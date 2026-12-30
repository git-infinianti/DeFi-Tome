"""The floor of a casino: its front room, the page of each game, free practice, and rounds to look back at.

The games themselves run in the browser (static/js/lucky*.js) and talk to Lucky.api. These pages never decide a result.
"""
import re
from decimal import ROUND_DOWN, Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from Practice.actions import refresh_actions
from Practice.chain import EVR
from Practice.page import practice_view
from Quibloom.network import evr_name

from . import bank, play, practice as pretend
from .api import round_answer
from .games import BY_SLUG, GAMES
from .games.base import CARDS, MINI, SLOTS, IllegalMove
from .games.fair import commitment
from .models import House, Round, Seat, Trophy
from .proof import coins, is_round_right, plain, rules_hash

ROUNDS_ON_A_PAGE = 30
GROUPS = ((SLOTS, 'Slots'), (MINI, 'Mini games'), (CARDS, 'Card games'))
# What stands in the window of a cabinet. Card games show playing cards.
SCREENS = {
    'lucky-lanterns': ('lantern', 'golden_light', 'seven'), 'night-garden': ('bloomquib', 'egg', 'violquib'),
    'tide-pool': ('tidequib', 'moon_drop', 'coralquib'), 'starfall': ('dusquib', 'star', 'lunquib'),
    'wheel': ('moon_drop',), 'light-drop': ('light', 'lantern'), 'scratch': ('crown', 'crown', 'crown'), 'thorns': ('leaf', 'thorn', 'leaf'),
}
HANDS = {
    'blackjack': ('AS', 'KH'), 'video-poker': ('10H', 'JH', 'QH'), 'three-card': ('QD', 'QC', 'QS'), 'baccarat': ('9H', 'KS'),
    'high-low': ('7C', 'JD'),
}
# Rules of a game that its picture needs before the first round.
FOR_THE_PICTURE = ('reels', 'art', 'lines', 'scatter_pays', 'free_spins', 'free_times', 'wheels', 'rows', 'fields', 'most_paid')


# ---------- What a page needs ----------

def _house(house_id):
    """A casino for players. One that never came to be is not there."""
    house = get_object_or_404(House.objects.here().exclude(status=House.STATUS_FAILED).select_related('garden'), pk=house_id)
    if house.status == House.STATUS_SETTING_UP:
        # Open it when its transaction is in a block, whoever is looking.
        refresh_actions(house.created_by)
        bank.refresh_house(house)
    return house


def coin_label(house):
    """What amounts are counted in. Test EVR has no value, so it always says that it is test EVR."""
    return evr_name(house.network_mode) if house.coin == EVR else house.coin_name


def _seat(house, user):
    """The seat of a visitor, or None. Looking around doesn't make one."""
    return Seat.objects.filter(house=house, user=user).first() if user.is_authenticated else None


def gives_back(game):
    """What comes back in the long run, as a sentence."""
    numbers = re.sub(r'[\d.]+', r'\g<0>%', game.returned)
    if game.returned_note.startswith('of '):
        return f'Gives back {numbers} {game.returned_note}, in the long run'
    of_what = '' if ' on ' in numbers else ' of all bets'
    note = f' {game.returned_note}' if game.returned_note else ''
    return f'Gives back {numbers}{of_what}{note} in the long run'


def _card(card):
    """A card for the template, with the dressed quib that stands on a picture card."""
    rank, suit = card[:-1], card[-1]
    return {'rank': rank, 'suit': suit.lower(), 'face': {'J': 'knight', 'Q': 'queen', 'K': 'king'}.get(rank, '')}


def _cabinet(game, url, highest):
    return {
        'game': game, 'url': url, 'highest': highest, 'returned': gives_back(game), 'sprites': SCREENS.get(game.slug, ()),
        'cards': [_card(card) for card in HANDS.get(game.slug, ())],
    }


def _groups(cabinets):
    found = ((name, kind, [one for one in cabinets if one['game'].kind == kind]) for kind, name in GROUPS)
    return [group for group in found if group[2]]


def _short(sats):
    """A balance to read: four places are enough, and never more than is there. The cashier has all of them."""
    amount = coins(sats)
    return plain(amount.quantize(Decimal('0.0001'), ROUND_DOWN) if amount >= Decimal('0.01') else amount)


def _bar(house, seat, here=''):
    """The balance and links on top of the pages."""
    return {'house': house, 'seat': seat, 'balance': _short(seat.balance_sats) if seat else '0', 'coin': coin_label(house), 'here': here}


