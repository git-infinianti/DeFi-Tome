"""Bitcoin that the site's Lightning node received for sellers, and paying it out.

Someone who sells without a Lightning node of their own is paid through the site's. The site then
owes them that bitcoin until they move it to the bitcoin address in their wallet. The balance is
worked out from finished sales, less the site's part for running the node, and payouts each time, so there is no number that could drift.

A payout is a raw transaction: we choose the coins, the node signs, we check and save the result, and
only then is it sent. Every new attempt sends the same transaction, so nobody can be paid twice.
"""
import logging
import math
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import IntegrityError
from django.db.models import F, Sum
from django.utils import timezone

from . import bitcoin, lnd
from .errors import LightningError
from .models import BitcoinAddress, LightningNode, LightningSale, Payout
from .steps import advance, save

logger = logging.getLogger(__name__)

# Below this, the network fee would take too large a part.
MIN_PAYOUT = 1000
# Virtual bytes of a transaction with its payment and change, and of each coin in it. Rounded up.
BASE_SIZE, COIN_SIZE = 74, 69
# The node keeps the coins of a signed payment aside for ten minutes. After this, missing means spent.
SIGN_AGAIN_AFTER = timedelta(hours=1)
SHORT_OF_COINS = 'The site does not have enough coins ready to send this right now. The bitcoin is still yours.'


# ---------- Who has what ----------

def _total(records):
    return records.aggregate(total=Sum('sats'))['total'] or 0


def _for_sellers(sales):
    return sales.aggregate(total=Sum(F('sats') - F('upkeep_sats')))['total'] or 0


def upkeep_percent(user, node):
    """What the site keeps of a person's sales. Nothing when it doesn't hold their bitcoin."""
    return settings.LIGHTNING_UPKEEP_PERCENT if is_held(user, node) else Decimal(0)


def upkeep(listing, sats):
    """The site's part of a payment, rounded up to whole sats."""
    return math.ceil(sats * listing.upkeep_percent / 100)


def is_held(user, node):
    """Whether the site receives the bitcoin for this person and owes it to them."""
    return node is not None and not user.is_staff and lnd.is_site_node(node)


def _earned():
    # Real and test bitcoin are never added up: each network has its own node and its own balances.
    return LightningSale.objects.here().filter(is_held_by_site=True, status=LightningSale.COMPLETED)


def balance(user):
    """The sats this site holds for a person, without what is already being paid out."""
    return _for_sellers(_earned().filter(listing__seller=user)) - _total(Payout.objects.here().filter(user=user))


def owed():
    """The sats on the site's node that belong to sellers."""
    return _for_sellers(_earned()) - _total(Payout.objects.here().filter(status=Payout.SENT))


# ---------- Paying out ----------

def _name(coin):
    return f'{coin.txid}:{coin.index}'


def _choose(node, sats, rate, payout=None):
    """The fewest coins of the node that pay for this, and the network fee.

    The rest has to be large enough to come back as change. Otherwise the site would pay for it.
    """
    others = Payout.objects.here().filter(status=Payout.SENDING).exclude(pk=payout and payout.pk)
    taken = {name for names in others.values_list('coins', flat=True) for name in names}
    coins = [coin for coin in node.own_coins() if _name(coin) not in taken]
    if sum(coin.sats for coin in coins) < sats + node.reserve():
        raise LightningError(SHORT_OF_COINS)
    coins = sorted(coins, key=lambda coin: -coin.sats)[:bitcoin.MAX_INPUTS]
    total = 0
    for count, coin in enumerate(coins, 1):
        total += coin.sats
        fee = rate * (BASE_SIZE + COIN_SIZE * count)
        if total >= sats + bitcoin.DUST:
            if sats - fee < bitcoin.DUST:
                raise LightningError('The network fee is too high for this amount right now.')
            return [_name(coin) for coin in coins[:count]], fee
    raise LightningError(SHORT_OF_COINS)


def payout_fee(sats):
    """The network fee for moving this much right now."""
    lnd.payout_node()  # refuses when payouts are off
    return _choose(lnd.wallet_node(), sats, bitcoin.current_fee_rate())[1]


