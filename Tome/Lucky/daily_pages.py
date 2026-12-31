"""The pages of the daily wheel: the one where players spin it, and the one where admins look after it."""
import math
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect, ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from Listings.dec_views import _can_manage_dec_admin
from Practice.actions import refresh_actions
from Practice.chain import EVR, ISSUE_COSTS, PracticeError, call, to_amount, user_addresses
from Practice.models import ChainAction
from Practice.page import announce, attempt, practice_view
from Quibloom import game, quibs, upkeep
from Quibloom.models import Garden
from Quibloom.rules import RARITIES
from User.password_check import password_required

from . import bank, daily, deposits, play
from .api import json_object
from .floor import _bar, _seat
from .models import DailyWheel, House, QuibClaim
from .proof import coins, plain

SPINS_SHOWN = 10
QUIB_COST = to_amount(ISSUE_COSTS['unique'][1])
QUIB_CHOICE = 'quib:'


def _house(house_id):
    return get_object_or_404(House.objects.here().exclude(status=House.STATUS_FAILED), pk=house_id)


# ---------- The picture ----------

# One colour for each place, dark enough for the sprites and all different. What there is only one of is gold.
TONES = ('#3f4f7d', '#a4447a', '#1f6f73', '#6b4bb3', '#8c4a2f', '#2c6aa0', '#2f6b3f', '#7d2f4f', '#177a8c', '#6d6420', '#4a4a9f')
NOTHING_TONE, SINGLE_TONE = '#2a2147', '#ffd36b'
# Quibs, from common to ultra rare.
QUIB_TONES = ('#55705a', '#2f7d5b', '#2f6fb0', '#8a4bc4', '#c2418a')
RADIUS = 96
# A place that is wider than this part of the wheel is cut into pieces, which lie apart. Together they are as wide as it is likely.
WIDEST = 1 / 7


def tones(places):
    """The colour of each place."""
    left = iter(TONES)
    return [QUIB_TONES[one['level']] if daily.is_quib(one) else NOTHING_TONE if not one['coin'] else SINGLE_TONE if one['is_single'] else next(left, TONES[-1]) for one in places]


def drawing(places):
    """The pieces of a wheel, clockwise from the top. All pieces of a place together are exactly as wide as it is likely."""
    if not places:
        return []
    total, pieces = sum(one['weight'] for one in places), []
    for index, (one, tone) in enumerate(zip(places, tones(places), strict=True)):
        share = one['weight'] / total
        count = math.ceil(share / WIDEST) if len(places) > 1 else 1
        # Spread evenly, and never two at the same spot, so the order is always the same.
        pieces += [((turn + 0.5) / count + index * 1e-6, index, one, tone, share / count) for turn in range(count)]
    drawn, start = [], 0.0
    for _order, index, one, tone, share in sorted(pieces, key=lambda piece: piece[:2]):
        end = start + share * 360
        drawn.append({'place': index, 'tone': tone, 'is_gold': tone == SINGLE_TONE, 'path': _path(start, end),
                      'start': f'{start:.4f}', 'end': f'{end:.4f}', **_on_it(one, start, end)})
        start = end
    return drawn


def _path(start, end):
    if end - start > 359.99:
        return f'M0 -{RADIUS}A{RADIUS} {RADIUS} 0 1 1 0 {RADIUS}A{RADIUS} {RADIUS} 0 1 1 0 -{RADIUS}Z'
    (x1, y1), (x2, y2) = ((RADIUS * math.sin(math.radians(angle)), -RADIUS * math.cos(math.radians(angle))) for angle in (start, end))
    return f'M0 0L{x1:.3f} {y1:.3f}A{RADIUS} {RADIUS} 0 {int(end - start > 180)} 1 {x2:.3f} {y2:.3f}Z'


def _on_it(one, start, end):
    """The sprite and the amount on a piece, as large as it has room for. A very narrow one has neither, and is told by its colour."""
    width = math.radians(min(end - start, 60)) * 78
    size = min(28, width * 0.82)
    amount = plain(coins(one['sats'])) if one['coin'] and not one['is_single'] else ''
    return {
        'middle': f'{(start + end) / 2:.3f}', 'sprite': one['sprite'] if size >= 7 else '', 'size': f'{size:.1f}', 'left': f'{-size / 2:.1f}',
        'top': f'{-RADIUS + 4:.1f}', 'text': amount if len(amount) * 5 < width * 0.8 else '', 'text_at': f'{-RADIUS + 14 + size:.1f}',
    }