def _picture_rules(game):
    """What the script needs to draw a game before anything is played. Letters and numbers, nothing that decides a round."""
    rules = {name: getattr(game, name) for name in FOR_THE_PICTURE if hasattr(game, name)}
    if game.kind == SLOTS:
        rules['symbols'] = {letter: {'name': name, 'pays': pays} for letter, (name, pays) in game.symbols.items()}
        rules['shares'] = game.shares
    if game.slug == 'light-drop':
        rules['slots'] = {value: [tenths / 10 for tenths in game.slots(value)] for value, _label in game.choices}
    if game.slug == 'wheel':
        rules['wheels'] = {value: [tenths / 10 for tenths in wheel] for value, wheel in game.wheels.items()}
    if game.slug == 'scratch':
        rules['prizes'] = [{'symbol': symbol, 'name': name, 'pays': multiple} for symbol, name, multiple, _count in game.prizes]
    if game.slug == 'video-poker':
        rules['pays'] = [{'hand': hand, 'name': name, 'pays': multiple} for hand, (name, multiple) in game.pays.items()]
    return rules


def _config(game, **more):
    return {
        'slug': game.slug, 'name': game.name, 'kind': game.kind, 'choices': [list(choice) for choice in game.choices],
        'rules': _picture_rules(game), 'names': {one.slug: one.name for one in GAMES},
        'sprites': static('lucky/sprites/'), **more,
    }


# ---------- A casino ----------

@require_GET
@never_cache
@practice_view
def home(request, house_id):
    house = _house(house_id)
    if request.user.is_authenticated:
        # Chips that are in a block by now.
        bank.settle(house, request.user)
    seat, risk = _seat(house, request.user), play.at_risk(house)
    cabinets = [
        _cabinet(game, reverse('lucky_game', args=[house.pk, game.slug]), plain(coins(play.highest_bet(house, game, risk))))
        for game in play.games_of(house)
    ]
    open_round = seat and seat.rounds.filter(is_done=False).first()
    return render(request, 'lucky/home.html', {
        **_bar(house, seat, 'lucky'), 'groups': _groups(cabinets), 'is_paused': house.status == House.STATUS_PAUSED,
        'is_setting_up': house.status == House.STATUS_SETTING_UP, 'min_bet': house.rules['min_bet'],
        'has_chips': bool(seat and seat.balance_sats), 'open_round': open_round,
        'open_game': open_round and BY_SLUG[open_round.game],
    })


@login_required
@require_GET
@never_cache
@ensure_csrf_cookie
def game(request, house_id, slug):
    house, one = _house(house_id), BY_SLUG.get(slug)
    if one is None or not play.is_on(house, one):
        raise Http404
    bank.settle(house, request.user)
    seat = play.seat_of(house, request.user)
    urls = {what: reverse(f'lucky_{what}', args=[house.pk]) for what in ('state', 'start', 'move', 'reveal', 'cashier', 'rounds', 'trophies')}
    urls.update(game=reverse('lucky_game', args=[house.pk, 'any']), login=f'{settings.LOGIN_URL}?next={request.path}',
                round=reverse('lucky_round', args=[0]))
    return render(request, 'lucky/game.html', {
        **_bar(house, seat, slug), **_about(one), 'odds_url': reverse('lucky_odds', args=[house.pk]),
        'config': _config(one, place=str(house.pk), coin=coin_label(house), urls=urls, pretend=False),
        'others': [(other.name, reverse('lucky_game', args=[house.pk, other.slug])) for other in play.games_of(house) if other is not one],
    })


def _about(one):
    return {
        'game': one, 'returned': gives_back(one), 'tables': [
            {'title': title, 'headings': headings, 'rows': rows} for title, headings, rows in one.odds()
        ],
    }


# ---------- Practice ----------

@require_GET
@never_cache
def practice(request):
    highest = plain(coins(pretend.MAX_BET))
    return render(request, 'lucky/practice.html', {
        'groups': _groups([_cabinet(one, reverse('lucky_practice_game', args=[one.slug]), highest) for one in GAMES]),
        'coin': 'pretend chips', 'start': coins(pretend.START), 'houses': House.objects.here().filter(status=House.STATUS_OPEN),
    })


