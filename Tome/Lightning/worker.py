"""The work that goes on when nobody has a page open.

`manage.py runserver` and scripts/public_site.py run this in the background. Elsewhere, start
`manage.py run_lightning`. Two at once do no harm: only one of them works at a time.
"""
import json
import logging
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta

from django.core.cache import cache
from django.db import DatabaseError, close_old_connections
from django.db.models import Q
from django.utils import timezone

from Tome.rpc_client import NETWORK_TESTNET, BroadcastBlockedError, using_network_mode

from . import buyer, earnings, nostr, offers, relays, seller
from .errors import LightningError
from .models import LightningListing, LightningPurchase, LightningSale, Payout, SharedOffer, WorkerState

logger = logging.getLogger(__name__)

PAUSE_SECONDS = 8
LEASE = timedelta(seconds=60)
PUBLISH_AGAIN = timedelta(minutes=5)
READ_OFFERS_SECONDS = 45
# A buyer waits two minutes for an answer, so an older order is not worth answering.
ORDER_LIFETIME = timedelta(minutes=5)
OFFER_LIFETIME = timedelta(minutes=15)
CLOSED_STATUSES = ('offer_taken', 'offer_withdrawn', 'buyer_invoice_paid', 'buyer_invoice_settled', 'purchase_delivered')
MAX_KEYS_PER_FILTER = 200
WATCH_AFTER_CANCELLING = timedelta(days=2)


def run_once():
    """Move every open trade along, then exchange news with the relays."""
    with using_network_mode(NETWORK_TESTNET):
        for sale in LightningSale.objects.filter(status__in=LightningSale.OPEN_STATUSES).order_by('id'):
            _try(seller.step_sale, sale)
        for purchase in LightningPurchase.objects.filter(status__in=LightningPurchase.OPEN_STATUSES).order_by('id'):
            _try(buyer.step_purchase, purchase)
        for payout in Payout.objects.filter(status__in=Payout.OPEN_STATUSES).order_by('id'):
            _try(earnings.step_payout, payout)
        # A transaction that was given up can still turn up in a block. The item must come back then.
        given_up = LightningSale.objects.filter(
            status=LightningSale.CANCELLED, updated_at__gte=timezone.now() - WATCH_AFTER_CANCELLING,
        ).exclude(funding_txid='')
        for sale in given_up:
            _try(seller.recheck_sale, sale)
        late = LightningPurchase.objects.filter(
            status=LightningPurchase.EXPIRED, created_at__gte=timezone.now() - timedelta(hours=6),
        ).exclude(invoice='').filter(Q(sale=None) | Q(sale__status__in=LightningSale.OPEN_STATUSES))
        for purchase in late:
            _try(buyer.recheck, purchase)
        if relays.is_configured():
            _try(exchange_with_relays)


def _try(function, *args):
    """One trade in trouble must not hold up the others."""
    try:
        function(*args)
    except (LightningError, BroadcastBlockedError) as exc:
        logger.info('Lightning: %s has to wait: %s', args[0] if args else function.__name__, exc)
    except Exception:
        logger.exception('Lightning: %s failed.', args[0] if args else function.__name__)


# ---------- Relays ----------

def exchange_with_relays():
    now = timezone.now()
    shared = LightningListing.objects.filter(is_shared=True)
    active = list(shared.filter(status=LightningListing.STATUS_ACTIVE)[:MAX_KEYS_PER_FILTER])
    events, listings = [], {}
    for listing in active:
        if listing.published_at is None or listing.published_at < now - PUBLISH_AGAIN:
            event = nostr.make_event(
                listing.nostr_key, nostr.KIND_OFFER, json.dumps(offers.offer_content(listing)),
            )
            events.append(event)
            listings[event['id']] = listing
    withdrawn = {}
    for listing in shared.filter(status=LightningListing.STATUS_ENDED, withdrawn_at=None)[:MAX_KEYS_PER_FILTER]:
        for event in _withdrawal(listing):
            events.append(event)
            withdrawn[event['id']] = listing

    filters = []
    keys = {nostr.public_key(listing.nostr_key): listing for listing in active}
    if keys:
        filters.append({
            'kinds': [nostr.KIND_MESSAGE], '#p': list(keys), 'limit': 200,
            'since': int((now - ORDER_LIFETIME).timestamp()),
        })
    if cache.add('lightning-read-offers', 1, READ_OFFERS_SECONDS):
        filters.append({
            'kinds': [nostr.KIND_OFFER, nostr.KIND_STATUS], 'limit': 300,
            'since': int((now - OFFER_LIFETIME).timestamp()),
        })
    if not events and not filters:
        return
    result = relays.exchange(events, filters)
    for event_id in result.accepted:
        if event_id in listings:
            # Not if the offer was taken in the meantime: then the next one must go out at once.
            LightningListing.objects.filter(
                pk=listings[event_id].pk, offer_id=listings[event_id].offer_id,
            ).update(published_at=now)
        elif event_id in withdrawn:
            LightningListing.objects.filter(pk=withdrawn[event_id].pk).update(withdrawn_at=now)

    # Oldest first, so that whoever asked first is served first.
    messages = [event for event in reversed(result.events) if event['kind'] == nostr.KIND_MESSAGE]
    replies = [reply for event in messages for reply in _answer(event, keys)]
    if replies:
        relays.exchange(replies, [])
    remember_offers([event for event in result.events if event['kind'] != nostr.KIND_MESSAGE], set(keys))