def _table(places):
    """What can be won and how likely it is, the quibs first, and then the best chance."""
    rows = [
        {'words': daily.prize_words(one), 'odds': words.split(', ', 1), 'tone': tone, 'share': share, 'place': one}
        for (one, share, words), tone in zip(daily.odds(places), tones(places), strict=True)
    ] if places else []
    return sorted(rows, key=lambda row: (not daily.is_quib(row['place']), not row['place']['coin'], -row['share']))


# ---------- For players ----------

def result(one):
    """What a spin gave, for a page. one: a DailySpin."""
    place = one.places[one.place]
    is_chips = one.coin == one.seat.house.coin
    return {
        'spin': one, 'sprite': place['sprite'], 'words': daily.prize_words(place), 'is_win': bool(one.coin) or daily.is_quib(place), 'is_quib': daily.is_quib(place), 'is_single': place['is_single'],
        'is_chips': is_chips,
    }


def standing(house, user, back):
    """How things stand between a player and the wheel of a casino. None without a wheel."""
    wheel = DailyWheel.objects.filter(house=house).first()
    if wheel is None:
        return None
    day, spun = daily.today(), daily.spin_today(house, user)
    return {
        'house': house, 'wheel': wheel, 'today': result(spun) if spun else None, 'next': daily.start_of(day + 1),
        'closed': '' if spun else daily.why_closed(house, wheel, day, user), 'obstacle': None if spun else daily.why_not_you(house, user, back),
    }


@require_GET
@never_cache
@ensure_csrf_cookie
@practice_view
def daily_page(request, house_id):
    """For everyone to look at. Prizes that arrived meanwhile are counted first."""
    house = _house(house_id)
    bank.settle(house)
    can_manage = _can_manage_dec_admin(request.user)
    stands = standing(house, request.user, request.path)
    if stands is None or not stands['wheel'].is_open and not stands['today'] and not can_manage:
        if can_manage:
            return redirect('lucky_manage_daily', house.pk)
        messages.info(request, 'There is no daily wheel here right now.')
        return redirect('lucky', house.pk)
    # The fingerprint of the secret has to be seen before the word is chosen, so everyone who can spin gets a seat.
    seat, places = play.seat_of(house, request.user) if request.user.is_authenticated else None, daily.shown(stands['wheel'], request.user)
    book = play.open_book(seat) if seat else None
    past = list(seat.daily_spins.select_related('book', 'seat__house')[:SPINS_SHOWN]) if seat else []
    return render(request, 'lucky/daily.html', {
        **_bar(house, seat, 'daily'), **stands, 'pieces': drawing(places), 'rows': _table(places), 'seen': daily.fingerprint(places),
        'can_spin': not (stands['today'] or stands['closed'] or stands['obstacle']), 'book': book, 'can_manage': can_manage,
        'past': [{**result(one), 'day': daily.start_of(one.day), 'is_right': daily.is_right(one), 'rows': _spin_rows(one)} for one in past],
        'can_reveal': bool(book and any(one.book_id == book.pk for one in past)), 'spins_left': _spins_left(stands['wheel']),
        'new_days': daily.NEW_FOR.days, 'needed_evr': deposits.NEEDED, 'claims': [_claim(one) for one in daily.open_claims(request.user).filter(house=house)], **_quib_terms(stands['wheel'], request.user),
    })


def _claim(one):
    return {'claim': one, 'name': daily.quib_name(one.level), 'ordinary': daily.ordinary_chance(one), 'sprite': daily.QUIB_SPRITES[one.level],
            'has_upkeep': bool(upkeep.offered(one.garden.rules))}


def _quib_terms(wheel, user=None):
    """What has to be known about quibs before spinning, and why there are none if so."""
    has_places = any(daily.is_quib(one) for one in wheel.places)
    return {
        'has_quibs': has_places, 'no_quibs': has_places and daily.why_no_quibs(wheel, user), 'quib_garden': daily.garden_of(wheel),
        'quib_cost': QUIB_COST, 'quib_reserve': quibs.BURN_RESERVE, 'claim_days': daily.CLAIM_DAYS, 'quibs_left': daily.quibs_left(wheel, daily.today()),
    }


def _spins_left(wheel):
    return max(wheel.spins_a_day - daily.spins_on(wheel, daily.today()).count(), 0)


def _spin_rows(one):
    """The places of an earlier spin, in the order in which the draw counts them."""
    return [{'words': daily.prize_words(place), 'weight': place['weight'], 'is_hit': index == one.place} for index, place in enumerate(one.places)]


