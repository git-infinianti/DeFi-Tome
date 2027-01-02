"""Savings for a fixed time at a fixed interest, as a certificate that somebody can keep, give away or sell.

Unlike savings in the Granary, nothing of it is lent out. All the interest is taken from the chest and put beside the coins on the
first day, so it is never promised without being there. Whoever has the certificate when its time is over is paid.
"""
from decimal import Decimal

from django.db.models import Sum

from .clock import DAY
from .models import COIN, Certificate
from .options import PERCENT, Option
from .turn import TownError, plain, read_number, read_sats

CHEST = 'chest'
TERMS = {30: Decimal('4.5'), 90: Decimal('5.2'), 180: Decimal(6), 365: Decimal('7.5')}
# Over the Quibery rate, for a town that follows it (granary.follows_reference). With the rate at 4% they give the TERMS.
MARGINS = {30: Decimal('0.5'), 90: Decimal('1.2'), 180: Decimal(2), 365: Decimal('3.5')}
MOST_CERTIFICATES = 20

OPTIONS = (
    *(Option(f'term_rate_{days}', 'Fixed savings', f'Interest a year for {days} days', PERCENT, percent, 0, 50, missing=Decimal(0), places=2,
             help='0 = not offered. With a policy rate, any positive value enables the term; the actual rate is the policy rate plus the spread below. The chest pays it.' if days == 30 else '') for days, percent in TERMS.items()),
    Option('term_part', 'Fixed savings', 'Most of the chest that can be promised as this interest', PERCENT, 10, 1, 50,
           help='When so much is promised, new certificates have to wait until others are paid out.'),
    *(Option(f'term_margin_{days}', 'Fixed savings', f'Over the town policy rate for {days} days', PERCENT, margin, Decimal(-50), 50,
             places=2, help='With a local policy rate (or a legacy shared rate): the reference plus this, for the lengths offered above. A certificate keeps '
                            'the rate it was bought at.' if days == 30 else '')
      for days, margin in MARGINS.items()),
)


def rate_for(turn, days):
    """The yearly rate of a new certificate for so many days, or 0 where the town doesn't offer that length."""
    from .granary import policy_rate
    own = turn.rules[f'term_rate_{days}']
    reference = policy_rate(turn.land) if own else None
    if reference is None:
        return own
    return max(Decimal(0), reference + turn.rules[f'term_margin_{days}'])


def interest_for(sats, days, rate):
    """Satoshis for the whole time. rate: percent a year, a Decimal with at most 2 places."""
    return sats * int(rate * 100) * days // (365 * 100 * 100)


def _promised(land):
    return Certificate.objects.filter(land=land, status=Certificate.OPEN).aggregate(all=Sum('interest'))['all'] or 0


def _left(turn):
    """How much interest can still be promised."""
    promised, chest = _promised(turn.land), turn.balance(CHEST)
    from .treasury_reserve import discretionary
    room = max(0, (promised + chest) * turn.rules['term_part'] // 100 - promised)
    return min(room, discretionary(turn)) if room and turn.rules.get('reserve_policy') else room


def fix_savings(turn, data):
    days, sats = data.get('days'), read_sats(data.get('amount'))
    rate = rate_for(turn, int(days)) if type(days) in (int, float) and days in TERMS else 0
    if not rate:
        raise TownError('This town has no fixed savings for that time.')
    days = int(days)
    interest = interest_for(sats, days, rate)
    if not interest:
        raise TownError('That is too little to earn anything.')
    left = _left(turn)
    if interest > left:
        most = left * 365 * 100 * 100 // (int(rate * 100) * days)
        raise TownError(
            f'The chest can promise interest for at most {plain(most)} for that time right now.' if most else 'The chest can\'t promise any more interest right now.')
    if turn.settler.certificates.filter(status=Certificate.OPEN).count() >= MOST_CERTIFICATES:
        raise TownError(f'You have {MOST_CERTIFICATES} certificates already. That is the most.')
    made = Certificate.objects.create(
        land=turn.land, holder=turn.settler, sats=sats, interest=interest, days=days, began=turn.now, ends=turn.now + days * DAY)
    turn.move(turn.me, made.owner, COIN, sats)
    turn.move(CHEST, made.owner, COIN, interest)
    turn.note('fix_savings', certificate=made.pk)
    return {'certificate': made.pk, 'saved': plain(sats), 'interest': plain(interest)}


def mine(turn, number):
    """A running certificate of whose turn it is."""
    problem = 'You don\'t have that certificate any more.'
    found = turn.settler.certificates.filter(pk=read_number(number, problem), status=Certificate.OPEN).first()
    if found is None:
        raise TownError(problem)
    return found


def cash_certificate(turn, data):
    """early: agreed to go without the interest."""
    one = mine(turn, data.get('certificate'))
    is_early = turn.now < one.ends
    if is_early and data.get('early') is not True:
        raise TownError('This certificate is not over yet. You can get your coins back early, but then without any interest.')
    turn.move(one.owner, turn.me, COIN, one.sats)
    turn.move(one.owner, CHEST if is_early else turn.me, COIN, one.interest)
    if not is_early:
        turn.earn(turn.settler, one.interest, income=True)
    one.status = Certificate.EARLY if is_early else Certificate.PAID
    one.save(update_fields=['status'])
    turn.note('cash_certificate', certificate=one.pk, early=is_early)
    return {'paid': plain(one.sats + (0 if is_early else one.interest)), 'interest': '0' if is_early else plain(one.interest)}


ACTIONS = {'fix_savings': fix_savings, 'cash_certificate': cash_certificate}


def show(turn, one):
    return {
        'id': one.pk, 'saved': plain(one.sats), 'interest': plain(one.interest), 'days': one.days, 'left': max(0, one.ends - turn.now),
        'is_over': turn.now >= one.ends,
    }


def state(turn):
    left = _left(turn)
    terms = []
    for days in TERMS:
        rate = rate_for(turn, days)
        if rate:
            terms.append({'days': days, 'rate': f'{rate.normalize():f}', 'most': plain(left * 365 * 100 * 100 // (int(rate * 100) * days))})
    return {
        'terms': terms, 'promised': plain(_promised(turn.land)),
        'mine': [] if turn.settler is None else [show(turn, one) for one in turn.settler.certificates.filter(status=Certificate.OPEN)],
    }
