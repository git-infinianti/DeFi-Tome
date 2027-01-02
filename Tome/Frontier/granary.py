"""Savings, from which the lodge lends.

Savers own shares ('~granary') of all coins that lie here or are lent out. Interest makes each share worth more, and a debt that
nobody pays makes it worth less. The town put in the first shares itself and keeps them.

The sums, all in whole numbers:
    debts       A loan has parts, and one part grows with `index`. Both are scaled by SCALE. A debt is rounded up.
    worth       coins here + all debts, rounded down: what all shares together can ever get.
    shares      One share more and one satoshi more than there are count in every price. So a price exists also when all is
                gone, and nobody can make a share so dear that the next saver loses what rounding takes off.
    the cut     The lodge gets its part of the interest as shares that nobody holds. They turn into coins when interest is paid, half
                for the chest and half for whoever holds the region. A loss makes them worth less, like all others.
Interest only depends on what happened and when, never on who looked: the books are written when coins move, and read as if
they had been.
"""
from decimal import Decimal
from fractions import Fraction

from .clock import DAY
from .models import COIN, Granary, Saver
from .options import PERCENT, YES_NO, Option, OptionError
from .turn import TownError, plain, read_sats

SCALE = 10 ** 18
YEAR = 365 * DAY
# Up to here interest rises slowly, and from here on fast, so that savers can nearly always get their coins.
FULL = Fraction(80, 100)
OWNER, SHARE, CHEST, DUES = 'granary', '~granary', 'chest', 'dues:lodge'
# What fits into an Account. Only a loss of nearly everything could bring the shares near it.
MOST_SHARES = 9 * 10 ** 18

OPTIONS = (
    Option('granary_seed', 'Savings', 'Part of the chest that the town saves at the start', PERCENT, 20, 1, 80,
           help='The first loans are paid from it. The town keeps these savings.', fixed=True),
    Option('rate_low', 'Savings', 'Interest a year while nothing is lent out', PERCENT, Decimal(2), 0, 500, places=2),
    Option('rate_middle', 'Savings', 'Interest a year when 80% is lent out', PERCENT, Decimal(12), 0, 500, places=2),
    Option('rate_high', 'Savings', 'Interest a year when everything is lent out', PERCENT, Decimal(60), 0, 500, places=2,
           help='High, so that borrowers pay back and savers can get their coins.'),
    Option('lodge_cut', 'Savings', 'Part of the interest that the town keeps', PERCENT, 10, 0, 50,
           help='Half goes to the chest, half to the guild that holds Lodge Row. Savers get the rest.'),
    # Like banks with a central bank's rate. Towns from before it keep the three rates above (missing = no).
    Option('follows_reference', 'Savings', 'Legacy shared Quibery rate', YES_NO, True, missing=False,
           help='The Quibery rate is set by the site\'s admins, like a central bank\'s rate, and every change is written into the '
                'town\'s record. Interest is then the Quibery rate plus the three margins below, never below 0, and the three rates '
                'above are not used. Fixed savings follow it too.'),
    Option('local_policy', 'Savings', 'Independent town policy rate', YES_NO, False, missing=False),
    Option('margin_low', 'Savings', 'Spread over the policy rate while nothing is lent out', PERCENT, Decimal(-2), Decimal(-50), 500,
           places=2, help='Below 0 to pay less than this town’s policy rate. With the rate at 4%, the defaults give 2%, 12% and 60%.'),
    Option('margin_middle', 'Savings', 'Spread over the policy rate when 80% is lent out', PERCENT, Decimal(8), Decimal(-50), 500,
           places=2),
    Option('margin_high', 'Savings', 'Spread over the policy rate when everything is lent out', PERCENT, Decimal(56), Decimal(-50), 500,
           places=2),
)


# Every new town has its own policy; only historical records follow the shared rate.
FIXED = {'follows_reference': False, 'local_policy': True}


