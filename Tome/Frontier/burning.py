"""Coins that a town takes out of circulation, the way a central bank retires part of the money that comes back to it.

A share of every fee that goes to the town chest is destroyed instead (fee_burn_percent): the fee of a trade, of renting a
quib, of selling a quib for its loan, of founding a guild, and the coins that buildings cost. Those coins go to the owner
'burned', from which no rule of the game ever moves anything. They still lie in the town's address, so the record and the
network keep matching (open.check_money), but they are out of circulation for good. Every town's record, which other
sites replay, shows each one, and the money record page (Chain/ledger_views.py) adds them up.

This makes up for coins that are made: when admins make more of a coin, as a central bank may, everyday play takes some
back out again.
"""
from decimal import Decimal

from .models import COIN
from .options import PERCENT, Option

BURNED = 'burned'
MONEY = 'Money'
OPTIONS = (
    Option('fee_burn_percent', MONEY, 'Part of the fees for the chest that is destroyed', PERCENT, Decimal(30), 0, 100, places=2,
           missing=Decimal(0), help='Fees of trades, rents, sales for loans, guilds and buildings. The rest goes to the chest. '
           'Destroyed coins stay in the town address where nothing can move them, and every town record shows them.'),
)


def pay_fee(turn, source, sats):
    """Move a fee for the chest from source: the share that is destroyed, and the rest to the chest. Returns what was destroyed."""
    burned = int(sats * turn.rules['fee_burn_percent'] / 100)
    turn.move(source, BURNED, COIN, burned)
    turn.move(source, 'chest', COIN, sats - burned)
    return burned


def destroyed(land):
    """All coins that a town has destroyed so far, in satoshis."""
    from .models import Account
    return Account.objects.filter(land=land, owner=BURNED, unit=COIN).values_list('sats', flat=True).first() or 0
