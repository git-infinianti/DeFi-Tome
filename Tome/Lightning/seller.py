"""The seller's side: offers, orders, and getting paid.

The order of things protects both sides. The buyer's payment is held first. Then the asset is
locked for the buyer. Collecting it shows the secret, and only the secret lets the seller keep
the payment. If the buyer never collects, the asset comes back and so does the payment.
"""
import logging
import math
import secrets
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Sum
from django.utils import timezone

from DeFi import holds
from DeFi.models import OfferHold, SwapFundingLock
from Practice.chain import PracticeError, balance, user_addresses, user_party
from Tome.rpc_client import NETWORK_MAINNET, BroadcastBlockedError, assert_broadcast_allowed, get_current_network_mode
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from . import bolt11, chain, earnings, lnd, nostr, offers
from .errors import LightningError
from .models import LightningListing, LightningSale
from .steps import FREE, advance, new_lease, save

logger = logging.getLogger(__name__)

EVR_BUNDLE = Decimal('1')
# Between two people on this site. It pays for collecting, and what is left returns to the held offer.
LOCAL_BUNDLE = Decimal('0.5')
# What sending the asset costs at most, on top of the EVR that goes along.
FEE_ALLOWANCE = chain.FEE_ALLOWANCE
INVOICE_SECONDS = 300
# Bitcoin blocks for which the payment can be held. About ten hours.
HOLD_BLOCKS = 60
# How far ahead the buyer may set the block from which the asset can be taken back.
MIN_TIMELOCK_AHEAD, MAX_TIMELOCK_AHEAD = 60, 130
# With less time than this left, the asset is not locked at all.
MIN_BLOCKS_TO_LOCK = 50
# LND returns a held payment 18 blocks before it runs out.
LND_RESERVE_BLOCKS = 20
REFUND_DELAY_BLOCKS = 10
# How long to keep trying to lock the asset once the payment is held.
LOCK_PATIENCE = timedelta(minutes=10)
MAX_UNPAID_PER_LISTING = 5
# For one buyer from another app.
MAX_UNPAID_PER_BUYER = 2
# By then a Lightning node has sent back any payment on its own, even if it no longer answers here.
NODE_PATIENCE = timedelta(days=1)
BALANCE_CACHE_SECONDS = 15
TEST_PREFIXES, REAL_PREFIXES = ('tb', 'tbs', 'bcrt'), ('bc',)


def is_mainnet():
    return get_current_network_mode() == NETWORK_MAINNET


# ---------- Offers ----------

def _new_offer():
    return {'offer_id': secrets.token_hex(32), 'refund_key': chain.new_key()[0]}


def _holding(user, asset):
    """What a person can still sell of an asset: without what other trades already need."""
    try:
        held = balance(user_addresses(user), asset)
    except PracticeError as exc:
        raise LightningError(str(exc)) from exc
    promised = LightningSale.objects.here().filter(
        listing__seller=user, listing__hold=None, asset_name=asset, status=LightningSale.WAITING,
    ).aggregate(total=Sum('quantity'))['total'] or 0
    locked = SwapFundingLock.objects.filter(
        user=user, token_symbol=asset, status='locked', swap_offer__network_mode=get_current_network_mode(),
    ).aggregate(total=Sum('amount'))['total'] or 0
    return max(0, int(held - promised - locked))


def _left(listing):
    """What a listing can still sell: what waits at its address, without what unpaid orders already need."""
    if listing.hold is None:
        return _holding(listing.seller, listing.asset_name)
    if listing.hold.status != OfferHold.OPEN:
        return 0
    try:
        held = holds.held(listing.hold, listing.asset_name)
    except PracticeError as exc:
        raise LightningError(str(exc)) from exc
    promised = listing.sales.filter(status=LightningSale.WAITING).aggregate(total=Sum('quantity'))['total'] or 0
    return max(0, int(held - promised))


