"""Weather, gathering and salvage.

What a trip brings is fixed and set aside when it begins, so a player knows it before they send a quib:

    what is left in the wild x its share per day x length of the trip x power of the quib / power of everybody who gathers it

times talent, cart, weather and lunch. A share of what is left can never use it up, and a share of the power means that many
small quibs, or many accounts, get no more than a few strong ones. The free helpers of all players together count as a few quibs.
The power of everybody is the larger of what is out now and its average over a day. Otherwise somebody with many quibs could let
all of them come home, and get far more than their share by sending them out again one by one.

The weather and the storms of a day follow from the hash of a block (Weather, draws.py) that nobody has mined yet when the day before begins.
"""
from fractions import Fraction
from hashlib import sha256
from decimal import Decimal

from . import build, insurance, land, rentals, residents, runes, specialty, taxes, upkeep
from .clock import DAY, HOUR, MINUTE
from .models import BERRY, CRYSTAL, GOODS, TIMBER, Crowd, Resident, Sky, Weather
from .options import PERCENT, WHOLE, Option
from .turn import TownError, plain

WORK, WEATHER = 'Work', 'Weather'
OPTIONS = (
    Option('helper_power', WORK, 'What the town helper gathers', PERCENT, 25, 0, 100,
           help='An average quib gathers 100. Where players start with a grown quib, the helper is rented for EVR. Otherwise it is free, '
                'and with 0 nobody gets one.'),
    Option('helpers_together', WORK, 'All free helpers together count as at most this many average quibs', WHOLE, 10, 1, 10_000,
           help='So that nobody gains from opening many accounts. When more helpers are out than that, they share it.'),
    *(Option(f'gather_{good}', WORK, f'{name} that can be gathered in a day', PERCENT, Decimal(share), Decimal('0.01'), 5, places=2,
             help=text)
      for good, name, share, text in (
          (BERRY, 'Berries', '0.3', 'A part of what is left in the wild, shared by everybody who gathers. It gets less by itself, and never runs out.'),
          (TIMBER, 'Timber', '0.12', ''), (CRYSTAL, 'Crystal', '0.03', ''),
      )),
    Option('crowd_quibs', WORK, 'Average quibs that it takes to gather all of that', WHOLE, 100, 1, 100_000,
           help='While fewer are out, each gets one part of so many. So a few early players can not take everything.'),
    Option('talent_bonus', WORK, 'More for a quib that gathers what it is best at', PERCENT, 25, 0, 100),
    Option('bloom_percent', WEATHER, 'What a trip brings while a good is in bloom', PERCENT, 150, 100, 300),
    Option('shortage_percent', WEATHER, 'What a trip brings in a shortage', PERCENT, 40, 1, 100),
    Option('storms_per_day', WEATHER, 'The most storms in a day', WHOLE, 2, 0, 6, help='Each of them comes with a chance of 3 in 4.'),
    Option('storm_damage', WEATHER, 'What a quib outside loses of its haul in a storm', PERCENT, 30, 0, 100,
           help='Before guards and shutters. It goes back to the wild. The quib itself is never harmed.'),
    *specialty.OPTIONS,
)
check_options = specialty.check_options

CALM, BLOOM, SHORTAGE = 'calm', 'bloom', 'shortage'
HALF_DAY = 12 * HOUR
WARNING, STORM, AFTER_STORM = 30 * MINUTE, 20 * MINUTE, 10 * MINUTE
STORM_CHANCE, FORECAST_RIGHT = 75, 80
# Hours -> what is left of the pay of an hour: long trips are a little tiring, so looking in more often is a little better.
HOURS = {1: 100, 4: 95, 8: 90}
LUNCH_GAIN, LUNCH_COST = 20, 10  # percent of the haul, and of a plain haul of berries of the same length
SALVAGE_TIMES = 3
HELPER = 'helper'
OUTSIDE = (Resident.GATHER, Resident.SALVAGE)
AVERAGE = 10 ** 18
QUIB = 10_000
# Hauls are whole ten-thousandths, which is what the screen shows.
STEP = 10_000


# ---------- Weather ----------

def _roll(secret, what, sides):
    return int(sha256(f'{secret}:{what}'.encode()).hexdigest(), 16) % sides


def _kind(roll):
    return CALM if roll < 60 else BLOOM if roll < 80 else SHORTAGE


