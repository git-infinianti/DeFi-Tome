"""Renting out quibs: a quib works for another player for some days, and always goes back to its owner.

The renter pays coins for each day when it begins, or gives the owner a part of every haul, or both. Meanwhile the quib lives in the
cabin of the renter, and its place in the cabin of its owner stays free. It can only gather and salvage, and has to be back in time.
"""
import re

from django.db.models import F, Q

from . import burning, deeds, residents, upkeep
from .clock import DAY, HOUR, MINUTE
from .models import COIN, Land, Lease, Resident
from .options import PERCENT, Option
from .turn import TownError, plain, read_number, read_sats

OPTIONS = (
    Option('rent_fee', 'Rentals', 'Of the coins that a rented quib costs, for the chest', PERCENT, 5, 0, 50),
)

MOST_DAYS, MOST_SHARE = 14, 90
# The owner of a quib that only costs a share can call it back when it did not work for so long.
IDLE_DAYS = 2
MOST_SHOWN = 60
JOBS = (Resident.GATHER, Resident.SALVAGE)


# ---------- What the other parts ask ----------

def before_job(turn, resident, job, ends):
    """residents.give_job() is about to give a quib this job. Raises TownError when a rented quib can't do it."""
    if resident.hold != Resident.RENTED:
        return
    if job not in JOBS:
        raise TownError('This quib is rented. It can only gather and salvage.')
    lease = _running(resident)
    if ends is None or ends > lease.ends:
        raise TownError(f'This quib is rented for only {_time(lease.ends - turn.now)} more, and has to be back by then.')


def split(turn, resident, good, sats):
    """A haul comes home, and lies with 'trip:ID'. Gives the owner of a rented quib their share, and returns how much that was."""
    if resident.hold != Resident.RENTED:
        return 0
    lease = _running(resident)
    if resident.job_ends is not None and turn.now >= resident.job_ends:
        lease.worked_at = resident.job_ends  # a whole trip. One that is called home again at once is no work
        lease.save(update_fields=['worked_at'])
    part = sats * lease.share // 100
    if part:
        turn.move(f'trip:{resident.pk}', lease.owner.owner, good, part)
        lease.brought = {**lease.brought, good: lease.brought.get(good, 0) + part}
        lease.save(update_fields=['brought'])
    return part


def withdraw(resident_id):
    """A quib left town or belongs to somebody else now, or there is a new offer for it."""
    Lease.objects.filter(resident=resident_id, status=Lease.OFFERED).update(status=Lease.WITHDRAWN)


def _running(resident):
    return Lease.objects.select_related('owner').get(resident=resident, status=Lease.RUNNING)


def _time(seconds):
    """Such as '1 day and 3 hours', rounded down."""
    for unit, next_unit, name, next_name in ((DAY, HOUR, 'day', 'hour'), (HOUR, MINUTE, 'hour', 'minute')):
        if seconds >= unit:
            count, more = seconds // unit, seconds % unit // next_unit
            return f'{count} {name}{"s" * (count != 1)}' + (f' and {more} {next_name}{"s" * (more != 1)}' if more else '')
    count = max(0, seconds) // MINUTE
    return f'{count} minute{"s" * (count != 1)}' if count else 'a moment'


# ---------- What players do ----------

def _is_none(value):
    """Whether somebody typed nothing or a zero."""
    return value is None or type(value) in (str, int, float) and re.fullmatch(r'\s*0*\.?0*\s*', str(value)[:40]) is not None


def _is_valid(lease):
    """Whether the quib still belongs to whoever offers it, and is in town."""
    return lease.resident.status == Resident.HERE and lease.resident.settler_id == lease.owner_id


def _is_ready(lease):
    return _is_valid(lease) and lease.resident.hold == Resident.FREE and lease.resident.job == Resident.IDLE


def offer(turn, data):
    resident = residents.mine(turn, {'resident': read_number(data.get('resident'), 'That quib is not in your town.')})
    if resident.is_helper:
        raise TownError('The town helper belongs to the town. It can\'t be rented out.')
    if resident.young:
        raise TownError('A quibling can\'t be rented out. It can once it is grown.')
    if resident.hold == Resident.RENTED:
        raise TownError('You only rent this quib. Its owner decides who it works for.')
    if resident.hold != Resident.FREE:
        raise TownError('This quib is security for a loan. Pay the loan back first.')
    price = 0 if _is_none(data.get('price')) else read_sats(data['price'], 'The price')
    problem = f'The share is a whole number from 0 to {MOST_SHARE} percent.'
    share = 0 if _is_none(data.get('share')) else read_number(data['share'], problem)
    if share > MOST_SHARE:
        raise TownError(problem)
    if not price and not share:
        raise TownError('Ask for coins, for a share of the hauls, or for both.')
    days = _days(data, MOST_DAYS)
    withdraw(resident.pk)
    made = Lease.objects.create(land=turn.land, owner=turn.settler, resident=resident, price=price, share=share, most_days=days)
    turn.note('rent_offer', offer=made.pk, resident=resident.pk)
    return {'offer': made.pk}


