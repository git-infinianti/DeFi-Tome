"""Loans against quibs and goods, and what happens when they are not paid.

A loan is good while the debt is at most limit_percent of what its security counts for. Above that it is in trouble:
    goods   Anyone may pay a part of the debt and gets goods for it, worth a little more than they paid (pay_off).
    a quib  It is for sale at once and gets no new jobs. Anybody can buy it without asking its owner, and its price falls until
            somebody does (buy_quib). Before that, is_close tells the owner that it could happen soon.
A loan is also in trouble when it is older than loan_days, until all of it is paid: a debt is there to be paid back. Two prices count
for goods (watch.py): a careful one for new loans, and a patient one for loans that are open. Goods can only be security up to a part of
what lies in their stall, because more could not be sold for that price.

Paying enough back at any moment before somebody bought it undoes all of that. When a loan has no security left, what is still
owed is a loss for the savings.

A debt is paid back as soon as possible: what a player earns in town goes to their loans first (pay_debts). What counts as earned
is said where it is earned, with turn.earn().

Whether a loan is in trouble follows from interest and prices alone, so it is worked out whenever somebody looks. Only what happens
to a quib is written down, in Loan.status. That is done in tick(). While a good has no price, nothing happens to the loans that it is
part of.
"""
from fractions import Fraction

from django.db.models import Sum

from . import build, burning, daycare, market, night, rentals, residents, runes, watch, work
from .clock import DAY, HOUR
from .granary import CHEST, Books, percent_text, up
from .models import COIN, GOODS, Account, Loan, Resident
from .options import COIN as COIN_OPTION
from .options import PERCENT, WHOLE, YES_NO, Option, OptionError
from .turn import SATS, TownError, plain, read_sats

# What somebody gets who pays off a part of a loan, in percent of what they paid.
GOODS_PERCENT = 105
# Of the price of a quib, for the chest.
SALE_PERCENT = 5
# A quib that is worth less than its loan falls to this part of its worth.
LEAST_PERCENT = 10
# From here on a player is told that a loan is close to trouble: in percent of the limit, or days until interest gets it there.
CLOSE, CLOSE_DAYS = 90, 7
MOST_LOANS = 12
MOST_SHOWN = 40
LEVELS = ('common', 'uncommon', 'rare', 'epic', 'ultra')

OPTIONS = (
    *(Option(f'quib_worth_{level}', 'Loans', f'What {name} quib counts for as security', COIN_OPTION, worth, 0, 1_000_000_000,
             help='Set this below what such a quib really sells for, and so that half of it is worth less than 5 EVR, which a new quib costs. '
                  'Otherwise people borrow and never pay back.' if level == 'common' else '')
      for level, name, worth in zip(LEVELS, ('a common', 'an uncommon', 'a rare', 'an epic', 'an ultra rare'), (50, 100, 250, 750, 2500))),
    Option('borrow_percent', 'Loans', 'How much of the security can be borrowed', PERCENT, 50, 1, 90),
    Option('limit_percent', 'Loans', 'A loan is in trouble when more than this part of the security is owed', PERCENT, 75, 2, 95),
    Option('repay_first', 'Loans', 'How much of what a borrower earns goes to their loans first', PERCENT, 100, 0, 100,
           help='Wages, rewards, bonuses, treasure, and what they get for goods and quibs that they sell.'),
    Option('loan_days', 'Loans', 'Days until a loan has to be paid back', WHOLE, 30, 0, 3650,
           help='After that it is in trouble until it is paid. 0 for never.'),
    Option('pledge_percent', 'Loans', 'How much of a good can be security in all, compared with what lies in its stall', PERCENT, 10, 1, 100,
           help='What is behind loans has to be sold when they are not paid, and a small market can\'t take a lot.'),
    Option('pledge_later', 'Loans', 'That limit also counts for goods that are added to a loan later', YES_NO, True, missing=False,
           help='Otherwise one player could use up the limit alone, and nobody else could borrow on that good.'),
    Option('sale_hours', 'Loans', 'Hours in which the price of a quib falls to what is owed', WHOLE, 24, 1, 720),
    Option('least_loan', 'Loans', 'Smallest loan', COIN_OPTION, 1, 0, 1_000_000),
    Option('small_loan', 'Loans', 'Others can pay off all of a loan up to this size at once', COIN_OPTION, 20, 0, 1_000_000,
           help='Of a larger loan they can pay off half at a time.'),
)


