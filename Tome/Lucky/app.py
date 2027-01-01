"""The casino as an app: the page with the Godot game (games/lucky) in it, and what the game asks besides Lucky.api.

GET  api/floor/                     -> the casino: every game with its rules and odds, machines, jackpot, daily wheel, tables
POST api/quib/   {}                 -> take the chips that a well-kept quib brings once a day
GET  api/daily/                     -> the daily wheel. It is spun at daily/spin/
POST api/tables/ {name, buy_in, seat_count, turn_seconds}                -> open a Hold'em table. Answers {ok, problem, id}
GET  api/tables/ID/?version=N       -> a table as this player may see it
POST api/tables/ID/ {do, turn, amount, word}    do: join, leave, close, start, back, fold, check, call or raise

Like everywhere in the casino, the site decides every result and moves every chip. The game shows, asks and waits.
Buying chips, moving them to a wallet and everything else that takes a password stays on the pages of the site.
"""
import re
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.templatetags.static import static
from django.urls import reverse
from django.utils.http import urlencode
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_GET

from Listings.dec_views import _can_manage_dec_admin
from Poker import services as poker
from Poker.models import PokerTable
from Chain.page import chain_view
from Quibloom.network import evr_name

from . import bank, daily, daily_pages, district, guests, holdem, play, quib_link
from .api import _problem, json_object
from .floor import HANDS, SCREENS, _bar, _house, _jackpot, _picture_rules, _purses, _seat, _short, about
from .games import BY_SLUG
from .models import House, Machine
from .proof import coins, plain
from .templatetags.lucky_holdem import holdem_tables

# Where the game can be opened at: ?at=wheel, ?at=machine-3, ?at=daily, ?at=holdem or ?at=table-7.
PLACE = re.compile(r'^[a-z0-9-]{1,40}$')
MOVES = ('fold', 'check', 'call', 'raise')
COULD_NOT_READ = 'The game sent something the site cannot read. Please reload the page.'


# ---------- The pages ----------

def _place(request):
    at = request.GET.get('at', '')
    return at if PLACE.match(at) else ''


@require_GET
@never_cache
@chain_view
def page(request, house_id):
    house = _house(house_id)
    return render(request, 'lucky/app.html', {
        **_bar(house, _seat(house, request.user), 'lucky'), 'at': _place(request), 'can_manage': _can_manage_dec_admin(request.user),
    })


@require_GET
@never_cache
@ensure_csrf_cookie
@xframe_options_sameorigin
def frame(request, house_id):
    """The game itself. It also works on its own, over the whole screen."""
    house = _house(house_id)
    names = {name: f'lucky_{name}' for name in ('state', 'start', 'move', 'reveal')}
    names |= {name: f'lucky_app_{name}' for name in ('floor', 'quib', 'daily', 'tables')}
    urls = {name: reverse(url, args=[house.pk]) for name, url in names.items()} | {'spin': reverse('lucky_daily_spin', args=[house.pk])}
    return render(request, 'lucky/frame.html', {'house': house, 'site': {'urls': urls, 'at': _place(request)}})


# ---------- What the game asks ----------

def _asked(methods, needs_player=True):
    """An address that only answers with JSON. The view gets the casino and what was sent."""
    def decorator(view):
        @wraps(view)
        def wrapped(request, house_id, **where):
            if request.method not in methods:
                response = _problem(405, 'This address cannot be used like that.')
                response['Allow'] = ', '.join(methods)
                return response
            if needs_player and not request.user.is_authenticated:
                return _problem(401, 'Please sign in to play for chips.')
            data = json_object(request) if request.method == 'POST' else {}
            if data is None:
                return _problem(400, COULD_NOT_READ)
            house = _house(house_id) if request.method == 'GET' else get_object_or_404(
                House.objects.here().exclude(status=House.STATUS_FAILED), pk=house_id)
            return JsonResponse(view(request, house, data, **where))
        return never_cache(csrf_protect(wrapped))
    return decorator


@_asked(('GET',), needs_player=False)
def floor(request, house, _data):
    user = request.user
    if user.is_authenticated:
        # Chips that are in a block by now.
        bank.settle(house, user)
    seat, risk = _seat(house, user), play.at_risk(house)
    games = [_game(game, highest=plain(coins(play.highest_bet(house, game, risk)))) for game in play.games_of(house)]
    games += [_machine(one) for one in play.machines_of(house).select_related('house')]
    open_round = seat and seat.rounds.filter(is_done=False).first()
    guest = guests.guest_of(user) if user.is_authenticated else None
    return {
        'title': house.title, 'coin': house.coin_name, 'evr': evr_name(house.network_mode), 'min_bet': plain(house.rules['min_bet']),
        'is_paused': house.status == House.STATUS_PAUSED, 'is_setting_up': house.status == House.STATUS_SETTING_UP,
        'sells_chips': house.sells_chips, 'is_signed_in': user.is_authenticated, 'guest_from': guest.home if guest else '',
        # Older versions of the game, on other copies of the site, ask for the age unless this is set.
        'is_adult': True, 'is_on_break': user.is_authenticated and quib_link.is_on_break(user),
        'balance': plain(coins(seat.balance_sats)) if seat else '0', 'bought': plain(coins(seat.bought_sats)) if seat else '0',
        'purses': [{'coin': coin, 'balance': balance} for coin, balance in _purses(seat)],
        'jackpot': _jackpot(house) or '0', 'jackpot_odds': house.rules['jackpot_odds'],
        'quib': _quib(house, user), 'games': games, 'holdem': _tables(house, user), 'daily': _wheel_sign(house, user),
        'open_round': open_round and {
            'game': open_round.game, 'name': BY_SLUG[open_round.game].name, 'machine': open_round.machine_id,
        } or None,
        'sprites': static('lucky/sprites/'), 'urls': _links(house),
    }


