"""The work that goes on when nobody has a page open.

`manage.py runserver` and scripts/public_site.py run this in the background. Elsewhere, start
`manage.py run_lightning`. Two at once do no harm: only one of them works at a time.
"""
import json
import logging
import re
import secrets
import threading
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256

from django.core.cache import cache
from django.db import DatabaseError, close_old_connections
from django.db.models import Q
from django.utils import timezone

from Settings.networks import site_network
from Tome.rpc_client import (
    NETWORK_MAINNET,
    NETWORK_TESTNET,
    BroadcastBlockedError,
    get_current_network_mode,
    using_network_mode,
)

from . import buyer, chain, earnings, nostr, offers, relays, seller
from .errors import LightningError
from .models import LightningListing, LightningPurchase, LightningSale, Payout, SharedOffer, WorkerState

logger = logging.getLogger(__name__)

NETWORKS = (NETWORK_MAINNET, NETWORK_TESTNET)
PAUSE_SECONDS = 8
BUSY_PAUSE_SECONDS = 2  # while somebody waits for another copy of the site, or that copy for us
LEASE = timedelta(seconds=60)
PUBLISH_AGAIN = timedelta(minutes=5)
READ_OFFERS_SECONDS = 45
# A buyer waits two minutes for an answer, so an older order is not worth answering.
ORDER_LIFETIME = timedelta(minutes=5)
OFFER_LIFETIME = timedelta(minutes=15)
# What an app's note about its offer means, the same as in EvrLight Desktop. After these it is over.
FINAL_STATUSES = ('offer_withdrawn', 'buyer_invoice_settled', 'purchase_delivered')
# These say that no sale came of it. Anything else means that someone is buying it right now.
OPEN_STATUSES = ('', 'funding_failed', 'buyer_never_paid', 'acceptance_rejected')
CHECK_OFFERS_SECONDS = 10
MAX_KEYS_PER_FILTER = 200
WATCH_AFTER_CANCELLING = timedelta(days=2)


def run_once():
    """Move every open trade along on both networks, then exchange news with the relays.

    A held payment and a lock have a time limit, so a trade goes on when the site is on the other network.
    Orders from elsewhere are only taken on the network the site is on.
    """
    for network in NETWORKS:
        with using_network_mode(network):
            _move_along()
    if relays.is_configured():
        with using_network_mode(site_network()):
            _try(exchange_with_relays)
            # Swaps for EVR and coins, between copies of this site.
            from DeFi import shared_swaps
            _try(shared_swaps.exchange)


def _move_along():
    """The trades of the network in use."""
    from DeFi import holds
    for sale in LightningSale.objects.here().filter(status__in=LightningSale.OPEN_STATUSES).order_by('id'):
        _try(seller.step_sale, sale)
    for purchase in LightningPurchase.objects.here().filter(
        status__in=LightningPurchase.OPEN_STATUSES,
    ).order_by('id'):
        _try(buyer.step_purchase, purchase)
    for payout in Payout.objects.here().filter(status__in=Payout.OPEN_STATUSES).order_by('id'):
        _try(earnings.step_payout, payout)
    # A transaction that was given up can still turn up in a block. The item must come back then.
    given_up = LightningSale.objects.here().filter(
        status=LightningSale.CANCELLED, updated_at__gte=timezone.now() - WATCH_AFTER_CANCELLING,
    ).exclude(funding_txid='')
    for sale in given_up:
        _try(seller.recheck_sale, sale)
    late = LightningPurchase.objects.here().filter(
        status=LightningPurchase.EXPIRED, created_at__gte=timezone.now() - timedelta(hours=6),
    ).exclude(invoice='').filter(Q(sale=None) | Q(sale__status__in=LightningSale.OPEN_STATUSES))
    for purchase in late:
        _try(buyer.recheck, purchase)
    # Last, so that an offer that has just ended sends back what is left of it.
    _try(holds.work)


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
    shared = LightningListing.objects.here().filter(is_shared=True)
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
    if cache.add(f'lightning-read-offers-{get_current_network_mode()}', 1, READ_OFFERS_SECONDS):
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


