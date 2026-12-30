"""Dividends: the EVR that players pay as upkeep goes to the holders of the game's coin, each by their share.

How often is an option of the game. First the shares are fixed in the database, which reserves the EVR for
them. Then they are sent, many in one transaction, and the network fee comes out of the dividend. A share that
is too small to send waits until its holder is owed enough.

A game with EVR as its coin has no dividends, because nobody can list who holds EVR. Its upkeep goes to the
reward fund instead.
"""
import logging
from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from Practice.actions import perform, undo_for
from Practice.chain import (
    EVR,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    Party,
    PracticeError,
    call,
    spendable_outputs,
    to_amount,
    to_sats,
    user_addresses,
)
from Practice.models import ChainAction
from Settings.networks import site_network
from Wallet.models import WalletAddress
from Wallet.rpc import _resolve_burn_address

from . import coin, proof, upkeep
from .models import Dividend, DividendShare, Garden
from .network import on_its_network


logger = logging.getLogger(__name__)

# Sending less than this would cost about as much as it is worth.
LEAST_SHARE = to_sats('0.001')
# Below this a dividend waits for the next date, and the EVR stays where it is.
LEAST_TOTAL = to_sats('0.01')
SHARES_AT_ONCE = 500
# Bytes in a transaction, for the network fee.
INPUT_SIZE, OUTPUT_SIZE = 150, 34


def pays(garden):
    return garden.upkeep_vault_id is not None


def every(garden):
    return timedelta(days=upkeep.PERIODS[garden.rules['dividend_every']])


def next_at(garden):
    return garden.next_dividend_at or garden.created_at + every(garden)


def pay_due(garden=None):
    """Fix the dividends whose date has come, and send what is owed. Safe to run at any time.

    Only for the network that the site is on. The other games go on when it comes back to them.
    Returns how many transactions were sent.
    """
    gardens = Garden.objects.filter(
        network_mode=site_network(),
        status__in=(Garden.STATUS_OPEN, Garden.STATUS_PAUSED), upkeep_vault__isnull=False,
    ).select_related('upkeep_vault', 'created_by')
    if garden is not None:
        gardens = gardens.filter(pk=garden.pk)
    sent = 0
    for one in gardens:
        try:
            sent += _pay(one)
        except PracticeError as exc:
            logger.warning('The dividend of Quibloom game %s has to wait: %s', one.pk, exc)
    return sent


@on_its_network
def _pay(garden):
    """Returns how many transactions were sent."""
    if _is_uncertain(garden):
        return 0
    if next_at(garden) <= timezone.now():
        _declare(garden)
    sent = 0
    while _send(garden):
        sent += 1
    return sent


def _is_uncertain(garden):
    """Whether nobody knows yet if a payment reached the network. Until then the EVR can't be counted."""
    return DividendShare.objects.filter(
        dividend__garden=garden, action__status=ChainAction.STATUS_SENDING,
    ).exists()


def _unpaid(garden):
    return DividendShare.objects.filter(dividend__garden=garden, action=None)


def owed(garden):
    """Satoshis of EVR that belong to holders and were not sent yet."""
    return _unpaid(garden).aggregate(sum=Sum('amount_sats'))['sum'] or 0


def holders(garden):
    """address -> satoshis of the coin, for everyone who gets a share.

    Coins that nobody owns get none: those in reward funds, pools and other addresses of the site, and those
    that were destroyed. Someone with a wallet on this site is one holder, however many addresses they use.
    """
    held = {
        address: to_sats(amount) for address, amount in (call('listaddressesbyasset', garden.coin) or {}).items()
        if address != _resolve_burn_address('global_burn_address')
    }
    wallets = {}
    addresses = list(held)
    for start in range(0, len(addresses), 500):
        wallets.update(WalletAddress.objects.filter(
            address__in=addresses[start:start + 500],
        ).values_list('address', 'wallet'))
    people = {}
    for address, sats in held.items():
        wallet = wallets.get(address)
        if sats > 0 and wallet != garden.upkeep_vault.wallet_id:
            people.setdefault(wallet or address, []).append((sats, address))
    # Paid to the address that holds the most.
    return {max(parts)[1]: sum(sats for sats, _address in parts) for parts in people.values()}