@require_POST
@never_cache
@csrf_protect
def spin(request, house_id):
    """Answers as JSON: {ok, problem, place, balance, html}. html: the result in words, the same as when the page is loaded later."""
    if not request.user.is_authenticated:
        return JsonResponse({'ok': False, 'problem': 'Please sign in again. You still have your spin.'}, status=401)
    house, data = _house(house_id), json_object(request)
    if data is None:
        return JsonResponse({'ok': False, 'problem': 'The page sent something the site cannot read. Please reload it.'}, status=400)
    try:
        one = daily.spin(house, request.user, str(data.get('word') or ''), str(data.get('seen') or ''))
    except play.LuckyError as exc:
        return JsonResponse({'ok': False, 'problem': str(exc)})
    seat = _seat(house, request.user)
    context = {'today': result(one), 'next': daily.start_of(one.day + 1), 'house': house, 'quib_cost': QUIB_COST, 'claim_days': daily.CLAIM_DAYS}
    return JsonResponse({
        'ok': True, 'problem': '', 'place': one.place, 'balance': _bar(house, seat)['balance'],
        'html': render_to_string('lucky/_daily_result.html', context, request),
    })


@login_required
@require_POST
@never_cache
def reveal(request, house_id):
    """Show the secret of the rounds and spins so far, and begin with a new one."""
    house = _house(house_id)
    seat = _seat(house, request.user)
    if seat is None:
        raise Http404
    try:
        play.reveal(house, seat)
    except play.LuckyError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, 'Here are the secrets of your spins so far, and each one was checked. From now on there is a new secret.')
    return redirect(f'{reverse("lucky_daily", args=[house.pk])}#checks')


@login_required
@require_POST
@never_cache
@practice_view
def collect(request, house_id):
    """Put a quib that was won on offer to its player, and go to where they see all costs and pay for it."""
    house, text = _house(house_id), request.POST.get('claim', '')
    claim = get_object_or_404(QuibClaim, pk=int(text) if text.isdecimal() and len(text) < 15 else 0, user=request.user, house=house)
    try:
        quib = attempt(request, daily.prepare, house, request.user, claim)
    except game.GameError as exc:
        messages.error(request, str(exc))
        quib = None
    return redirect('quibloom_new', quib.garden_id) if quib else redirect(f'{reverse("lucky_daily", args=[house.pk])}#quib')


# ---------- For admins ----------

