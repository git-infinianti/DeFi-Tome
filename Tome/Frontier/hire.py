"""How a player starts in a town, and the town helper that they can rent for EVR.

In a town that opens with start_grown, nobody starts for free. A player looks around as long as they like, but can do nothing in town
until a quib of their own arrives there: one that they raised to maturity in Quibloom and brought from their wallet (wharf.py). From then
on they have started, also when that quib leaves again, so nothing of theirs is ever locked in.

There is no free helper there. A player who has started can rent the town helper instead, for helper_rent_days at a time. The rent is a
real payment of EVR from their wallet to the pot of the town, like any shipment, and counts once it is in a block (wharf.hire_helper).
Paying again while a helper works adds the days to it. When its time is up, it finishes the trip that
it is on (no trip can be longer than the rent) and leaves. The helper gathers like helper_power says, only gathers, and never eats.

Towns that opened before this keep their rules: start_grown is off for them and the helper is not for rent, so whoever got a free
helper there keeps it.

Who gets the rent: the players who pay for the helper's haul. It gathers from the same wild as everybody, and counts in the same crowd
(work.py), so each quib that is out gathering or salvaging when the rent comes in brings home a little less. Those players share the
rent by the power of their quibs, at once, into their purse, from where they can take it to their wallet like any EVR. Where nobody
is out, the quibs on guard share it, since they keep storms off the hauls. Only where neither is there does it go to the chest.
The quibs of the player who pays never count (helper_rent_to_others): rent that came back to its payer would make the helper free for
a player alone in town.
"""
from decimal import Decimal

from .clock import DAY
from .models import EVR, Resident, Settler
from .options import EVR as EVR_AMOUNT, WHOLE, YES_NO, Option
from .turn import SATS, TownError, plain

GROUP = 'Starting and the town helper'
OPTIONS = (
    Option('start_grown', GROUP, 'Players start with a quib that they raised to maturity', YES_NO, True, missing=False,
           help='Nobody gets a free helper. A player can do nothing in town until a grown quib of their own has arrived.'),
    Option('helper_rent_evr', GROUP, 'Rent of the town helper', EVR_AMOUNT, Decimal('0.5'), Decimal(0), Decimal(1_000_000), missing=Decimal(0),
           help='Only where players start with a grown quib. Paid from the wallet of the player to the pot, for the days below. The players whose quibs '
                'are out gathering then share it, or those on guard. 0, or a helper that gathers nothing, means that it is not for rent.'),
    Option('helper_rent_days', GROUP, 'Days that one rent of the helper lasts', WHOLE, 7, 1, 30, missing=7),
    Option('helper_rent_to_others', GROUP, 'The rent never goes back to the player who pays it', YES_NO, True, missing=False,
           help="Their own quibs that gather or guard get none of it. Otherwise a player alone in town would rent the helper for free."),
)

CHEST = 'chest'


# ---------- Starting ----------

def has_started(rules, settler):
    """Whether a player can do things in town."""
    return not rules['start_grown'] or Settler.objects.filter(pk=settler.pk, started=True).exists()


def check_started(turn):
    if not has_started(turn.rules, turn.settler):
        raise TownError(
            'You start here with a quib of your own. Raise one to maturity in Quibloom, move it to your wallet, and bring it in at the wharf.'
        )


def grown_arrived(turn, resident):
    """A grown quib of a player is in town now, or grew up in its daycare. Only in a town with start_grown, so that older records come out
    as they were."""
    if turn.rules['start_grown'] and resident.quib_id is not None and not resident.young:
        Settler.objects.filter(pk=resident.settler_id, started=False).update(started=True)


# ---------- The helper ----------

def price(rules):
    """Satoshis of EVR for one rent, or 0 where the helper is not for rent: it is free where players don't start with a grown quib,
    and there is none where it gathers nothing."""
    if not rules['start_grown'] or not rules['helper_power']:
        return 0
    return int(rules['helper_rent_evr'] * SATS)


def rented_helper(settler):
    """The helper that works for a player now, or None."""
    return settler.residents.filter(quib__isnull=True, until__isnull=False, status=Resident.HERE).first()


