"""The floor of a casino: its front room, the page of each game, and rounds to look back at.

The games themselves run in the browser (static/js/lucky*.js) and talk to Lucky.api. These pages never decide a result.
"""
import re
from decimal import ROUND_DOWN, Decimal

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.templatetags.static import static
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from Chain.actions import refresh_actions
from Chain.page import chain_view
from Quibloom.network import evr_name

from . import bank, play
from .api import round_answer
from .games import BY_SLUG, GAMES
from .games.base import CARDS, MINI, SLOTS, IllegalMove
from .games.fair import commitment
from .models import House, Machine, Round, Seat, Trophy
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


def _pays_on_average(machine):
    """The same for a machine that pays another coin, where a percentage would need a price."""
    average = (Decimal(BY_SLUG[machine.game].returned) / 100 * machine.term('rate')).quantize(Decimal('0.0001'), ROUND_DOWN)
    return f'A bet of 1 {machine.house.coin_name} wins {plain(average)} {machine.coin_name} on average in the long run'


def _card(card):
    """A card for the template, with the dressed quib that stands on a picture card."""
    rank, suit = card[:-1], card[-1]
    return {'rank': rank, 'suit': suit.lower(), 'face': {'J': 'knight', 'Q': 'queen', 'K': 'king'}.get(rank, '')}


def _cabinet(game, url, highest):
    return {
        'game': game, 'url': url, 'highest': highest, 'returned': gives_back(game), 'sprites': SCREENS.get(game.slug, ()),
        'cards': [_card(card) for card in HANDS.get(game.slug, ())],
    }


def _machine_cabinet(house, one):
    game = BY_SLUG[one.game]
    is_open = one.status == Machine.STATUS_OPEN
    return {
        **_cabinet(game, reverse('lucky_machine', args=[house.pk, one.pk]), plain(coins(play.highest_at(one))) if is_open else '0'),
        'machine': one, 'pool': _short(one.pool_sats), 'returned': gives_back(game) if one.pays_chips else _pays_on_average(one),
    }


def _groups(cabinets):
    found = ((name, kind, [one for one in cabinets if one['game'].kind == kind]) for kind, name in GROUPS)
    return [group for group in found if group[2]]


def _short(sats):
    """A balance to read: four places are enough, and never more than is there. The cashier has all of them."""
    amount = coins(sats)
    return plain(amount.quantize(Decimal('0.0001'), ROUND_DOWN) if amount >= Decimal('0.01') else amount)


def _bar(house, seat, here=''):
    """The balance and links on top of the pages. town: the town whose night district this casino is, where players came from."""
    from . import district
    joined = district.of_house(house)
    return {
        'town': joined.land if joined else None, 'closed_text': '' if joined else district.CLOSED_TEXT,
        'house': house, 'seat': seat, 'balance': _short(seat.balance_sats) if seat else '0', 'coin': house.coin_name, 'here': here,
        # Of the balance, the chips that were bought with EVR: only they can win the jackpot.
        'bought': _short(seat.bought_sats) if seat else '0',
    }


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


def _jackpot(house):
    """The EVR that any slot machine can pay now, to read. Nothing while there is too little."""
    return plain(coins(play.jackpot(house)).quantize(Decimal('0.01'), ROUND_DOWN)) if play.jackpot(house) else None


def _purses(seat):
    """What a player won in other coins and did not move to their wallet yet."""
    return [(purse.coin_name, _short(purse.balance_sats)) for purse in seat.purses.filter(balance_sats__gt=0)] if seat else []


# ---------- A casino ----------

@require_GET
@never_cache
@chain_view
def home(request, house_id):
    """The casino as plain pages, for browsers and readers that the app is nothing for. The app is in app.py."""
    house = _house(house_id)
    if request.user.is_authenticated:
        # Chips that are in a block by now.
        bank.settle(house, request.user)
    seat, risk = _seat(house, request.user), play.at_risk(house)
    cabinets = [
        _cabinet(game, reverse('lucky_game', args=[house.pk, game.slug]), plain(coins(play.highest_bet(house, game, risk))))
        for game in play.games_of(house)
    ]
    cabinets += [_machine_cabinet(house, one) for one in play.machines_of(house).select_related('house')]
    open_round = seat and seat.rounds.filter(is_done=False).first()
    return render(request, 'lucky/home.html', {
        **_bar(house, seat, 'lucky'), 'groups': _groups(cabinets), 'is_paused': house.status == House.STATUS_PAUSED,
        'is_setting_up': house.status == House.STATUS_SETTING_UP, 'min_bet': house.rules['min_bet'], 'purses': _purses(seat),
        'has_chips': bool(seat and seat.balance_sats), 'open_round': open_round,
        'jackpot': _jackpot(house), 'jackpot_odds': house.rules['jackpot_odds'],
        'open_game': open_round and BY_SLUG[open_round.game],
    })


def _game_page(view):
    """What the pages of all games have in common: for players who are signed in, never kept, with a token to play."""
    return login_required(require_GET(never_cache(ensure_csrf_cookie(view))))


@_game_page
def game(request, house_id, slug):
    house, one = _house(house_id), BY_SLUG.get(slug)
    if one is None or not play.is_on(house, one):
        raise Http404
    return _show_game(request, house, one)


@_game_page
def machine(request, house_id, machine_id):
    house = _house(house_id)
    one = get_object_or_404(house.machines.select_related('house').exclude(status=Machine.STATUS_FAILED), pk=machine_id)
    if one.status not in (Machine.STATUS_OPEN, Machine.STATUS_PAUSED):
        messages.info(request, f'{one.title} is closed. Here are the other games.')
        return redirect('lucky', house.pk)
    return _show_game(request, house, BY_SLUG[one.game], one)