def _declare(garden):
    """Divide the EVR that is there. The date moves on in any case."""
    due, now = next_at(garden), timezone.now()
    # What is owed is read first: if something is sent in between, this counts too little and never too much.
    reserved = owed(garden)
    outputs = spendable_outputs([garden.upkeep_vault.address], EVR)[:MAX_INPUTS_PER_COIN]
    people = holders(garden)
    transactions = -(-len(people) // SHARES_AT_ONCE)
    fee = to_sats(coin.fee_for(200 * transactions + INPUT_SIZE * len(outputs) + OUTPUT_SIZE * len(people)))
    total = sum(output.sats for output in outputs) - reserved - fee
    everything = sum(people.values())
    following = due + every(garden)
    while following <= now:
        following += every(garden)
    with transaction.atomic():
        moved = Garden.objects.filter(pk=garden.pk, next_dividend_at=garden.next_dividend_at)
        if not moved.update(next_dividend_at=following):
            return
        garden.next_dividend_at = following
        if not people or total < max(LEAST_TOTAL, fee):
            return
        shares = {address: total * sats // everything for address, sats in people.items()}
        shares = {address: share for address, share in shares.items() if share}
        dividend = Dividend.objects.create(
            garden=garden, total=to_amount(sum(shares.values())), counted=to_amount(everything), holders=len(shares),
        )
        DividendShare.objects.bulk_create([
            DividendShare(dividend=dividend, address=address, held=to_amount(people[address]), amount_sats=share)
            for address, share in shares.items()
        ], batch_size=500)


def _send(garden):
    """Send what holders are owed, as far as it fits in one transaction. Returns whether anything was sent."""
    ready = dict(
        _unpaid(garden).values('address').annotate(sum=Sum('amount_sats')).filter(sum__gte=LEAST_SHARE)
        .order_by('address').values_list('address', 'sum')[:SHARES_AT_ONCE]
    )
    if not ready:
        return False
    vault = garden.upkeep_vault
    payer = Party(keys={vault.address: vault.wif}, change=vault.address)
    build = AtomicTransaction(payer)
    for address, sats in ready.items():
        build.move(payer, address, EVR, to_amount(sats))
    total = sum(ready.values())

    def record(action):
        shares = _unpaid(garden).filter(address__in=ready)
        if (shares.aggregate(sum=Sum('amount_sats'))['sum'] or 0) != total:
            raise PracticeError('These dividends were just sent.')
        DividendShare.objects.filter(pk__in=list(shares.values_list('pk', flat=True))).update(action=action)
    count = len(ready)
    action = perform(
        garden.created_by, 'quibloom_dividend',
        f'Dividend of {proof.plain(to_amount(total))} EVR from {garden.title} to {count} holder{"" if count == 1 else "s"}',
        build, record=record,
    )
    return action.status != ChainAction.STATUS_SENDING


@undo_for('quibloom_dividend')
def _undo_send(action):
    """The holders are still owed it."""
    DividendShare.objects.filter(action=action).update(action=None)


def summary(garden, user=None):
    """What people can read about the dividends of a game. This does not ask the network anything."""
    if not pays(garden):
        return None
    paid = DividendShare.objects.filter(dividend__garden=garden, action__isnull=False)
    mine = None
    if user is not None and user.is_authenticated:
        found = paid.filter(address__in=user_addresses(user)).aggregate(sum=Sum('amount_sats'))['sum']
        mine = to_amount(found or 0)
    recent = list(garden.dividends.order_by('-pk')[:5])
    for dividend in recent:
        dividend.txids = list(
            dividend.shares.filter(action__isnull=False).order_by('action_id').values_list('action__txid', flat=True).distinct()
        )
    return {
        'every': upkeep.PERIODS[garden.rules['dividend_every']], 'next': next_at(garden), 'recent': recent, 'mine': mine,
        'paid': to_amount(paid.aggregate(sum=Sum('amount_sats'))['sum'] or 0),
        'waiting': to_amount(owed(garden)),
    }