def admins_only(view):
    """As for the other games of the arcade."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not _can_manage_dec_admin(request.user):
            messages.error(request, 'Only admins can manage the casino.')
            return redirect('dec_poker_lobby')
        return view(request, *args, **kwargs)
    return login_required(wrapped)


def held(user):
    """What an admin can put on the wheel from their wallet: (coins, collectibles), each as [(name, amount)]."""
    addresses = user_addresses(user)
    if not addresses:
        return [], []
    found = sorted(
        (entry['assetName'], to_amount(entry['balance'])) for entry in call('getaddressbalance', {'addresses': addresses}, True)
        if entry['balance'] > 0 and entry['assetName'] != EVR and entry['assetName'][0] not in '$#' and not any(mark in entry['assetName'] for mark in '!~')
    )
    return [one for one in found if '#' not in one[0]], [one for one in found if '#' in one[0]]


@admins_only
@require_GET
@never_cache
@practice_view
def manage_daily(request, house_id):
    house = _house(house_id)
    refresh_actions(house.created_by)
    bank.refresh_house(house)
    bank.settle(house)
    wheel = daily.wheel_of(house)
    # Settling may have changed what is on it, and the bank.
    wheel.refresh_from_db()
    house.refresh_from_db()
    places, problem, wallet = daily.shown(wheel), '', ([], [])
    try:
        wallet = held(request.user)
    except PracticeError as exc:
        problem = str(exc)
    words = {one['id']: (words, tone) for (one, _share, words), tone in zip(daily.odds(places), tones(places), strict=True)} if places else {}
    pools = {pool.coin: pool for pool in wheel.pools.select_related('owner')}
    used = {one['coin'] for one in wheel.places}
    return render(request, 'lucky/manage_daily.html', {
        **_bar(house, None), 'wheel': wheel, 'pieces': drawing(places), 'closed': daily.why_closed(house, wheel, daily.today()) if wheel.is_open else '',
        'rows': [{'place': one, 'words': daily.prize_words(one), 'amount': plain(coins(one['sats'])), 'odds': words.get(one['id'], ('', ''))[0],
                  'tone': words.get(one['id'], ('', ''))[1], 'is_fixed': not one['coin'] or one['is_single'],
                  'is_off': not one['waits'] and one['id'] not in words} for one in wheel.places],
        'pools': [{'pool': pool, 'held': coins(pool.pool_sats), 'is_mine': pool.owner_id == request.user.pk, 'is_used': pool.coin in used,
                   'is_coming': daily.in_transit(pool)} for pool in pools.values() if pool.pool_sats or pool.coin in used],
        'coins': [(name, amount) for name, amount in wallet[0] if name != house.coin], 'collectibles': wallet[1], 'problem': problem,
        'has_room': len(wheel.places) < daily.MOST_PLACES, 'most_places': daily.MOST_PLACES, 'most_weight': daily.MOST_WEIGHT,
        'chips_a_day': plain(coins(wheel.chips_a_day_sats)), 'spins_today': daily.spins_on(wheel, daily.today()).count(),
        'given_today': coins(wheel.chips_a_day_sats - daily.chips_left(house, wheel, daily.today())), 'costs': daily.costs(house, wheel),
        'new_days': daily.NEW_FOR.days, 'needed_evr': deposits.NEEDED, **_quib_terms(wheel), 'levels': [(f'{QUIB_CHOICE}{level}', daily.quib_name(level)) for level in range(len(RARITIES))],
        'gardens': Garden.objects.here().filter(status=Garden.STATUS_OPEN), 'own_garden': house.garden, 'quibs_today': wheel.quibs_a_day - daily.quibs_left(wheel, daily.today()),
        'open_actions': ChainAction.objects.here().filter(user=request.user, status__in=ChainAction.OPEN_STATUSES),
    })


def _back(house):
    return redirect('lucky_manage_daily', house.pk)


def _place_id(request):
    text = request.POST.get('place', '')
    return int(text) if text.isdecimal() and len(text) < 9 else 0


def _from_wallet(request):
    house = _house(request.resolver_match.kwargs['house_id'])
    coin = request.POST.get('coin', '')
    return coin not in ('', 'nothing', house.coin) and not coin.startswith(QUIB_CHOICE)


def _admin_post(view):
    return admins_only(never_cache(require_POST(view)))


@_admin_post
@password_required('put this prize on the wheel', recent_ok=True, when=_from_wallet)
@practice_view
def add_prize(request, house_id):
    house, coin = _house(house_id), request.POST.get('coin', '')
    if coin == 'nothing' or coin.startswith(QUIB_CHOICE):
        level = None if coin == 'nothing' else int(coin[-1]) if coin[len(QUIB_CHOICE):].isdecimal() and len(coin) == len(QUIB_CHOICE) + 1 else -1
        if attempt(request, lambda: daily.add_without_coin(house, request.POST.get('weight'), level) or True):
            messages.success(request, 'The wheel has a new place where nothing is won.' if level is None else 'The quib is on the wheel.')
        return _back(house)

    def add():
        return daily.add_prize(request.user, house, coin, request.POST.get('amount'), request.POST.get('weight'), request.POST.get('pool')) or 'there'
    action = attempt(request, add)
    if action == 'there':
        messages.success(request, 'The prize is on the wheel.')
    elif action:
        announce(request, action, 'The prize is on its way, and players see it once it has arrived.')
    return _back(house)


@_admin_post
def change_prize(request, house_id):
    house = _house(house_id)
    if attempt(request, lambda: daily.change_prize(house, _place_id(request), request.POST.get('amount'), request.POST.get('weight')) or True):
        messages.success(request, 'Changed, for spins from now on.')
    return _back(house)


@_admin_post
def remove_prize(request, house_id):
    house = _house(house_id)
    done = attempt(request, lambda: (daily.remove_prize(house, _place_id(request)),))
    if done:
        action = done[0] and attempt(request, daily.return_rest, house, done[0])
        if action:
            announce(request, action, 'The prize is off the wheel, and what is left of it is on its way back to the wallet that it came from.')
        else:
            messages.success(request, 'It is off the wheel.')
    return _back(house)


@_admin_post
@password_required('add to the wheel', recent_ok=True)
@practice_view
def fill(request, house_id):
    house = _house(house_id)
    pool = get_object_or_404(daily.wheel_of(house).pools, pk=request.POST.get('pool') if request.POST.get('pool', '').isdecimal() else 0)
    action = attempt(request, daily.fill, request.user, house, pool, request.POST.get('amount'))
    if action:
        announce(request, action, f'More {pool.coin_name} is on its way to the wheel.')
    return _back(house)


@_admin_post
def set_limits(request, house_id):
    house = _house(house_id)
    chosen = request.POST.get('garden', '')
    garden = get_object_or_404(Garden.objects.here(), pk=int(chosen)) if chosen.isdecimal() and len(chosen) < 9 else None
    if attempt(request, lambda: daily.set_limits(house, *(request.POST.get(name) for name in ('chips', 'spins', 'quibs')), garden) or True):
        messages.success(request, 'The limits are saved.')
    return _back(house)


@_admin_post
def set_open(request, house_id):
    house, is_open = _house(house_id), request.POST.get('open') == 'yes'
    if attempt(request, lambda: daily.set_open(house, is_open) or True):
        messages.success(request, 'The daily wheel is open.' if is_open else 'The daily wheel is closed. Players can still see what they won.')
    return _back(house)