@require_GET
@never_cache
@ensure_csrf_cookie
def practice_game(request, slug):
    one = BY_SLUG.get(slug)
    if one is None:
        raise Http404
    urls = {what: reverse(f'lucky_practice_{what}') for what in ('state', 'start', 'move', 'reveal')}
    urls['game'] = reverse('lucky_practice_game', args=['any'])
    return render(request, 'lucky/game.html', {
        **_about(one), 'is_practice': True, 'coin': 'pretend chips',
        'config': _config(one, place='practice', coin='pretend chips', urls=urls, pretend=True),
        'others': [(other.name, reverse('lucky_practice_game', args=[other.slug])) for other in GAMES if other is not one],
    })


# ---------- Looking back ----------

@login_required
@require_GET
@never_cache
def rounds(request, house_id):
    """All rounds of one player. The totals are of every page, so that nobody has to add up what they lost."""
    house = _house(house_id)
    seat = play.seat_of(house, request.user)
    done = seat.rounds.filter(is_done=True)
    page = Paginator(done.select_related('book').order_by('-id'), ROUNDS_ON_A_PAGE).get_page(request.GET.get('page'))
    totals = done.aggregate(staked=Sum('staked_sats'), paid=Sum('paid_sats'))
    staked, paid = totals['staked'] or 0, totals['paid'] or 0
    return render(request, 'lucky/rounds.html', {
        **_bar(house, seat, 'rounds'), 'page': page, 'rows': [_row(one) for one in page],
        'staked': coins(staked), 'paid': coins(paid), 'difference': coins(paid - staked),
        'gap': coins(abs(paid - staked)), 'open_round': seat.rounds.filter(is_done=False).first(),
    })


def _row(one):
    return {
        'round': one, 'name': BY_SLUG[one.game].name, 'staked': coins(one.staked_sats), 'paid': coins(one.paid_sats),
        'difference': coins(one.paid_sats - one.staked_sats), 'can_check': one.book.revealed_at is not None,
    }


@require_GET
@never_cache
def round_page(request, round_id):
    """One round, for anyone who has the link once its secret is out. Who played it is not told."""
    one = get_object_or_404(Round.objects.select_related('book', 'seat__house'), pk=round_id)
    is_mine = request.user.is_authenticated and one.seat.user_id == request.user.pk
    if one.book.revealed_at is None and not is_mine:
        raise Http404
    house, one_game = one.seat.house, BY_SLUG[one.game]
    if not one.is_done:
        return redirect('lucky_game', house.pk, one.game)
    same_rules = rules_hash(house.options, house.coin) == house.rules_hash
    try:
        shown = round_answer(one, play.result_of(one))
    except (IllegalMove, KeyError):
        shown = None
    trophy = Trophy.objects.filter(round=one).first()
    return render(request, 'lucky/round.html', {
        **_bar(house, None), **_row(one), 'game': one_game, 'is_mine': is_mine, 'gap': coins(abs(one.paid_sats - one.staked_sats)),
        'bet': coins(one.bet_sats), 'moves': describe(one), 'trophy': trophy if trophy and (is_mine or trophy.status == Trophy.STATUS_MADE) else None,
        'same_rules': same_rules, 'is_right': one.book.revealed_at is not None and is_right(one),
        'config': shown and _config(one_game, place=str(house.pk), coin=coin_label(house), urls={}, pretend=False, shown=shown),
    })


def is_right(one):
    """Whether the secret is the one that was promised, and the round comes out the same when it is played again."""
    book = one.book
    return commitment(book.secret) == book.commitment and is_round_right(
        book.secret, book.word, one.number, one.game, one.bet_sats, one.moves, one.staked_sats, one.paid_sats,
    )


MOVES = {
    'hit': 'Took a card', 'stand': 'Stood', 'double': 'Doubled the bet for one more card', 'split': 'Split the pair into two hands',
    'raise': 'Raised with a second bet', 'fold': 'Folded', 'higher': 'Guessed higher', 'lower': 'Guessed lower', 'stop': 'Stopped and took the win',
}


def describe(one):
    """The moves of a round in words."""
    choice, *moves = one.moves
    label = dict((value, name) for value, name, *_rest in BY_SLUG[one.game].choices).get(choice)
    return [*([f'Chose {label}'] if label else []), *(_move_name(move) for move in moves)]


def _move_name(move):
    if isinstance(move, list):
        places = ', '.join(str(place + 1) for place in move if type(place) is int)
        return f'Kept card {places}' if len(move) == 1 else f'Kept cards {places}' if move else 'Kept no cards'
    if type(move) is int:
        return f'Turned over leaf {move + 1}'
    return MOVES.get(move, str(move))
