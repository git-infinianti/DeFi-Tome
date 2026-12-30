"""The buyer's side: asking for a payment request, and collecting what was paid for.

The buyer's secret stays here until the asset is locked in a block. Showing it earlier would
let the seller keep the payment without delivering.
"""
import logging
import secrets
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

from django.utils import timezone

from Practice.chain import PracticeError, user_party
from Tome.rpc_client import BroadcastBlockedError, assert_broadcast_allowed, get_current_network_mode
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from . import chain, nostr, offers, relays, seller
from .errors import LightningError
from .models import LightningListing, LightningPurchase, LightningSale
from .steps import advance, save

logger = logging.getLogger(__name__)

# Blocks from now until the seller can take the asset back. The same in every EvrLight app.
TIMELOCK_BLOCKS = 100
# With less time than this left, collecting could fail after the secret is out.
MIN_BLOCKS_TO_COLLECT = 10
ASK_AGAIN = timedelta(seconds=30)
ASK_PATIENCE = timedelta(minutes=2)
# Longer than any honest seller needs. The payment could be stuck for this long.
MAX_HOLD_BLOCKS = 300


def _new_purchase(user, content, quantity):
    """A purchase with fresh keys and a fresh secret, not saved yet."""
    try:
        destination = user_party(user).change
    except PracticeError as exc:
        raise LightningError(str(exc)) from exc
    assert_broadcast_allowed('sendrawtransaction', get_current_network_mode())
    chain.asset_units(content['asset_name'])
    preimage = secrets.token_bytes(32)
    lock_key, lock_pubkey = chain.new_key()
    purchase = LightningPurchase(
        buyer=user, quantity=quantity, sats=offers.price_sats(content, quantity),
        evr_bundle=Decimal(str(content['evr_bundle_amount'])), asset_name=content['asset_name'],
        offer_id=content['offer_id'], payment_hash=sha256(preimage).hexdigest(), preimage=preimage.hex(),
        buyer_pubkey=lock_pubkey, lock_key=lock_key, refund_pubkey=content['pubkey'],
        timelock=chain.height() + TIMELOCK_BLOCKS, destination=destination,
    )
    purchase.lock_address = chain.lock_address(seller.script_of(purchase))
    return purchase


def buy_listing(user, listing, quantity):
    """Buy from someone who sells on this site."""
    listing = LightningListing.objects.get(pk=listing.pk)
    if listing.network_mode != get_current_network_mode():
        raise LightningError('This offer is on the other network.')
    if listing.seller_id == user.pk:
        raise LightningError('This is your own listing.')
    purchase = _new_purchase(user, offers.offer_content(listing), quantity)
    order = offers.parse_request(offers.request_message(purchase))
    purchase.sale = seller.accept_order(listing, order)
    purchase.evr_bundle = purchase.sale.evr_bundle
    purchase.invoice = purchase.sale.invoice
    purchase.invoice_expires_at = purchase.sale.invoice_expires_at
    purchase.status = LightningPurchase.WAITING
    purchase.save()
    return purchase


def buy_shared(user, shared_offer, quantity):
    """Buy from a seller who uses another EvrLight app. The seller is asked over the relays."""
    if shared_offer.network_mode != get_current_network_mode():
        raise LightningError('This offer is on the other network.')
    content = shared_offer.content
    if not content['asset_min_amount'] <= quantity <= content['asset_max_amount']:
        raise LightningError('The seller does not sell that quantity.')
    purchase = _new_purchase(user, content, quantity)
    purchase.seller_nostr_pubkey = shared_offer.author
    purchase.nostr_key = nostr.new_key()
    purchase.save()
    return purchase


def cancel(purchase):
    """Stop a purchase that has not been paid."""
    purchase.refresh_from_db()
    sale = purchase.sale
    if purchase.status not in (LightningPurchase.ASKING, LightningPurchase.WAITING):
        raise LightningError('This purchase can no longer be cancelled.')
    if sale:
        seller.cancel_sale(sale)
    # The worker keeps an eye on it. If it was paid after all, it is still delivered.
    LightningPurchase.objects.filter(
        pk=purchase.pk, status__in=(LightningPurchase.ASKING, LightningPurchase.WAITING),
    ).update(status=LightningPurchase.EXPIRED, error='You cancelled this purchase.', updated_at=timezone.now())
    purchase.refresh_from_db()


# ---------- Moving a purchase along ----------

def step_purchase(purchase):
    if purchase.sale_id and purchase.sale.is_open:
        try:
            seller.step_sale(purchase.sale)
        except LightningError as exc:
            # The seller's Lightning node may be away. Collecting does not depend on it.
            logger.info('Lightning sale %s has to wait: %s', purchase.sale_id, exc)
    advance(purchase, _HANDLERS)