def _check_evr(listing, bundle):
    """Each sale takes some EVR along: first what is held with the offer, then from the seller's wallet."""
    unpaid = LightningSale.objects.here().filter(listing__seller=listing.seller, status=LightningSale.WAITING)
    needed = sum((sale.evr_bundle + FEE_ALLOWANCE for sale in unpaid), bundle + FEE_ALLOWANCE)
    try:
        ready = balance(user_addresses(listing.seller), 'EVR')
        if listing.hold:
            ready += holds.held(listing.hold, 'EVR')
    except PracticeError as exc:
        raise LightningError(str(exc)) from exc
    if ready < needed:
        raise LightningError(f'The seller needs {needed} EVR to send this and has {ready.normalize():f} EVR.')


def _left_key(listing):
    return f'lightning-left-{listing.pk}'


def known_left(listing):
    """What sellable() last said, or None. Never asks the network."""
    return cache.get(_left_key(listing))


def sellable(listing):
    """How many are left to sell, for showing on a page. Orders are checked against the network itself."""
    if not listing.is_active:
        return 0
    key = _left_key(listing)
    left = cache.get(key)
    if left is None:
        left = _left(listing)
        cache.set(key, left, BALANCE_CACHE_SECONDS)
    return left


def price(listing, quantity):
    """The whole price in sats: the items, 1 sat for the EVR that comes along and 1 sat that EvrLight needs."""
    return offers.price_sats(offers.offer_content(listing), quantity)


def _whole(value, label):
    if type(value) is not int or value < 1:
        raise LightningError(f'{label} must be a whole number, 1 or more.')
    return value


def _sellers_node(user):
    node = lnd.node_for(user)
    if node is None:
        raise LightningError('There is no Lightning node to receive the bitcoin on this network yet.')
    return node


def _check_room(node, sats):
    """Refuse an order that the site's node has no room to receive. The buyer's payment would only fail."""
    watcher = lnd.wallet_node() if lnd.is_site_node(node) else None
    if watcher is None:
        return
    try:
        room = watcher.funds()[1]
    except LightningError:
        return
    if room < sats:
        raise LightningError('This site cannot receive that much bitcoin right now. Try a smaller number, or later.')


def create_listing(user, asset_name, price_sats, min_quantity, max_quantity, note='', is_shared=False, total=None):
    """Put total of an asset up for sale. They and some EVR move from the seller's wallet to an address of the site."""
    total = max_quantity if total is None else total
    asset = chain.check_asset_name(asset_name, shared=is_shared)
    _whole(price_sats, 'The price')
    _whole(min_quantity, 'The smallest quantity')
    _whole(max_quantity, 'The largest quantity')
    if min_quantity > max_quantity:
        raise LightningError('The smallest quantity cannot be more than the largest.')
    if _whole(total, 'The number for sale') < max_quantity:
        raise LightningError('One sale cannot be larger than the number you put up for sale.')
    if '#' in asset and total != 1:
        raise LightningError('There is only one of this item, so the quantity must be 1.')
    assert_broadcast_allowed('sendrawtransaction', get_current_network_mode())
    chain.asset_units(asset)
    chain.check_spent_index(user_addresses(user), asset)
    held = _holding(user, asset)
    if held < total:
        raise LightningError(f'You have {held} {asset} to sell. Choose a number up to that.')
    node = _sellers_node(user)
    lnd.check_node(node)
    listing = LightningListing(
        seller=user, asset_name=asset, price_sats=price_sats, min_quantity=min_quantity, max_quantity=max_quantity,
        evr_bundle=EVR_BUNDLE, upkeep_percent=earnings.upkeep_percent(user, node), note=note.strip()[:280], is_shared=is_shared, nostr_key=nostr.new_key(), **_new_offer(),
    )
    price(listing, max_quantity)  # refuses a total that is too large
    try:
        holds.check(user, asset, total)
        with transaction.atomic():
            listing.hold = holds.new_hold(user, asset, Decimal(total))
            listing.save()
        try:
            holds.deposit(listing.hold)
        except PracticeError:
            # Nothing was sent, and nobody has seen this listing yet.
            listing.delete()
            raise
    except PracticeError as exc:
        raise LightningError(str(exc)) from exc
    return listing


def end_listing(listing, reason=''):
    """Take a listing down. A sale that is under way still finishes."""
    LightningListing.objects.filter(pk=listing.pk, status=LightningListing.STATUS_ACTIVE).update(
        status=LightningListing.STATUS_ENDED, ended_reason=reason[:255], updated_at=timezone.now(),
    )
    listing.refresh_from_db()


