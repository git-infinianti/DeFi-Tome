"""The night district: a casino of this site that an admin joined to the town (Lucky/district.py).

The casino uses the coin of the town, so its chips are coins of the town, and players move them straight between their purse here
and their seat there. Each day the casino pays the town a rent, a part of all chips that were bet in it. That comes like a shipment
(wharf.py), and is shared out here:

    night_dues   for the guild that holds the Night Market (guilds.py, dues:night)
    night_tips   for the tip jar of the quibs on a night shift
    the rest     for the chest

Quibs on a shift share the jar hour by hour, by power, the way guards share their wages (watch.py): an index says how much each of
them gets, so whoever comes later or leaves earlier gets exactly their time. A day pays out what the jar holds, a little less each
hour as it empties. Below FULL power on shift, the share of the missing ones stays in the jar for later.

Whether a town has a district is written down by a deed of its own, because a copy that does the deeds again has no casino.
"""
from fractions import Fraction

from django.db.models import Sum

from . import clock, deeds, residents
from .models import COIN, Night, Resident
from .options import PERCENT, Option, OptionError
from .turn import TownError, plain

GROUP = 'Night district'
OPTIONS = (
    Option('night_dues', GROUP, 'Part of the rent of the casino for the guild that holds the Night Market', PERCENT, 30, 0, 100,
           help='The casino of the night district pays the town a part of what is bet there, once a day.'),
    Option('night_tips', GROUP, 'Part of that rent for the quibs on a night shift', PERCENT, 50, 0, 100,
           help='The rest goes to the chest.'),
)

REGION = 'night'
JAR, SET_ASIDE = 'tips', 'shift_pay'
HOURS = (4, 8)
SCALE = 10 ** 18
# A jar is never shared by less than this: 100 average quibs, as with guards.
FULL = 1_000_000


def check_options(chosen):
    if chosen['night_dues'] + chosen['night_tips'] > 100:
        raise OptionError('The parts of the rent for the Night Market and for the tips are more than all of it.')


# ---------- The district ----------

def of(land):
    return Night.objects.filter(land=land).first()


def is_open(land):
    return Night.objects.filter(land=land, is_open=True).exists()


def _night(turn):
    return Night.objects.get_or_create(land=turn.land, defaults={'paid_until': turn.now})[0]


def set_open(land, is_open, name=''):
    """Lucky/district.py calls this when an admin joins a casino to the town, or takes it away again."""
    from .turn import take_turn
    data = {'open': bool(is_open), 'name': str(name)[:60]}
    with take_turn(land, deed=('night', data)) as turn:
        _set_open(turn, data)


@deeds.deed('night')
def _set_open(turn, data):
    night = _night(turn)
    if data['open']:
        # Time without a district pays nobody: the jar starts from now.
        _set_aside(turn, turn.now)
        night.refresh_from_db()
        night.is_open, night.name = True, data['name'] or night.name
        night.save(update_fields=['is_open', 'name'])
        turn.note('night_open', settler=None)
        return
    for resident in _on_shift(turn.land).select_related('settler').order_by('id'):
        _end(turn, resident, turn.now)
    night.refresh_from_db()
    night.is_open = False
    night.save(update_fields=['is_open'])
    turn.note('night_closed', settler=None)


# ---------- The rent ----------

@deeds.deed('night_rent')
def take_rent(turn, data):
    """Rent from the casino is in a block. wharf.py counts it once."""
    sats = data['sats']
    tick(turn)  # shifts that ended before it are paid up to their end
    _set_aside(turn, turn.now)  # what comes now is not for hours that are over
    dues = sats * turn.rules['night_dues'] // 100
    tips = sats * turn.rules['night_tips'] // 100
    turn.arrive(f'dues:{REGION}', COIN, dues)
    turn.arrive(JAR, COIN, tips)
    turn.arrive('chest', COIN, sats - dues - tips)
    night = _night(turn)
    night.rent_sats += sats
    night.rent_at = turn.now
    night.save(update_fields=['rent_sats', 'rent_at'])
    turn.note('night_rent', settler=None, shipment=data['shipment'])


# ---------- Tips ----------

def _on_shift(land):
    return Resident.objects.filter(land=land, job=Resident.SHIFT)


def _power(found):
    return found.aggregate(sum=Sum('power'))['sum'] or 0