def check_options(chosen):
    if chosen['follows_reference'] and chosen['local_policy']:
        raise OptionError('A town cannot have both its own policy and a shared reference rate.')
    if not chosen['rate_low'] <= chosen['rate_middle'] <= chosen['rate_high']:
        raise OptionError('Interest has to rise with how much is lent out.')
    if not chosen['margin_low'] <= chosen['margin_middle'] <= chosen['margin_high']:
        raise OptionError('The margins over the Quibery rate have to rise with how much is lent out.')


def followed_rate(land):
    """The Quibery rate as this town has it in its record (Decimal), or None when the town keeps its own rates."""
    if not land.rules.get('follows_reference'):
        return None
    text = Granary.objects.filter(land=land).values_list('reference', flat=True).first()
    return Decimal(text) if text else None


def policy_rate(land):
    """The local policy rate, or the recorded legacy shared rate, for new contracts."""
    return land.rules['bond_base_rate'] if land.rules.get('local_policy') else followed_rate(land)


def rates_of(rules, reference):
    """The three yearly rates in percent, low, middle and high."""
    if rules.get('local_policy'):
        reference = rules['bond_base_rate']
    if (rules.get('local_policy') or rules.get('follows_reference')) and reference is not None:
        return [max(Decimal(0), reference + rules[f'margin_{name}']) for name in ('low', 'middle', 'high')]
    return [rules[f'rate_{name}'] for name in ('low', 'middle', 'high')]


def read_reference(data):
    """The Quibery rate as a deed carries it: text with at most 2 places, from 0 to 50."""
    try:
        number = Decimal(str(data.get('percent', '')))
    except ArithmeticError:
        raise TownError('The Quibery rate in this deed is not a number.') from None
    if not number.is_finite() or not 0 <= number <= 50 or number != round(number, 2):
        raise TownError('The Quibery rate in this deed is out of bounds.')
    return number


# ---------- The sums ----------