def condition(secret, half, good):
    """half: 0 for the first twelve hours of the day, 1 for the others."""
    return _kind(_roll(secret, f'weather:{half}:{good}', 100))


def forecast(secret, half, good):
    """What the town expects. It is right at least four times in five, whatever it says."""
    if _roll(secret, f'forecast:{half}:{good}', 100) < FORECAST_RIGHT:
        return condition(secret, half, good)
    return _kind(_roll(secret, f'guess:{half}:{good}', 100))


def storms(secret, day, most):
    """When the storms of a day begin. Each has a part of the day of its own, in which its warning and itself fit."""
    part = DAY // most if most else 0
    return [
        day * DAY + i * part + WARNING + _roll(secret, f'storm:{i}:when', part - WARNING - STORM)
        for i in range(most) if _roll(secret, f'storm:{i}:comes', 100) < STORM_CHANCE
    ]


def _next_storm(land, after):
    found = Weather.objects.filter(land=land, day__gte=after // DAY).exclude(secret='')
    return min((at for one in found for at in storms(one.secret, one.day, land.rules['storms_per_day']) if at > after), default=None)


def _new_day(turn, sky):
    if turn.draws.tip is None:
        return False  # no node, no new day: the weather stays calm until it answers
    today = turn.now // DAY
    for day in (today, today + 1):
        Weather.objects.get_or_create(land=turn.land, day=day, defaults={'draw_height': turn.draws.next})
    sky.day = today
    sky.next_storm = _next_storm(turn.land, turn.now)
    return True


def _draw(turn, sky):
    """The blocks that decide a day were mined."""
    drawn = False
    for one in Weather.objects.filter(land=turn.land, secret='') if turn.draws.blocks else ():
        if one.draw_height in turn.draws.blocks:
            one.secret, drawn = turn.draws.blocks[one.draw_height], True
            one.save(update_fields=['secret'])
    if drawn:
        # A storm that could not be known yet when somebody was here last still hits who is outside since then.
        sky.next_storm = _next_storm(turn.land, max(sky.last_storm or 0, sky.seen))
    return drawn



def storm_now(turn):
    """The storm that is over the town at the moment, as {began, ends} in town time, or None."""
    sky = Sky.objects.filter(land=turn.land).first()
    if sky is None or sky.last_storm is None or not sky.last_storm <= turn.now < sky.last_storm + STORM:
        return None
    return {'began': sky.last_storm, 'ends': sky.last_storm + STORM}


def damage(land, settler, shield=None):
    """The part of a haul that a storm takes from this player now, as a Fraction."""
    from . import watch
    shield = Fraction(watch.shield(land)) if shield is None else shield
    protected = 0 if settler is None else build.storm_percent(settler)
    return Fraction(land.rules['storm_damage'], 100) * (1 - shield) * Fraction(100 - protected) / 100 * taxes.seawall_factor(land)


# ---------- Time ----------

def begin(turn):
    for what in (*GOODS, HELPER):
        Crowd.objects.get_or_create(land=turn.land, what=what, defaults={'at': turn.now})
    sky = Sky.objects.get_or_create(land=turn.land, defaults={'seen': turn.now})[0]
    _new_day(turn, sky)
    sky.save()


def tick(turn):
    sky = Sky.objects.filter(land=turn.land).first()
    if sky is None:
        begin(turn)
        return
    is_new = _draw(turn, sky)
    # No trip is longer than the time that Weather is made for in advance, so no storm that hits anybody is missed.
    while sky.next_storm is not None and sky.next_storm <= turn.now:
        at = sky.next_storm
        _come_home(turn.land, sky, at)
        _strike(turn, at)
        sky.last_storm, sky.next_storm, is_new = at, _next_storm(turn.land, at), True
    is_new = _come_home(turn.land, sky, turn.now) or is_new
    if sky.day < turn.now // DAY:
        is_new = _new_day(turn, sky) or is_new
    if is_new:
        sky.save()


def _come_home(land, sky, until):
    """Whose trip is over no longer counts as gathering, from the moment it ended. The haul waits until it is collected."""
    due = Resident.objects.filter(land=land, job__in=OUTSIDE, job_ends__gt=sky.seen, job_ends__lte=until).order_by('job_ends')
    if not due.exists():
        return False
    crowds = _crowds(land)
    for resident in due:
        _count(crowds, resident, -1, resident.job_ends)
    for crowd in crowds.values():
        crowd.save()
    sky.seen = until
    return True


def _strike(turn, at):
    """A storm begins. Everybody outside loses a part of the haul, once."""
    from . import watch
    outside = Resident.objects.filter(land=turn.land, job=Resident.GATHER, job_began__lt=at, job_ends__gt=at)
    outside = list(outside.select_related('settler').order_by('settler_id', 'id'))
    turn.note('storm_began', settler=None, trips=len(outside))
    shield = Fraction(watch.shield(turn.land)) if outside else None
    lost, hit, trips = {}, {}, []
    for i, resident in enumerate(outside):
        settler, good = resident.settler, resident.job_data['good']
        has = turn.balance(f'trip:{resident.pk}', good)
        loses = _up(has * damage(turn.land, settler, shield) * runes.storm_part(turn, resident))
        runes.wear(turn, resident, runes.SHELTER, runes.STORM_WEAR)
        turn.move(f'trip:{resident.pk}', 'wild', good, loses)
        resident.job_data = {**resident.job_data, 'sats': plain(has - loses), 'lost': plain(loses)}
        resident.save(update_fields=['job_data'])
        lost[good] = lost.get(good, 0) + loses
        trips.append((resident, loses))
        upkeep.wear_shutters(settler, resident.job_ends - resident.job_began)
        if i + 1 == len(outside) or outside[i + 1].settler_id != settler.pk:
            turn.note('storm', settler=settler, lost={unit: plain(sats) for unit, sats in lost.items()})
            hit[settler], lost = lost, {}
    taxes.relief(turn, hit, insurance.storm(turn, trips))


# ---------- Who is out ----------

def _crowds(land):
    return {one.what: one for one in Crowd.objects.filter(land=land)}


def _average(crowd, now):
    """Its average power over about a day up to now, times AVERAGE."""
    passed = max(0, now - crowd.at)
    return (crowd.average * DAY + crowd.power * AVERAGE * passed) // (DAY + passed)


def _count(crowds, resident, sign, now):
    """Somebody goes out (1) or is back (-1). The caller saves."""
    for what in (resident.job_data['good'], HELPER)[:1 + resident.is_helper]:
        crowd = crowds[what]
        crowd.average, crowd.at = _average(crowd, now), max(crowd.at, now)
        crowd.power = max(0, crowd.power + sign * (resident.power if what == HELPER else resident.job_data['_power']))


def a_day(turn, good):
    """What an average quib would gather of a good in 24 hours, as a Fraction: no weather, no extras. What costs in proportion to it
    follows the wild and the number of players."""
    crowd = Crowd.objects.get(land=turn.land, what=good)
    others = max(turn.rules['crowd_quibs'] * QUIB, crowd.power, -(-_average(crowd, turn.now) // AVERAGE))
    return turn.balance('wild', good) * Fraction(turn.rules[f'gather_{good}']) / 100 * specialty.factor(turn.rules, good) * Fraction(QUIB, others)


def gathering_power(land, good=None):
    """The power of everybody who is out for a good now, or for any. Free helpers count for no more than what they gather."""
    return sum(Crowd.objects.filter(land=land, what__in=[good] if good else GOODS).values_list('power', flat=True))


class Outlook:
    """What a trip that begins now would bring to this player."""

    def __init__(self, turn):
        self.turn, self.rules, self.crowds = turn, turn.land.rules, _crowds(turn.land)
        self.wild = {good: turn.balance('wild', good) for good in GOODS}
        today = Weather.objects.filter(land=turn.land, day=turn.now // DAY).first()
        half = turn.now % DAY // HALF_DAY
        self.weather = {good: condition(today.secret, half, good) if today and today.secret else CALM for good in GOODS}
        self.storm = storm_now(turn)
        self.cart = {good: Fraction(100 + build.haul_percent(turn.settler, good)) / 100 for good in GOODS}
        self.roads = taxes.roads_factor(turn.land)
        self.plot = land.haul_factor(turn)
        self.lost_by_storm = damage(turn.land, turn.settler) if self.storm else 0

    def _crowd(self, what, power, least):
        crowd = self.crowds[what]
        return max(least, crowd.power + power, -(-_average(crowd, self.turn.now) // AVERAGE))

    def power(self, resident):
        """What it counts for. All free helpers together count as a few quibs."""
        if not resident.is_helper:
            return resident.power
        most = self.rules['helpers_together'] * QUIB
        return resident.power * most // self._crowd(HELPER, resident.power, most)

    def weather_percent(self, good):
        return {CALM: 100, BLOOM: self.rules['bloom_percent'], SHORTAGE: self.rules['shortage_percent']}[self.weather[good]]

    def plain_haul(self, resident, good, seconds):
        """Before talent, cart, weather and everything else."""
        power = self.power(resident)
        share = Fraction(self.rules[f'gather_{good}']) / 100 * specialty.factor(self.rules, good) * Fraction(seconds, DAY)
        return self.wild[good] * share * Fraction(power, self._crowd(good, power, self.rules['crowd_quibs'] * QUIB))

    def _full(self, resident, good, seconds):
        talent = 100 + self.rules['talent_bonus'] * (good == resident.talent)
        rune = Fraction(100 + runes.boost(self.turn, resident, runes.HARVEST), 100)
        return self.plain_haul(resident, good, seconds) * Fraction(talent * self.weather_percent(good), 100 * 100) * self.cart[good] * rune \
            * upkeep.strength(self.turn, resident) * self.roads * self.plot(resident, good)

    def hauls(self, resident, good, hours):
        """(without lunch, with lunch), in satoshis."""
        full = self._full(resident, good, hours * HOUR) * Fraction(HOURS[hours], 100)
        full *= 1 - self.lost_by_storm * runes.storm_part(self.turn, resident)
        return _down(full), _down(full * Fraction(100 + LUNCH_GAIN, 100))

    def lasts(self, resident, hours):
        """Seconds that a trip takes. A rune makes it shorter, and changes nothing about the haul."""
        return hours * HOUR * 100 // (100 + runes.boost(self.turn, resident, runes.HASTE))

    def lunch(self, resident, hours):
        """The berries that it takes along."""
        return max(1, _up(self.plain_haul(resident, BERRY, hours * HOUR) * Fraction(HOURS[hours] * LUNCH_COST, 100 * 100), STEP))

    def salvage(self, resident, good):
        return _down(self._full(resident, good, self.storm['ends'] + AFTER_STORM - self.turn.now) * SALVAGE_TIMES)


def _down(value, step=STEP):
    return int(value // step) * step


def _up(value, step=1):
    return -int(-value // step) * step


# ---------- What a player does ----------

def _send(turn, look, resident, job, good, sats, seconds):
    if sats <= 0:
        raise TownError('There is too little left in the wild for this trip.')
    turn.move('wild', f'trip:{resident.pk}', good, sats)
    residents.give_job(turn, resident, job, turn.now + seconds, good=good, sats=plain(sats), _power=look.power(resident))
    crowds = _crowds(turn.land)
    _count(crowds, resident, 1, turn.now)
    for crowd in crowds.values():
        crowd.save()
    upkeep.wear_out(turn, resident.settler, good, seconds)
    return {'resident': resident.pk, 'good': good, 'sats': plain(sats), 'lasts': seconds}


def gather(turn, data):
    tick(turn)
    resident = residents.mine_idle(turn, data)
    good, hours = data.get('good'), data.get('hours')
    if not isinstance(good, str) or good not in GOODS:
        raise TownError('Choose what to gather.')
    if type(hours) not in (int, float) or hours not in HOURS:
        raise TownError('A trip takes 1, 4 or 8 hours.')
    hours, has_lunch = int(hours), data.get('lunch') is True
    look = Outlook(turn)
    if has_lunch:
        turn.move(turn.me, 'wild', BERRY, look.lunch(resident, hours))
    sent = _send(turn, look, resident, Resident.GATHER, good, look.hauls(resident, good, hours)[has_lunch], look.lasts(resident, hours))
    cover = insurance.trip_left(turn, resident, good, turn.balance(f'trip:{resident.pk}', good))
    if cover is not None and cover.covered:
        sent['covered'] = cover.covered * 100 // cover.needs
    if sent['lasts'] < hours * HOUR:
        resident.job_data['_hours'] = hours
        resident.save(update_fields=['job_data'])
    if look.storm:
        runes.wear(turn, resident, runes.SHELTER, runes.STORM_WEAR)
    turn.note('gather', resident=resident.pk, good=good, hours=hours, lunch=has_lunch)
    return sent


def salvage(turn, data):
    tick(turn)
    resident = residents.mine_idle(turn, data)
    if resident.is_helper:
        raise TownError('The town helper stays inside in a storm. A quib of your own can go.')
    look = Outlook(turn)
    if not look.storm:
        raise TownError('There is no storm now. Salvage is only possible during one.')
    today = Weather.objects.get(land=turn.land, day=look.storm['began'] // DAY)
    good = GOODS[_roll(today.secret, f'salvage:{look.storm["began"]}:{resident.pk}', len(GOODS))]
    seconds = look.storm['ends'] + AFTER_STORM - turn.now
    sent = _send(turn, look, resident, Resident.SALVAGE, good, look.salvage(resident, good), seconds)
    turn.note('salvage', resident=resident.pk, good=good)
    return sent


def _take_in(turn, resident):
    """Bring the haul of one trip to its owner, or the part of it that is done. Returns (good, sats). The caller writes it down."""
    good, trip = resident.job_data['good'], f'trip:{resident.pk}'
    has = turn.balance(trip, good)
    gets, lasts = has, resident.job_ends - resident.job_began
    done = min(lasts, max(0, turn.now - resident.job_began))
    # A rune wears by the length of the trip without it.
    used = resident.job_data['_hours'] * HOUR * done // lasts if '_hours' in resident.job_data else done
    for kind in (runes.HARVEST, runes.HASTE):
        runes.wear(turn, resident, kind, used)
    if turn.now < resident.job_ends:
        gets = has * done // lasts
        crowds = _crowds(turn.land)
        _count(crowds, resident, -1, turn.now)
        for crowd in crowds.values():
            crowd.save()
    rent = rentals.split(turn, resident, good, gets)  # what the owner of a rented quib got of it
    turn.move(trip, f'settler:{resident.settler_id}', good, gets - rent)
    turn.move(trip, 'wild', good, has - gets)
    residents.end_job(resident, turn.now)
    return good, gets - rent


def collect(turn, data):
    tick(turn)
    resident = residents.mine(turn, data)
    if resident.job not in OUTSIDE:
        raise TownError('This quib has nothing to bring home.')
    if turn.now < resident.job_ends:
        raise TownError('This quib is not back yet.')
    good, sats = _take_in(turn, resident)
    turn.note('collect', resident=resident.pk)
    return {'got': {good: plain(sats)}}


def collect_all(turn, _data):
    tick(turn)
    got, back = {}, list(residents.in_town(turn).filter(job__in=OUTSIDE, job_ends__lte=turn.now))
    if not back:
        raise TownError('Nobody is back with a haul yet.')
    for resident in back:
        good, sats = _take_in(turn, resident)
        got[good] = got.get(good, 0) + sats
    turn.note('collect', residents=[resident.pk for resident in back])
    return {'got': {good: plain(sats) for good, sats in got.items()}}


def call_home(turn, data):
    tick(turn)
    resident = residents.mine(turn, data)
    if resident.job not in OUTSIDE:
        raise TownError('This quib is not out gathering.')
    good, sats = _take_in(turn, resident)
    turn.note('call_home', resident=resident.pk)
    return {'got': {good: plain(sats)}}


def end_early(turn, resident):
    """For lodge.py, when a quib goes on sale: its owner gets what it gathered so far, and it is idle. Other jobs stay as they are."""
    tick(turn)
    resident.refresh_from_db(fields=['job', 'job_began', 'job_ends', 'job_data'])
    if resident.job in OUTSIDE:
        _take_in(turn, resident)
        turn.note('call_home', settler=resident.settler, resident=resident.pk)


ACTIONS = {'gather': gather, 'salvage': salvage, 'collect': collect, 'collect_all': collect_all, 'call_home': call_home}


# ---------- What the screen shows ----------

def state(turn):
    """
    weather    good -> {kind, percent, left, next}. next is what comes after `left` seconds, most likely
    specialty  null, or {rich, rich_percent, poor, poor_percent}: the good that the wild here gives more of a day, and the one it gives
               less of, each null where there is none
    storm      null, or {is_on, starts_in, left, damage}. damage: the percent of a haul that this player would lose
    fairness   {day, block, last: {day, secret, block} or null}
    gathering  good -> how many average quibs are out for it
    lunch      {gain}: percent
    idle       id of a quib that can go -> {trips: {good: {hours: {haul, worth, with_lunch, lunch_worth, lunch, lasts}}}, salvage}
               salvage: null, or {lasts, hauls: {good: sats}}: it brings one of these, and nobody knows which
    out        id -> {good, sats, is_back, so_far, lost}. so_far: what it brings when it is called home now
    """
    return {
        **_sky(turn), 'specialty': specialty.of(turn.rules), 'gathering': {good: gathering_power(turn.land, good) / QUIB for good in GOODS}, 'lunch': {'gain': LUNCH_GAIN},
        'idle': {} if turn.settler is None else _idle(turn), 'out': {} if turn.settler is None else _out(turn),
    }


def _sky(turn):
    day, left = turn.now // DAY, HALF_DAY - turn.now % HALF_DAY
    known = {one.day: one for one in Weather.objects.filter(land=turn.land, day__in=(day - 1, day, day + 1))}
    now, then = divmod(turn.now, DAY), divmod(turn.now + left, DAY)
    percents = {CALM: 100, BLOOM: turn.rules['bloom_percent'], SHORTAGE: turn.rules['shortage_percent']}
    weather = {}
    for good in GOODS:
        kind = condition(known[day].secret, now[1] // HALF_DAY, good) if day in known and known[day].secret else CALM
        likely = forecast(known[then[0]].secret, then[1] // HALF_DAY, good) if then[0] in known and known[then[0]].secret else CALM
        weather[good] = {'kind': kind, 'percent': percents[kind], 'left': left, 'next': likely, 'next_percent': percents[likely]}
    sky, storm = Sky.objects.filter(land=turn.land).first(), None
    on = storm_now(turn)
    if on or sky and sky.next_storm is not None and sky.next_storm - turn.now <= WARNING:
        starts = on['began'] if on else sky.next_storm
        storm = {
            'is_on': bool(on), 'starts_in': max(0, starts - turn.now), 'left': starts + STORM - turn.now,
            'damage': _up(damage(turn.land, turn.settler) * 1000) / 10,
        }
    last = known.get(day - 1)
    return {'weather': weather, 'storm': storm, 'fairness': {
        'day': day, 'block': known[day].draw_height if day in known else None,
        'last': last and {'day': last.day, 'secret': last.secret, 'block': last.draw_height},
    }}


def _idle(turn):
    from . import market
    can_go = [one for one in residents.in_town(turn).filter(job='') if one.hold != Resident.FOR_SALE]
    if not can_go:
        return {}
    look, prices, found = Outlook(turn), {good: market.spot(turn.land, good) for good in GOODS}, {}
    for one in can_go:
        trips = {}
        for good in GOODS:
            trips[good] = {}
            for hours in HOURS:
                haul, better = look.hauls(one, good, hours)
                trips[good][hours] = {
                    'haul': plain(haul), 'worth': _worth(haul, prices[good]), 'with_lunch': plain(better),
                    'lunch_worth': _worth(better, prices[good]), 'lunch': plain(look.lunch(one, hours)), 'lasts': look.lasts(one, hours),
                }
        can_salvage = look.storm and not one.is_helper
        found[one.pk] = {'trips': trips, 'salvage': {
            'lasts': look.storm['ends'] + AFTER_STORM - turn.now, 'hauls': {good: plain(look.salvage(one, good)) for good in GOODS},
        } if can_salvage else None}
    return found


def _worth(sats, price):
    """In coins at the price of the stall right now. None while there is no price."""
    return None if price is None else plain(_down(sats * price, 1_000_000))


def _out(turn):
    found = {}
    for one in residents.in_town(turn).filter(job__in=OUTSIDE):
        good = one.job_data['good']
        has, lasts = turn.balance(f'trip:{one.pk}', good), one.job_ends - one.job_began
        found[one.pk] = {
            'good': good, 'sats': plain(has), 'is_back': turn.now >= one.job_ends, 'lost': one.job_data.get('lost', '0'),
            'so_far': plain(has * min(lasts, max(0, turn.now - one.job_began)) // lasts),
        }
    return found
