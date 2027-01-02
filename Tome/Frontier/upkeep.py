"""Everyday spending: quibs eat, and what players built wears out until they repair it.

Everything it costs goes back to the wild, and follows what an average quib gathers at the moment (work.a_day), so it stays the
same part of what people earn, however many play and however much is left.

A quib of a player eats once a day. A day's meal is food_percent of the berries that it would gather in 24 hours. Players feed ahead for up to
7 days. A hungry quib is never harmed: it brings less, and does not start to guard, scout or sail. The free helper never eats. On guard,
at sea and while scouting it is fed there, and the food that it has lasts that much longer.

The cart, the tools and the cabin wear with every second of a trip, and the shutters with every trip that a storm hits. The further the use
gets to wear_hours, the less a building helps. A worn cabin makes quibs eat more, up to half. Nothing breaks: a repair makes it as new.
"""
from decimal import Decimal
from fractions import Fraction

from django.db.models import F, Max, Q

from .clock import DAY, HOUR
from .models import BERRY, COIN, CRYSTAL, TIMBER, Lease, Pantry, Resident, Wear
from .options import PERCENT, WHOLE, Option
from .turn import TownError, plain, read_number, read_sats

FOOD = 'Food and repairs'
OPTIONS = (
    Option('food_percent', FOOD, 'What a quib eats in a day, compared with the berries that it could gather in that day', PERCENT, 12, 0, 100, missing=0,
           help='The berries go back to the wild. With 0 nobody has to eat. The free helper never eats.'),
    Option('hungry_percent', FOOD, 'What a hungry quib brings from a trip', PERCENT, 50, 1, 100,
           help='Compared with one that ate. It also can not guard, scout or sail until it ate.'),
    Option('tool_percent', FOOD, 'More timber and crystal with each level of the tools', PERCENT, 6, 0, 50, missing=0,
           help='Tools are a building like the cart. With 0 there are none.'),
    Option('wear_hours', FOOD, 'Hours of trips until a building is worn out', WHOLE, 1000, 0, 1_000_000, missing=0,
           help='The more it is worn, the less it helps. With 0 nothing wears out.'),
    Option('food_service_percent', FOOD, 'Local coin food service fee (% of the local conservative value of berries)', PERCENT,
           Decimal('5'), 0, 100, places=2, missing=Decimal(0),
           help='In addition to berries, a small fee in this town’s own coin. The fee follows the local stall’s slow price, which limits sudden increases.'),
    Option('repair_service_percent', FOOD, 'Local coin repair service fee (% of the local conservative value of materials)', PERCENT,
           Decimal('5'), 0, 100, places=2, missing=Decimal(0),
           help='In addition to timber and crystal. The fee funds town services, less the part retired by the town money rules.'),
    Option('repair_percent', FOOD, 'What a repair costs, compared with what the building brought', PERCENT, 25, 0, 100,
           help='Half in timber, half in crystal. They go back to the wild.'),
)

# WORN_CABIN_EATS: how much more quibs eat under a cabin that is worn out, in percent.
FEED_DAYS, FEED_AHEAD = (1, 3, 7), 7
WORN_CABIN_EATS = 50
MOST_FED = 200
NEEDS_FOOD = (Resident.GUARD, Resident.SCOUT, Resident.VOYAGE, Resident.SHIFT)
# There a quib is fed, and its own food waits.
FED_THERE = (Resident.GUARD, Resident.STANDING_DOWN, Resident.SCOUT, Resident.VOYAGE, Resident.SHIFT)
REPAIRED_WITH = (TIMBER, CRYSTAL)


# ---------- What the other parts ask ----------

def before_job(turn, resident, job):
    """residents.give_job() is about to give a quib this job. Raises TownError when it is too hungry for it."""
    if not _eats(turn, resident):
        return
    if job in NEEDS_FOOD and _is_hungry(turn, resident):
        raise TownError('This quib is hungry. Feed it first.')
    if not Pantry.objects.filter(resident=resident).exists():
        _feed(turn, resident, _fed_until(turn, resident))


def _there(resident, now):
    """Seconds that a quib has been where it is fed."""
    until = now if resident.job_ends is None else min(now, resident.job_ends)
    return max(0, until - resident.job_began) if resident.job in FED_THERE else 0


def comes_back(resident, now):
    """A job ends. The food of a quib that was fed there lasts that much longer."""
    there = _there(resident, now)
    if there and not resident.is_helper and resident.land.rules['food_percent']:
        Pantry.objects.filter(resident=resident).update(fed_until=F('fed_until') + there)


def strength(turn, resident):
    """The part of a usual haul that a quib brings, as a Fraction: 1, or less when it is hungry."""
    is_weak = _eats(turn, resident) and _is_hungry(turn, resident)
    return Fraction(turn.rules['hungry_percent'], 100) if is_weak else Fraction(1)