def _show_game(request, house, one, at=None):
    """at: the slot machine that it is played at."""
    bank.settle(house, request.user)
    seat = play.seat_of(house, request.user)
    urls = {what: reverse(f'lucky_{what}', args=[house.pk]) for what in ('state', 'start', 'move', 'reveal', 'cashier', 'rounds', 'trophies')}
    urls.update(game=reverse('lucky_game', args=[house.pk, 'any']), login=f'{settings.LOGIN_URL}?next={request.path}',
                round=reverse('lucky_round', args=[0]), floor=reverse('lucky_pages', args=[house.pk]))
    others = [(other.name, reverse('lucky_game', args=[house.pk, other.slug])) for other in play.games_of(house) if other is not one]
    others += [(other.title, reverse('lucky_machine', args=[house.pk, other.pk])) for other in play.machines_of(house) if other != at]
    return render(request, 'lucky/game.html', {
        **_bar(house, seat, one.slug), **about(one, at), 'odds_url': reverse('lucky_odds', args=[house.pk]), 'machine': at,
        'name': at.title if at else one.name, 'pool': at and _short(at.pool_sats),
        'config': _config(one, place=f'{house.pk}-{at.pk}' if at else str(house.pk), coin=house.coin_name, urls=urls, machine=at and at.pk, evr=evr_name(house.network_mode)),
        'others': others, 'jackpot': at and _jackpot(house), 'jackpot_odds': house.rules['jackpot_odds'],
    })


MULTIPLE = re.compile(r'^([\d,.]+)x$')


def about(one, at=None):
    """What a page tells about a game. A machine that pays another coin has its prizes as amounts of that coin."""
    if at is None or at.pays_chips:
        return {'game': one, 'returned': gives_back(one), 'tables': [
            {'title': title, 'headings': headings, 'rows': rows} for title, headings, rows in one.odds()
        ]}
    bet = at.term('min_bet')

    def prize(cell, share):
        found = MULTIPLE.match(str(cell))
        if not found:
            return cell
        won = Decimal(found[1].replace(',', '')) * at.term('rate') * bet / share
        return f'{plain(won.quantize(Decimal("0.00000001"), ROUND_DOWN))} {at.coin_name}'
    tables = []
    for title, headings, rows in one.odds():
        # Slots tell what one line or one way pays, which is only a share of the whole bet.
        name = re.sub(r', times (?:the bet on one line|a 25th of the bet, for each way)$', ' on one line' if one.lines else ' for each way', title)
        share = one.shares if name != title else 1
        tables.append({
            'title': f'{name}, for a bet of {plain(bet)} {at.house.coin_name}',
            'headings': [heading.replace(', times the bet', '') for heading in headings],
            'rows': [[prize(cell, share) for cell in row] for row in rows],
        })
    return {'game': one, 'returned': _pays_on_average(at), 'tables': tables}


# ---------- Looking back ----------

@login_required
@require_GET
@never_cache
def rounds(request, house_id):
    """All rounds of one player. The totals are of every page, so that nobody has to add up what they lost."""
    house = _house(house_id)
    seat = play.seat_of(house, request.user)
    done = seat.rounds.filter(is_done=True)
    page = Paginator(done.select_related('book', 'machine__house', 'seat__house').order_by('-id'), ROUNDS_ON_A_PAGE).get_page(request.GET.get('page'))
    in_chips, staked = Q(machine=None) | Q(machine__coin=house.coin), done.aggregate(sum=Sum('staked_sats'))['sum'] or 0
    paid = done.filter(in_chips).aggregate(sum=Sum('paid_sats'))['sum'] or 0
    others = done.exclude(in_chips).order_by().values_list('machine__coin_name').annotate(sum=Sum('paid_sats'))
    return render(request, 'lucky/rounds.html', {
        **_bar(house, seat, 'rounds'), 'page': page, 'rows': [_row(one) for one in page],
        'staked': coins(staked), 'paid': coins(paid), 'difference': coins(paid - staked),
        'gap': coins(abs(paid - staked)), 'other_wins': [(name, coins(sats)) for name, sats in others], 'open_round': seat.rounds.filter(is_done=False).first(),
    })


def _row(one):
    return {
        'round': one, 'name': one.machine.title if one.machine else BY_SLUG[one.game].name, 'staked': coins(one.staked_sats),
        'paid': coins(one.paid_sats), 'paid_coin': one.paid_coin_name, 'pays_chips': one.pays_chips,
        'difference': coins(one.paid_sats - one.staked_sats) if one.pays_chips else None, 'can_check': one.book.revealed_at is not None,
        'jackpot': coins(one.jackpot_sats or 0),
    }


@require_GET
@never_cache
def round_page(request, round_id):
    """One round, for anyone who has the link once its secret is out. Who played it is not told."""
    one = get_object_or_404(Round.objects.select_related('book', 'seat__house', 'machine__house'), pk=round_id)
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
        'config': shown and _config(one_game, place=str(house.pk), coin=house.coin_name, urls={}, shown=shown),
    })


def is_right(one):
    """Whether the secret is the one that was promised, and the round comes out the same when it is played again."""
    book = one.book
    return commitment(book.secret) == book.commitment and is_round_right(
        book.secret, book.word, one.number, one.game, one.bet_sats, one.moves, one.staked_sats, one.paid_sats, one.rate,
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