def _days(data, most):
    problem = f'Choose from 1 to {most} days.' if most > 1 else 'This quib can only be rented for 1 day.'
    days = read_number(data.get('days'), problem)
    if days > most:
        raise TownError(problem)
    return days


def _offer(turn, data):
    number = read_number(data.get('offer'), 'Choose an offer.')
    found = Lease.objects.select_related('owner', 'resident').filter(land=turn.land, pk=number, status=Lease.OFFERED).first()
    if found is None:
        raise TownError('Somebody was faster, or it was taken down.')
    return found


def take_down(turn, data):
    lease = _offer(turn, data)
    if lease.owner_id != turn.settler.pk:
        raise TownError('That is not your offer.')
    lease.status = Lease.WITHDRAWN
    lease.save(update_fields=['status'])
    turn.note('rent_end', offer=lease.pk)


def take(turn, data):
    from . import build
    lease = _offer(turn, data)
    owner, resident = lease.owner, lease.resident
    if owner.pk == turn.settler.pk:
        raise TownError('That is your own offer.')
    if not _is_ready(lease):
        raise TownError('This quib can\'t be rented right now.')
    days = _days(data, lease.most_days)
    if not build.has_room(turn.settler):
        raise TownError('You have no room for another quib. Build a bigger cabin first.')
    paid = lease.price * days
    fee = paid * turn.rules['rent_fee'] // 100
    burning.pay_fee(turn, turn.me, fee)
    turn.move(turn.me, owner.owner, COIN, paid - fee)
    # What somebody gets for something pays their debts first, as everywhere in town.
    turn.earn(owner, paid - fee, income=True)
    lease.renter, lease.days, lease.status = turn.settler, days, Lease.RUNNING
    lease.began, lease.ends, lease.worked_at = turn.now, turn.now + days * DAY, turn.now
    lease.save()
    resident.settler, resident.hold = turn.settler, Resident.RENTED
    resident.save(update_fields=['settler', 'hold'])
    turn.note('rent_take', lease=lease.pk, resident=resident.pk, days=days)
    turn.note('rented_out', settler=owner, lease=lease.pk, resident=resident.pk, days=days, got=plain(paid - fee))
    return {'resident': resident.pk, 'paid': plain(paid)}


def _lease(turn, data, **whose):
    number = read_number(data.get('lease'), 'Choose a rented quib.')
    found = Lease.objects.select_related('owner', 'renter', 'resident').filter(land=turn.land, pk=number, status=Lease.RUNNING, **whose).first()
    if found is None:
        raise TownError('That quib is not rented any more.')
    return found


def _go_back(turn, lease, kind):
    """The quib is with its owner again. What it carries is brought home first, and split as agreed."""
    from . import work
    resident = lease.resident
    if resident.job in work.OUTSIDE:
        work._take_in(turn, resident)
    resident.settler, resident.hold = lease.owner, Resident.FREE
    resident.save(update_fields=['settler', 'hold'])
    lease.status = Lease.OVER
    lease.save(update_fields=['status'])
    for settler in (lease.renter, lease.owner):
        turn.note(kind, settler=settler, lease=lease.pk, resident=resident.pk)


def give_back(turn, data):
    """The renter needs it no longer. They get no coins back."""
    _go_back(turn, _lease(turn, data, renter=turn.settler), 'rent_return')


def call_back(turn, data):
    lease = _lease(turn, data, owner=turn.settler)
    if lease.price:
        raise TownError('This quib is paid for until its time is up.')
    if not _can_call_back(turn, lease):
        raise TownError(f'You can only call it back when it did nothing for {IDLE_DAYS} days.')
    _go_back(turn, lease, 'rent_call_back')


def _can_call_back(turn, lease):
    """A haul that nobody collects doesn't keep a quib: it did nothing since it came back. Nor do trips that were broken off."""
    resident = lease.resident
    since = resident.job_ends if resident.job in JOBS else lease.worked_at
    return not lease.price and turn.now - since >= IDLE_DAYS * DAY


