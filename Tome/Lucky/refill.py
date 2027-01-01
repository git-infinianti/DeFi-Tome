"""Slot machines that keep themselves filled, so that no admin has to.

A machine that pays chips keeps the bets, and the casino keeps a little of all bets, so its pool grows over time. What
is above its target goes to the bank, and the bank helps a pool that runs low, up to a limit a day.

On a machine that pays another coin, the chips that were bet are traded for that coin in the pool of the two coins on
this site (the Counting House, Frontier.house.pools), at its price. The admin who opened the machine pays the network fee. Someone could bend the
price of a small pool to make the casino pay too much, so trades are small, few a day, and wait while the price is far
from what it was in the days before. Without such a pool, the machine trades with players itself (counter.py). No coins are ever made to refill a pool.
In a night district (district.py), the market of the town says what its goods are worth where no pool trades them.
"""
import logging
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal
from statistics import median

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from Frontier.house import pools
from Frontier.house.models import TokenPool
from Practice.actions import perform, undo_for
from Practice.chain import PracticeError, to_sats
from Practice.models import ChainAction

from . import bank, counter, machines, play
from .models import House, Machine, Transfer
from .network import on_its_network
from .proof import coins, plain

logger = logging.getLogger(__name__)

# In hundredths of the target: above this the rest goes to the bank, below that the bank helps.
FULL, LOW = 150, 50
# The bank gives a machine at most this many times its target a day, and at most this part of what it has at once.
MOST_A_DAY = 2
PART_OF_BANK = 20
# A trade is at most this part of the chips in the pool of the two coins, and there are at most so many a day.
PART_OF_POOL = Decimal('0.01')
TRADES_A_DAY = 5
# How much worse than usual the price can be, and over how many days usual is.
WORSE = Decimal('0.9')
DAYS = 7
# Below what the bets bring in, so that a machine doesn't lose when the price moves a little.
RATE_PART = Decimal('0.98')
RATE_STEP = Decimal('0.05')


def _today():
    return timezone.now().date().isoformat()


# ---------- Machines that pay chips ----------