def _end_if_sold_out(listing):
    if not listing.is_active or listing.sales.filter(status__in=LightningSale.OPEN_STATUSES).exists():
        return
    try:
        left = _left(listing)
    except LightningError:
        return
    if left < listing.min_quantity:
        end_listing(listing, 'Sold out')
        holds.try_step(listing.hold)


# ---------- Taking an order ----------

def accept_order(listing, order, buyer_nostr_pubkey=''):
    """Check an order and make its payment request. The asset stays with the seller until the payment is held.

    order: what offers.parse_request returns. It may come from a stranger.
    """
    listing = LightningListing.objects.select_related('seller', 'hold__vault').get(pk=listing.pk)
    known = LightningSale.objects.filter(payment_hash=order['hash']).first()
    if known:
        # The same order again, because the answer got lost. It must not become a second sale.
        same = (known.listing_id, known.offer_id, known.buyer_nostr_pubkey, known.lock_address)
        if known.invoice and known.status == LightningSale.WAITING and buyer_nostr_pubkey and same == (
            listing.pk, order['offer_id'], buyer_nostr_pubkey, order['script_address'],
        ):
            return known
        raise LightningError('This order was already used. Start a new one.')
    if not listing.is_active or not listing.seller.is_active or listing.network_mode != get_current_network_mode():
        raise LightningError('This is not for sale any more.')
    if order['offer_id'] != listing.offer_id:
        raise LightningError('Someone else was just ahead of you. Look again and retry.')
    quantity = order['asset_amount']
    if not listing.min_quantity <= quantity <= listing.max_quantity:
        raise LightningError(f'You can buy {listing.min_quantity} to {listing.max_quantity} at a time.')
    assert_broadcast_allowed('sendrawtransaction', get_current_network_mode())
    refund_pubkey = chain.public_key(listing.refund_key)
    if order['pubkey'] == refund_pubkey:
        raise LightningError('That request has no valid key.')
    if not MIN_TIMELOCK_AHEAD <= order['timelock'] - chain.height() <= MAX_TIMELOCK_AHEAD:
        raise LightningError('The time limit of this order does not fit. Start a new one.')
    script = chain.lock_script(order['hash'], order['pubkey'], refund_pubkey, order['timelock'])
    address = chain.lock_address(script)
    if address != order['script_address']:
        raise LightningError('The lock address of this order is not right.')
    chain.asset_units(listing.asset_name)
    chain.check_spent_index(user_addresses(listing.seller), listing.asset_name)
    unpaid = listing.sales.filter(status=LightningSale.WAITING)
    if buyer_nostr_pubkey and unpaid.filter(buyer_nostr_pubkey=buyer_nostr_pubkey).count() >= MAX_UNPAID_PER_BUYER:
        raise LightningError('Pay for your other orders first.')
    if unpaid.count() >= MAX_UNPAID_PER_LISTING:
        raise LightningError('Several people are buying this right now. Try again in a few minutes.')
    if _left(listing) < quantity:
        raise LightningError('There are not that many left right now.')
    # A buyer from another app keeps the EVR that comes along, as that offer says. Here it returns to the offer.
    bundle = LOCAL_BUNDLE if listing.hold and not buyer_nostr_pubkey else listing.evr_bundle
    _check_evr(listing, bundle)
    sats = price(listing, quantity)
    node = _sellers_node(listing.seller)
    lnd.check_node(node)
    _check_room(node, sats)
    details, is_held = node.details(), earnings.is_held(listing.seller, node)

    try:
        with transaction.atomic():
            # Each offer is good for one sale. Whoever changes it first has the sale.
            if not LightningListing.objects.filter(
                pk=listing.pk, offer_id=listing.offer_id, status=LightningListing.STATUS_ACTIVE,
            ).update(**_new_offer(), published_at=None, updated_at=timezone.now()):
                raise LightningError('Someone else was just ahead of you. Look again and retry.')
            sale = LightningSale.objects.create(
                network_mode=listing.network_mode, listing=listing, quantity=quantity, sats=sats, evr_bundle=bundle,
                asset_name=listing.asset_name, offer_id=order['offer_id'], payment_hash=order['hash'],
                buyer_pubkey=order['pubkey'], refund_pubkey=refund_pubkey, refund_key=listing.refund_key,
                timelock=order['timelock'], lock_address=address, buyer_nostr_pubkey=buyer_nostr_pubkey,
                invoice_expires_at=timezone.now() + timedelta(seconds=INVOICE_SECONDS),
                node_url=details['url'], node_macaroon=details['macaroon_hex'],
                node_certificate=details['certificate_pem'], node_is_private=details['allow_private'],
                is_held_by_site=is_held, upkeep_sats=earnings.upkeep(listing, sats) if is_held else 0,
                # Ours until the invoice is made, so that nobody takes its absence for a cancelled sale.
                **new_lease(),
            )
    except IntegrityError as exc:
        raise LightningError('This order was already used. Start a new one.') from exc

    try:
        invoice = node.add_hold_invoice(
            sale.payment_hash, sats, f'{quantity} {listing.asset_name} on Evrmore' + ('' if is_mainnet() else ' testnet'),
            INVOICE_SECONDS, HOLD_BLOCKS,
        )
        check_invoice(invoice, sale.payment_hash, sats)
    except LightningError as exc:
        # Nobody has seen this invoice, so nobody can pay it.
        save(sale, status=LightningSale.CANCELLED, error=str(exc), **FREE)
        raise
    save(sale, invoice=invoice, **FREE)
    return sale