@deeds.deed('rent_release')
def release(turn, data):
    """Only while the town is paused, when no lease could end: its owner takes the quib out of town (wharf.leave_town)."""
    if turn.land.status != Land.STATUS_PAUSED:
        raise TownError('This quib comes back when its time is up.')
    _go_back(turn, _lease(turn, data, owner=turn.settler), 'rent_over')


ACTIONS = {'rent_offer': offer, 'rent_end': take_down, 'rent_take': take, 'rent_return': give_back, 'rent_call_back': call_back}


# ---------- What time does, and what the screen shows ----------

def tick(turn):
    """Quibs whose time is up go back to their owners, with a haul that nobody collected yet split as agreed."""
    due = Lease.objects.filter(land=turn.land, status=Lease.RUNNING, ends__lte=turn.now)
    for lease in due.select_related('owner', 'renter', 'resident').order_by('ends', 'id'):
        # No trip is longer than the lease, so it is back, and work.py counted it out already.
        _go_back(turn, lease, 'rent_over')


def state(turn):
    """
    fee, most_days, most_share, idle_days
    offers     [{id, player, is_mine, price, share, days, is_ready, is_hungry, resident}], newest first. price: coins a day. days: the most.
               player: the number of the owner. resident: as residents.show(). is_ready: false for an own offer that nobody sees now,
               because the quib is busy or is security. Those of others are always ready
    rented     [{id, resident, player, price, share, days, left, lasts}]: quibs that work for this player. resident: its id in me.residents.
               player: the owner. left, lasts: seconds
    lent       [{id, resident, player, price, share, days, left, lasts, brought: {good: sats}, can_call_back}]: quibs of this player that work for
               others. brought: amounts as text. resident: as residents.show(), because it is not in me.residents. player: the renter
    can_offer  ids of quibs that this player could offer now, also busy ones and those that are offered already
    """
    return {
        'fee': turn.rules['rent_fee'], 'most_days': MOST_DAYS, 'most_share': MOST_SHARE, 'idle_days': IDLE_DAYS,
        'offers': _offers(turn), **_leases(turn),
        'can_offer': [] if turn.settler is None else list(
            residents.in_town(turn).filter(hold=Resident.FREE, quib__isnull=False, young=False).order_by('id').values_list('pk', flat=True)),
    }


def _offers(turn):
    """All of this player, and as many others as fit."""
    valid = Lease.objects.filter(land=turn.land, status=Lease.OFFERED, resident__status=Resident.HERE, resident__settler=F('owner'))
    valid = valid.select_related('resident__quib', 'resident__pantry').order_by('-id')
    mine = [] if turn.settler is None else list(valid.filter(owner=turn.settler)[:MOST_SHOWN])
    others = valid.filter(resident__hold=Resident.FREE, resident__job=Resident.IDLE).exclude(pk__in=[one.pk for one in mine])
    found = sorted((*mine, *others[:MOST_SHOWN - len(mine)]), key=lambda one: -one.pk)
    return [{
        'id': one.pk, 'player': one.owner_id, 'is_mine': turn.settler is not None and one.owner_id == turn.settler.pk,
        'price': plain(one.price), 'share': one.share, 'days': one.most_days, 'is_ready': _is_ready(one),
        'is_hungry': upkeep.is_hungry(turn, one.resident), 'resident': residents.show(one.resident, turn.now),
    } for one in found]


def _leases(turn):
    shown = {'rented': [], 'lent': []}
    if turn.settler is None:
        return shown
    mine = Lease.objects.filter(Q(owner=turn.settler) | Q(renter=turn.settler), land=turn.land, status=Lease.RUNNING)
    for one in mine.select_related('resident__quib').order_by('ends', 'id'):
        about = {
            'id': one.pk, 'price': plain(one.price), 'share': one.share, 'days': one.days,
            'left': max(0, one.ends - turn.now), 'lasts': one.ends - one.began,
        }
        if one.renter_id == turn.settler.pk:
            shown['rented'].append({**about, 'resident': one.resident_id, 'player': one.owner_id})
        else:
            shown['lent'].append({
                **about, 'resident': residents.show(one.resident, turn.now), 'player': one.renter_id,
                'brought': {good: plain(sats) for good, sats in one.brought.items() if sats > 0},
                'can_call_back': _can_call_back(turn, one),
            })
    return shown
