"""Expeditions: players fill a ship together, and what it brings home is a draw.

A ship gathers coins and quibs until its goal is reached, or for GATHER_FOR. Then it sails, or everybody gets everything back.
If it fails, its coins are lost: most go to the wrecks, the rest to the chest and to whoever holds the harbour. The quibs come
home in any case. If it succeeds, everybody gets their coins back and a share of the treasure.

Why this can't be milked:
- Coins in a treasure only come from `wrecks`, and only lost coins get there. So expeditions never pay out more than they took.
- The largest treasure is worked out from the chance of failure so that one ship brings, on average, no more than what the wrecks
  can expect to get from it. The average result in coins is thus below 100 of every 100, on every ship and for every crew.
- Goods in a treasure are what the crew would have gathered in that time at most. They only come if the ship does.
- What a ship can find is set aside in voyage:ID when it sails, so that two ships never count on the same coins.

Why nobody can choose the result, or know it first: it follows from a word, which is the SHA-256 of the crew list and fixed when the
ship sails, and from the hash of a block that nobody has mined yet at that moment (draws.py). See outcome().
"""
import re
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from typing import NamedTuple

from django.db.models import Count, Q, Sum

from . import runes, upkeep, work
from .clock import HOUR
from .models import COIN, GOODS, Resident, Voyage, VoyageCrew
from .options import COIN as COIN_OPTION, PERCENT, WHOLE, YES_NO, Option, OptionError
from .residents import end_job, give_job, mine_idle
from .turn import SATS, TownError, plain, read_sats

GROUP = 'Expeditions'
GATHER_FOR = 24 * HOUR
AVERAGE_QUIB = 10_000
FULL = 10_000  # chances are in hundredths of a percent
# (chance in percent, how large in tenths of the average, name). The average of all three is exactly 10 tenths.
FINDS = ((55, 4, 'A small find'), (30, 10, 'A good find'), (15, 32, 'A great find'))
AVERAGE, LARGEST = 10, 32
BY_COINS = 70  # percent of a treasure that is split by coins, the rest by the power of the quibs
LOG = 8
NAME = re.compile(r'[A-Za-z0-9]+( [A-Za-z0-9]+)*')
NAMES = ('Merry Lantern', 'Salty Biscuit', 'Brave Turnip', 'Paper Moon', 'Second Breakfast', 'Lucky Barnacle', 'Quiet Kettle',
         'Tin Whistle', 'Velvet Anchor', 'Humble Pie', 'Night Marmalade', 'Old Umbrella')


class Route(NamedTuple):
    key: str
    name: str
    about: str
    hours: int
    # The most of each wild good that one ship can bring, whatever its crew.
    most_wild: Fraction


ROUTES = {route.key: route for route in (
    Route('near', 'Near Isles', 'A short trip in calm water, for a small crew.', 6, Fraction(2, 1000)),
    Route('misty', 'Misty Deep', 'A day in thick fog. Some ships never find the way.', 24, Fraction(6, 1000)),
    Route('reef', 'Far Reef', 'Three days to a reef full of wrecks. Almost half of the ships fail.', 72, Fraction(20, 1000)),
)}
_GOALS, _CREWS, _DANGERS = {'near': 50, 'misty': 200, 'reef': 1000}, {'near': 1, 'misty': 3, 'reef': 8}, {'near': 8, 'misty': 25, 'reef': 45}