def check_options(chosen):
    if chosen['borrow_percent'] >= chosen['limit_percent']:
        raise OptionError('What can be borrowed has to be less than where a loan gets into trouble.')


# ---------- The sums ----------

def most_to_borrow(security, percent):
    return security * percent // 100


def is_over(debt, security, percent):
    return debt * 100 > security * percent


def falls_below(debt, others, sats, percent):
    """The price of a good, in satoshis for one, under which a loan gets into trouble while the other security stays as it is.
    None when that good alone can't bring it into trouble."""
    least = Fraction(debt * 100, percent) - others
    return up(least.numerator * SATS, least.denominator * sats) if least > 0 and sats else None


def days_left(debt, security, percent, a_year):
    """Whole days until interest alone brings a loan into trouble. None when it never does."""
    if not a_year or not debt:
        return None
    return max(0, int((Fraction(security * percent, debt * 100) - 1) / a_year * 365))


def spare_goods(sats, spare, price):
    """How much of a good can be taken back when so much of the security is not needed."""
    return min(sats, int(max(0, spare) / price)) if price else sats


def sale_price(worth, debt, passed, lasts):
    """Falls evenly from what a quib is worth to what is owed. If more is owed than it is worth, it falls until somebody wants it."""
    low = debt if debt < worth else up(worth * LEAST_PERCENT, 100)
    return max(1, worth - (worth - low) * min(max(passed, 0), lasts) // lasts)


def goods_for(sats, goods, value):
    """The part of the goods that somebody gets who pays sats, and all of them from the point where nothing would be left."""
    if sats * GOODS_PERCENT >= value * 100:
        return dict(goods)
    return {good: some * sats * GOODS_PERCENT // (value * 100) for good, some in goods.items()}


def most_to_pay(debt, value, small):
    """How much of a debt somebody else can pay at once."""
    whole = debt if debt <= small else up(debt, 2)
    return min(whole, up(value * 100, GOODS_PERCENT))


# ---------- Reading ----------

def _sats(turn, key):
    return int(turn.rules[key] * SATS)


def _whole(value):
    """An id out of JSON, or None."""
    is_whole = type(value) is int or type(value) is float and value.is_integer()
    return int(value) if is_whole and 0 < value < 2 ** 63 else None


def _loan(turn, data, **which):
    number = _whole(data.get('loan'))
    found = number and Loan.objects.filter(
        land=turn.land, pk=number, status__in=Loan.RUNNING, **which,
    ).select_related('settler', 'resident__quib', 'resident__settler').first()
    if not found:
        raise TownError('That loan is not open any more.')
    return found


def _read_goods(data):
    typed = data.get('goods') or {}
    if not isinstance(typed, dict) or any(good not in GOODS for good in typed):
        raise TownError('Only goods of this town can be security.')
    return {good: read_sats(amount) for good, amount in typed.items() if amount not in (None, '')}


def _read_quib(turn, data):
    """A quib that can become security, or None when none was named."""
    if data.get('resident') is None:
        return None
    found = residents.mine(turn, {'resident': _whole(data['resident'])})
    if found.is_helper:
        raise TownError('The town helper belongs to the town. It can\'t be security.')
    if found.young:
        raise TownError('A quibling can\'t be security. It can once it is grown.')
    if found.hold == Resident.RENTED:
        raise TownError('This quib is rented. Only its owner can use it as security.')
    if found.hold:
        raise TownError('This quib is already security for a loan.')
    return found


def _worth(turn, resident):
    return _sats(turn, f'quib_worth_{LEVELS[resident.quib.rarity]}') if resident else 0


def _prices(turn):
    """For loans that are open."""
    return {good: watch.held_price(turn.land, good) for good in GOODS}


def _new_prices(turn):
    """For borrowing, and for taking security back."""
    return {good: watch.safe_price(turn.land, good) for good in GOODS}


def _check_market(turn, goods, held=()):
    """Refuse more security than the market could take. goods: what would be added. held: goods that are already security here."""
    for good in {*held, *(good for good, sats in goods.items() if sats)}:
        most = market.in_stall(turn.land, good) * turn.rules['pledge_percent'] // 100
        pledged = Account.objects.filter(land=turn.land, unit=good, owner__startswith='pledge:').aggregate(sum=Sum('sats'))['sum'] or 0
        left = most - pledged
        if goods.get(good, 0) > left:
            name = turn.land.wares[good].name
            raise TownError(f'The lodge can take only {plain(max(0, left))} more {name} as security right now, because the market is too small for more.')


def _is_late(turn, loan):
    days = turn.rules['loan_days']
    return bool(days) and turn.now >= loan.began + days * DAY


def _value(goods, prices):
    """What goods count for in satoshis. None when one of them has no price."""
    if any(prices[good] is None for good, sats in goods.items() if sats):
        return None
    return sum(int(prices[good] * sats) for good, sats in goods.items() if sats)


def _security(loan, goods, prices):
    value = _value(goods, prices)
    return None if value is None else loan.worth + value


def _pledged(turn, loans):
    """Loan id -> good -> satoshis."""
    found = {loan.pk: {} for loan in loans}
    owners = {loan.owner: loan.pk for loan in loans}
    if owners:
        rows = Account.objects.filter(land=turn.land, owner__startswith='pledge:', sats__gt=0).values_list('owner', 'unit', 'sats')
        for owner, unit, sats in rows:
            if owner in owners:
                found[owners[owner]][unit] = sats
    return found


def _in_trouble(turn, books, loan, goods, prices):
    """None when nobody can tell, because a good has no price."""
    if _is_late(turn, loan):
        return True
    security = _security(loan, goods, prices)
    return None if security is None else is_over(books.owed(loan), security, turn.rules['limit_percent'])


# ---------- What happens to a loan ----------

def _give(turn, loan, goods, resident):
    for good, sats in goods.items():
        turn.move(turn.me, loan.owner, good, sats)
    if resident:
        loan.resident, loan.worth = resident, _worth(turn, resident)
        _hold(resident, Resident.PLEDGED)


def _hold(resident, hold):
    resident.hold = hold
    resident.save(update_fields=['hold'])


def _release(loan):
    _hold(loan.resident, Resident.FREE)
    loan.resident, loan.worth = None, 0


def _finish(turn, books, loan, **data):
    """After every payment: close a loan that is paid, or that has nothing left behind it. Returns the loss."""
    goods, loss = _pledged(turn, [loan])[loan.pk], 0
    if not loan.parts:
        for good, sats in goods.items():
            turn.move(loan.owner, loan.settler.owner, good, sats)
        loan.status = Loan.PAID
        if loan.resident:
            _hold(loan.resident, Resident.FREE)
    elif not loan.resident and not goods:
        loss = books.write_off(loan)
        loan.status = Loan.LOST
    if loan.status not in Loan.RUNNING:
        loan.turns_at, loan.ended = None, turn.now
    loan.save()
    return loss


def _end_work(turn, resident):
    """End what a quib that goes on sale does, as far as that takes nothing from anybody else. Its owner gets what is done.

    An expedition under way, a scout and an artisan at a rune stay at it, because other people count on them. Whoever buys the quib gets it when it is back,
    and what it brings belongs to the one who sent it.
    """
    work.end_early(turn, resident)
    watch.end_guard(turn, resident)
    night.end_early(turn, resident)
    runes.end_early(turn, resident)
    daycare.end_early(turn, resident)
    if resident.job == Resident.VOYAGE and resident.job_ends is None:
        residents.end_job(resident, turn.now)  # the ship is still in the harbour
    resident.refresh_from_db(fields=['job', 'job_ends', 'job_data'])


def _judge(turn, books, loan, goods, prices):
    """Put a quib on sale, or take it off again, by how the loan stands now. Safe at any time and as often as you like."""
    trouble = _in_trouble(turn, books, loan, goods, prices)
    if not loan.resident_id or loan.status not in Loan.RUNNING or trouble is None:
        return
    if trouble and loan.status == Loan.OPEN:
        _hold(loan.resident, Resident.FOR_SALE)
        loan.status, loan.turns_at = Loan.SALE, turn.now
        loan.save()
        turn.note('quib_for_sale', settler=loan.settler, loan=loan.pk, resident=loan.resident_id)
        _end_work(turn, loan.resident)
    elif not trouble and loan.status == Loan.SALE:
        _hold(loan.resident, Resident.PLEDGED)
        loan.status, loan.turns_at = Loan.OPEN, None
        loan.save()
        turn.note('loan_good_again', settler=loan.settler, loan=loan.pk, resident=loan.resident_id)


def _judge_now(turn, books, loan):
    _judge(turn, books, loan, _pledged(turn, [loan])[loan.pk], _prices(turn))


def pay_debts(turn):
    """What players earned in this turn goes to what they owe first: to loans in trouble, and then to the oldest. turn.py calls this."""
    earned, turn.earned = turn.earned, {}
    owing = Loan.objects.filter(land=turn.land, status__in=Loan.RUNNING, settler_id__in=earned).select_related('settler', 'resident')
    loans = list(owing.order_by('began', 'pk')) if turn.rules['repay_first'] else []
    if not loans:
        return
    books, prices, pledged = Books(turn), _prices(turn), _pledged(turn, loans)
    loans.sort(key=lambda loan: not _in_trouble(turn, books, loan, pledged[loan.pk], prices))
    left = {settler: sats * turn.rules['repay_first'] // 100 for settler, sats in earned.items()}
    for loan in loans:
        me = loan.settler
        sats = min(left[me.pk], books.owed(loan), turn.balance(me.owner))
        if not sats:
            continue
        left[me.pk] -= sats
        turn.repaid[me.pk] = turn.repaid.get(me.pk, 0) + sats
        books.pay_in(loan, me.owner, sats)
        _finish(turn, books, loan)
        turn.note('repay', settler=me, loan=loan.pk, by_itself=True)
        _judge_now(turn, books, loan)


def tick(turn):
    """Only loans with a quib have something that time changes. A few hundred of them take three queries."""
    pay_debts(turn)
    loans = list(Loan.objects.filter(land=turn.land, status__in=Loan.RUNNING, resident__isnull=False))
    if not loans:
        return
    books, prices, pledged = Books(turn), _prices(turn), _pledged(turn, loans)
    for loan in loans:
        trouble = _in_trouble(turn, books, loan, pledged[loan.pk], prices)
        if trouble is not None and trouble == (loan.status == Loan.OPEN):
            _judge(turn, books, loan, pledged[loan.pk], prices)


# ---------- What players do ----------

def _asked_for(turn, data):
    resident, goods = _read_quib(turn, data), _read_goods(data)
    prices = _new_prices(turn)
    for good, sats in goods.items():
        if sats and prices[good] is None:
            raise TownError(f'{turn.land.wares[good].name} has no price right now, so the lodge can\'t lend on it. Try again later.')
    _check_market(turn, goods)
    return resident, goods, prices, _worth(turn, resident) + _value(goods, prices)


def _credit_room(books):
    """Keep liquid savings available. Interest owed is not cash in the granary."""
    from .house.risk import utilization_fraction
    return max(0, min(books.idle, int(books.worth * utilization_fraction()) - books.lent))


def loan_quote(turn, data):
    """What a loan would be like, for the form. Nothing changes. It answers with `problem` where borrow() would refuse."""
    try:
        _resident, goods, prices, security = _asked_for(turn, data)
        sats = read_sats(data['amount']) if data.get('amount') not in (None, '', '0') else 0
    except TownError as exc:
        return {'problem': str(exc)}
    books, rules = Books(turn), turn.rules
    room = _credit_room(books)
    most = min(most_to_borrow(security, rules['borrow_percent']), room)
    a_year = books.rate(min(sats, room))
    return {
        'problem': '', 'security': plain(security), 'most': plain(most), 'amount': plain(sats), 'is_too_much': sats > most,
        'savings_are_short': room < most_to_borrow(security, rules['borrow_percent']),
        'credit_room': plain(room), 'cash_reserved': plain(books.idle - room),
        'rate': percent_text(a_year), 'used_percent': _used(sats, security),
        **_outlook(turn, sats, security, goods, prices, a_year),
    }


def borrow(turn, data):
    sats = read_sats(data.get('amount'))
    resident, goods, _known, security = _asked_for(turn, data)
    if not security:
        raise TownError('Choose a quib or goods as security first.')
    if sats < _sats(turn, 'least_loan'):
        raise TownError(f'The smallest loan is {plain(_sats(turn, "least_loan"))}.')
    most = most_to_borrow(security, turn.rules['borrow_percent'])
    if sats > most:
        raise TownError(f'With this security you can borrow up to {plain(most)}.')
    if Loan.objects.filter(settler=turn.settler, status__in=Loan.RUNNING).count() >= MOST_LOANS:
        raise TownError(f'You already have {MOST_LOANS} loans. Pay one back first.')
    books = Books(turn)
    if not turn.is_replay and _credit_room(books) < sats <= books.idle:
        # Historical deeds must still replay exactly as recorded. This guard
        # only admits new lending; repaying or increasing security is untouched.
        raise TownError(f'To keep savings available, the lodge can lend only {plain(_credit_room(books))} more right now.')
    loan = Loan.objects.create(land=turn.land, settler=turn.settler, began=turn.now)
    _give(turn, loan, goods, resident)
    books.lend(loan, sats)
    loan.save()
    turn.note('borrow', loan=loan.pk, resident=resident and resident.pk)
    return {'loan': loan.pk, 'borrowed': plain(sats)}


def repay(turn, data):
    loan, books = _loan(turn, data, settler=turn.settler), Books(turn)
    debt = books.owed(loan)
    everything = data.get('all') is True or data.get('amount') == 'all'
    sats = debt if everything else min(debt, read_sats(data.get('amount')))
    books.pay_in(loan, turn.me, sats)
    _finish(turn, books, loan)
    turn.note('repay', loan=loan.pk)
    _judge_now(turn, books, loan)
    return {'paid': plain(sats), 'is_paid': loan.status == Loan.PAID}


def add_security(turn, data):
    loan, resident, goods = _loan(turn, data, settler=turn.settler), _read_quib(turn, data), _read_goods(data)
    if not resident and not goods:
        raise TownError('Choose what to add.')
    if resident and loan.resident:
        raise TownError('There is already a quib in this loan. Add goods, or pay some of it back.')
    if turn.rules['pledge_later'] and not _in_trouble(turn, Books(turn), loan, _pledged(turn, [loan])[loan.pk], _prices(turn)):
        _check_market(turn, goods)
    _give(turn, loan, goods, resident)
    loan.save()
    turn.note('add_security', loan=loan.pk, resident=resident and resident.pk)
    _judge_now(turn, Books(turn), loan)


def take_security(turn, data):
    """goods: what to take back. resident: true, or its id, for the quib."""
    loan, goods, books, prices = _loan(turn, data, settler=turn.settler), _read_goods(data), Books(turn), _new_prices(turn)
    quib = data.get('resident')
    if quib not in (None, False) and not (loan.resident_id and (quib is True or _whole(quib) == loan.resident_id)):
        raise TownError('That quib is not in this loan.')
    if not goods and not quib:
        raise TownError('Choose what to take back.')
    has = _pledged(turn, [loan])[loan.pk]
    if any(sats > has.get(good, 0) for good, sats in goods.items()):
        raise TownError('There is not that much in this loan.')
    left = _value({good: sats - goods.get(good, 0) for good, sats in has.items()}, prices)
    if left is None:
        raise TownError('A good in this loan has no price right now. Try again later, or pay the loan back.')
    debt, security = books.owed(loan), left + (0 if quib else loan.worth)
    if is_over(debt, security, turn.rules['borrow_percent']):
        raise TownError(f'You owe {plain(debt)}. What stays here would only be enough for {plain(most_to_borrow(security, turn.rules["borrow_percent"]))}.')
    if quib and debt:
        _check_market(turn, {}, [good for good, sats in has.items() if sats])
    for good, sats in goods.items():
        turn.move(loan.owner, turn.me, good, sats)
    # Where so little is owed, a quib that was for sale is let go first.
    if quib:
        _release(loan)
        loan.status, loan.turns_at = Loan.OPEN, None
    loan.save()
    turn.note('take_security', loan=loan.pk, resident=quib and True)
    _judge_now(turn, books, loan)


def pay_off(turn, data):
    """Pay a part of somebody else's loan that is in trouble, for goods of theirs. A larger amount than possible is taken as the most."""
    loan, books, prices = _loan(turn, data), Books(turn), _prices(turn)
    if loan.settler_id == turn.settler.pk:
        raise TownError('This is your own loan. You can pay it back.')
    sats = read_sats(data.get('amount'))
    goods = _pledged(turn, [loan])[loan.pk]
    value = _value(goods, prices)
    if value is None:
        raise TownError('There is no price for these goods right now. Try again later.')
    if not goods or not _in_trouble(turn, books, loan, goods, prices):
        raise TownError('This loan is not in trouble any more.')
    sats = min(sats, max(1, most_to_pay(books.owed(loan), value, _sats(turn, 'small_loan'))))
    gets = goods_for(sats, goods, value)
    if not any(gets.values()):
        raise TownError('That is too little to get anything for it.')
    books.pay_in(loan, turn.me, sats)
    for good, some in gets.items():
        turn.move(loan.owner, turn.me, good, some)
    loss = _finish(turn, books, loan)
    turn.note('pay_off', loan=loan.pk)
    shown = {good: plain(some) for good, some in gets.items() if some}
    turn.note('loan_paid_off', settler=loan.settler, loan=loan.pk, paid=plain(sats), goods=shown, loss=plain(loss))
    _judge_now(turn, books, loan)
    return {'paid': plain(sats), 'goods': shown}


def _room(turn):
    return build.room(turn.settler) - build.used(turn.settler)


def _price(turn, books, loan):
    return sale_price(loan.worth, books.owed(loan), turn.now - loan.turns_at, turn.rules['sale_hours'] * HOUR)


def buy_quib(turn, data):
    """most: what the player agreed to. They pay the price of this moment, which can only be lower."""
    loan, books = _loan(turn, data), Books(turn)
    if loan.settler_id == turn.settler.pk:
        raise TownError('This is your own quib. Pay your loan back to get it back.')
    if loan.status != Loan.SALE:
        raise TownError('This quib is not for sale any more.')
    price, most = _price(turn, books, loan), read_sats(data.get('most'))
    if price > most:
        raise TownError(f'The price is {plain(price)} now. Look again.')
    if _room(turn) < 1:
        raise TownError('You have no room for another quib. Build a bigger cabin first.')
    owner, resident = loan.settler, loan.resident
    to_savings = min(price, books.owed(loan))
    fee = min(price - to_savings, price * SALE_PERCENT // 100)
    books.pay_in(loan, turn.me, to_savings)
    burning.pay_fee(turn, turn.me, fee)
    turn.move(turn.me, owner.owner, COIN, price - to_savings - fee)
    turn.earn(owner, price - to_savings - fee)
    _release(loan)
    runes.take_all_off(turn, resident)
    resident.settler = turn.settler
    resident.save(update_fields=['settler'])
    rentals.withdraw(resident.pk)
    loan.status, loan.turns_at = Loan.OPEN, None
    loss = _finish(turn, books, loan)
    turn.note('buy_quib', loan=loan.pk, resident=resident.pk, price=plain(price))
    turn.note('quib_sold', settler=owner, loan=loan.pk, resident=resident.pk, price=plain(price),
              left=plain(price - to_savings - fee), loss=plain(loss))
    return {'price': plain(price), 'resident': resident.pk}


ACTIONS = {
    'loan_quote': loan_quote, 'borrow': borrow, 'repay': repay, 'add_security': add_security, 'take_security': take_security,
    'pay_off': pay_off, 'buy_quib': buy_quib,
}


# ---------- What the screen shows ----------

def _used(debt, security):
    """How much of the security is owed, in percent, never shown as less than it is."""
    return min(999.0, up(debt * 1000, security) / 10) if security else 999.0 if debt else 0.0


def _outlook(turn, debt, security, goods, prices, a_year):
    """What a debt costs, and when it gets into trouble."""
    limit = turn.rules['limit_percent']
    below = {}
    for good, sats in goods.items():
        price = falls_below(debt, security - int(prices[good] * sats), sats, limit) if sats else None
        if price is not None:
            below[good] = plain(price)
    cost = debt * a_year / 365
    return {
        'per_day': plain(up(cost.numerator, cost.denominator)), 'falls_below': below, 'days': days_left(debt, security, limit, a_year),
        'trouble_at': plain(security * limit // 100),
    }


def _show_loan(turn, books, loan, goods, prices, new_prices):
    debt, security, rules = books.owed(loan), _security(loan, goods, prices), turn.rules
    is_known, is_late = security is not None, _is_late(turn, loan)
    if loan.status == Loan.OPEN:
        status = 'trouble' if is_late or is_known and is_over(debt, security, rules['limit_percent']) else 'good'
    else:
        status = loan.status
    shown = {
        'id': loan.pk, 'status': status, 'left': _left(turn, loan), 'lasts': _lasts(turn, loan),
        'owed': plain(debt), 'borrowed': plain(loan.taken), 'interest': plain(max(0, debt - loan.taken)),
        'security_worth': plain(security) if is_known else None, 'quib_worth': plain(loan.worth),
        'used_percent': _used(debt, security) if is_known else None,
        'borrow_percent': rules['borrow_percent'], 'limit_percent': rules['limit_percent'],
        'goods': {good: plain(sats) for good, sats in goods.items()}, 'resident': loan.resident_id, 'is_late': is_late,
        # Seconds until all of it has to be paid.
        'due': max(0, loan.began + rules['loan_days'] * DAY - turn.now) if rules['loan_days'] else None,
    }
    if is_known:
        shown.update(_outlook(turn, debt, security, goods, prices, books.rate()))
        over = debt - security * rules['limit_percent'] // 100
        # What has to be paid until the loan is out of trouble, and what of the security is more than it takes.
        shown['to_be_good'] = plain(debt if is_late else max(0, over))
        counts = _security(loan, goods, new_prices)
        spare = 0 if counts is None else counts - up(debt * 100, rules['borrow_percent'])
        shown['can_take'] = {good: plain(spare_goods(sats, spare, new_prices[good])) for good, sats in goods.items()}
        shown['is_close'] = status == 'good' and (
            shown['used_percent'] >= rules['limit_percent'] * CLOSE / 100 or shown['days'] is not None and shown['days'] < CLOSE_DAYS
            or shown['due'] is not None and shown['due'] < CLOSE_DAYS * DAY)
        shown['can_take_quib'] = bool(loan.resident_id) and spare >= loan.worth
    if loan.status == Loan.SALE:
        shown.update(_show_sale(turn, books, loan))
    return shown


def _left(turn, loan):
    """Until the price is as low as it gets."""
    return max(0, loan.turns_at + _lasts(turn, loan) - turn.now) if loan.status == Loan.SALE else None


def _lasts(turn, loan):
    return turn.rules['sale_hours'] * HOUR if loan.status == Loan.SALE else None


def _show_sale(turn, books, loan):
    price, debt, lasts = _price(turn, books, loan), books.owed(loan), turn.rules['sale_hours'] * HOUR
    # At the end the price is the debt, which still grows a little. So the player agrees to slightly more than they see.
    return {'price': plain(price), 'most': plain(price + up(price, 1000)), 'low': plain(sale_price(loan.worth, debt, lasts, lasts))}


def _show_other(turn, books, loan, goods, prices):
    """A loan of somebody else, or None when there is nothing to see. It never tells whose it is."""
    trouble, debt = _in_trouble(turn, books, loan, goods, prices), books.owed(loan)
    if not trouble and loan.status == Loan.OPEN:
        return None
    shown = {
        'id': loan.pk, 'status': 'trouble' if loan.status == Loan.OPEN else loan.status, 'left': _left(turn, loan), 'lasts': _lasts(turn, loan),
        'owed': plain(debt), 'goods': {good: plain(sats) for good, sats in goods.items()}, 'can_pay_off': False, 'resident': None,
    }
    value = _value(goods, prices)
    if trouble and goods and value:
        most = max(1, most_to_pay(debt, value, _sats(turn, 'small_loan')))
        gets = {good: sats for good, sats in goods_for(most, goods, value).items() if sats}
        if gets:
            shown.update(can_pay_off=True, most_to_pay=plain(most), gets={good: plain(sats) for good, sats in gets.items()},
                         gets_worth=plain(_value(gets, prices)))
    if loan.resident_id and loan.status != Loan.OPEN:
        # What it does is the business of its owner: a scout knows prices that are still secret.
        shown['resident'] = {**residents.show(loan.resident, turn.now), 'doing': {}}
        shown['quib_worth'] = plain(loan.worth)
        if loan.status == Loan.SALE:
            shown.update(_show_sale(turn, books, loan))
    return shown if shown['can_pay_off'] or shown['resident'] else None


def state(turn):
    books, prices, new_prices, rules, me = Books(turn), _prices(turn), _new_prices(turn), turn.rules, turn.settler and turn.settler.pk
    loans = list(Loan.objects.filter(land=turn.land, status__in=Loan.RUNNING).select_related('resident__quib'))
    pledged = _pledged(turn, loans)
    others = (_show_other(turn, books, loan, pledged[loan.pk], prices) for loan in loans if loan.settler_id != me)
    first = {Loan.SALE: 0, 'trouble': 1}
    return {
        'borrow_percent': rules['borrow_percent'], 'limit_percent': rules['limit_percent'], 'goods_percent': GOODS_PERCENT,
        'sale_percent': SALE_PERCENT, 'repay_first': rules['repay_first'], 'loan_days': rules['loan_days'], 'sale_hours': rules['sale_hours'],
        'least_loan': plain(_sats(turn, 'least_loan')), 'small_loan': plain(_sats(turn, 'small_loan')), 'most_loans': MOST_LOANS,
        'idle': plain(books.idle), 'rate': percent_text(books.rate()),
        'credit_room': plain(_credit_room(books)), 'cash_reserved': plain(books.idle - _credit_room(books)),
        'prices': {good: None if price is None else plain(int(price * SATS)) for good, price in new_prices.items()},
        'held_prices': {good: None if price is None else plain(int(price * SATS)) for good, price in prices.items()},
        'loans': [_show_loan(turn, books, loan, pledged[loan.pk], prices, new_prices) for loan in loans if loan.settler_id == me],
        'others': sorted((one for one in others if one), key=lambda one: first[one['status']])[:MOST_SHOWN],
        # The quibs that can be security, and what each counts for.
        'can_pledge': [] if turn.settler is None else [
            {'id': one.pk, 'worth': plain(_worth(turn, one))} for one in residents.in_town(turn) if not one.is_helper and not one.hold
        ],
        'has_room': turn.settler is not None and _room(turn) > 0,
    }