def check_invoice(text, payment_hash, sats):
    """An invoice must ask for exactly this trade, in the bitcoin of this network. Returns what it says."""
    invoice = bolt11.decode(text)
    if invoice.network_prefix not in (REAL_PREFIXES if is_mainnet() else TEST_PREFIXES):
        kind = 'test' if is_mainnet() else 'real'
        raise LightningError(f'The payment request asks for {kind} bitcoin, so it is not shown.')
    if invoice.payment_hash != payment_hash or invoice.sats != sats:
        raise LightningError('The payment request does not match this purchase, so it is not shown.')
    return invoice


# ---------- Moving a sale along ----------

def script_of(record):
    return chain.lock_script(record.payment_hash, record.buyer_pubkey, record.refund_pubkey, record.timelock)


def step_sale(sale):
    changed_from = sale.status
    done = advance(sale, _HANDLERS)
    if done and sale.status != changed_from and not sale.is_open:
        sale.listing.refresh_from_db()
        _end_if_sold_out(sale.listing)


def cancel_sale(sale):
    """Call off a sale for the buyer. Refused once the payment has arrived."""
    try:
        if not advance(sale, {LightningSale.WAITING: _cancel_unpaid, LightningSale.CANCELLING: _while_cancelling}):
            raise LightningError('This purchase is being worked on right now. Try again in a moment.')
    except LightningError:
        # Once it says so, nothing is sent any more. The worker tells the Lightning node later.
        if sale.status != LightningSale.CANCELLING:
            raise
    if sale.status not in (LightningSale.CANCELLING, LightningSale.CANCELLED):
        raise LightningError('Your payment has arrived, so the item is on its way.')


def recheck_sale(sale):
    """Look after a cancelled sale whose item turned up on the lock after all."""
    advance(sale, {LightningSale.CANCELLED: _after_cancelling, **_HANDLERS})


def _node(sale):
    """The node that holds the payment. If the seller still uses it, with the newest access to it."""
    pinned = lnd.LndClient(
        sale.node_url, sale.node_macaroon, sale.node_certificate, allow_private=sale.node_is_private,
    )
    try:
        current = lnd.node_for(sale.listing.seller)
    except LightningError:
        current = None
    return current if current and current.place == pinned.place else pinned


def _node_is_gone(sale):
    return timezone.now() > sale.invoice_expires_at + NODE_PATIENCE


def _give_up(sale, reason):
    """Send the payment back. Only for a sale whose asset is not locked.

    Saved before the node is told, so that nobody can lock the asset for a payment that is gone.
    """
    save(sale, status=LightningSale.CANCELLING, error=reason)