OPTIONS = (
    *(Option(f'voyage_goal_{key}', GROUP, f'{route.name}: coins that a ship needs', COIN_OPTION, Decimal(_GOALS[key]), Decimal(1))
      for key, route in ROUTES.items()),
    *(Option(f'voyage_crew_{key}', GROUP, f'{route.name}: crew that a ship needs, in average quibs', WHOLE, _CREWS[key], 1, 100,
             help='A crew of twice as much halves the danger.' if key == 'near' else '') for key, route in ROUTES.items()),
    *(Option(f'voyage_danger_{key}', GROUP, f'{route.name}: chance that a ship fails', PERCENT, _DANGERS[key], 1, 80)
      for key, route in ROUTES.items()),
    Option('voyage_most', GROUP, 'Most that one player can put into a ship, of the coins it needs', PERCENT, 40, 10, 100,
           help='Someone who is alone on a ship to the Near Isles can fill it alone.'),
    Option('voyage_to_chest', GROUP, 'Part of lost coins that goes to the chest of the town', PERCENT, 20, 0, 100),
    Option('voyage_to_harbour', GROUP, 'Part of lost coins for the guild that holds the harbour', PERCENT, 10, 0, 100,
           help='All other lost coins go to the wrecks, from which later treasures come.'),
    Option('voyage_wrecks', GROUP, 'Most that one ship can find of what lies in the wrecks', PERCENT, 50, 1, 100),
    Option('voyage_goods', GROUP, 'Goods in an average treasure, compared to what the crew would have gathered', PERCENT, 100, 0, 100,
           help='With 100, a ship that comes home brings what its quibs would have gathered in that time, a third of each good.'),
    Option('voyage_rest', GROUP, 'Hours that a crew rests after its ship failed', WHOLE, 2, 0, 48),
    # Towns from before kept their rules: there the food of quibs that waited at the pier or sailed on a ship that failed ran on,
    # and a crew went home from a ship that still waited for its block.
    Option('voyage_food_waits', GROUP, 'Food waits while at sea, and a crew stays aboard until its ship is home', YES_NO, True,
           missing=False, help='A quib\'s own food lasts as much longer as it waited at the pier, was at sea and rested.'),
)


def check_options(chosen):
    if chosen['voyage_to_chest'] + chosen['voyage_to_harbour'] > 100:
        raise OptionError('Expeditions: the parts of lost coins cannot be more than 100 together.')


# ---------- The numbers ----------
def goal_of(turn, route):
    return int(turn.rules[f'voyage_goal_{route}'] * SATS)


def need_of(turn, route):
    return turn.rules[f'voyage_crew_{route}'] * AVERAGE_QUIB


