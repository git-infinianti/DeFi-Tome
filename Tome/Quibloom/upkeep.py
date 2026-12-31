"""What it costs to keep a quib: a price for each day, week, month or year that it lives in the game.

Players pay it themselves in EVR and the coin of the game together, from their wallet (see quibs.py). Where the coin of the game is what
upkeep is paid in, they can also use what they earned and did not collect yet: in a game with EVR, and in
games from before upkeep was in EVR. Nothing is ever taken by itself. This is only the bookkeeping, without the network:
Quib.upkeep_log has a line for all that decides until when a quib is paid, and paid_until is
their sum, so that a proof can show it.

    [time, 'hatched', seconds]                             the days that come with a new quib
    [time, 'arrived', 0]                                   it came from another game, where nothing is paid here yet
    [time, 'paid', seconds, period, count, amount, txid]   txid is '' for a payment from earned coins. What was paid in
                                                           the coin on top of EVR comes last, if anything was
    [time, 'still', seconds, why]                          time stood still: 'pause', 'outage' or 'out'
    [time, 'held', seconds]                                more time, because the fund owes the player or nobody could pay

The same clock as for the pet counts. Call these with a locked keeper, inside a transaction.
"""
import math
from datetime import datetime, timezone as datetime_timezone

from django.db import transaction

from . import game, options, proof, uptime
from .care import DAY, EGG, Pet
from .models import ProofEntry, Quib, Upkeep
from .network import evr_name

# How many days each period has.
PERIODS = {'day': 1, 'week': 7, 'month': 30, 'year': 365}
MOST_AT_ONCE = 12
MOST_AHEAD = 2 * 365 * DAY


# Prices

def applies(values):
    """Whether a game with these options asks for upkeep."""
    return any(price(values, period) > 0 for period in PERIODS)


def price(values, period):
    return values[f'upkeep_{period}']


def coin_price(values, period):
    """What it costs in the coin of the game on top of the EVR."""
    return values[f'upkeep_coin_{period}'] if is_in_evr(values) else 0


def is_in_evr(values):
    return values[options.UPKEEP_IN] == 'EVR'


def coin_of(garden):
    """The coin that upkeep is paid in."""
    return 'EVR' if is_in_evr(garden.rules) else garden.coin


def goes_to_fund(garden):
    """Otherwise it goes to an address of its own, for the interest of the quibs."""
    return garden.upkeep_vault_id is None


def coin_name(garden):
    return evr_name(garden.network_mode) if coin_of(garden) == 'EVR' else garden.coin_name


def can_use_earned(garden):
    """Whether what a player earned is of the coin that upkeep is paid in."""
    return coin_of(garden) == garden.coin


def offered(values):
    """The periods that can be paid for: [{"period", "days", "price", "coin_price", "per_day"}], shortest first."""
    return [
        {'period': period, 'days': days, 'price': price(values, period), 'coin_price': coin_price(values, period),
         'per_day': price(values, period) / days}
        for period, days in PERIODS.items() if price(values, period) > 0
    ]


# The time that is paid

def paid_until(log):
    """Seconds since 1970, or None when nothing has to be paid."""
    return log[0][0] + sum(line[2] for line in log) if log else None


def start(quib, now):
    """The quib hatched. The first days are part of its price."""
    values = quib.garden.rules
    _keep_log(quib, [[now, 'hatched', values['upkeep_first_days'] * DAY]] if applies(values) else [])


def forget(quib):
    """An egg has nothing to pay."""
    _keep_log(quib, [])


def move(quib, garden, stopped_at, now):
    """Let a quib play in another game. What is paid in the old one waits there. The caller saves the quib.

    now: empty for an egg, which has nothing to pay. Returns the time since which its upkeep here stands still.
    """
    kept = dict(quib.upkeep_kept)
    if quib.upkeep_log:
        kept[str(quib.garden_id)] = {'log': quib.upkeep_log, 'since': stopped_at}
    back = kept.pop(str(garden.pk), None)
    quib.origin, quib.garden, quib.upkeep_kept = quib.home, garden, kept
    quib.upkeep_log = back['log'] if back else [[now, 'arrived', 0]] if now is not None and applies(garden.rules) else []
    quib.paid_until = paid_until(quib.upkeep_log)
    return back['since'] if back else now or stopped_at


def on_arrival(quib, garden):
    """What has to be paid to bring a quib that is out into a game: an offer as in offered(), or None.

    Only in EVR, because nobody has the coin of a game before playing it. Nothing where it played before, because what was paid there waited, and nothing for an egg.
    """
    is_new = quib.garden_id != garden.pk and str(garden.pk) not in quib.upkeep_kept
    return offered(garden.rules)[0] if is_new and quib.pet['stage'] != EGG and applies(garden.rules) else None


def add_time(quib, line):
    _keep_log(quib, [*quib.upkeep_log, line])


def remove_time(quib, line):
    """Take a line out again, for a payment that never happened. Returns whether it was there."""
    log = list(quib.upkeep_log)
    if line not in log:
        return False
    log.remove(line)
    _keep_log(quib, log)
    return True


def stood_still(quib, now, since, why):
    """Time stood still for the quib from `since` to now, so what is paid lasts that much longer."""
    if quib.upkeep_log and now > since:
        add_time(quib, [now, 'still', now - since, why])