def is_hungry(turn, resident):
    """The same for the quib of anybody, read with its pantry."""
    pantry = getattr(resident, 'pantry', None) if _eats(turn, resident) else None  # only asked of quibs at rest
    return pantry is not None and pantry.fed_until <= turn.now


def kept(settler, what):
    """How much of its help a building still gives, as a Fraction from 0 (worn out) to 1 (as new)."""
    from . import build
    if not build.level(settler, what) or not _worn_out(settler):
        return Fraction(1)
    seconds = Wear.objects.filter(settler=settler, what=what).values_list('seconds', flat=True).first() or 0
    return _kept(settler, seconds)


def wear_out(turn, settler, good, seconds):
    """A trip for a good begins: it wears the cart, the cabin and, for timber and crystal, the tools."""
    from . import build
    _use(settler, build.CART, seconds)
    if turn.rules['food_percent']:
        _use(settler, build.CABIN, seconds)
    if good in (TIMBER, CRYSTAL):
        _use(settler, build.TOOLS, seconds)


def wear_shutters(settler, seconds):
    """A storm hit a trip that long."""
    from . import build
    _use(settler, build.SHUTTERS, seconds)


def renew(settler, what):
    """build.py built another level, which makes all of it new."""
    Wear.objects.filter(settler=settler, what=what).delete()


# ---------- Food ----------

def _eats(turn, resident):
    return turn.rules['food_percent'] > 0 and not resident.is_helper


def _known(turn, resident):
    """What the Pantry says of a quib, or None. Read once in a turn for all quibs of its player, since a screen asks for each trip."""
    found = turn.__dict__.setdefault('fed', {})
    if resident.pk not in found:
        same = Q(pk=resident.pk) | Q(settler=resident.settler_id, status=Resident.HERE)
        for one in Resident.objects.filter(same).select_related('pantry').order_by('pk'):
            until = one.pantry.fed_until + _there(one, turn.now) if hasattr(one, 'pantry') else None
            if until is None and one.quib_id:
                # It may have been in this town before, and only the first time is on the house.
                until = Pantry.objects.filter(resident__land=turn.land, resident__quib=one.quib_id).aggregate(until=Max('fed_until'))['until']
            found[one.pk] = until
    return found[resident.pk]


def _fed_until(turn, resident):
    until = _known(turn, resident)
    return turn.now + DAY if until is None else until


def _is_hungry(turn, resident):
    return _fed_until(turn, resident) <= turn.now


def _feed(turn, resident, until):
    Pantry.objects.update_or_create(resident_id=resident.pk, defaults={'fed_until': until - _there(resident, turn.now)})
    turn.__dict__.setdefault('fed', {})[resident.pk] = until


def _meals(turn, eaters):
    """id -> what it eats in a day, in satoshis."""
    from . import build, work
    if not eaters:
        return {}
    more = 1 + Fraction(WORN_CABIN_EATS, 100) * (1 - kept(turn.settler, build.CABIN))
    average = work.a_day(turn, BERRY) * turn.rules['food_percent'] / 100 * more
    return {one.pk: work._up(average * one.power / work.QUIB, work.STEP) for one in eaters}


def _missing(turn, resident, days):
    """Seconds until so many days from now for which it has no food yet."""
    return max(0, _ahead(turn, resident, days) - max(turn.now, _fed_until(turn, resident)))


def _ahead(turn, resident, days):
    """Until when so many days last. Nobody feeds a rented quib for longer than they have it."""
    until = turn.now + days * DAY
    if resident.hold != Resident.RENTED:
        return until
    ends = turn.__dict__.setdefault('leases', {})
    if resident.pk not in ends:
        ends[resident.pk] = Lease.objects.values_list('ends', flat=True).get(resident=resident, status=Lease.RUNNING)
    return min(until, ends[resident.pk])


def _cost(turn, resident, meal, days):
    from . import work
    return work._up(Fraction(meal * _missing(turn, resident, days), DAY), work.STEP)


def _eaters(turn):
    from . import residents
    return [one for one in residents.in_town(turn).order_by('id') if not one.is_helper]


def _chosen(turn, wanted):
    """The quibs that a player wants to feed, each once."""
    eaters = _eaters(turn)
    if wanted == 'all':
        return [one for one in eaters if one.job not in FED_THERE]
    if type(wanted) is not list or not wanted:
        raise TownError('Choose who to feed.')
    if len(wanted) > MOST_FED:
        raise TownError('These are too many at once.')
    ids = {read_number(one, 'That quib is not in your town.') for one in wanted}
    if ids - {one.pk for one in eaters}:
        if turn.settler.residents.filter(pk__in=ids, quib=None).exists():
            raise TownError('The town helper never has to eat.')
        raise TownError('That quib is not in your town.')
    return [one for one in eaters if one.pk in ids]


