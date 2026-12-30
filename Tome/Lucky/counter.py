"""The counter: players trade chips for the coin that a slot machine pays, and that coin for chips, with the machine itself.

It is for coins that nobody sells anywhere. Half of the pool is then for sale once, so that the coin gets a price and
gets around, and the chips that were bet on the machine buy it back from whoever wants to sell it. That refills the pool
without a transaction. The price goes by what the machine itself takes a chip to be worth, a little more when it sells and
a little less when it buys, so trading back and forth never takes anything out. What is for sale pays no prizes.
"""
from decimal import ROUND_DOWN, ROUND_UP, Decimal

from django.db import transaction

from Casino.limits import SpendingLimitReached, check_player
from Practice.chain import PracticeError, to_sats

from . import machines, play
from .models import Entry, Machine
from .proof import coins, plain

SELLS_AT, BUYS_AT = Decimal('1.05'), Decimal('0.95')


def value(machine):
    """How many chips one of its coin is worth to a machine."""
    return 1 / machine.term('rate')


def selling_price(machine):
    return value(machine) * SELLS_AT


def buying_price(machine):
    return value(machine) * BUYS_AT


def is_open(machine):
    return not machine.pays_chips and (machine.status == Machine.STATUS_OPEN or machine.ran_empty)


def can_sell(machine):
    """The most that players can sell to a machine now: as much as the bets on it can pay for, until its pool is full."""
    room = max(machine.target_sats - machine.pool_sats, 0)
    return _whole(min(coins(room), coins(machine.trade_sats) / buying_price(machine)), machine) if is_open(machine) else Decimal(0)


def _whole(amount, machine):
    return amount.quantize(Decimal(1).scaleb(-machine.units), ROUND_DOWN)


def offer_half(machine):
    """Put half of a pool up for sale, or less where the rest couldn't pay the biggest win any more. Not while some still is."""
    with transaction.atomic():
        _house, machine = machines._locked(machine)
        if machine.status != Machine.STATUS_OPEN or machine.sale_sats or machine.pool_sats < machine.target_sats:
            return
        needed = to_sats(machines.needed_for(machine))
        offered = to_sats(_whole(coins(min(machine.pool_sats // 2, machine.pool_sats - needed)), machine))
        if offered > 0:
            machine.pool_sats -= offered
            machine.sale_sats = offered
            play.save(machine, 'pool_sats', 'sale_sats')


def take_back(machine):
    """What is for sale pays prizes again when the pool of a locked machine runs low. Doesn't save."""
    if machine.sale_sats and not play.highest_at(machine):
        machine.pool_sats += machine.sale_sats
        machine.sale_sats = 0


def _read(amount, machine):
    try:
        amount = Decimal(str(amount).strip())
        is_right = amount.is_finite() and amount > 0 and amount == _whole(amount, machine)
    except ArithmeticError:
        is_right = False
    if not is_right:
        raise PracticeError(f'That is not an amount of {machine.coin_name} that can be traded.')
    return amount


def _trade(house, user, machine, amount, do):
    amount = _read(amount, machine)
    try:
        check_player(user)
    except SpendingLimitReached as exc:
        raise PracticeError(str(exc)) from exc
    seat = play.seat_of(house, user)
    with transaction.atomic():
        _house, machine = machines._locked(machine)
        seat = play.fresh(seat)
        if not is_open(machine):
            raise PracticeError('This machine doesn\'t trade right now.')
        chips = do(seat, machine, amount)
        machines.settle_status(machine)
        play.save(machine, 'pool_sats', 'sale_sats', 'trade_sats', 'status', 'ran_empty')
    return chips


def buy(house, user, machine, amount):
    """Buy some of the coin of a machine with chips from the seat. Returns what it cost."""
    def do(seat, machine, amount):
        sats, price = to_sats(amount), (amount * selling_price(machine)).quantize(Decimal('0.00000001'), ROUND_UP)
        if sats > machine.sale_sats:
            raise PracticeError(f'There are {plain(coins(machine.sale_sats))} {machine.coin_name} for sale right now.')
        if to_sats(price) > seat.balance_sats:
            raise PracticeError(f'That costs {plain(price)} {machine.house.coin_name}, and you have {plain(coins(seat.balance_sats))} here.')
        play.add_entry(seat, Entry.KIND_COUNTER, -to_sats(price), machine=machine.title)
        play.add_won(seat, Entry.KIND_COUNTER, play.purse_of(seat, machine.coin, machine.coin_name, machine.units), sats, machine=machine.title)
        machine.sale_sats -= sats
        machine.trade_sats += to_sats(price)
        return price
    return _trade(house, user, machine, amount, do)


def sell(house, user, machine, amount):
    """Sell some of the coin of a machine, out of the purse, for chips. Returns what it brought."""
    def do(seat, machine, amount):
        sats, price = to_sats(amount), (amount * buying_price(machine)).quantize(Decimal('0.00000001'), ROUND_DOWN)
        purse = play.purse_of(seat, machine.coin, machine.coin_name, machine.units)
        if sats > purse.balance_sats:
            raise PracticeError(f'You have {plain(coins(purse.balance_sats))} {machine.coin_name} here.')
        if amount > can_sell(machine) or to_sats(price) > machine.trade_sats:
            raise PracticeError(f'This machine buys at most {plain(can_sell(machine))} {machine.coin_name} right now.')
        play.add_won(seat, Entry.KIND_COUNTER, purse, -sats, machine=machine.title)
        play.add_entry(seat, Entry.KIND_COUNTER, to_sats(price), machine=machine.title)
        machine.pool_sats += sats
        machine.trade_sats -= to_sats(price)
        return price
    return _trade(house, user, machine, amount, do)
