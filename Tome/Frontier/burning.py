"""Coins that a town takes out of circulation, the way a central bank retires part of the money that comes back to it.

A share of every fee that goes to the town chest is retired internally (fee_burn_percent): the fee of a trade, of renting a
quib, of selling a quib for its loan, of founding a guild, and the coins that buildings cost. Those coins go to the owner
'burned', from which no rule of the game ever releases spendable coins. They still lie in the town's address, so the record and the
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
    Option('fee_burn_percent', MONEY, 'Part of the fees for the chest that is retired internally', PERCENT, Decimal(30), 0, 100, places=2,
           missing=Decimal(0), help='Fees of trades, rents, services, sales for loans, guilds and buildings. The rest goes to the chest. '
           'Retired coins stay in the town pot, locked from play. An explicit on-chain settlement, where supported, provably burns them.'),
)


def pay_fee(turn, source, sats):
    """Move a fee for the chest from source: the share that is retired, and the rest to the chest. Returns what was destroyed."""
    burned = int(sats * turn.rules['fee_burn_percent'] / 100)
    turn.move(source, BURNED, COIN, burned)
    turn.move(source, 'chest', COIN, sats - burned)
    return burned


def destroyed(land):
    """Coins still retired internally, not yet sent to the blockchain burn address, in satoshis."""
    from .models import Account
    return Account.objects.filter(land=land, owner=BURNED, unit=COIN).values_list('sats', flat=True).first() or 0


# ---------- Explicit settlement of previously retired coins ----------
# A guarded pot only permits player withdrawals; do not weaken those checks
# to accommodate burns. Retired balances in such towns stay locked internally.
from Chain import ledger
from Chain.actions import perform, undo_for
from Chain.chain import AtomicTransaction, ChainError, balance, parse_amount, to_amount, to_sats
from Chain.models import ChainAction, LedgerEntry
from Wallet.rpc import _resolve_burn_address

from . import deeds
from .network import on_its_network
from .turn import take_turn, plain, totals

ACTION_KIND = 'frontier_retired_burn'


def waiting(land):
    return ChainAction.objects.filter(network_mode=land.network_mode, kind=ACTION_KIND,
                                      details__land=land.pk, status__in=ChainAction.OPEN_STATUSES)


def summary(land):
    """What is actually retired, awaiting confirmation, and confirmed on-chain."""
    rows = LedgerEntry.objects.filter(network_mode=land.network_mode, place=f'frontier:{land.pk}',
                                     kind=ledger.BURN, action__kind=ACTION_KIND)
    from django.db.models import Sum
    return {
        'retired': to_amount(destroyed(land)),
        'pending': rows.filter(action__status__in=ChainAction.OPEN_STATUSES).aggregate(total=Sum('amount'))['total'] or Decimal(0),
        'confirmed': rows.filter(action__status=ChainAction.STATUS_CONFIRMED).aggregate(total=Sum('amount'))['total'] or Decimal(0),
        'entries': rows.select_related('action').order_by('-number')[:10],
    }


@on_its_network
def settle_retired(land, user, typed_amount, typed_coin):
    """Send only already-retired units to the protocol burn address, never automatically."""
    from . import wharf
    from .open import require_ready
    require_ready(land)
    if land.pot_script:
        raise ChainError('This town is guarded. Retired coins stay internally locked; guarded burn settlement is not supported.')
    ware = land.wares[COIN]
    if str(typed_coin or '').strip().upper() != ware.asset:
        raise ChainError(f'Type {ware.asset} to confirm the permanent burn.')
    amount = parse_amount(typed_amount, ware.asset)
    sats = to_sats(amount)
    if sats > destroyed(land):
        raise ChainError('You can burn only coins that are already retired in this town.')
    if waiting(land).exists() or any(found.exists() for found in wharf.on_the_way(land)):
        raise ChainError('A payment is already on its way. Wait until town payments settle.')
    if balance(land.pot.address, ware.asset) < to_amount(totals(land)[COIN]):
        raise ChainError('The town coin pot is short of its recorded balances. No coins can be burned.')
    payer, pot = wharf._payer(user), wharf._pot(land)
    destination = _resolve_burn_address('global_burn_address')
    statement = ledger.prepare(
        ledger.BURN, place=f'frontier:{land.pk}', coin=ware.asset, amount=amount, by=ledger.ADMIN,
        what=f'Settled {plain(sats)} retired {ware.asset} on-chain for {land.title}',
        facts={'town_pot': land.pot.address, 'burn_address': destination, 'was_retired': True}, required=True,
    )
    build = AtomicTransaction(payer)
    build.move(pot, destination, ware.asset, amount, message=statement.cid)

    def record(action):
        wharf.same_pot(land)
        data = {'sats': sats, 'asset': ware.asset, 'txid': action.txid, 'cid': statement.cid}
        with take_turn(land, deed=('retired_burn_out', data)) as turn:
            if waiting(turn.land).exclude(pk=action.pk).exists() or any(found.exists() for found in wharf.on_the_way(turn.land)):
                raise ChainError('Another payment was just started. Nothing more was sent.')
            if balance(turn.land.pot.address, ware.asset) < to_amount(totals(turn.land)[COIN]):
                raise ChainError('The town coin pot is short of its recorded balances. No coins can be burned.')
            _burn_out(turn, data)
        statement.write(action)

    return perform(user, ACTION_KIND, statement.what, build, record=record,
                   details={'land': land.pk, 'sats': sats, 'asset': ware.asset, 'pot': land.pot.address, 'cid': statement.cid})


@deeds.deed('retired_burn_out')
def _burn_out(turn, data):
    sats = data.get('sats')
    if turn.land.pot_script or type(sats) is not int or sats <= 0 or data.get('asset') != turn.land.wares[COIN].asset:
        raise ChainError('That cannot be a retired town coin settlement.')
    if sats > turn.balance(BURNED, COIN):
        raise ChainError('The retired balance changed. Nothing was sent.')
    last = _last_burn(turn, data['txid'])
    if last is not None and last.kind == 'retired_burn_out':
        raise ChainError('This retired burn has already departed.')
    # The only route out of this owner is a departure to the network. Never
    # release retirement to a player, treasury or another town.
    turn.depart(BURNED, COIN, sats)
    turn.note('retired_burn_out', txid=data['txid'], sats=sats)


def _last_burn(turn, txid):
    from .models import Event
    return Event.objects.filter(land=turn.land, kind__in=('retired_burn_out', 'retired_burn_back'),
                                data__txid=txid).order_by('-id').first()


@deeds.deed('retired_burn_back')
def _burn_back(turn, data):
    sats = data.get('sats')
    if turn.land.pot_script or type(sats) is not int or sats <= 0:
        raise ChainError('That retired burn cannot be returned.')
    last = _last_burn(turn, data['txid'])
    if last is None or last.kind != 'retired_burn_out' or last.data['sats'] != sats:
        raise ChainError('There is no matching retired burn to return.')
    turn.arrive(BURNED, COIN, sats)
    turn.note('retired_burn_back', txid=data['txid'], sats=sats)


@undo_for(ACTION_KIND)
def _undo_burn(action):
    """A definite network refusal restores only the retired balance, not spendable cash."""
    from .models import Land
    land = Land.objects.get(pk=action.details['land'], network_mode=action.network_mode)
    data = {'sats': action.details['sats'], 'txid': action.txid}
    with take_turn(land, deed=('retired_burn_back', data)) as turn:
        _burn_back(turn, data)