def even_out(house, machine):
    """Move chips between the pool of a locked machine and the locked bank. Saves the bank, but not the machine."""
    target = machine.target_sats
    if machine.pool_sats * 100 > target * FULL:
        house.bank_sats += machine.pool_sats - target
        machine.pool_sats = target
    elif machine.pool_sats * 100 < target * LOW or not play.highest_at(machine):
        taken = machine.refilled.get('sats', 0) if machine.refilled.get('day') == _today() else 0
        more = min(target - machine.pool_sats, target * MOST_A_DAY - taken, (house.bank_sats - play.at_risk(house)) // PART_OF_BANK)
        if more <= 0:
            return
        house.bank_sats -= more
        machine.pool_sats += more
        machine.refilled = {**machine.refilled, 'day': _today(), 'sats': taken + more}
        play.save(machine, 'refilled')
    play.save(house, 'bank_sats')


def _reopen(machine):
    """Try again to fill a machine that ran empty, for example on the next day."""
    with transaction.atomic():
        house, machine = machines._locked(machine)
        if machine.status != Machine.STATUS_CLOSED or not machine.ran_empty:
            return
        even_out(house, machine)
        machines.settle_status(machine)
        play.save(machine, 'pool_sats', 'status', 'ran_empty')


# ---------- Machines that pay another coin ----------

def pool_of(house, coin):
    """The pool of the chips and another coin on this site, or None."""
    return TokenPool.objects.filter(
        Q(coin_a=house.coin, coin_b=coin) | Q(coin_a=coin, coin_b=house.coin), network_mode=house.network_mode,
        open_action__status=ChainAction.STATUS_CONFIRMED,
    ).select_related('vault').first()


def _state(pool):
    return pools._swappable_state(pool)


def price_now(state, chip):
    """How much of the other coin one chip brings, for a small amount and after the fee of the pool."""
    reserve_in, reserve_out = (state.reserve_a, state.reserve_b) if state.pool.coin_a == chip else (state.reserve_b, state.reserve_a)
    return reserve_out / reserve_in * (1 - state.pool.fee_percent / 100)


@on_its_network
def rate_for(house, coin):
    """The rate that the bets on a machine can pay for at today's price, or None without a pool."""
    pool = pool_of(house, coin)
    if pool:
        return _tidy(price_now(_state(pool), house.coin) * RATE_PART)
    from .district import town_price  # it imports the town, which imports the casino
    price = town_price(house, coin)
    return _tidy(price * RATE_PART) if price else None


def _tidy(rate):
    """Four digits are enough, and easier to read. Never 0."""
    rounded = rate.quantize(Decimal(1).scaleb(max(rate.adjusted() - 3, -8)), ROUND_DOWN)
    return max(rounded, Decimal('0.00000001'))


@on_its_network
def look_after(house, machine):
    """Keep the prizes in line with the price, and trade some of the bets for more of them. Returns the ChainAction of a trade or None."""
    pool = pool_of(house, machine.coin)
    if pool is None:
        # In a night district, the market of the town says what a good of the town is worth (district.py).
        from .district import town_price
        price = town_price(house, machine.coin)
        if price and machine.follows_price:
            _follow(machine, min(price, _note_price(machine, price)))
        counter.offer_half(machine)
        return None
    state = _state(pool)
    price = price_now(state, house.coin)
    usual = _note_price(machine, price)
    if machine.follows_price:
        _follow(machine, min(price, usual))
    return _trade(house, machine, state, usual)


def _note_price(machine, price):
    """Write down the price once a day. Returns the usual one: the middle of the last days, before today where there are any."""
    earlier = [one for one in machine.refilled.get('prices', []) if one[0] != _today()][-DAYS:]
    if machine.refilled.get('priced') != _today():
        machine.refilled = {**machine.refilled, 'priced': _today(), 'prices': [*earlier, [_today(), plain(price)]]}
        Machine.objects.filter(pk=machine.pk).update(refilled=machine.refilled)
    # A machine that is new goes by the rate that its admin chose.
    return median(Decimal(one[1]) for one in earlier) if earlier else machine.term('rate') / RATE_PART


def _follow(machine, price):
    """Move the rate towards the price, a small step a day, so that nobody can bend it for a moment and win more."""
    rate, wanted = machine.term('rate'), _tidy(price * RATE_PART)
    if machine.refilled.get('followed') == _today() or abs(wanted - rate) < rate * Decimal('0.02'):
        return
    Machine.objects.filter(pk=machine.pk).update(refilled={**machine.refilled, 'followed': _today()})
    rate = _tidy(min(max(wanted, rate * (1 - RATE_STEP)), rate * (1 + RATE_STEP)))
    try:
        machines.set_terms(machine, min_bet=machine.terms['min_bet'], max_bet=machine.terms['max_bet'], rate=plain(rate))
    except PracticeError as exc:
        # The pool is too small for higher prizes.
        logger.info('The rate of slot machine %s stays: %s', machine.pk, exc)


def _trade(house, machine, state, usual):
    trades = machine.transfers.filter(kind=Transfer.KIND_TRADE).exclude(action__status=ChainAction.STATUS_FAILED)
    if not machine.trade_sats or machine.pool_sats >= machine.target_sats or trades.filter(settled_at=None).exists() \
            or trades.filter(created_at__gt=timezone.now() - timedelta(days=1)).count() >= TRADES_A_DAY:
        return None
    pool, chip = state.pool, house.coin
    reserve = state.reserve_a if pool.coin_a == chip else state.reserve_b
    amount = min(coins(machine.trade_sats), reserve * PART_OF_POOL).quantize(Decimal(1).scaleb(-house.units), ROUND_DOWN)
    if not amount:
        return None
    try:
        quote = pools.quote_swap(state, chip, amount)
    except PracticeError:
        # Too little to buy the smallest part of the other coin.
        return None
    if quote.receive < amount * usual * WORSE:
        return None
    payer = bank._payer(machine.owner)
    build = pools.PoolTransaction(payer, state)
    build.move(bank._pot(house), pool.vault.address, chip, amount)
    build.move(build.vault, house.pot.address, machine.coin, quote.receive)
    build.hold(chip, reserve, house.units)

    def record(action):
        _house, locked = machines._locked(machine)
        if locked.trade_sats < to_sats(amount):
            raise PracticeError('The machine changed in the meantime. Try again.')
        locked.trade_sats -= to_sats(amount)
        play.save(locked, 'trade_sats')
        Transfer.objects.create(
            house=house, machine=machine, kind=Transfer.KIND_TRADE, coin=chip, amount=amount, got=quote.receive, action=action,
        )
    return perform(
        machine.owner, 'lucky_trade', f'Traded {plain(amount)} {chip} for {plain(quote.receive)} {machine.coin} to refill {machine.title}',
        build, record=record, details={'pool': pool.pk},
    )


@undo_for('lucky_trade')
def _undo_trade(action):
    transfer = Transfer.objects.select_related('house', 'machine').get(action=action)
    house = play.lock(transfer.house)
    machine = Machine.objects.get(pk=transfer.machine_id)
    if machine.status == Machine.STATUS_CLOSED and not machine.ran_empty:
        # Closed by an admin in the meantime, so the bets go where the others went.
        house.bank_sats += to_sats(transfer.amount)
        play.save(house, 'bank_sats')
        return
    machine.trade_sats += to_sats(transfer.amount)
    play.save(machine, 'trade_sats')


# ---------- For the regular job ----------

def run(house=None):
    """Look after every machine of a casino, or of the network in use. Yields each with the problem, or ''."""
    houses = House.objects.filter(pk=house.pk) if house else House.objects.here()
    waiting = Machine.objects.filter(house__in=houses.filter(status=House.STATUS_OPEN)).filter(
        Q(status=Machine.STATUS_OPEN) | Q(status=Machine.STATUS_CLOSED, ran_empty=True),
    ).select_related('house__pot', 'owner')
    for machine in waiting:
        try:
            if machine.pays_chips:
                _reopen(machine)
            else:
                look_after(machine.house, machine)
            yield machine, ''
        except PracticeError as exc:
            yield machine, str(exc)