def _is_open(status, status_at, event_at):
    """Whether an offer stands, after the newest note about it. An offer repeated after "taken" is free again."""
    if status in OPEN_STATUSES:
        return True
    return status not in FINAL_STATUSES and event_at > status_at


def _can_exist(content):
    """Whether this site's own node knows the asset, and there are as many as the offer sells."""
    name = content['asset_name']
    key = f'lightning-asset-{get_current_network_mode()}-' + sha256(name.encode()).hexdigest()
    supply = cache.get(key)
    if supply is None:
        try:
            supply = str(chain.asset_facts(name)[1])
        except LightningError:
            return False  # not known, or no answer: the offer comes by again
        cache.set(key, supply, 3600)
    return content['asset_min_amount'] <= Decimal(supply)


def _expiry(event):
    """When an offer ends by itself, if its app says so (NIP-40)."""
    text = next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == 'expiration'), '')
    if not re.fullmatch('[0-9]{1,12}', text):
        return None
    return datetime.fromtimestamp(min(int(text), nostr.MAX_CREATED_AT), tz=UTC)


def remember_offers(events, own_keys):
    """Keep the newest valid offer of each seller elsewhere, and note which ones are taken."""
    now = time.time()
    # Newest first. Only a seller's newest offer counts.
    newest = {}
    for event in events:
        if event['kind'] == nostr.KIND_OFFER and event['pubkey'] not in own_keys and event['created_at'] <= now + 600:
            newest.setdefault(event['pubkey'], event)
    deadline = time.monotonic() + CHECK_OFFERS_SECONDS
    for event in sorted(newest.values(), key=lambda event: event['created_at']):
        if time.monotonic() > deadline:
            break  # the node is slow or away, and trades must go on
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
        if not _can_exist(content):
            continue
        is_same = known and known.offer_id == content['offer_id']
        status, status_at = (known.status, known.status_at) if is_same else ('', None)
        SharedOffer.objects.update_or_create(author=event['pubkey'], defaults={
            'network_mode': content['network'], 'offer_id': content['offer_id'], 'asset_name': content['asset_name'], 'content': content,
            'is_open': _is_open(status, status_at, event_at), 'event_at': event_at, 'status': status,
            'status_at': status_at, 'expires_at': _expiry(event),
        })
    for event in events:
        if event['kind'] != nostr.KIND_STATUS or event['created_at'] > now + 600:
            continue
        offer_id = next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == 'd'), '')
        try:
            status = json.loads(event['content'])['status']
        except (ValueError, KeyError, TypeError, RecursionError):
            continue
        if not isinstance(status, str) or not re.fullmatch('[a-z_]{1,40}', status):
            continue
        # Only the seller's own notes count.
        offer = SharedOffer.objects.filter(author=event['pubkey'], offer_id=offer_id).first()
        status_at = datetime.fromtimestamp(event['created_at'], tz=UTC)
        if offer and (offer.status_at is None or status_at > offer.status_at):
            offer.status, offer.status_at = status, status_at
            offer.is_open = _is_open(status, status_at, offer.event_at)
            offer.save()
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
        pause = PAUSE_SECONDS
        try:
            if _hold(holder):
                from DeFi import calls
                from Announcements import reader
                from Frontier import guards
                from Practice import elsewhere
                _try(calls.listen)
                _try(guards.work_soon)
                run_once()
                _try(reader.start)
                # Tells staff when payments are stuck or the scheduled jobs stopped (at most every 15 minutes).
                from Settings import alerts
                _try(alerts.check_soon)
                if relays.is_configured() and elsewhere.is_busy():
                    pause = BUSY_PAUSE_SECONDS
            else:
                from DeFi import calls
                calls.stop_listening()
        except DatabaseError as exc:
            logger.warning('Lightning: the database is not ready: %s', exc)
        except Exception:
            logger.exception('Lightning: this round failed.')
        finally:
            close_old_connections()
        stop.wait(pause)


def start_in_background():
    """For a process that also serves the web pages."""
    from . import relay_site
    relay_site.is_served_here = True
    thread = threading.Thread(target=run_forever, name='lightning', daemon=True)
    thread.start()
    return thread
