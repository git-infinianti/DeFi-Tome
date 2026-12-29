"""Bitcoin that the site's Lightning node received for sellers, and paying it out.

Someone who sells without a Lightning node of their own is paid through the site's. The site then
owes them that bitcoin until they move it to the bitcoin address in their wallet. The balance is
worked out from finished sales and payouts each time, so there is no number that could drift.

A payout is saved, with the exact coins that will pay for it, before the node hears about it. Every
new attempt uses the same coins. If an earlier attempt did go out, they are spent, and the network
can't accept a second one.
"""
import logging
import secrets
from datetime import timedelta

from django.db import IntegrityError
from django.db.models import F, Sum
from django.utils import timezone

from . import bitcoin, lnd
from .errors import LightningError
from .models import BitcoinAddress, LightningSale, Payout
from .steps import advance, save

logger = logging.getLogger(__name__)

# Below this, the network fee would take too large a part.
MIN_PAYOUT = 1000
# Virtual bytes of a transaction with its payment and change, and of each coin in it. Rounded up.
BASE_SIZE, COIN_SIZE = 86, 69
# An attempt without an answer is surely over by then.
ATTEMPT_PATIENCE = timedelta(hours=1)
SHORT_OF_COINS = 'The site does not have enough coins ready to send this right now. The bitcoin is still yours.'


# ---------- Who has what ----------

def _total(records):
    return records.aggregate(total=Sum('sats'))['total'] or 0


def _earned():
    return LightningSale.objects.filter(is_held_by_site=True, status=LightningSale.COMPLETED)


def balance(user):
    """The sats this site holds for a person, without what is already being paid out."""
    return _total(_earned().filter(listing__seller=user)) - _total(Payout.objects.filter(user=user))


def owed():
    """The sats on the site's node that belong to sellers."""
    return _total(_earned()) - _total(Payout.objects.filter(status=Payout.SENT))


# ---------- Paying out ----------

def _name(coin):
    return f'{coin.txid}:{coin.index}'


def _choose(node, sats, payout=None):
    """The fewest coins of the node that pay for this, and the network fee.

    The rest has to be large enough to come back as change. Otherwise the site would pay for it.
    """
    others = Payout.objects.filter(status=Payout.SENDING).exclude(pk=payout and payout.pk)
    taken = {name for names in others.values_list('coins', flat=True) for name in names}
    coins = [coin for coin in node.own_coins() if _name(coin) not in taken]
    if sum(coin.sats for coin in coins) < sats + node.reserve():
        raise LightningError(SHORT_OF_COINS)
    coins = sorted(coins, key=lambda coin: -coin.sats)[:bitcoin.MAX_INPUTS]
    total = 0
    for count, coin in enumerate(coins, 1):
        total += coin.sats
        fee = bitcoin.FEE_RATE * (BASE_SIZE + COIN_SIZE * count)
        if total >= sats + bitcoin.DUST:
            if sats - fee < bitcoin.DUST:
                raise LightningError('The network fee is too high for this amount right now.')
            return [_name(coin) for coin in coins[:count]], fee
    raise LightningError(SHORT_OF_COINS)


def pay_out(user):
    """Send everything the site holds for a person to their own bitcoin address."""
    # In this order: a payout that is saved after the count takes our number, so ours is refused.
    number = Payout.objects.filter(user=user).count() + 1
    sats = balance(user)
    if sats < MIN_PAYOUT:
        raise LightningError(f'You can move bitcoin to your wallet from {MIN_PAYOUT:,} sats.')
    lnd.payout_node()  # refuses when payouts are off
    overview = bitcoin.overview(user)
    if not overview.is_synced:
        raise LightningError('The node is still catching up with the Bitcoin network. Try again when it is done.')
    coins, fee = _choose(lnd.wallet_node(), sats)
    try:
        payout = Payout.objects.create(
            user=user, number=number, sats=sats, fee_sats=fee, address=overview.address, coins=coins,
            label=f'defitome-payout-{secrets.token_hex(8)}',
        )
    except IntegrityError as exc:
        raise LightningError('Your bitcoin is already on its way.') from exc
    try:
        step_payout(payout)
    except LightningError as exc:
        # It is saved, so the worker carries on.
        logger.warning('Payout %s has to wait: %s', payout.pk, exc)
    return payout


def step_payout(payout):
    advance(payout, {Payout.SENDING: _while_sending})


def _while_sending(payout):
    node = lnd.wallet_node()
    if node is None:
        raise LightningError('Payouts are not switched on for this site.')
    # The coins before the transactions: whatever spent a missing coin is then in the list.
    ready = {_name(coin) for coin in node.own_coins()}
    txid = next((item.get('tx_hash') for item in node.transactions() if item.get('label') == payout.label), None)
    if txid:
        _sent(payout, txid)
        return
    if not set(payout.coins) <= ready:
        # Something else used them, such as another payout or a new channel.
        if payout.attempted_at and timezone.now() < payout.attempted_at + ATTEMPT_PATIENCE:
            raise LightningError('Waiting to see whether the last attempt went out.')
        try:
            coins, fee = _choose(node, payout.sats, payout)
        except LightningError as exc:
            save(payout, error=str(exc))
            raise
        save(payout, coins=coins, fee_sats=fee, attempted_at=None)
    # An unclear attempt stays marked, also while others are refused.
    was_unclear = payout.attempted_at
    save(payout, attempted_at=timezone.now())
    try:
        txid = lnd.payout_node().send_coins(
            payout.address, payout.arrives, bitcoin.FEE_RATE, payout.coins, payout.label,
        )
    except lnd.LndRefused as exc:
        logger.warning('Payout %s was refused: %s', payout.pk, exc.detail)
        save(payout, attempted_at=was_unclear, error='The node could not send this yet. Trying again.')
        return
    _sent(payout, txid)


def _sent(payout, txid):
    save(payout, status=Payout.SENT, txid=txid, error='')
    # So that replacing the wallet warns about it, even before anyone has looked at the balance.
    BitcoinAddress.objects.filter(user=payout.user_id, address=payout.address).update(
        sats=F('sats') + payout.arrives,
    )