def _way_out(house):
    """Where a player goes back to: the town whose night district this is, else the arcade."""
    joined = district.of_house(house)
    return reverse('frontier', args=[joined.land_id]) if joined else reverse('dec_poker_lobby')


def _links(house):
    """Pages of the site that the game can send a player to."""
    here = reverse('lucky', args=[house.pk])
    urls = {name: reverse(f'lucky_{name}', args=[house.pk]) for name in ('cashier', 'odds', 'rounds', 'trophies', 'coin')}
    return {
        **urls, 'login': f'{settings.LOGIN_URL}?{urlencode({"next": here})}', 'daily': reverse('lucky_daily', args=[house.pk]),
        'round': reverse('lucky_round', args=[0]), 'limits': reverse('casino_stats'), 'arcade': _way_out(house),
        **({'quib': reverse('quibloom', args=[house.garden_id])} if house.garden_id else {}),
    }


def _quib(house, user):
    """The quib that sits with a player and the chips it has for them today, or an invitation to get one. None for a visitor."""
    if not user.is_authenticated:
        return None
    shown = quib_link.chips_today(house, user)
    garden = shown['garden']
    if not (shown['quib'] or shown['chips']):
        return None
    return {
        'quib': shown['quib'], 'chips': plain(shown['chips']), 'can_collect': shown['can_collect'], 'note': shown['note'],
        'garden': garden and {'title': garden.title, 'url': reverse('quibloom', args=[garden.pk])},
    }


def _game(game, at=None, **more):
    told = about(game, at)
    return {
        'id': f'machine-{at.pk}' if at else game.slug, 'slug': game.slug, 'machine': at and at.pk, 'name': at.title if at else game.name,
        'kind': game.kind, 'tagline': game.tagline, 'choices': [[str(value), label] for value, label, *_rest in game.choices], 'rules': _picture_rules(game),
        'sprites': SCREENS.get(game.slug, ()), 'cards': HANDS.get(game.slug, ()), 'how': list(game.how), 'returned': told['returned'],
        'tables': [{**table, 'rows': [[str(cell) for cell in row] for row in table['rows']]} for table in told['tables']], **more,
    }


def _machine(one):
    is_open = one.status == Machine.STATUS_OPEN
    return _game(
        BY_SLUG[one.game], one, highest=plain(coins(play.highest_at(one))) if is_open else '0', pays=one.coin_name,
        pays_chips=one.pays_chips, pool=_short(one.pool_sats),
    )


@_asked(('POST',))
def quib_chips(request, house, _data):
    """The chips that a well-kept quib brings once a day."""
    try:
        entry = quib_link.claim_chips(house, request.user)
    except play.LuckyError as exc:
        return {'ok': False, 'problem': str(exc)}
    return {'ok': True, 'problem': '', 'amount': plain(coins(entry.amount_sats))}


# ---------- The daily wheel ----------

def _wheel_sign(house, user):
    """What the floor says about the daily wheel, or None where there is none."""
    stands = daily_pages.standing(house, user, reverse('lucky', args=[house.pk]))
    if stands is None or not stands['wheel'].is_open and not stands['today']:
        return None
    return {
        'closed': stands['closed'], 'is_done': bool(stands['today']), 'next': stands['next'].isoformat(),
        'can_spin': not (stands['today'] or stands['closed'] or stands['obstacle']),
    }