def page_context(user):
    """What the site holds for someone and what moving it to their wallet costs, for showing on a page."""
    sats, fee, problem = balance(user), None, ''
    if sats >= MIN_PAYOUT:
        try:
            fee = payout_fee(sats)
        except LightningError as exc:
            problem = str(exc)
    return {
        'balance': sats,
        'payout_fee': fee,
        'payout_arrives': sats - (fee or 0),
        'payout_problem': problem,
        'payouts': user.bitcoin_payouts.here()[:60],
        'min_payout': MIN_PAYOUT,
        'has_own_node': LightningNode.objects.here().filter(user=user).exists(),
    }


def pay_out(user, agreed_fee):
    """Send everything the site holds for a person to their own bitcoin address, for at most this fee."""
    # In this order: a payout that is saved after the count takes our number, so ours is refused.
    number = Payout.objects.here().filter(user=user).count() + 1
    sats = balance(user)
    if sats < MIN_PAYOUT:
        raise LightningError(f'You can move bitcoin to your wallet from {MIN_PAYOUT:,} sats.')
    lnd.payout_node()  # refuses when payouts are off
    lnd.check_sending()
    overview = bitcoin.overview(user)
    if not overview.is_synced:
        raise LightningError('The node is still catching up with the Bitcoin network. Try again when it is done.')
    coins, fee = _choose(lnd.wallet_node(), sats, bitcoin.current_fee_rate())
    if fee > agreed_fee:
        raise LightningError(f'The network fee is {fee:,} sats now. Look at the new amount and try again.')
    try:
        payout = Payout.objects.create(
            user=user, number=number, sats=sats, fee_sats=fee, address=overview.address, coins=coins,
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
    if payout.raw_tx and _is_out(node, payout):
        return
    lnd.check_sending()
    if not payout.raw_tx or _coins_are_gone(node, payout):
        _sign(node, payout)
    try:
        node.publish(bytes.fromhex(payout.raw_tx))
    except lnd.LndRefused as exc:
        logger.warning('Payout %s was refused: %s', payout.pk, exc.detail)
        save(payout, error='The Bitcoin network did not accept this yet. Trying again.')
        return
    _sent(payout)


def _is_out(node, payout):
    if any(item.get('tx_hash') == payout.txid for item in node.transactions()):
        _sent(payout)
        return True
    return False


def _coins_are_gone(node, payout):
    """Whether something else, such as a new channel, spent the coins, so that our transaction never can."""
    if timezone.now() < payout.signed_at + SIGN_AGAIN_AFTER:
        return False
    if set(payout.coins) <= {_name(coin) for coin in node.own_coins()}:
        return False
    # Looked up after the coins: if it was our own transaction that spent them, it is in the list by now.
    return not any(item.get('tx_hash') == payout.txid for item in node.transactions())


def _agreed_rate(payout):
    """The fee rate that the fee of a payout was worked out with."""
    return payout.fee_sats // (BASE_SIZE + COIN_SIZE * len(payout.coins))


def _sign(node, payout):
    try:
        ready = {_name(coin) for coin in node.own_coins()}
        if not set(payout.coins) <= ready:
            # At the rate they agreed to, also when it has gone up since.
            coins, fee = _choose(node, payout.sats, _agreed_rate(payout), payout)
            save(payout, coins=coins, fee_sats=fee, raw_tx='', txid='', signed_at=None)
        raw = lnd.payout_node().signed_payment(payout.address, payout.arrives, _agreed_rate(payout), payout.coins)
        txid, outputs = bitcoin.read_transaction(raw)
        if (payout.arrives, bitcoin.output_script(payout.address, node.info().network)) not in outputs:
            raise LightningError('The node signed something else.')
    except LightningError as exc:
        logger.warning('Payout %s could not be signed: %s', payout.pk, getattr(exc, 'detail', '') or exc)
        save(payout, error='The node could not prepare this yet. Trying again.')
        raise
    save(payout, raw_tx=raw.hex(), txid=txid, signed_at=timezone.now(), error='')


def _sent(payout):
    save(payout, status=Payout.SENT, error='')
    # So that replacing the wallet warns about it, even before anyone has looked at the balance.
    BitcoinAddress.objects.filter(user=payout.user_id, address=payout.address).update(
        sats=F('sats') + payout.arrives,
    )