def _withdrawal(listing):
    author = nostr.public_key(listing.nostr_key)
    status = json.dumps({
        'status': 'offer_withdrawn', 'seller_pubkey': author, 'asset_name': listing.asset_name,
    })
    return (
        nostr.make_event(listing.nostr_key, nostr.KIND_STATUS, status, [['d', listing.offer_id]]),
        nostr.make_event(listing.nostr_key, 5, '', [
            ['a', f'{nostr.KIND_OFFER}:{author}:'], ['k', str(nostr.KIND_OFFER)],
        ]),
    )


def _answer(event, keys):
    """Answer one order from another app: with a payment request, or with why not."""
    listing = next((keys[tag[1]] for tag in event['tags'] if len(tag) > 1 and tag[0] == 'p' and tag[1] in keys), None)
    now = time.time()
    if listing is None or not now - ORDER_LIFETIME.total_seconds() <= event['created_at'] <= now + 600:
        return
    if not cache.add(f'lightning-order-{event["id"]}', 1, 3600):
        return
    try:
        order = offers.parse_request(nostr.decrypt(listing.nostr_key, event['pubkey'], event['content']))
    except LightningError:
        return
    try:
        text = seller.accept_order(listing, order, event['pubkey']).invoice
    except (LightningError, BroadcastBlockedError) as exc:
        text = json.dumps({'error': str(exc)})
    except Exception:
        logger.exception('Lightning: an order for listing %s failed.', listing.pk)
        text = json.dumps({'error': 'The seller has a problem. Try again later.'})
    yield nostr.make_event(
        listing.nostr_key, nostr.KIND_MESSAGE, nostr.encrypt(listing.nostr_key, event['pubkey'], text),
        [['p', event['pubkey']]],
    )


def remember_offers(events, own_keys):
    """Keep the newest valid offer of each seller elsewhere, and note which ones are taken."""
    now = time.time()
    # Newest first. Only a seller's newest offer counts.
    newest = {}
    for event in events:
        if event['kind'] == nostr.KIND_OFFER and event['pubkey'] not in own_keys and event['created_at'] <= now + 600:
            newest.setdefault(event['pubkey'], event)
    for event in sorted(newest.values(), key=lambda event: event['created_at']):
        try:
            content = offers.parse_offer(event['content'])
        except LightningError:
            continue
        event_at = datetime.fromtimestamp(event['created_at'], tz=UTC)
        known = SharedOffer.objects.filter(author=event['pubkey']).first()
        if known and known.event_at >= event_at:
            continue
        # An offer number belongs to whoever showed it first.
        if SharedOffer.objects.filter(offer_id=content['offer_id']).exclude(author=event['pubkey']).exists():
            continue
        is_open = known.is_open if known and known.offer_id == content['offer_id'] else True
        SharedOffer.objects.update_or_create(author=event['pubkey'], defaults={
            'offer_id': content['offer_id'], 'asset_name': content['asset_name'], 'content': content,
            'is_open': is_open, 'event_at': event_at,
        })
    for event in events:
        if event['kind'] != nostr.KIND_STATUS:
            continue
        offer_id = next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == 'd'), '')
        try:
            status = json.loads(event['content'])['status']
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
        if status in CLOSED_STATUSES:
            SharedOffer.objects.filter(
                author=event['pubkey'], offer_id=offer_id,
                event_at__lte=datetime.fromtimestamp(min(event['created_at'], now + 600), tz=UTC),
            ).update(is_open=False)
    SharedOffer.objects.filter(event_at__lt=timezone.now() - timedelta(days=1)).delete()


# ---------- Running ----------

def _hold(holder):
    """Take or keep the right to work. Whoever has it loses it a minute after stopping."""
    now = timezone.now()
    WorkerState.objects.get_or_create(name='main')
    return bool(WorkerState.objects.filter(
        Q(holder=holder) | Q(held_until=None) | Q(held_until__lt=now), name='main',
    ).update(holder=holder, held_until=now + LEASE))


def run_forever(stop=None):
    stop = stop or threading.Event()
    holder = secrets.token_hex(8)
    while not stop.is_set():
        close_old_connections()
        try:
            if _hold(holder):
                run_once()
        except DatabaseError as exc:
            logger.warning('Lightning: the database is not ready: %s', exc)
        except Exception:
            logger.exception('Lightning: this round failed.')
        finally:
            close_old_connections()
        stop.wait(PAUSE_SECONDS)


def start_in_background():
    thread = threading.Thread(target=run_forever, name='lightning', daemon=True)
    thread.start()
    return thread