def why_not_rent(land, settler):
    """Why a player can't rent the helper now, or ''. Without asking the network."""
    if not price(land.rules):
        return 'This town has no helper for rent.'
    if settler is None or not has_started(land.rules, settler):
        return 'You start here with a quib of your own. Bring a grown one first, and then you can rent the helper.'
    if settler.residents.filter(quib__isnull=True, until__isnull=True, status=Resident.HERE).exists():
        return 'You have the free town helper already.'
    return ''


def _share_out(turn, sats):
    """Give the rent to the players whose quibs gather now, or guard, by power. Returns {settler id: sats}."""
    from . import work
    here = Resident.objects.filter(land=turn.land, status=Resident.HERE, quib__isnull=False).order_by('id')
    if turn.rules['helper_rent_to_others'] and turn.settler:
        # Towns from before this option keep sharing as they did, so that their records come out the same.
        here = here.exclude(settler=turn.settler)
    for found in (here.filter(job__in=work.OUTSIDE, job_ends__gt=turn.now), here.filter(job=Resident.GUARD)):
        found = list(found)
        total = sum(one.power for one in found)
        if total:
            break
    else:
        turn.arrive(CHEST, EVR, sats)
        return {}
    got = {}
    for one in found:
        got[one.settler_id] = got.get(one.settler_id, 0) + sats * one.power // total
    # What rounding leaves goes to the first of them.
    got[found[0].settler_id] += sats - sum(got.values())
    for settler_id, part in sorted(got.items()):
        turn.arrive(f'settler:{settler_id}', EVR, part)
    return got


def hired(turn, data):
    """The rent is in a block. wharf.py counts it once, and it is shared out whatever happens, so that the pot always adds up."""
    sats = data['sats']
    shared = _share_out(turn, sats)
    if sats != price(turn.rules):
        # Can't happen: the price is fixed when the town opens. The EVR is in the town, so it is at least counted.
        turn.note('helper_rent_odd', shipment=data['shipment'], shared={str(key): value for key, value in shared.items()})
        return None
    adds = turn.rules['helper_rent_days'] * DAY
    helper = rented_helper(turn.settler)
    if helper is None:
        helper = Resident.objects.create(
            land=turn.land, settler=turn.settler, status=Resident.HERE, power=turn.rules['helper_power'] * 100, until=turn.now + adds,
        )
    else:
        helper.until = max(helper.until, turn.now) + adds
        helper.save(update_fields=['until'])
    turn.note('helper_hired', resident=helper.pk, until=helper.until, shipment=data['shipment'], shared={str(key): value for key, value in shared.items()})
    return helper


def before_job(turn, resident, job, ends):
    """residents.give_job() is about to give a quib this job. A rented helper has to be back before its rent ends."""
    if resident.quib_id is not None or resident.until is None:
        return
    if ends is None or ends > resident.until:
        from .rentals import _time
        left = resident.until - turn.now
        raise TownError(f'The town helper is rented for only {_time(left)} more, and has to be back by then. Pay its rent again at the wharf, or send it for less time.')


def tick(turn):
    """Rented helpers whose time is up leave. No trip is longer than the rent, so each is back, and a haul that nobody collected yet
    goes to its player first."""
    from . import work
    due = Resident.objects.filter(land=turn.land, quib__isnull=True, until__lte=turn.now, status=Resident.HERE).order_by('until', 'id')
    for helper in due.select_related('settler'):
        if helper.job in work.OUTSIDE and helper.job_ends is not None and helper.job_ends <= turn.now:
            work._take_in(turn, helper)
        elif helper.job:
            continue  # can't happen. It leaves once it is back
        helper.status = Resident.GONE
        helper.save(update_fields=['status'])
        turn.note('helper_left', settler=helper.settler, resident=helper.pk)


def state(turn):
    """
    start_grown  whether a player starts with a grown quib of their own
    started      whether this player can do things in town. True where nobody is signed in and start_grown is off
    rent         EVR for one rent, as text, or None where the helper is not for rent. days: how long one rent lasts
    helper       {id, left}: the helper that this player rents now, or None. left: seconds until its rent ends
    """
    settler, rules = turn.settler, turn.rules
    helper = rented_helper(settler) if settler else None
    return {
        'start_grown': rules['start_grown'],
        'started': has_started(rules, settler) if settler else not rules['start_grown'],
        'rent': plain(price(rules)) if price(rules) else None,
        'days': rules['helper_rent_days'],
        'helper': None if helper is None else {'id': helper.pk, 'left': max(0, helper.until - turn.now)},
    }


ACTIONS = {}