def up(number, by):
    return -(-number // by)


def owed(parts, index):
    """A debt in satoshis."""
    return up(parts * index, SCALE * SCALE)


def parts_for(sats, index):
    return up(sats * SCALE * SCALE, index)


def lent(parts, index):
    """All debts, as savers may count on them."""
    return parts * index // (SCALE * SCALE)


def rate(idle, out, low, middle, high):
    """Interest a year as a Fraction, by which part of all coins is lent out."""
    used = Fraction(out, idle + out) if out else Fraction(0)
    if used <= FULL:
        percent = low + (middle - low) * used / FULL
    else:
        percent = middle + (high - middle) * (used - FULL) / (1 - FULL)
    return percent / 100


def grown(index, a_year, seconds):
    extra = index * a_year * max(0, seconds) / YEAR
    return index + up(extra.numerator, extra.denominator)


def shares_for(sats, shares, worth):
    """What somebody gets for saving sats."""
    return sats * (shares + 1) // (worth + 1)


def coins_for(some, shares, worth):
    """What some of the shares get."""
    return some * (worth + 1) // (shares + 1)


def shares_to_take(sats, shares, worth):
    """How many shares it takes to get sats."""
    return up(sats * (shares + 1), worth + 1)


def cut_of(interest, percent, shares, worth):
    """New shares that are worth this part of the interest, which is already in worth."""
    sats = interest * percent // 100
    return sats * (shares + 1) // (worth + 1 - sats)


# ---------- The books ----------

class Books:
    """The savings as they are at turn.now. Only save() writes that down."""

    def __init__(self, turn):
        self.turn = turn
        self.row = Granary.objects.filter(land=turn.land).first() or Granary(land=turn.land, at=turn.now)
        self.idle = turn.balance(OWNER)
        rules = turn.rules
        self.rates = [Fraction(one) for one in rates_of(rules, Decimal(self.row.reference) if self.row.reference else None)]
        self.percent = rules['lodge_cut']
        self._grow()

    def _grow(self):
        row, seconds = self.row, self.turn.now - self.row.at
        if seconds <= 0:
            return
        if row.parts:
            before = self.lent
            row.index = grown(row.index, self.rate(), seconds)
            row.cut_shares += cut_of(self.lent - before, self.percent, self.shares, self.worth)
        row.at = self.turn.now

    @property
    def lent(self):
        return lent(self.row.parts, self.row.index)

    @property
    def worth(self):
        return self.idle + self.lent

    @property
    def shares(self):
        return self.row.shares + self.row.cut_shares

    def rate(self, more=0):
        """more: as if so many satoshis more were lent out."""
        return rate(self.idle - more, self.lent + more, *self.rates)

    def owed(self, loan):
        return owed(loan.parts, self.row.index)

    def save(self):
        self.row.save()

    # What lodge.py does. The caller notes it and saves the loan.

    def lend(self, loan, sats):
        if sats > self.idle:
            raise TownError(f'The savings have only {plain(self.idle)} left to lend right now.')
        self.turn.move(OWNER, loan.settler.owner, COIN, sats)
        self.idle -= sats
        self._set(loan, parts_for(sats, self.row.index))
        loan.taken = sats
        self.save()

    def pay_in(self, loan, payer, sats):
        """Interest is paid first. sats: at most what is owed."""
        debt = self.owed(loan)
        assert 0 <= sats <= debt
        self.turn.move(payer, OWNER, COIN, sats)
        self.idle += sats
        interest = min(sats, max(0, debt - loan.taken))
        loan.taken -= sats - interest
        self._set(loan, parts_for(debt - sats, self.row.index))
        self._pay_cut(interest * self.percent // 100)
        self.save()

    def write_off(self, loan):
        """Nothing covers this debt any more. Every share is worth less from now on. Returns the loss."""
        debt = self.owed(loan)
        self._set(loan, 0)
        self.row.lost += debt
        self.save()
        return debt

    def _set(self, loan, parts):
        self.row.parts += parts - loan.parts
        loan.parts = parts

    def _pay_cut(self, most):
        row = self.row
        # When nobody owes anything, no more interest comes that the rest could wait for.
        some = min(row.cut_shares, shares_for(most, self.shares, self.worth)) if row.parts else row.cut_shares
        sats = coins_for(some, self.shares, self.worth)
        self.turn.move(OWNER, DUES, COIN, sats // 2)
        self.turn.move(OWNER, CHEST, COIN, sats - sats // 2)
        row.cut_shares -= some
        self.idle -= sats


# ---------- What players do ----------

def save(turn, data):
    sats = read_sats(data.get('amount'))
    books = Books(turn)
    some = shares_for(sats, books.shares, books.worth)
    if not some:
        raise TownError('That is too little to save.')
    if books.shares + some > MOST_SHARES:
        raise TownError('The savings can\'t take that much.')
    turn.move(turn.me, OWNER, COIN, sats)
    turn.arrive(turn.me, SHARE, some)
    books.row.shares += some
    books.save()
    saver, _is_new = Saver.objects.get_or_create(settler=turn.settler)
    saver.put_in += sats
    saver.save()
    turn.note('save')
    return {'saved': plain(sats)}


def take_savings(turn, data):
    books, mine = Books(turn), turn.balance(turn.me, SHARE)
    if not mine:
        raise TownError('You have no savings here.')
    has = coins_for(mine, books.shares, books.worth)
    if data.get('all') is True or data.get('amount') == 'all':
        sats, some = has, mine
    else:
        sats = read_sats(data.get('amount'))
        some = shares_to_take(sats, books.shares, books.worth)
        if some > mine:
            raise TownError(f'Your savings are worth {plain(has)}.')
    if sats > books.idle:
        raise TownError(f'Only {plain(books.idle)} can be taken out right now. The rest is lent out and comes back as loans are paid.')
    turn.move(OWNER, turn.me, COIN, sats)
    turn.depart(turn.me, SHARE, some)
    books.row.shares -= some
    books.save()
    saver, _is_new = Saver.objects.get_or_create(settler=turn.settler)
    saver.put_in = saver.put_in * (mine - some) // mine
    saver.save()
    turn.note('take_savings')
    return {'taken': plain(sats)}


def hand_on(turn, source, target, some):
    """Savings go from one player to another. What was put in goes along, so nobody seems to have earned what they were given."""
    has = turn.balance(source.owner, SHARE)
    old, _is_new = Saver.objects.get_or_create(settler=source)
    new, _is_new = Saver.objects.get_or_create(settler=target)
    part = old.put_in * some // has
    turn.move(source.owner, target.owner, SHARE, some)
    for one, more in ((old, -part), (new, part)):
        one.put_in += more
        one.save()


ACTIONS = {'save': save, 'take_savings': take_savings}


def follow(turn, data):
    """A new Quibery rate (Quibery/bank.py), as a deed in the town's record. Interest up to now grows at the old one."""
    percent = read_reference(data)
    if not turn.rules.get('follows_reference'):
        raise TownError('This town keeps its own interest rates.')
    books = Books(turn)
    books.row.reference = f'{percent:f}'
    books.save()
    turn.note('quibery_rate', percent=f'{percent:f}', digest=str(data.get('digest', ''))[:64])


RATE_OPTIONS = ('rate_low', 'rate_middle', 'rate_high', 'margin_low', 'margin_middle', 'margin_high', 'lodge_cut')


def changes_interest(was, will):
    return (any(was[key] != will[key] for key in RATE_OPTIONS)
            or was['follows_reference'] != will['follows_reference']
            or was['local_policy'] != will['local_policy']
            or (was['local_policy'] and was['bond_base_rate'] != will['bond_base_rate']))


def settle_interest(turn):
    """Let the debts grow to now at the rates in force, before they change."""
    if Granary.objects.filter(land=turn.land).exists():
        Books(turn).save()


def begin(turn):
    start = getattr(turn, 'begin_data', {}).get('quibery_rate')
    if start is not None and turn.rules.get('follows_reference'):
        Granary.objects.update_or_create(land=turn.land, defaults={'reference': f'{read_reference({"percent": start}):f}', 'at': turn.now})
    books, sats = Books(turn), turn.balance(CHEST) * turn.rules['granary_seed'] // 100
    turn.move(CHEST, OWNER, COIN, sats)
    turn.arrive(CHEST, SHARE, sats)
    books.row.shares = sats
    books.save()
    turn.note('granary_opened')


def percent_text(part):
    """0.0212 -> '2.12'"""
    return f'{float(part * 100):.2f}'.rstrip('0').rstrip('.')


def state(turn):
    books = Books(turn)
    a_year = books.rate()
    used = Fraction(books.lent, books.worth) if books.lent else Fraction(0)
    for_savers = a_year * used * (100 - books.percent) / 100
    return {
        'saved': plain(books.worth), 'idle': plain(books.idle), 'lent': plain(books.lent), 'lent_percent': percent_text(used),
        'rate': percent_text(a_year), 'saver_rate': percent_text(for_savers), 'cut_percent': books.percent,
        'rates': [percent_text(one / 100) for one in books.rates], 'full_percent': percent_text(FULL),
        'quibery_rate': books.row.reference if turn.rules.get('follows_reference') else '',
        **({'policy_rate': f"{turn.rules['bond_base_rate']:f}"} if turn.rules.get('local_policy') else {}),
        'by_town': plain(coins_for(turn.balance(CHEST, SHARE), books.shares, books.worth)),
        'lost': plain(books.row.lost),
        'mine': None if turn.settler is None else _mine(turn, books, for_savers),
    }


def _mine(turn, books, for_savers):
    has = coins_for(turn.balance(turn.me, SHARE), books.shares, books.worth)
    saver = Saver.objects.filter(settler=turn.settler).first()
    put_in = saver.put_in if saver else 0
    return {
        'worth': plain(has), 'put_in': plain(put_in), 'earned': plain(max(0, has - put_in)), 'lost': plain(max(0, put_in - has)),
        'can_take': plain(min(has, books.idle)), 'per_day': plain(int(has * for_savers / 365)),
    }
