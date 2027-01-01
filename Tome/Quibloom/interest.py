"""Interest: a quib works like a savings deposit for whoever looks after it.

It earns on what was paid into it here: its making and its upkeep, each coin at the yearly rate that the admin set
for it. The rate goes up with the days of good care that the quib has had. Only good care counts, by the same rule
as for rewards (Pet.care_points): nothing while its needs are low, its upkeep is overdue or nobody looked after it.

    EVR                 paid from the interest fund, the address that upkeep in EVR goes to (Garden.upkeep_vault)
    the game's coin     paid from the reward fund, where upkeep in that coin goes, once rewards are covered

Nothing is promised that is not there. look() reads from the network how much is free, and accrue() takes interest
out of that until the next look. When nothing is free no interest is earned, and it is not made up for later.
A player keeps what was earned, whatever happens to the quib, until coin.collect_interest() pays it out.
"""
from django.db import transaction
from django.db.models import F, Sum

from Chain.chain import EVR, ISSUE_COSTS, balance, to_sats
from Chain.models import ChainAction

from . import fund, rewards
from .care import DAY
from .models import DividendShare, Garden, InterestPayout, Keeper, Quib, Upkeep
from .network import on_its_network

KINDS = ('evr', 'coin')
# Days of good care from which each rate counts.
STEPS = (0, 90, 180, 365)
YEAR = 365 * DAY


def applies(garden):
    """Not in a game from before upkeep had an address of its own."""
    return garden.upkeep_vault_id is not None


def rates(values, kind):
    """[(days of good care, yearly percent from then on)]"""
    return [(days, values[f'interest_{kind}_{days}']) for days in STEPS]


def values_for(garden):
    """The options of a game, with its interest as it is now: the Quibery rate plus the margins when the game follows it.

    A kind of interest that the game doesn't pay (all its own rates 0, like the coin's in a game of EVR) stays 0.
    """
    from Quibery import bank
    values = garden.rules
    reference = bank.for_quibloom(garden)
    if reference is None:
        return values
    values = dict(values)
    for kind in KINDS:
        if any(values[f'interest_{kind}_{days}'] for days in STEPS):
            for days in STEPS:
                values[f'interest_{kind}_{days}'] = bank.plus(reference, values[f'interest_margin_{days}'])
    return values


def rate_now(values, kind, cared_for):
    return [rate for days, rate in rates(values, kind) if cared_for >= days * DAY][-1]


def deposits(quib, garden):
    """What was paid into a quib in this game, in satoshis: {'evr', 'coin'}. What was paid in another one stays there."""
    paid = Upkeep.objects.filter(quib=quib, keeper__garden=garden).exclude(settled_at=None).aggregate(
        evr=Sum('amount'), coin=Sum('coin_amount'))
    return {'evr': ISSUE_COSTS['unique'][1] + to_sats(paid['evr'] or 0), 'coin': to_sats(paid['coin'] or 0)}


def worth(values, kind, deposit, cared_for, seconds):
    """What so many more seconds of good care bring, in satoshis and parts of one."""
    steps, total = rates(values, kind), 0.0
    for (days, rate), following in zip(steps, [*(days for days, _rate in steps[1:]), None]):
        end = cared_for + seconds if following is None else min(cared_for + seconds, following * DAY)
        total += float(rate) * max(end - max(cared_for, days * DAY), 0.0)
    return deposit * total / 100 / YEAR


def accrue(keeper, quib, points):
    """Count the good care of a locked keeper's quib up to now. points: all of it since care_from. The caller saves the keeper."""
    fresh = points - keeper.interest_points
    keeper.interest_points = points
    if fresh <= 0 or quib is None or not applies(keeper.garden):
        return
    values, paid = values_for(keeper.garden), deposits(quib, keeper.garden)
    cared_for = Quib.objects.values_list('cared_for', flat=True).get(pk=quib.pk)
    for kind in KINDS:
        name, rest = f'interest_{kind}', f'interest_{kind}_rest'
        value = worth(values, kind, paid[kind], cared_for, fresh) + getattr(keeper, rest)
        setattr(keeper, rest, value % 1)
        setattr(keeper, name, getattr(keeper, name) + _take(keeper.garden, name, int(value)))
    Quib.objects.filter(pk=quib.pk).update(cared_for=F('cared_for') + fresh)


def _take(garden, name, sats):
    """Reserve interest in a fund. Returns how much of it there was."""
    if not sats:
        return 0
    field = f'{name}_left'
    sats = min(sats, Garden.objects.values_list(field, flat=True).get(pk=garden.pk))
    return sats if sats and Garden.objects.filter(pk=garden.pk, **{f'{field}__gte': sats}).update(**{field: F(field) - sats}) else 0


def look_at_funds(garden):
    """Work out the pace of rewards, and then what is left for interest."""
    fund.look(garden)
    look(garden)


@on_its_network
def look(garden):
    """Work out how much interest can be promised from what is in the funds now. Look at the fund's pace first."""
    if not applies(garden):
        return
    # What is owed is read first: if something is paid in between, this promises too little and never too much.
    before = _owed(garden)
    held = {'evr': to_sats(balance(garden.upkeep_vault.address, EVR)), 'coin': to_sats(balance(garden.pot.address, garden.coin))}
    with transaction.atomic():
        # Writing first takes the lock.
        Garden.objects.filter(pk=garden.pk).update(interest_evr_left=0, interest_coin_left=0)
        now = _owed(garden)
        left = {kind: max(held[kind] - max(before[kind], now[kind]), 0) for kind in KINDS}
        garden.refresh_from_db(fields=['pays_dividends', 'pace', 'fund_seen_at'])
        if garden.pays_dividends:
            # Everything there still belongs to the holders of the coin.
            left['evr'] = 0
        # Rewards come first: only what they can't use up before the pace runs out is free.
        days = garden.rules['fund_days']
        rewards_need = fund.most_in_a_day(garden) * days * garden.pace // rewards.FULL
        left['coin'] = max(left['coin'] - rewards_need, 0)
        Garden.objects.filter(pk=garden.pk).update(interest_evr_left=left['evr'], interest_coin_left=left['coin'])
    garden.interest_evr_left, garden.interest_coin_left = left['evr'], left['coin']


def _owed(garden):
    """Satoshis in the two funds that belong to somebody already."""
    keepers = Keeper.objects.filter(garden=garden).aggregate(evr=Sum('interest_evr'))
    # Nobody knows yet whether these were sent.
    sending = {'action__status': ChainAction.STATUS_SENDING}
    paying = InterestPayout.objects.filter(keeper__garden=garden, **sending).aggregate(evr=Sum('evr'), coin=Sum('coin'))
    shares = DividendShare.objects.filter(dividend__garden=garden)
    dividends = sum(some.aggregate(sum=Sum('amount_sats'))['sum'] or 0 for some in (shares.filter(action=None), shares.filter(**sending)))
    return {
        'evr': (keepers['evr'] or 0) + to_sats(paying['evr'] or 0) + dividends,
        'coin': fund.owed(garden) + to_sats(paying['coin'] or 0),
    }