def _while_asking(purchase):
    now = timezone.now()
    if now > purchase.created_at + ASK_PATIENCE:
        save(purchase, status=LightningPurchase.FAILED, error='The seller did not answer. They may be offline.')
        return
    messages = []
    if purchase.asked_at is None or now > purchase.asked_at + ASK_AGAIN:
        text = nostr.encrypt(purchase.nostr_key, purchase.seller_nostr_pubkey, offers.request_message(purchase))
        messages = [nostr.make_event(
            purchase.nostr_key, nostr.KIND_MESSAGE, text, [['p', purchase.seller_nostr_pubkey]],
        )]
    me = nostr.public_key(purchase.nostr_key)
    result = relays.exchange(messages, [{
        'kinds': [nostr.KIND_MESSAGE], 'authors': [purchase.seller_nostr_pubkey], '#p': [me], 'limit': 10,
    }])
    if result.accepted:
        save(purchase, asked_at=now)
    refusal = ''
    for event in result.events:
        if event['pubkey'] != purchase.seller_nostr_pubkey or event['kind'] != nostr.KIND_MESSAGE:
            continue
        try:
            kind, text = offers.parse_reply(nostr.decrypt(purchase.nostr_key, event['pubkey'], event['content']))
            if kind == 'error':
                refusal = refusal or f'The seller said: {text}'
                continue
            invoice = seller.check_invoice(text, purchase.payment_hash, purchase.sats)
            if invoice.min_final_cltv > MAX_HOLD_BLOCKS:
                raise LightningError('The seller could hold the payment for too long, so it is not shown.')
        except LightningError as exc:
            refusal = refusal or str(exc)
            continue
        expires = datetime.fromtimestamp(
            min(invoice.created_at + invoice.expiry_seconds, int(now.timestamp()) + 3600), tz=UTC,
        )
        save(purchase, status=LightningPurchase.WAITING, invoice=text, invoice_expires_at=expires, error='')
        return
    if refusal:
        save(purchase, status=LightningPurchase.FAILED, error=refusal)


def _find_lock(purchase):
    return chain.find_funding(purchase.lock_address, purchase.asset_name, purchase.quantity, purchase.evr_bundle)


def _while_waiting(purchase):
    funding = _find_lock(purchase)
    if funding:
        save(purchase, status=LightningPurchase.LOCKED, funding_txid=funding.txid, error='')
    elif purchase.sale_id and purchase.sale.status in (LightningSale.CANCELLING, LightningSale.CANCELLED):
        save(purchase, status=LightningPurchase.EXPIRED, error=purchase.sale.error)
    elif not purchase.spend_tx and chain.height() >= purchase.timelock:
        save(purchase, status=LightningPurchase.EXPIRED, error='The seller did not send the item in time.')


def _while_locked(purchase):
    funding = _find_lock(purchase)
    if funding is None:
        # Its block was replaced, or the seller took back the transaction before it was in one.
        save(purchase, status=LightningPurchase.WAITING, funding_txid='')
        return
    spend = chain.find_spend(funding)
    if spend:
        if spend.preimage_hex:
            save(purchase, status=LightningPurchase.COLLECTING, spend_txid=spend.txid)
        else:
            save(purchase, status=LightningPurchase.EXPIRED, error='The seller took the item back after the time limit.')
        return
    if funding.confirmations < chain.confirmations_needed(purchase.sats):
        return
    # Once the secret is out, collecting is the only way forward, however late it is.
    if not purchase.spend_tx and chain.height() > purchase.timelock - MIN_BLOCKS_TO_COLLECT:
        save(purchase, status=LightningPurchase.EXPIRED, error='It was too late to collect the item safely.')
        return
    built = chain.build_collect(
        funding, purchase.asset_name, purchase.quantity, seller.script_of(purchase), purchase.lock_key,
        purchase.preimage, purchase.destination, evr_to=_home_of_evr(purchase),
    )
    assert_broadcast_allowed('sendrawtransaction', get_current_network_mode())
    save(
        purchase, status=LightningPurchase.COLLECTING, funding_txid=funding.txid, spend_tx=built['signed'],
        spend_txid=built['txid'],
    )
    _send(purchase)


def _home_of_evr(purchase):
    """Where the EVR on the lock goes, less the fee. The seller's offer paid it, if that is held by this site."""
    hold = purchase.sale.listing.hold if purchase.sale_id else None
    return hold.vault.address if hold else purchase.destination


def _send(purchase):
    try:
        chain.submit(purchase.spend_tx)
    except BroadcastUncertain:
        pass
    except (TransactionRejected, BroadcastBlockedError) as exc:
        logger.warning('Lightning purchase %s: collecting was refused: %s', purchase.pk, exc)
        save(purchase, status=LightningPurchase.LOCKED, error='The network has not accepted the delivery yet. Trying again.')


def _while_collecting(purchase):
    count = chain.confirmations(purchase.spend_txid)
    if count:
        save(purchase, status=LightningPurchase.COMPLETED, error='')
    elif count is None:
        funding = _find_lock(purchase)
        if funding and purchase.spend_tx and chain.find_spend(funding) is None:
            _send(purchase)
        else:
            save(purchase, status=LightningPurchase.LOCKED)


def _after_expiry(purchase):
    """A payment made at the last moment still counts: bring the purchase back when the asset is locked."""
    funding = _find_lock(purchase)
    if (
        funding and chain.find_spend(funding) is None
        and chain.height() <= purchase.timelock - MIN_BLOCKS_TO_COLLECT
    ):
        save(purchase, status=LightningPurchase.LOCKED, funding_txid=funding.txid, error='')


_HANDLERS = {
    LightningPurchase.ASKING: _while_asking,
    LightningPurchase.WAITING: _while_waiting,
    LightningPurchase.LOCKED: _while_locked,
    LightningPurchase.COLLECTING: _while_collecting,
}


def recheck(purchase):
    advance(purchase, {LightningPurchase.EXPIRED: _after_expiry, **_HANDLERS})