def _cancel_unpaid(sale):
    invoice = _node(sale).lookup(sale.payment_hash)
    if invoice and invoice.state not in ('OPEN', 'CANCELED'):
        raise LightningError('Your payment has arrived, so the item is on its way.')
    _give_up(sale, 'The buyer cancelled.')


def _while_cancelling(sale):
    _return_payment(sale, status=LightningSale.CANCELLED)


def _return_payment(sale, **changes):
    try:
        _node(sale).cancel(sale.payment_hash)
    except lnd.LndRefused:
        changes = {'status': LightningSale.ATTENTION, 'error': 'The payment was accepted outside this site.'}
    except LightningError:
        if not _node_is_gone(sale):
            raise
    save(sale, **changes)


def _after_cancelling(sale):
    if sale.funding_txid and chain.confirmations(sale.funding_txid) is not None:
        save(sale, status=LightningSale.LOCKED)


def _is_safe_to_lock(sale, invoice):
    """Whether the payment is held for longer than the buyer has to collect, with room to spare."""
    left = sale.timelock - chain.height()
    if left < MIN_BLOCKS_TO_LOCK:
        return False
    blocks = left + REFUND_DELAY_BLOCKS + chain.confirmations_needed(sale.sats)
    # Evrmore makes ten blocks for each Bitcoin block. Allow for twice that speed on the Bitcoin side.
    needed = LND_RESERVE_BLOCKS + math.ceil(blocks / 10 * 2)
    return invoice.accept_height_expiry - invoice.height >= needed


def _while_waiting(sale):
    try:
        invoice = _node(sale).lookup(sale.payment_hash)
    except LightningError:
        if not _node_is_gone(sale):
            raise
        invoice = None
    if invoice is None or invoice.state == 'CANCELED':
        save(sale, status=LightningSale.CANCELLED, error='The payment did not arrive in time.')
    elif invoice.state == 'OPEN':
        if timezone.now() > sale.invoice_expires_at + timedelta(minutes=1):
            _give_up(sale, 'The payment did not arrive in time.')
    elif invoice.state == 'ACCEPTED':
        _lock_asset(sale, invoice)
    else:
        save(sale, status=LightningSale.ATTENTION, error='The payment was accepted outside this site.')


def _lock_asset(sale, invoice):
    if invoice.sats != sale.sats or not _is_safe_to_lock(sale, invoice):
        _give_up(sale, 'There was not enough time left to send the item safely. The payment went back.')
        return
    try:
        assert_broadcast_allowed('sendrawtransaction', get_current_network_mode())
        built = chain.build_funding(
            sale.listing.seller, sale.lock_address, sale.asset_name, sale.quantity, sale.evr_bundle,
            hold=sale.listing.hold,
        )
    except (LightningError, BroadcastBlockedError) as exc:
        if timezone.now() > sale.invoice_expires_at + LOCK_PATIENCE:
            _give_up(sale, f'The item could not be sent, so the payment went back. {exc}')
        else:
            save(sale, error=str(exc))
        return
    # Saved first. If this stops here, the next step sends the very same transaction.
    save(
        sale, status=LightningSale.SENDING, funding_tx=built['signed'], funding_txid=built['txid'], error='',
    )
    _send_asset(sale, is_first=True)


def _send_asset(sale, is_first=False):
    try:
        chain.submit(sale.funding_tx)
    except BroadcastUncertain:
        logger.warning('Lightning sale %s: unknown whether %s was sent.', sale.pk, sale.funding_txid)
    except (TransactionRejected, BroadcastBlockedError) as exc:
        logger.warning('Lightning sale %s: %s was refused: %s', sale.pk, sale.funding_txid, exc)
        # Only a first attempt is surely nowhere. An earlier one may still turn up in a block.
        if not is_first or chain.confirmations(sale.funding_txid) is not None:
            return
        reason = 'The network did not accept the item.'
        if timezone.now() > sale.invoice_expires_at + LOCK_PATIENCE:
            _give_up(sale, f'{reason} The payment went back.')
        else:
            # Often another sale has just used the same coins. The next attempt picks others.
            save(sale, status=LightningSale.WAITING, funding_tx='', funding_txid='', error=f'{reason} Trying again.')