def service_price(turn, good):
    """Conservative local stall price, based entirely on the replayable town.
    One sudden trade cannot rapidly increase a service charge. The town's own
    opening price is only a fallback if a stall has not yet been established.
    """
    from . import market
    prices = turn.__dict__.setdefault('service_prices', {})
    if good not in prices:
        reported = market.slow_price(turn.land, good, turn.now)
        prices[good] = reported if reported else Fraction(turn.rules[f'price_{good}'])
    return prices[good]


def _service_fee(turn, goods, key):
    """Integer local-coin satoshis, proportional to use and local prices."""
    if not turn.rules[key]:
        return 0
    value = sum(service_price(turn, good) * sats for good, sats in goods.items())
    cost = value * Fraction(turn.rules[key]) / 100
    return -(-cost.numerator // cost.denominator)


def _charge_service(turn, data, fee):
    from . import burning
    if fee:
        if 'max_coin_fee' in data and fee > read_sats(data['max_coin_fee'], 'Your maximum coin fee'):
            raise TownError('The local coin fee changed. Look at the new price.')
        burning.pay_fee(turn, turn.me, fee)


def feed(turn, data):
    """data: residents, a list of ids or 'all', and days. Each of them gets what it lacks until so many days from now."""
    if not turn.rules['food_percent']:
        raise TownError('Nobody has to eat in this town.')
    problem = 'Choose food for 1, 3 or 7 days.'
    days = read_number(data.get('days'), problem)
    if days not in FEED_DAYS:
        raise TownError(problem)
    chosen = [one for one in _chosen(turn, data.get('residents')) if _missing(turn, one, days)]
    if not chosen:
        raise TownError('Nobody needs food for that long. They have enough already.')
    meals = _meals(turn, chosen)
    cost = sum(_cost(turn, one, meals[one.pk], days) for one in chosen)
    fee = _service_fee(turn, {BERRY: cost}, 'food_service_percent')
    _charge_service(turn, data, fee)
    turn.move(turn.me, 'wild', BERRY, cost)
    for one in chosen:
        _feed(turn, one, _ahead(turn, one, days))
    turn.note('feed', residents=[one.pk for one in chosen], days=days, **({'coin_fee': plain(fee)} if fee else {}))
    return {'fed': len(chosen), 'cost': plain(cost), **({'coin_fee': plain(fee)} if fee else {})}


# ---------- Wear ----------

def _worn_out(settler):
    """Seconds of trips until a building helps no more. 0 when nothing wears out."""
    return settler.land.rules['wear_hours'] * HOUR


def _kept(settler, seconds):
    return 1 - Fraction(min(seconds, _worn_out(settler)), _worn_out(settler))


def _use(settler, what, seconds):
    from . import build
    if not build.level(settler, what) or not _worn_out(settler):
        return
    wear = Wear.objects.filter(settler=settler, what=what).first() or Wear(settler=settler, what=what)
    used = min(wear.seconds + seconds, _worn_out(settler))
    if used != wear.seconds:
        wear.seconds = used
        wear.save()


def _gives(turn, what):
    """What a building as new adds to each hour of a trip, in percent of what an average quib gathers. For a cabin, what it saves."""
    from . import build
    rules, level = turn.rules, build.level(turn.settler, what)
    return {
        build.CABIN: Fraction(WORN_CABIN_EATS * rules['food_percent'], 100),
        build.CART: Fraction(build.HAUL * level),
        build.SHUTTERS: Fraction(rules['storm_damage'] * build.STORM * level, 100),
        build.TOOLS: Fraction(rules['tool_percent'] * level),
    }[what]


def _repairs(turn, worn):
    """what -> {good: sats}: what it costs to make each as new. In proportion to the use, so there is no better moment for it.

    worn: what -> seconds.
    """
    from . import work
    if not any(worn.values()):
        return {what: dict.fromkeys(REPAIRED_WITH, 0) for what in worn}
    an_hour = {good: work.a_day(turn, good) / 24 for good in REPAIRED_WITH}
    part = Fraction(turn.rules['repair_percent'], 100) / len(REPAIRED_WITH)
    return {
        what: {good: work._up(an_hour[good] * Fraction(seconds, HOUR) * _gives(turn, what) / 100 * part, work.STEP) for good in REPAIRED_WITH}
        for what, seconds in worn.items()
    }


def _worn(turn):
    """what -> seconds of use, of all that the player built."""
    from . import build
    used = dict(Wear.objects.filter(settler=turn.settler).values_list('what', 'seconds'))
    return {what: used.get(what, 0) for what in build.NAMES if build.level(turn.settler, what)}


def _sum(prices):
    return {good: sum(price[good] for price in prices) for good in REPAIRED_WITH}


def repair(turn, data):
    """data: what, a building or 'all'."""
    from . import build
    what = data.get('what')
    if not isinstance(what, str) or what != 'all' and what not in build.NAMES:
        raise TownError('Choose what to repair.')
    worn = {one: seconds for one, seconds in _worn(turn).items() if seconds and what in (one, 'all')} if turn.rules['wear_hours'] else {}
    if not worn:
        raise TownError('There is nothing to repair.')
    price = _sum(_repairs(turn, worn).values())
    fee = _service_fee(turn, price, 'repair_service_percent')
    _charge_service(turn, data, fee)
    for good, sats in price.items():
        turn.move(turn.me, 'wild', good, sats)
    for one in worn:
        renew(turn.settler, one)
    from . import taxes
    grant = taxes.repair_grant(turn, price)
    turn.note('repair', what=list(worn), **({'grant': plain(grant)} if grant else {}), **({'coin_fee': plain(fee)} if fee else {}))
    return {'price': {good: plain(sats) for good, sats in price.items()}, **({'coin_fee': plain(fee)} if fee else {}), **({'grant': plain(grant)} if grant else {})}


ACTIONS = {'feed': feed, 'repair': repair}


# ---------- What the screen shows ----------

def state(turn):
    """
    food   null when nobody has to eat, or {percent, hungry_percent, hungry, ahead: {days: cost}}
           hungry: how many quibs of the player are. ahead: berries to feed all of them until so many days from now, for 1, 3 and 7.
           Both without those that are fed where they work
    quibs  id -> {left, is_hungry, a_day, ahead: {days: cost}}. left: seconds until it is hungry. Not the helper
    wear   null when nothing wears out, or {
             buildings: what -> {condition, price: {timber, crystal}, missing: {good: sats}}, only those that were built,
             all: {price, missing}}: what it costs to repair everything
           condition: percent, 100 for as new, one decimal place. missing: what the player needs and doesn't have
    """
    turn.__dict__.pop('fed', None)  # what happened in this turn can have changed it
    eaters = [] if turn.settler is None or not turn.rules['food_percent'] else _eaters(turn)
    quibs = _quibs(turn, eaters)
    at_home = [quibs[one.pk] for one in eaters if one.job not in FED_THERE]
    return {
        'food': _food(turn, at_home) if turn.rules['food_percent'] else None,
        'quibs': {pk: {**one, 'ahead': {days: plain(sats) for days, sats in one['ahead'].items()},
                       **({'coin_ahead': {days: plain(_service_fee(turn, {BERRY: sats}, 'food_service_percent')) for days, sats in one['ahead'].items()}}
                          if turn.rules['food_service_percent'] else {})} for pk, one in quibs.items()},
        'wear': _wear(turn) if turn.rules['wear_hours'] else None,
    }


def _quibs(turn, eaters):
    meals = _meals(turn, eaters)
    return {one.pk: {
        'left': max(0, _fed_until(turn, one) - turn.now), 'is_hungry': _is_hungry(turn, one) and one.job not in FED_THERE, 'a_day': plain(meals[one.pk]),
        'ahead': {days: _cost(turn, one, meals[one.pk], days) for days in FEED_DAYS},
    } for one in eaters}


def _food(turn, at_home):
    return {
        'percent': turn.rules['food_percent'], 'hungry_percent': turn.rules['hungry_percent'],
        'hungry': sum(one['is_hungry'] for one in at_home),
        'ahead': {days: plain(sum(one['ahead'][days] for one in at_home)) for days in FEED_DAYS},
        **({'coin_ahead': {days: plain(_service_fee(turn, {BERRY: sum(one['ahead'][days] for one in at_home)}, 'food_service_percent')) for days in FEED_DAYS}}
           if turn.rules['food_service_percent'] else {}),
    }


def _wear(turn):
    worn = {} if turn.settler is None else _worn(turn)
    prices = _repairs(turn, worn)
    purse = {good: turn.balance(turn.me, good) if worn else 0 for good in (*REPAIRED_WITH, COIN)}

    def show(price):
        fee = _service_fee(turn, price, 'repair_service_percent')
        if fee:
            price = {**price, COIN: fee}
        return {
            'price': {good: plain(sats) for good, sats in price.items()},
            'missing': {good: plain(sats - purse[good]) for good, sats in price.items() if sats > purse[good]},
        }
    return {
        'buildings': {
            # Rounded down, so that 100 is as new.
            what: {'condition': int(_kept(turn.settler, seconds) * 1000) / 10, **show(prices[what])} for what, seconds in worn.items()
        },
        'all': show(_sum(prices.values())),
    }