@_asked(('GET',), needs_player=False)
def daily_wheel(request, house, _data):
    bank.settle(house)
    user = request.user
    stands = daily_pages.standing(house, user, reverse('lucky', args=[house.pk]))
    if stands is None or not stands['wheel'].is_open and not stands['today']:
        return {'ok': False, 'problem': 'There is no daily wheel here right now.'}
    wheel, spun = stands['wheel'], daily.spin_today(house, user)
    # After the spin the wheel stays as it was then, with the place where it stopped.
    places = spun.places if spun else daily.shown(wheel, user)
    # The fingerprint of the secret has to be seen before the word is chosen, so everyone who can spin gets a seat.
    book = play.open_book(play.seat_of(house, user)) if user.is_authenticated and not spun else None
    terms = daily_pages._quib_terms(wheel, user)
    return {
        'ok': True, 'problem': '', 'closed': stands['closed'], 'obstacle': stands['obstacle'],
        'can_spin': not (spun or stands['closed'] or stands['obstacle']), 'next': stands['next'].isoformat(),
        'pieces': [{'place': one['place'], 'tone': one['tone'], 'start': float(one['start']), 'end': float(one['end'])}
                   for one in daily_pages.drawing(places)],
        'places': [{'sprite': one['sprite'], 'words': daily.prize_words(one)} for one in places],
        'rows': [{'words': row['words'], 'odds': row['odds'], 'tone': row['tone'], 'sprite': row['place']['sprite']} for row in daily_pages._table(places)],
        'today': _won(spun) if spun else None, 'seen': daily.fingerprint(places), 'spins_left': daily_pages._spins_left(wheel),
        'commitment': book.commitment if book else '', 'word': book.word if book else '',
        'has_quibs': bool(terms['has_quibs'] and not terms['no_quibs']), 'no_quibs': terms['no_quibs'] or '',
        'quib_cost': plain(terms['quib_cost']), 'claim_days': terms['claim_days'], 'new_days': daily.NEW_FOR.days,
        'claims': len(daily.open_claims(user).filter(house=house)) if user.is_authenticated else 0,
    }


def _won(spun):
    told = daily_pages.result(spun)
    return {'place': spun.place, **{name: told[name] for name in ('sprite', 'words', 'is_win', 'is_quib', 'is_single', 'is_chips')}}


# ---------- Hold'em ----------

def _tables(house, user):
    """The tables on the floor, or None where there are none."""
    found = holdem_tables(house, user)
    if found is None:
        return None

    def row(one):
        table = one['table']
        return {'id': table.pk, 'name': table.name, 'host': table.host.username, 'taken': table.taken, 'seats': table.seat_count,
                'buy_in': plain(one['buy_in']), 'is_playing': table.status == PokerTable.STATUS_PLAYING}
    return {
        'mine': [row(one) for one in found['mine']], 'free': [row(one) for one in found['free']], 'can_open': bool(found['can_open']),
        'usual': found['usual'], 'least': plain(found['least']), 'seats': list(found['seats']), 'turns': list(found['turns']),
    }


def _whole(value):
    """A whole number that the game sent, or None."""
    return value if type(value) is int else int(value) if isinstance(value, str) and value.isdecimal() and len(value) < 15 else None


@_asked(('POST',))
def tables(request, house, data):
    try:
        table = poker.open_table(
            request.user, data.get('name'), _whole(data.get('seat_count')), _whole(data.get('turn_seconds')) or 30,
            str(data.get('word') or ''), house=house, buy_in=data.get('buy_in'),
        )
    except ValueError as exc:
        return {'ok': False, 'problem': str(exc)}
    return {'ok': True, 'problem': '', 'id': table.pk}


@_asked(('GET', 'POST'))
def table(request, house, data, table_id):
    get_object_or_404(PokerTable, pk=table_id, house=house)
    problem = ''
    if request.method == 'POST':
        try:
            _do(request.user, table_id, data)
        except ValueError as exc:
            problem = str(exc)
    poker.refresh(table_id)
    known = _whole(request.GET.get('version')) if request.method == 'GET' else None
    return {'ok': not problem, 'problem': problem, 'table': _table(request, house, table_id, known)}


def _do(user, table_id, data):
    what = data.get('do')
    simple = {'leave': poker.leave_table, 'close': poker.cancel_table, 'start': poker.start_table, 'back': poker.come_back}
    if what == 'join':
        poker.join_table(user, table_id, str(data.get('word') or ''))
    elif what in simple:
        simple[what](user, table_id)
    elif what in MOVES:
        poker.act(user, table_id, _whole(data.get('turn')), what, _whole(data.get('amount')))
    else:
        raise poker.PokerError(COULD_NOT_READ)


def _table(request, house, table_id, known):
    one = PokerTable.objects.select_related('host', 'winner', 'house').get(pk=table_id)
    view = poker.table_view(one, request.user)
    if known == one.version:
        return {'unchanged': True, 'version': one.version, 'seconds_left': view['seconds_left']}
    seats = list(one.seats.filter(left_at__isnull=True).select_related('player'))
    stake, seat = holdem.buy_in_of(one), _seat(house, request.user)
    return {
        **view, 'name': one.name, 'coin': house.coin_name, 'buy_in': plain(stake), 'pot_of_game': plain(stake * len(seats)),
        'full_pot': plain(stake * one.seat_count), 'was_shared': one.was_shared,
        'shares': [{'name': seat.player.username, 'amount': plain(coins(seat.paid_sats))} for seat in seats if seat.paid_sats],
        'quibs': {str(player): quib for player, quib in holdem.quibs_at(one, [seat.player for seat in seats]).items()},
        'balance': plain(coins(seat.balance_sats)) if seat else '0',
        'link': request.build_absolute_uri(f'{reverse("lucky", args=[house.pk])}?at=table-{one.pk}'),
        'record': reverse('poker_table', args=[one.pk]),
    }