def hold(quib, now):
    """Give one more day from now, because the fund cannot pay what the player earned, or nobody can pay upkeep."""
    more = now + DAY - leaves_at(quib)
    if more > 0:
        add_time(quib, [now, 'held', more])


def _keep_log(quib, log):
    quib.upkeep_log, quib.paid_until = log, paid_until(log)
    quib.save(update_fields=['upkeep_log', 'paid_until'])


# Where a quib stands

def is_overdue(quib, now):
    return quib.paid_until is not None and now >= quib.paid_until


def leaves_at(quib):
    """When a quib leaves if nothing more is paid."""
    return quib.paid_until + quib.garden.rules['upkeep_grace_days'] * DAY


def status(quib, pet, now):
    """How far a quib is paid. pet: its dict, as of the last visit.

    The times are to be read next to `now`: while time stands still for the pet, they move along with it.
    """
    if quib.paid_until is None:
        return {'applies': False, 'paid_until': None, 'overdue': False, 'leaves_at': None, 'days_owed': 0}
    seen = pet['last_time']
    still = max(now - seen, 0)
    overdue = is_overdue(quib, seen)
    return {
        'applies': True, 'paid_until': quib.paid_until + still, 'overdue': overdue,
        'leaves_at': leaves_at(quib) + still,
        # So many more days, and it is paid beyond now.
        'days_owed': math.floor((seen - quib.paid_until) / DAY) + 1 if overdue else 0,
    }


# Paying

def quote(keeper, quib, period, count):
    """(amount, amount in the coin on top of it, seconds) of a payment. Raises GameError when it cannot be made."""
    values = keeper.garden.rules
    if keeper.garden.status != keeper.garden.STATUS_OPEN:
        raise game.GameError('This game is paused. Time stands still for your quib, so nothing has to be paid now.')
    if quib is None or quib.status != Quib.STATUS_PLAYING or quib.paid_until is None:
        raise game.GameError('You have no quib here that needs upkeep.')
    if not isinstance(period, str) or period not in PERIODS or price(values, period) <= 0:
        raise game.GameError('Choose for how long you want to pay.')
    if type(count) is not int or not 1 <= count <= MOST_AT_ONCE:
        raise game.GameError(f'Choose a number from 1 to {MOST_AT_ONCE}.')
    seconds = PERIODS[period] * DAY * count
    if quib.paid_until + seconds > keeper.pet['last_time'] + MOST_AHEAD:
        raise game.GameError('You can pay at most 2 years ahead. Choose a shorter time.')
    return price(values, period) * count, coin_price(values, period) * count, seconds


def pay_from_earned(garden, user, period, count):
    """Pay with coins that were earned and not collected yet. Nothing is sent. Returns the Upkeep."""
    if not can_use_earned(garden):
        raise game.GameError(f'Upkeep is paid in {evr_name(garden.network_mode)}, from your wallet.')
    uptime.ensure()
    with transaction.atomic():
        keeper = game.locked_keeper(garden, user)
        now = game.bring_up_to_date(keeper)
        quib = game.current_quib(keeper)
        amount, _on_top, seconds = quote(keeper, quib, period, count)
        proof.seal_care(keeper)
        cost = proof.sats(amount)
        if keeper.earned_sats < cost:
            raise game.GameError(
                f'This costs {proof.plain(amount)} {garden.coin_name}, and you have earned '
                f'{proof.plain(game.earned(keeper))} so far.'
            )
        entry = ProofEntry.objects.create(keeper=keeper, kind=ProofEntry.KIND_UPKEEP, amount_sats=cost, data={
            'quib': quib.asset, 'period': period, 'count': count, 'seconds': seconds, 'time': now,
        })
        keeper.earned_sats -= cost
        keeper.save(update_fields=['earned_sats', 'updated_at'])
        add_time(quib, [now, 'paid', seconds, period, count, proof.plain(amount), ''])
        return Upkeep.objects.create(
            quib=quib, keeper=keeper, period=period, count=count, amount=amount, entry=entry, settled_at=_moment(now),
        )


# Not paying

def leave_unpaid(keeper, quib, now=None):
    """Let a quib leave for good whose upkeep is unpaid for too long. Returns whether it did.

    The caller has looked at the fund first, see hold(). Everything else is checked here once more.
    """
    now = game.bring_up_to_date(keeper, now)
    quib.refresh_from_db()
    waiting = quib.upkeep_payments.filter(settled_at=None).exclude(action__status='failed')
    if (
        keeper.garden.status != keeper.garden.STATUS_OPEN or quib.status != Quib.STATUS_PLAYING
        or quib.keeper_id != keeper.pk or quib.paid_until is None or now < leaves_at(quib) or waiting.exists()
    ):
        return False
    entry = proof.seal_care(keeper)
    pet = Pet.from_dict(keeper.pet, **proof.pet_rules(keeper.garden.rules))
    pet.leave()
    keeper.pet = pet.to_dict()
    keeper.care_from = {}
    keeper.round_seed = ''
    keeper.save()
    quib.status = Quib.STATUS_LEFT
    quib.left_reason = Quib.LEFT_UNPAID
    quib.left_at = _moment(now)
    quib.left_entry = entry
    quib.save(update_fields=['status', 'left_reason', 'left_at', 'left_entry'])
    return True


def _moment(time):
    return datetime.fromtimestamp(time, datetime_timezone.utc)