def _while_sending(sale):
    if chain.confirmations(sale.funding_txid) is not None:
        save(sale, status=LightningSale.LOCKED)
        return
    if chain.height() >= sale.timelock + REFUND_DELAY_BLOCKS:
        _give_up(sale, 'The item was never sent. The payment went back.')
        return
    invoice = _node(sale).lookup(sale.payment_hash)
    if invoice and invoice.state == 'ACCEPTED' and _is_safe_to_lock(sale, invoice):
        _send_asset(sale)


def _find_lock(sale):
    # Our own transaction, and no other. The buyer could have put something on the lock as well.
    return chain.read_funding(
        sale.funding_txid, sale.lock_address, sale.asset_name, sale.quantity, sale.evr_bundle,
    )


def _while_locked(sale):
    funding = _find_lock(sale)
    if funding is None:
        if chain.confirmations(sale.funding_txid) is None:
            save(sale, status=LightningSale.SENDING)
        return
    spend = chain.find_spend(funding)
    if spend and spend.preimage_hex:
        _collected(sale, spend.preimage_hex)
    elif spend:
        save(sale, status=LightningSale.REFUNDING, spend_txid=spend.txid)
    elif chain.height() >= sale.timelock + REFUND_DELAY_BLOCKS:
        # Back to where it was sold from. If the offer has ended by then, it goes on to the seller's wallet.
        hold = sale.listing.hold
        home = hold.vault.address if hold else user_party(sale.listing.seller).change
        built = chain.build_refund(
            funding, sale.asset_name, sale.quantity, script_of(sale), sale.refund_key, sale.timelock, home,
        )
        save(sale, status=LightningSale.REFUNDING, spend_tx=built['signed'], spend_txid=built['txid'])
        _send_refund(sale)


def _send_refund(sale):
    try:
        chain.submit(sale.spend_tx)
    except BroadcastUncertain:
        pass
    except (TransactionRejected, BroadcastBlockedError) as exc:
        # The buyer may have collected at the last moment. Look again, and make a new one if not.
        logger.warning('Lightning sale %s: taking the asset back was refused: %s', sale.pk, exc)
        save(sale, status=LightningSale.LOCKED, error='Taking the item back did not work yet. Trying again.')


def _while_refunding(sale):
    funding = _find_lock(sale)
    spend = chain.find_spend(funding) if funding else None
    if spend and spend.preimage_hex:
        _collected(sale, spend.preimage_hex)
    elif spend is None:
        if funding and sale.spend_tx:
            _send_refund(sale)
        else:
            save(sale, status=LightningSale.LOCKED)
    elif spend.confirmations >= chain.confirmations_needed(sale.sats):
        # Only now. Before, the buyer could still collect, and the payment would be gone.
        _return_payment(sale, status=LightningSale.REFUNDED, error='')


def _collected(sale, preimage):
    save(sale, status=LightningSale.SETTLING, preimage=preimage)
    _while_settling(sale)


def _while_settling(sale):
    try:
        _node(sale).settle(sale.preimage)
    except lnd.LndRefused as exc:
        logger.error('Lightning sale %s: the payment could not be accepted: %s', sale.pk, exc.detail)
        save(sale, status=LightningSale.ATTENTION, error='The buyer has the item, but the payment had already gone back.')
        return
    except LightningError:
        if not _node_is_gone(sale):
            raise
        save(
            sale, status=LightningSale.ATTENTION,
            error='The buyer has the item, but the site did not get the payment. Ask the person who runs it.'
            if sale.is_held_by_site else
            'The buyer has the item, but your Lightning node did not confirm the payment. Look for it there.',
        )
        return
    save(sale, status=LightningSale.COMPLETED, error='')


_HANDLERS = {
    LightningSale.WAITING: _while_waiting,
    LightningSale.SENDING: _while_sending,
    LightningSale.LOCKED: _while_locked,
    LightningSale.REFUNDING: _while_refunding,
    LightningSale.SETTLING: _while_settling,
    LightningSale.CANCELLING: _while_cancelling,
}