def danger_of(turn, route, power):
    """The chance of failure in hundredths of a percent. A crew stronger than needed lowers it, to half at most."""
    usual, need = turn.rules[f'voyage_danger_{route}'] * 100, need_of(turn, route)
    return usual if power <= need else max(-(-usual // 2), -(-usual * need // power))


def _sea(turn):
    """What the size of a treasure depends on, besides the ship."""
    sailing = VoyageCrew.objects.filter(voyage__land=turn.land, voyage__status=Voyage.SAILING).aggregate(all=Sum('power'))['all'] or 0
    return {
        'wrecks': turn.balance('wrecks'), 'wild': {good: turn.balance('wild', good) for good in GOODS},
        'busy': {good: work.gathering_power(turn.land, good) + sailing for good in GOODS},
    }


def largest_find(turn, sea, route, coins, power, danger):
    """unit -> sats of the largest treasure for a ship that sails like this. An average one is AVERAGE / LARGEST of it."""
    rules = turn.rules
    to_wrecks = 100 - rules['voyage_to_chest'] - rules['voyage_to_harbour']
    # An average treasure times the chance of success is what the wrecks can expect from the ship: coins x to_wrecks x danger.
    fair = coins * to_wrecks * danger * LARGEST // (100 * (FULL - danger) * AVERAGE)
    found = {COIN: min(fair, sea['wrecks'] * rules['voyage_wrecks'] // 100)}
    # What the crew would gather in that time with a third of its quibs for each good, less when the ship is not full.
    part = Fraction(ROUTES[route].hours * rules['voyage_goods'] * LARGEST, 24 * 100 * len(GOODS) * AVERAGE) * min(
        Fraction(1), Fraction(coins, goal_of(turn, route)))
    for good in GOODS:
        crowd = max(sea['busy'][good] + power, rules['crowd_quibs'] * AVERAGE_QUIB)
        bring = part * Fraction(rules[f'gather_{good}']) / 100 * Fraction(power, crowd)
        found[good] = int(sea['wild'][good] * min(bring, ROUTES[route].most_wild))
    return found


def find_of(aside, level):
    return {unit: sats * FINDS[level][1] // LARGEST for unit, sats in aside.items()}


def average_of(coins, danger, largest):
    """The average result in satoshis for coins, when the largest find is this. As a Fraction."""
    return Fraction(FULL - danger, FULL) * (coins + sum(Fraction(chance, 100) * (largest * size // LARGEST) for chance, size, _name in FINDS))


def share(sats, coins, all_coins, power, all_power):
    """The part of a treasure for one member of a crew, rounded down."""
    by_coins = sats * BY_COINS // 100
    return by_coins * coins // all_coins + ((sats - by_coins) * power // all_power if all_power else 0)


def outcome(secret, word, danger):
    """What a voyage comes to: None when it fails, or which of FINDS. Anybody can work it out again from what is shown.

    SHA-256 of 'secret:word' gives 64 hex digits. The first 12 as a number, modulo 10000: below the danger the ship fails.
    The next 12, modulo 100: below 55 a small find, below 85 a good one, else a great one.
    """
    digits = sha256(f'{secret}:{word}'.encode()).hexdigest()
    if int(digits[:12], 16) % FULL < danger:
        return None
    rolled = int(digits[12:24], 16) % 100
    for level, (chance, _size, _name) in enumerate(FINDS):
        rolled -= chance
        if rolled < 0:
            return level


def _hundredths(value):
    """A Fraction as text with two decimal places, rounded down."""
    return plain(int(value * 100) * SATS // 100)


# ---------- Who is aboard ----------
def _aboard(turn, voyage=None):
    """The quibs on ships: all of the town, or of one voyage."""
    found = Resident.objects.filter(land=turn.land, job=Resident.VOYAGE).select_related('quib')
    return [one for one in found if voyage is None or one.job_data.get('voyage') == voyage.pk]


def _can_sail(resident):
    return resident.status == Resident.HERE and resident.hold != Resident.FOR_SALE


def _power(turn, quibs):
    return sum(runes.power(turn, one) for one in quibs if _can_sail(one))


def _most_coins(turn, voyage, crew, settler):
    """How many coins this player can still put in. crew: the VoyageCrew of the ship."""
    goal = goal_of(turn, voyage.route)
    mine = sum(one.coins for one in crew if one.settler_id == settler.pk)
    is_alone = voyage.route == 'near' and all(one.settler_id == settler.pk for one in crew)
    most = goal if is_alone else goal * turn.rules['voyage_most'] // 100
    return max(0, min(goal - sum(one.coins for one in crew), most - mine))


# ---------- What players do ----------
def _voyage(turn, data):
    number = data.get('voyage')
    if type(number) is float and number.is_integer():
        number = int(number)
    found = Voyage.objects.filter(land=turn.land, pk=number).first() if type(number) is int else None
    if found is None:
        raise TownError('There is no such ship.')
    if found.status != Voyage.GATHERING:
        raise TownError('This ship has already sailed. Nobody can join or leave it now.' if found.status == Voyage.SAILING
                        else 'This trip is already over.')
    return found


def _wanted(data):
    """(sats, ids of quibs) that somebody wants to bring."""
    typed, listed = data.get('coins'), data.get('residents')
    is_none = typed in (None, '', 0) or isinstance(typed, str) and re.fullmatch(r'\s*0*\.?0*\s*', typed)
    ids = [] if listed is None else listed
    if not isinstance(ids, list) or len(ids) > 50:
        raise TownError('Choose which quibs should sail.')
    ids = [int(one) if type(one) is float and one.is_integer() else one for one in ids]
    if any(type(one) is not int for one in ids) or len(set(ids)) < len(ids):
        raise TownError('Choose which quibs should sail.')
    return 0 if is_none else read_sats(typed), ids


def _check_player(turn):
    """Whoever takes a break from betting brings no coins, because they can be lost here by a draw."""
    if turn.is_replay:
        return  # that is between the player and their own site
    from Casino.limits import SpendingLimitReached, check_break
    try:
        check_break(turn.settler.user)
    except SpendingLimitReached as exc:
        raise TownError(str(exc)) from exc


def _check_join(turn, voyage, sats, ids):
    """Whether this player can bring that. Returns their quibs, the VoyageCrew of the ship and the quibs that are aboard."""
    crew, aboard = list(voyage.crew.all()), _aboard(turn, voyage)
    most = _most_coins(turn, voyage, crew, turn.settler)
    if sats > most:
        raise TownError(
            f'You can put {plain(most)} more {turn.land.wares[COIN].name} into this ship, not {plain(sats)}.' if most
            else 'You can\'t put more into this ship. No player can fill most of a ship alone, and none takes more than it needs.')
    quibs, power, most_power = [], _power(turn, aboard), 2 * need_of(turn, voyage.route)
    for number in ids:
        quib = mine_idle(turn, {'resident': number})
        if quib.is_helper:
            raise TownError('Your town helper gets seasick. Only your own quibs can sail.')
        if quib.hold == Resident.RENTED:
            raise TownError('This quib is rented. It can only gather and salvage.')
        if power >= most_power:
            raise TownError('This ship has all the crew that it can use. Take fewer quibs.')
        power += runes.power(turn, quib)
        quibs.append(quib)
    return quibs, crew, aboard


def open_ship(turn, data):
    route, name = data.get('route'), data.get('name')
    if not isinstance(route, str) or route not in ROUTES:
        raise TownError('Choose where the ship should go.')
    if Voyage.objects.filter(land=turn.land, status=Voyage.GATHERING, opened_by=turn.settler).exists():
        raise TownError('You already have a ship at the pier. Fill it first, or leave it.')
    if name is None or name == '':
        name = NAMES[Voyage.objects.filter(land=turn.land).count() % len(NAMES)]
    name = ' '.join(name[:80].split()) if isinstance(name, str) else ''
    if not 3 <= len(name) <= 24 or not NAME.fullmatch(name):
        raise TownError('The name of a ship has 3 to 24 letters, digits and spaces.')
    voyage = Voyage.objects.create(
        land=turn.land, route=route, name=name, opened_by=turn.settler, opened_at=turn.now, due=turn.now + GATHER_FOR,
    )
    turn.note('voyage_open', voyage=voyage.pk, route=route)
    if any(_wanted(data)):
        join(turn, {**data, 'voyage': voyage.pk})
    return {'voyage': voyage.pk}


def join(turn, data):
    voyage = _voyage(turn, data)
    sats, ids = _wanted(data)
    if not sats and not ids:
        raise TownError('Choose some coins or a quib to bring.')
    if sats:
        _check_player(turn)
    quibs, _crew, aboard = _check_join(turn, voyage, sats, ids)
    mine, _is_new = VoyageCrew.objects.get_or_create(voyage=voyage, settler=turn.settler)
    turn.move(turn.me, voyage.owner, COIN, sats)
    mine.coins += sats
    mine.save(update_fields=['coins'])
    for quib in quibs:
        give_job(turn, quib, Resident.VOYAGE, voyage=voyage.pk, place=ROUTES[voyage.route].name)
    turn.note('voyage_join', voyage=voyage.pk, route=voyage.route, residents=[quib.pk for quib in quibs])
    is_full = turn.balance(voyage.owner) >= goal_of(turn, voyage.route) and _power(turn, aboard + quibs) >= need_of(turn, voyage.route)
    if is_full:
        if turn.draws.tip is None and not voyage.secret:
            raise TownError('The Evrmore network can\'t be reached right now, and it draws what the ship will find. Try again in a moment.')
        _sail(turn, voyage, turn.now)
    return {'voyage': voyage.pk, 'sailed': is_full}


def leave(turn, data):
    voyage = _voyage(turn, data)
    mine = voyage.crew.filter(settler=turn.settler).first()
    is_empty = not voyage.crew.exists()
    if mine is None and not (is_empty and voyage.opened_by_id == turn.settler.pk):
        raise TownError('You are not on this ship.')
    if mine:
        _give_back(turn, voyage, mine)
        for quib in _aboard(turn, voyage):
            if quib.settler_id == turn.settler.pk:
                end_job(quib, turn.now)
        mine.delete()
    turn.note('voyage_leave', voyage=voyage.pk, route=voyage.route)
    if not voyage.crew.exists():
        _call_off(turn, voyage, turn.now)


def quote(turn, data):
    """What it would come to for this player with what they want to bring, if the ship sailed right after that."""
    voyage = _voyage(turn, data)
    sats, ids = _wanted(data)
    quibs, crew, aboard = _check_join(turn, voyage, sats, ids)
    me = turn.settler.pk
    coins, all_coins = sats + sum(one.coins for one in crew if one.settler_id == me), sats + sum(one.coins for one in crew)
    power, all_power = _power(turn, quibs) + _power(turn, (one for one in aboard if one.settler_id == me)), _power(turn, [*quibs, *aboard])
    danger = danger_of(turn, voyage.route, all_power)
    all_coins = all_coins or goal_of(turn, voyage.route)  # only quibs so far: what they would get once it has its coins
    largest = largest_find(turn, _sea(turn), voyage.route, all_coins, all_power, danger)
    results, average = [], Fraction(0)
    for level, (chance, _size, name) in enumerate(FINDS):
        got = {unit: share(sats, coins, all_coins, power, all_power) for unit, sats in find_of(largest, level).items()}
        chance = Fraction(chance * (FULL - danger), 100 * FULL)
        average += chance * (coins + got[COIN])
        results.append({
            'name': name, 'chance': round(float(chance * 100), 1), 'coins': plain(coins + got[COIN]),
            'goods': {good: plain(got[good]) for good in GOODS},
        })
    return {
        'voyage': voyage.pk, 'stake': plain(coins), 'danger': danger / 100, 'results': results, 'average': plain(int(average)),
        'average_100': _hundredths(average * 100 / coins) if coins else None,
        'share': round(float(share(FULL * 100, coins, all_coins, power, all_power)) / FULL, 1),
        'sails': sats + sum(one.coins for one in crew) >= goal_of(turn, voyage.route) and all_power >= need_of(turn, voyage.route),
    }


ACTIONS = {
    'voyage_open': open_ship, 'voyage_join': join, 'voyage_leave': leave, 'voyage_quote': quote,
}


# ---------- What time does ----------
def tick(turn):
    # A quib that is for sale can't sail any more. One that is at sea comes home first, whoever owns it by then.
    for quib in Resident.objects.filter(
            land=turn.land, job=Resident.VOYAGE, job_ends=None, hold=Resident.FOR_SALE):
        end_job(quib, turn.now)
    later = []  # these wait for the network
    is_new = turn.rules['voyage_food_waits']
    while True:
        due = Voyage.objects.filter(
            land=turn.land, status__in=(Voyage.GATHERING, Voyage.SAILING), due__lte=turn.now).exclude(pk__in=later).order_by('due', 'id').first()
        if due is None:
            break
        due.secret = due.secret or turn.draws.blocks.get(due.draw_height, '')
        if due.status == Voyage.GATHERING and not due.secret and turn.draws.tip is None and is_new and not _is_enough(turn, due):
            _call_off(turn, due, due.due)  # that needs no block
        elif not due.secret and (due.status == Voyage.SAILING or turn.draws.tip is None):
            later.append(due.pk)
        elif due.status == Voyage.SAILING:
            _come_home(turn, due)
        else:
            (_sail if _is_enough(turn, due) else _call_off)(turn, due, due.due)
    # Rested. A quib whose ship is still at sea has the same end as the ship. So has one whose ship is due and waits for its block:
    # it stays aboard until the ship is home.
    for quib in Resident.objects.filter(land=turn.land, job=Resident.VOYAGE, job_ends__lte=turn.now):
        if is_new and quib.job_data.get('voyage') in later and not quib.job_data.get('tired'):
            continue
        end_job(quib, turn.now)


def _is_enough(turn, voyage):
    """Whether a ship whose time at the pier is over sails. Otherwise it is called off."""
    coins, power = turn.balance(voyage.owner), _power(turn, _aboard(turn, voyage))
    return 2 * coins >= goal_of(turn, voyage.route) and 2 * power >= need_of(turn, voyage.route)


def _give_back(turn, voyage, member):
    turn.move(voyage.owner, member.settler.owner, COIN, member.coins)


def _call_off(turn, voyage, when):
    """Everybody gets everything back."""
    for member in voyage.crew.select_related('settler'):
        _give_back(turn, voyage, member)
        turn.note('voyage_refund', settler=member.settler, voyage=voyage.pk, route=voyage.route)
    for quib in _aboard(turn, voyage):
        end_job(quib, turn.now)
    voyage.status, voyage.due = Voyage.OFF, when
    voyage.save(update_fields=['status', 'due'])
    turn.note('voyage_off', settler=None, voyage=voyage.pk, route=voyage.route)


def _sail(turn, voyage, when):
    """Fixes everything that the result depends on. From here on nobody can change it."""
    voyage.status, voyage.sailed_at, voyage.due = Voyage.SAILING, when, when + ROUTES[voyage.route].hours * HOUR
    # Saved as sailing only at the end: until then _sea() counts the crew as not yet at sea.
    crew = {member.settler_id: member for member in voyage.crew.all()}
    for quib in _aboard(turn, voyage):
        member = crew.get(quib.settler_id)
        if member is None or not _can_sail(quib):
            end_job(quib, turn.now)
            continue
        member.power += runes.power(turn, quib)
        runes.wear(turn, quib, runes.VOYAGE, voyage.due - when)
        member.quibs += 1
        if turn.rules['voyage_food_waits']:
            upkeep.comes_back(quib, when)  # the time at the pier, where it was fed
            quib.job_began, quib.job_ends = max(when, quib.job_began), voyage.due  # one that joined late, while the network was away
        else:
            quib.job_began, quib.job_ends = when, voyage.due
        quib.save(update_fields=['job_began', 'job_ends'])
    for member in [one for one in crew.values() if not one.coins and not one.quibs]:
        crew.pop(member.settler_id).delete()  # its only quib was put on sale while the ship waited
    VoyageCrew.objects.bulk_update(crew.values(), ['power', 'quibs'])
    coins, power = sum(one.coins for one in crew.values()), sum(one.power for one in crew.values())
    voyage.danger = danger_of(turn, voyage.route, power)
    voyage.aside = largest_find(turn, _sea(turn), voyage.route, coins, power, voyage.danger)
    voyage.crew_list = '\n'.join((
        f'ship {voyage.pk} to {voyage.route}, sailed at {when}',
        *(f'player {one.settler_id}: {plain(one.coins)} coins, {plain(one.power * SATS // 100)} crew power' for one in crew.values()),
    ))
    voyage.word = sha256(voyage.crew_list.encode()).hexdigest()
    if not voyage.secret:
        voyage.draw_height = turn.draws.next
    voyage.save()
    for unit, sats in voyage.aside.items():
        turn.move('wrecks' if unit == COIN else 'wild', voyage.owner, unit, sats)
    turn.note('voyage_sail', settler=None, voyage=voyage.pk, route=voyage.route, danger=voyage.danger, word=voyage.word)


def _come_home(turn, voyage):
    crew = list(voyage.crew.select_related('settler'))
    voyage.find = outcome(voyage.secret, voyage.word, voyage.danger)
    is_lost = voyage.find is None
    ends = voyage.due + turn.rules['voyage_rest'] * HOUR
    for quib in _aboard(turn, voyage):
        if is_lost and ends > turn.now and _can_sail(quib):
            if turn.rules['voyage_food_waits']:
                upkeep.comes_back(quib, voyage.due)  # the time at sea
            quib.job_began, quib.job_ends, quib.job_data = voyage.due, ends, {**quib.job_data, 'tired': True}
            quib.save(update_fields=['job_began', 'job_ends', 'job_data'])
        else:
            end_job(quib, turn.now)
    result = {'voyage': voyage.pk, 'route': voyage.route}
    if is_lost:
        voyage.status = Voyage.LOST
        coins = sum(one.coins for one in crew)
        turn.move(voyage.owner, 'chest', COIN, coins * turn.rules['voyage_to_chest'] // 100)
        turn.move(voyage.owner, 'dues:harbour', COIN, coins * turn.rules['voyage_to_harbour'] // 100)
        for one in crew:
            turn.note('voyage_loss', settler=one.settler, coins=plain(one.coins), **result)
    else:
        voyage.status, voyage.treasure = Voyage.BACK, find_of(voyage.aside, voyage.find)
        coins, power = sum(one.coins for one in crew), sum(one.power for one in crew)
        for one in crew:
            _give_back(turn, voyage, one)
            one.got = {unit: share(sats, one.coins, coins, one.power, power) for unit, sats in voyage.treasure.items()}
            for unit, sats in one.got.items():
                turn.move(voyage.owner, one.settler.owner, unit, sats)
            turn.earn(one.settler, one.got.get(COIN, 0))
            turn.note('voyage_home', settler=one.settler, **result)
        VoyageCrew.objects.bulk_update(crew, ['got'])
    # What was set aside and not found, what was lost and what rounding left over.
    for unit in (COIN, *GOODS):
        turn.move(voyage.owner, 'wrecks' if unit == COIN else 'wild', unit, turn.balance(voyage.owner, unit))
    voyage.save()
    turn.note('voyage_end', settler=None, find=voyage.find, secret=voyage.secret, **result)


# ---------- What the harbour shows ----------
def state(turn):
    me, sea = turn.settler, _sea(turn)
    aboard = {}
    for quib in _aboard(turn):
        aboard.setdefault(quib.job_data.get('voyage'), []).append(quib)
    ships = Voyage.objects.filter(land=turn.land).prefetch_related('crew')
    mine = Q(crew__settler=me) | Q(opened_by=me) if me else Q(pk=None)
    record = dict.fromkeys(ROUTES, (0, 0))
    for row in ships.filter(status__in=(Voyage.BACK, Voyage.LOST)).order_by().values('route').annotate(
            all=Count('id'), lost=Count('id', filter=Q(status=Voyage.LOST))):
        record[row['route']] = (row['all'], row['lost'])
    waiting = ships.filter(status=Voyage.GATHERING)
    fullest = waiting.annotate(coins=Sum('crew__coins')).order_by('-coins', 'id')[:20]
    waiting = {one.pk: one for one in (*waiting.filter(mine).distinct(), *fullest)}.values()
    sailing = ships.filter(status=Voyage.SAILING).order_by('due', 'id')
    sailing = {one.pk: one for one in (*sailing.filter(mine).distinct(), *sailing[:20])}.values()
    over = ships.order_by('-due', '-id')
    log = {one.pk: one for one in (
        *over.filter(status__in=(Voyage.BACK, Voyage.LOST))[:LOG],
        *(over.filter(crew__settler=me, status__in=(Voyage.BACK, Voyage.LOST, Voyage.OFF))[:LOG] if me else ()),
    )}
    return {
        'routes': [{
            'key': route.key, 'name': route.name, 'about': route.about, 'hours': route.hours,
            'goal': plain(goal_of(turn, route.key)), 'crew': need_of(turn, route.key) / 100, 'sailed': record[route.key][0], 'lost': record[route.key][1],
            'most_percent': turn.rules['voyage_most'], 'alone': route.key == 'near',
            'odds': _odds(turn, sea, route.key, goal_of(turn, route.key), need_of(turn, route.key)),
        } for route in ROUTES.values()],
        'gathering': [_show_waiting(turn, sea, one, aboard.get(one.pk, [])) for one in waiting],
        'sailing': [_show_sailing(turn, one) for one in sailing],
        'log': [_show_over(turn, one) for one in sorted(log.values(), key=lambda one: (-one.due, -one.pk))],
        'wrecks': plain(sea['wrecks']), 'by_coins': BY_COINS, 'rest_hours': turn.rules['voyage_rest'],
        'lost_to': {'chest': turn.rules['voyage_to_chest'], 'harbour': turn.rules['voyage_to_harbour'],
                    'wrecks': 100 - turn.rules['voyage_to_chest'] - turn.rules['voyage_to_harbour']},
        **_player(me),
    }


def _player(me):
    """Whether this player can bring coins, and if not, why: they take a break from betting."""
    if me is None:
        return {'break': ''}
    from Casino.limits import SpendingLimitReached, check_break
    try:
        check_break(me.user)
    except SpendingLimitReached as exc:
        return {'break': str(exc)}
    return {'break': ''}


def _odds(turn, sea, route, coins, power, danger=None, aside=None):
    """The honest numbers of a ship, per 100 coins: how often it fails, the most, the average and each find."""
    danger = danger_of(turn, route, power) if danger is None else danger
    largest = largest_find(turn, sea, route, coins, power, danger) if aside is None else aside
    return {
        'danger': danger / 100,
        'usual': turn.rules[f'voyage_danger_{route}'],
        'most': _hundredths(Fraction(100 * (coins + largest[COIN]), coins)),
        'average': _hundredths(average_of(coins, danger, largest[COIN]) * 100 / coins),
        'finds': [{
            'name': name, 'chance': round((FULL - danger) * chance / FULL, 1),
            'coins': _hundredths(Fraction(100 * (coins + largest[COIN] * size // LARGEST), coins)),
        } for chance, size, name in FINDS],
        # For the whole ship, when the find is a good one.
        'goods': {good: plain(largest[good] * AVERAGE // LARGEST) for good in GOODS},
    }


def _show(turn, voyage):
    route = ROUTES[voyage.route]
    return {
        'id': voyage.pk, 'name': voyage.name, 'route': route.key, 'route_name': route.name, 'hours': route.hours, 'status': voyage.status,
        'commitment': voyage.commitment, 'block': voyage.draw_height, 'players': len(voyage.crew.all()),
        'coins': plain(sum(one.coins for one in voyage.crew.all())),
    }


def _show_waiting(turn, sea, voyage, quibs):
    crew, me = list(voyage.crew.all()), turn.settler
    goal, need, power = goal_of(turn, voyage.route), need_of(turn, voyage.route), _power(turn, quibs)
    mine = next((one for one in crew if me and one.settler_id == me.pk), None)
    return {
        **_show(turn, voyage), 'goal': plain(goal), 'power': power / 100, 'need': need / 100, 'quibs': len(quibs),
        'full': int(100 * min(1, Fraction(sum(one.coins for one in crew), goal))),
        'left': max(0, voyage.due - turn.now), 'lasts': GATHER_FOR,
        # As if it fills up: the coins it needs, and at least the crew it needs.
        'odds': _odds(turn, sea, voyage.route, goal, max(power, need)),
        'can_add': plain(_most_coins(turn, voyage, crew, me)) if me else '0', 'takes_quibs': power < 2 * need,
        'is_mine': bool(me) and voyage.opened_by_id == me.pk,
        'me': None if mine is None else {
            'coins': plain(mine.coins), 'quibs': [one.pk for one in quibs if one.settler_id == me.pk],
        },
    }


def _show_sailing(turn, voyage):
    crew = list(voyage.crew.all())
    return {
        **_show(turn, voyage), 'left': max(0, voyage.due - turn.now), 'lasts': voyage.due - voyage.sailed_at,
        'power': sum(one.power for one in crew) / 100, 'quibs': sum(one.quibs for one in crew), 'word': voyage.word,
        'odds': _odds(turn, None, voyage.route, sum(one.coins for one in crew), 0, voyage.danger, voyage.aside),
        'me': _my_part(turn, crew),
    }


def _show_over(turn, voyage):
    crew = list(voyage.crew.all())
    has_sailed = voyage.status != Voyage.OFF
    return {
        **_show(turn, voyage), 'ago': max(0, turn.now - voyage.due), 'danger': voyage.danger / 100,
        'find': None if voyage.find is None else FINDS[voyage.find][2], 'size': voyage.find,
        'treasure': {unit: plain(sats) for unit, sats in voyage.treasure.items()},
        'crew': [_part(turn, crew, one) for one in sorted(crew, key=lambda one: (-one.coins, one.pk))[:30]] if has_sailed else [],
        'me': _my_part(turn, crew),
        # How to check the draw. A trip that was called off had none.
        'secret': voyage.secret if has_sailed else '', 'word': voyage.word, 'list': voyage.crew_list,
    }


def _my_part(turn, crew):
    return next((_part(turn, crew, one) for one in crew if turn.settler and one.settler_id == turn.settler.pk), None)


def _part(turn, crew, one):
    """Somebody's part of a ship that sailed. By number, never by name."""
    coins, power = sum(each.coins for each in crew), sum(each.power for each in crew)
    return {
        'number': one.settler_id, 'is_me': bool(turn.settler) and one.settler_id == turn.settler.pk, 'coins': plain(one.coins),
        'quibs': one.quibs, 'share': share(FULL, one.coins, coins, one.power, power) / 100 if coins else 0,
        'got': {unit: plain(sats) for unit, sats in one.got.items()},
    }