def _earned(turn, night, until):
    """(the index at a time, the coins to set aside for it). Hour by hour, so that it doesn't matter when somebody looks."""
    index, power, jar = night.tips_index, _power(_on_shift(turn.land)), turn.balance(JAR)
    if not power:
        return index, 0
    left, at = jar, night.paid_until
    while at < until:
        then = min(until, (at // clock.HOUR + 1) * clock.HOUR)
        budget = left * (then - at) // clock.DAY
        step = budget * SCALE // max(power, FULL)
        index += step
        left -= -(-step * power // SCALE)  # rounded up, and never above the budget
        at = then
    return index, jar - left


def _set_aside(turn, until):
    """Moves what the quibs on shift earned up to a time out of the jar. Before anybody starts, ends or collects."""
    night = _night(turn)
    if until > night.paid_until:
        night.tips_index, sats = _earned(turn, night, until)
        night.paid_until = until
        night.save(update_fields=['tips_index', 'paid_until'])
        if sats:
            turn.move(JAR, SET_ASIDE, COIN, sats)
            turn.note('tips', settler=None)
    return night.tips_index


def _due(resident, index):
    return resident.power * (index - int(resident.job_data.get('_index', index))) // SCALE


def _end(turn, resident, at):
    """Pay a quib on shift what it earned up to a time, and let it rest. Returns what it got."""
    sats = _due(resident, _set_aside(turn, at))
    turn.move(SET_ASIDE, resident.settler.owner, COIN, sats)
    turn.earn(resident.settler, sats, income=True)
    residents.end_job(resident, at)
    turn.note('shift_over', settler=resident.settler, resident=resident.pk, tips=plain(sats))
    return sats


# ---------- What a player does ----------

def shift(turn, data):
    if not is_open(turn.land):
        raise TownError('This town has no night district.')
    hours = data.get('hours')
    if type(hours) is not int or hours not in HOURS:
        raise TownError('A night shift is 4 or 8 hours long.')
    resident = residents.mine_idle(turn, data)
    if resident.is_helper:
        raise TownError('The town helper can only gather. A night shift takes a grown quib of your own.')
    index = _set_aside(turn, turn.now)
    residents.give_job(turn, resident, Resident.SHIFT, turn.now + hours * clock.HOUR, hours=hours, _index=str(index))
    turn.note('shift', resident=resident.pk)


def end_shift(turn, data):
    """Come back before the shift is over. What it earned so far is paid."""
    resident = residents.mine(turn, data)
    if resident.job != Resident.SHIFT:
        raise TownError('This quib is not on a night shift.')
    return {'tips': plain(_end(turn, resident, turn.now))}


def collect(turn, data):
    """The tips of all own quibs on shift so far. They stay at work."""
    index, sats = _set_aside(turn, turn.now), 0
    for resident in _on_shift(turn.land).filter(settler=turn.settler):
        sats += _due(resident, index)
        resident.job_data['_index'] = str(index)
        resident.save(update_fields=['job_data'])
    if not sats:
        raise TownError('There are no tips to collect yet.')
    turn.move(SET_ASIDE, turn.me, COIN, sats)
    turn.earn(turn.settler, sats, income=True)
    turn.note('collect_tips', tips=plain(sats))
    return {'tips': plain(sats)}


def end_early(turn, resident):
    """For lodge.py, when a quib goes on sale: its owner gets its tips so far, and it is idle."""
    if resident.job == Resident.SHIFT:
        _end(turn, resident, turn.now)


ACTIONS = {'night_shift': shift, 'night_end': end_shift, 'night_collect': collect}


# ---------- What time does ----------

def tick(turn):
    """Shifts that are over, in the order in which they ended, each paid up to its own end."""
    while True:
        resident = _on_shift(turn.land).filter(job_ends__lte=turn.now).select_related('settler').order_by('job_ends', 'id').first()
        if resident is None:
            return
        _end(turn, resident, resident.job_ends)


# ---------- What the screen shows ----------

def _per_hour(turn, night, power):
    """What an average quib on shift gets in the next hour, at the power that is on shift now."""
    jar = turn.balance(JAR)
    return jar * Fraction(clock.HOUR, clock.DAY) * Fraction(10_000, max(power + 10_000, FULL))


def state(turn):
    night = of(turn.land)
    if night is None or not (night.is_open or turn.balance(JAR) or turn.balance(SET_ASIDE)):
        return {'is_open': False}
    found = _on_shift(turn.land)
    power = _power(found)
    index = _earned(turn, night, turn.now)[0] if night.paid_until <= turn.now else night.tips_index
    mine = list(found.filter(settler=turn.settler)) if turn.settler else []
    return {
        'is_open': night.is_open, 'name': night.name, 'region': REGION, 'hours': list(HOURS),
        'jar': plain(turn.balance(JAR)), 'dues': plain(turn.balance(f'dues:{REGION}')),
        'on_shift': len(found), 'power': power / 100,
        'per_hour': plain(int(_per_hour(turn, night, power))),
        'rent': plain(night.rent_sats), 'rent_ago': None if night.rent_at is None else max(0, turn.now - night.rent_at),
        'dues_percent': turn.rules['night_dues'], 'tips_percent': turn.rules['night_tips'],
        'mine': [{'resident': one.pk, 'tips': plain(_due(one, index))} for one in mine],
        'to_collect': plain(sum(_due(one, index) for one in mine)),
    }
