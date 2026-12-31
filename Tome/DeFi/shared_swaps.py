"""Swaps shown on every copy of DeFi Tome, whoever runs it.

Each copy puts its open offers on the relays in EVRLIGHT_RELAYS, and shows what the others put
there. Nothing a stranger says is believed: the item, who holds it and who made the offer are
checked on this copy's own Evrmore node first.

Taking one works without trusting the other copy. The buyer's side builds the whole swap and signs
the buyer's half. The seller's side checks it, adds the seller's half and sends it. The network
accepts both halves together or nothing. The seller's half never leaves the seller's side alone, so
an offer that ended can't be used later.
"""
import hmac
import json
import logging
import re
import secrets
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.cache import cache
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from Lightning import chain, nostr, relays
from Lightning.errors import LightningError
from Practice.chain import NodeUnavailable
from Settings.networks import site_network
from Tome.rpc_client import (
    RPC,
    BroadcastBlockedError,
    assert_broadcast_allowed,
    get_active_network_mode,
    using_network_mode,
)
from Wallet.asset_names import normalize_asset_name
from Wallet.asset_tracking import classify_asset_type
from Wallet.asset_units import normalize_amount_for_asset
from Wallet.models import TrackedAsset
from Wallet.rpc import (
    TRANSACTION_FOUND,
    BroadcastUncertain,
    create_raw_atomic_asset_asset_swap_transaction,
    create_raw_atomic_asset_evr_swap_transaction,
    lookup_transaction,
    require_evr_with_fees,
    signed_transaction_id,
    submit_signed_transaction,
)

from . import holds
from .models import SharedSwap, SharedSwapTrade, SiteIdentity, SwapOffer
from .settlement_recovery import complete_swap_settlement, release_swap_settlement

logger = logging.getLogger(__name__)

VERSION = 1
# Nostr's kind for the data of an app (NIP-78). A newer note with the same "d" tag replaces the old one.
KIND_SWAP = 30078
TOPIC = 'defi-tome-swap'
NETWORKS = ('testnet', 'mainnet')  # never mixed: an offer is shown, checked and taken on its own network only

PUBLISH_AGAIN = timedelta(minutes=5)
READ_SECONDS = 45
# Copies repeat their offers. One that has gone quiet can't answer a buyer.
OFFER_LIFETIME = timedelta(minutes=15)
ORDER_LIFETIME = timedelta(minutes=3)
ANSWER_PATIENCE = timedelta(minutes=4)
WATCH_UNANSWERED = timedelta(days=2)
NODE_REST_SECONDS = 120
MESSAGE_SECONDS = 8  # for all requests of one round

MAX_OWN_OFFERS = 200
MAX_NEW_CHECKS = 60  # each one costs a few questions to the node
MAX_FROM_ONE_SITE = 200
MAX_CONTENT_CHARS = 2048
MAX_TX_CHARS = 40_000
FINAL_SEQUENCE = 0xfffffffe  # below this, a transaction may be replaced
MAX_AMOUNT = Decimal(21_000_000_000)
MAX_LIFETIME = timedelta(days=366)
# An offer has to name an end. One that stands until it is taken down names a date further away than anyone
# can choose, and moves it along each time it is repeated.
LONGEST_CHOICE, NO_END = timedelta(days=365), timedelta(days=365, hours=12)
OFFER_FIELDS = {'v', 'id', 'network', 'item', 'want', 'price', 'address', 'expires', 'proof'}
PRICE = re.compile(r'(0|[1-9][0-9]{0,10})(\.[0-9]{1,8})?')


class SharedSwapError(Exception):
    """Something that can be shown to the person."""


class NodeAway(Exception):
    """This site's node can't say right now."""


def site_key():
    """This copy's key on the relays. It names the site, not a person, and holds no coins.

    Copies can have the same secret key: the built-in one of a development copy, or that of a copied .env. A copy takes
    whatever comes with its own key for its own, so each database adds something of its own.
    """
    salt = SiteIdentity.objects.filter(pk=1).values_list('salt', flat=True).first()
    if salt is None:
        salt = SiteIdentity.objects.get_or_create(pk=1, defaults={'salt': secrets.token_hex(32)})[0].salt
    return hmac.digest(settings.SECRET_KEY.encode(), b'shared swaps v2' + salt.encode(), 'sha256').hex()


def _site():
    return nostr.public_key(site_key())


def can_send(network_mode):
    """Whether swaps can be made here now: the site is on this network, and sending isn't switched off."""
    if site_network() != network_mode:
        return False
    try:
        assert_broadcast_allowed('sendrawtransaction', network_mode)
    except BroadcastBlockedError:
        return False
    return True


# ---------- The offer as other copies see it ----------

def _statement(offer, site):
    """What the seller's address signs. Naming the site stops others from repeating it as theirs."""
    return '\n'.join((
        'DeFi Tome swap offer 1', site, offer['id'], offer['network'], offer['item'], offer['want'], offer['price'],
        offer['address'], str(offer['expires']),
    ))


def _plain(amount):
    return f'{Decimal(amount).normalize():f}'


def _tag(offer_id):
    return f'defi-tome/swap/{offer_id}'


def _seller_address(offer):
    """Where the item is: at the address of its offer, or in the wallet for an offer from before the site held them."""
    from .views import _get_user_primary_address
    return offer.hold.vault.address if offer.hold else _get_user_primary_address(offer.initiator)


def _seller_key(offer, address):
    from .views import _derive_user_wif_for_address
    return offer.hold.vault.wif if offer.hold else _derive_user_wif_for_address(offer.initiator, address)


def _offer_event(offer):
    address = _seller_address(offer)
    if not address or not _holds(address, offer.offer_token):
        return None
    content = {
        'v': VERSION, 'id': str(offer.reconciliation_id), 'network': offer.network_mode, 'item': offer.offer_token,
        'want': normalize_asset_name(offer.request_token), 'price': _plain(offer.request_amount), 'address': address,
        'expires': int((offer.expires_at or timezone.now() + NO_END).timestamp()),
    }
    content['proof'] = RPC.signmessagewithprivkey(
        _seller_key(offer, address), _statement(content, _site()),
    )
    return nostr.make_event(
        site_key(), KIND_SWAP, json.dumps(content, separators=(',', ':')),
        [['d', _tag(content['id'])], ['t', TOPIC], ['client', 'defi-tome'], ['expiration', content['expires']]],
    )


def _ended_event(offer):
    offer_id = str(offer.reconciliation_id)
    return nostr.make_event(
        site_key(), KIND_SWAP, json.dumps({'v': VERSION, 'id': offer_id, 'ended': True}),
        [['d', _tag(offer_id)], ['t', TOPIC], ['client', 'defi-tome']],
        # Of two notes from the same second, a relay may keep the older one.
        created_at=max(time.time(), offer.shared_at.timestamp() + 2),
    )


def _is_name(name):
    try:
        return chain.check_asset_name(name) == name
    except LightningError:
        return False


def parse_offer(text):
    """Check the form of an offer from another copy. What it claims is checked by check_on_chain."""
    wrong = SharedSwapError('That offer makes no sense.')
    if len(text) > MAX_CONTENT_CHARS:
        raise wrong
    try:
        offer = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise wrong from exc
    if not isinstance(offer, dict) or set(offer) != OFFER_FIELDS or offer['v'] != VERSION:
        raise wrong
    if not all(isinstance(offer[name], str) for name in OFFER_FIELDS - {'v', 'expires'}):
        raise wrong
    try:
        same_id = str(uuid.UUID(offer['id'])) == offer['id']
    except ValueError:
        same_id = False
    if not same_id or offer['network'] not in NETWORKS or not PRICE.fullmatch(offer['price']):
        raise wrong
    if not 0 < Decimal(offer['price']) <= MAX_AMOUNT:
        raise wrong
    now = time.time()
    if type(offer['expires']) is not int or not now < offer['expires'] < now + MAX_LIFETIME.total_seconds():
        raise wrong
    if not re.fullmatch('[1-9A-HJ-NP-Za-km-z]{26,36}', offer['address']) or len(offer['proof']) > 120:
        raise wrong
    if (
        classify_asset_type(offer['item']) != TrackedAsset.ASSET_TYPE_UNIQUE
        or not _is_name(offer['item'])
        or offer['want'] != 'EVR' and ('#' in offer['want'] or not _is_name(offer['want']))
    ):
        raise wrong
    return offer


def _ask(method, *args):
    try:
        return getattr(RPC, method)(*args)
    except Exception as exc:
        raise NodeAway(str(exc)) from exc


def _holds(address, item):
    balances = _ask('listassetbalancesbyaddress', address)
    return isinstance(balances, dict) and Decimal(str(balances.get(item, 0))) >= 1


def check_on_chain(offer, site):
    """Whether the network agrees: whoever made this offer holds the item, and the price can be paid."""
    if not _holds(offer['address'], offer['item']):
        return False
    try:
        if RPC.verifymessage(offer['address'], offer['proof'], _statement(offer, site)) is not True:
            return False
    except Exception:  # the node refuses a proof that is not even a signature
        return False
    if offer['want'] == 'EVR':
        return True
    coin = _ask('getassetdata', offer['want'])
    if not isinstance(coin, dict) or coin.get('name') != offer['want']:
        return False
    places = -Decimal(offer['price']).normalize().as_tuple().exponent
    return places <= int(coin.get('units') or 0)


# ---------- One round of the background worker ----------

def exchange():
    """Put this copy's offers on the relays, take in those of others, and move trades along."""
    from Casino import shared_games
    from Listings import shared_markets
    from Lucky import elsewhere
    from Practice import elsewhere as practice
    if not relays.is_configured():
        return
    now = timezone.now()
    events, published = _own_events(now)
    ended = {}
    for offer in SwapOffer.objects.exclude(shared_at=None).exclude(status='pending')[:MAX_OWN_OFFERS]:
        event = _ended_event(offer)
        events.append(event)
        ended[event['id']] = offer.pk

    market_events, tell_markets = shared_markets.own_events()
    events += market_events
    trade_events, tell_trades = shared_markets.own_trade_events()
    events += trade_events
    casino_events, tell_casinos = elsewhere.own_events()
    events += casino_events
    game_events, tell_games = shared_games.own_events()
    events += game_events
    pool_events, tell_pools = practice.own_events()
    events += pool_events

    filters = []
    is_waiting = SharedSwapTrade.objects.filter(status=SharedSwapTrade.STATUS_ASKED).exists()
    if is_waiting or SwapOffer.objects.exclude(shared_at=None).exists() or shared_markets.is_listening() \
            or practice.is_listening():
        filters.append({
            'kinds': [nostr.KIND_MESSAGE], '#p': [_site()], 'limit': 200,
            'since': int((now - ANSWER_PATIENCE).timestamp()),
        })
    if cache.add('shared-swaps-read', 1, READ_SECONDS):
        # Without an end, notes dated far ahead would crowd out the others.
        period = {'since': int((now - OFFER_LIFETIME).timestamp()), 'until': int(now.timestamp()) + 600}
        filters.append({'kinds': [KIND_SWAP], '#t': [TOPIC], 'limit': 400, **period})
        filters.append({'kinds': [KIND_SWAP], '#t': [shared_markets.TOPIC], 'limit': 200, **period})
        filters.append({'kinds': [KIND_SWAP], '#t': [elsewhere.TOPIC], 'limit': 100, **period})
        filters.append({'kinds': [KIND_SWAP], '#t': [shared_games.TOPIC], 'limit': 100, **period})
        filters.append({'kinds': [KIND_SWAP], '#t': [shared_games.TOWN_TOPIC], 'limit': 100, **period})
        filters.append({'kinds': [KIND_SWAP], '#t': [practice.TOPIC], 'limit': 200, **period})
        # These are long, so each one is fetched once. Without an answer, the next round asks for the same time again.
        trades_until = period['until'] - 600
        since = cache.get('shared-trades-until', 0) - 60
        filters.append({
            'kinds': [KIND_SWAP], '#t': [shared_markets.TRADES_TOPIC], 'limit': 100,
            **period, 'since': max(period['since'], since),
        })
    else:
        trades_until = None
    if events or filters:
        result = relays.exchange(events, filters)
        SwapOffer.objects.filter(pk__in=[published[key] for key in result.accepted if key in published]).update(shared_at=now)
        SwapOffer.objects.filter(pk__in=[ended[key] for key in result.accepted if key in ended]).update(shared_at=None)
        tell_markets(result.accepted)
        tell_trades(result.accepted)
        tell_casinos(result.accepted)
        tell_games(result.accepted)
        tell_pools(result.accepted)
        shared = [event for event in result.events if event['kind'] == KIND_SWAP]
        is_market = {event['id'] for event in shared if ['t', shared_markets.TOPIC] in event['tags']}
        is_casino = {event['id'] for event in shared if ['t', elsewhere.TOPIC] in event['tags']}
        is_game = {event['id'] for event in shared if ['t', shared_games.TOPIC] in event['tags'] or ['t', shared_games.TOWN_TOPIC] in event['tags']}
        is_trades = {event['id'] for event in shared if ['t', shared_markets.TRADES_TOPIC] in event['tags']}
        is_pools = {event['id'] for event in shared if ['t', practice.TOPIC] in event['tags']}
        others = is_market | is_casino | is_game | is_trades | is_pools
        remember([event for event in shared if event['id'] not in others])
        practice.remember([event for event in shared if event['id'] in is_pools])
        shared_games.remember([event for event in shared if event['id'] in is_game])
        elsewhere.remember([event for event in shared if event['id'] in is_casino])
        shared_markets.remember([event for event in shared if event['id'] in is_market])
        shared_markets.remember_trades([event for event in shared if event['id'] in is_trades])
        if trades_until and result.answered:
            cache.set('shared-trades-until', trades_until, OFFER_LIFETIME.total_seconds())
        answers, until = [], time.monotonic() + MESSAGE_SECONDS
        # Oldest first: whoever asked first is served first.
        for event in reversed(result.events):
            if event['kind'] != nostr.KIND_MESSAGE:
                continue
            if time.monotonic() > until:
                break  # the others come by again
            try:
                answer = _read_message(event)
            except Exception:  # a stranger wrote it, and others are waiting too
                logger.exception('Shared swaps: a message could not be handled.')
                continue
            if answer:
                answers.append(answer)
        if answers:
            relays.exchange(answers, [])
    _follow_trades(now)
    shared_markets.follow_trades(now)
    practice.follow_requests(now)


def _rest(network, exc):
    """After a node did not answer, leave it alone for a while. Waiting for it holds up the other work."""
    logger.info('Shared swaps: the %s node did not answer: %s', network, exc)
    cache.set(f'shared-swaps-rest-{network}', 1, NODE_REST_SECONDS)


def _is_resting(network):
    return cache.get(f'shared-swaps-rest-{network}') is not None


def _own_events(now):
    events, offers = [], {}
    waiting = SwapOffer.objects.open().filter(
        Q(shared_at=None) | Q(shared_at__lt=now - PUBLISH_AGAIN), counterparty=None,
        # An offer that this site could not carry out would only disappoint people elsewhere.
        network_mode=site_network() if can_send(site_network()) else None,
    ).select_related('initiator__user_wallet', 'hold__vault')
    for offer in waiting[:MAX_OWN_OFFERS]:
        if _is_resting(offer.network_mode):
            continue
        with using_network_mode(offer.network_mode):
            try:
                event = _offer_event(offer)
            except NodeAway as exc:
                _rest(offer.network_mode, exc)
                continue
            except Exception:
                logger.exception('Shared swaps: offer %s could not be shared.', offer.pk)
                continue
        if event:
            events.append(event)
            offers[event['id']] = offer.pk
    return events, offers


def remember(events):
    """Keep the newest version of each offer from other copies, if it is true."""
    now, seen, checks = time.time(), set(), 0
    for event in events:  # newest first
        tag = next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == 'd'), '')
        key = (event['pubkey'], tag)
        if event['pubkey'] == _site() or key in seen or event['created_at'] > now + 600:
            continue
        seen.add(key)
        offer_id = tag.removeprefix('defi-tome/swap/')
        known = SharedSwap.objects.filter(site=event['pubkey'], offer_id=offer_id).first()
        at = datetime.fromtimestamp(event['created_at'], tz=UTC)
        if known and known.seen_at >= at:
            continue
        try:
            offer = parse_offer(event['content'])
            is_true = offer['id'] == offer_id
        except SharedSwapError:
            is_true = False
        if is_true:
            network = offer['network']
            if network != site_network():
                continue
            if _is_resting(network) or checks >= MAX_NEW_CHECKS:
                continue  # it comes by again
            checks += 1
            with using_network_mode(network):
                try:
                    is_true = check_on_chain(offer, event['pubkey'])
                except NodeAway as exc:
                    _rest(network, exc)
                    continue
        if not is_true:
            # Also how a copy says that an offer has ended.
            if known:
                SharedSwap.objects.filter(pk=known.pk).update(is_open=False, seen_at=at)
            continue
        if not known and SharedSwap.objects.filter(site=event['pubkey']).count() >= MAX_FROM_ONE_SITE:
            continue
        SharedSwap.objects.update_or_create(site=event['pubkey'], offer_id=offer_id, defaults={
            'network_mode': offer['network'], 'item': offer['item'], 'want': offer['want'],
            'price': Decimal(offer['price']), 'address': offer['address'],
            'expires_at': _end_of(offer), 'is_open': True, 'seen_at': at,
        })
    SharedSwap.objects.filter(seen_at__lt=timezone.now() - timedelta(days=1)).delete()


def _end_of(offer):
    """When an offer from another copy ends, or None when it stands until it is taken down."""
    end = datetime.fromtimestamp(offer['expires'], tz=UTC)
    return None if end > timezone.now() + LONGEST_CHOICE else end


def current(network_mode, item=None):
    """Offers of other copies that are open now, newest first."""
    if not relays.is_configured():
        return SharedSwap.objects.none()
    now = timezone.now()
    found = SharedSwap.objects.filter(
        Q(expires_at=None) | Q(expires_at__gt=now), network_mode=network_mode, is_open=True,
        seen_at__gte=now - OFFER_LIFETIME,
    )
    return found.filter(item=item) if item else found


# ---------- The buyer's side ----------

def _sign(raw, wif):
    """Sign with this one key and nothing else: never with a wallet the node may have."""
    signed = _ask('signrawtransaction', raw, None, [wif], 'ALL')
    if not isinstance(signed, dict) or not signed.get('hex'):
        raise SharedSwapError('The swap could not be signed.')
    return signed['hex'], signed.get('complete') is True


def take(user, shared):
    """Sign the buyer's half of a swap and pass it to the copy that has the seller."""
    from .views import _derive_user_wif_for_address, _get_user_primary_address
    if shared.network_mode != get_active_network_mode():
        raise SharedSwapError('This offer is on the other network.')
    with using_network_mode(shared.network_mode):
        if not current(shared.network_mode).filter(pk=shared.pk).exists():
            raise SharedSwapError('This offer has ended, or the site it is on has gone offline.')
        if SharedSwapTrade.objects.filter(user=user, status=SharedSwapTrade.STATUS_ASKED, item=shared.item).exists():
            raise SharedSwapError('You have already asked for this item. Give the other site a moment.')
        try:
            assert_broadcast_allowed('sendrawtransaction', shared.network_mode)
        except BroadcastBlockedError as exc:
            raise SharedSwapError(str(exc)) from exc
        address = _get_user_primary_address(user)
        if not address:
            raise SharedSwapError('Create your wallet first.')
        if address == shared.address:
            raise SharedSwapError('This is your own offer.')
        try:
            if not _holds(shared.address, shared.item):
                raise SharedSwapError('The seller no longer has this item.')
            is_evr = shared.want == 'EVR'
            require_evr_with_fees(address, shared.price if is_evr else 0, transactions=1)
            if is_evr:
                built = create_raw_atomic_asset_evr_swap_transaction(
                    seller_address=shared.address, buyer_address=address, asset_name=shared.item, asset_quantity=1,
                    payment_evr=shared.price,
                )
            else:
                built = create_raw_atomic_asset_asset_swap_transaction(
                    seller_address=shared.address, buyer_address=address, seller_asset_name=shared.item,
                    seller_asset_quantity=1, buyer_asset_name=shared.want,
                    buyer_asset_quantity=normalize_amount_for_asset(
                        shared.price, shared.want, shared.network_mode, field_label='Price',
                    ),
                )
            half, _complete = _sign(built['raw_tx'], _derive_user_wif_for_address(user, address))
        except NodeAway as exc:
            raise SharedSwapError('The Evrmore node of this site did not answer. Try again in a moment.') from exc
        except SharedSwapError:
            raise
        except Exception as exc:
            raise SharedSwapError(str(exc)) from exc
    if len(half) > MAX_TX_CHARS:
        raise SharedSwapError('Your coins are in too many small pieces for this swap.')
    trade = SharedSwapTrade.objects.create(
        user=user, site=shared.site, offer_id=shared.offer_id, network_mode=shared.network_mode, item=shared.item,
        want=shared.want, price=shared.price, seller_address=shared.address, address=address,
    )
    text = json.dumps({'v': VERSION, 'take': shared.offer_id, 'tx': half})
    if not relays.exchange([_message(shared.site, text)], []).accepted:
        # Still watched: the note may have arrived although nobody said so.
        trade.status, trade.error = SharedSwapTrade.STATUS_UNANSWERED, 'The other site could not be reached. Try again later.'
        trade.save()
        raise SharedSwapError(trade.error)
    return trade


def _message(site, text):
    return nostr.make_event(site_key(), nostr.KIND_MESSAGE, nostr.encrypt(site_key(), site, text), [['p', site]])


def _decode(raw):
    """A stranger's transaction, if it can be read and is final."""
    if not isinstance(raw, str) or len(raw) > MAX_TX_CHARS or not re.fullmatch('([0-9a-f]{2})+', raw):
        raise SharedSwapError('That swap could not be read.')
    try:
        swap = RPC.decoderawtransaction(raw)
    except Exception as exc:
        raise SharedSwapError('That swap could not be read.') from exc
    if swap.get('locktime') or any(spent.get('sequence', 0) < FINAL_SEQUENCE for spent in swap.get('vin') or []):
        # It could wait, or the buyer could swap it for another one after the offer is closed.
        raise SharedSwapError('That swap is not final.')
    return swap


def _outputs(transaction_):
    """(address, asset or EVR, amount) of every plain output. Anything unusual has no address."""
    for output in transaction_.get('vout') or []:
        yield _coin_of(output)


def _coin_of(output, is_spent=False):
    script = output.get('scriptPubKey') or {}
    addresses, kind = script.get('addresses') or [], script.get('type')
    address = addresses[0] if len(addresses) == 1 else None
    if kind == 'pubkeyhash':
        return address, 'EVR', Decimal(str(output.get('value') or 0))
    # Someone who made a coin holds it in the output that made it until it moves.
    if kind == 'transfer_asset' or is_spent and kind in ('new_asset', 'reissue_asset'):
        asset = script.get('asset') or {}
        return address, asset.get('name'), Decimal(str(asset.get('amount') or 0))
    return None, None, Decimal(0)


def _arrived(trade, txid):
    """Whether this transaction is on the network and brought the item to the buyer."""
    if not nostr.is_hex(txid, 64) or lookup_transaction(txid) != TRANSACTION_FOUND:
        return False
    found = _ask('decoderawtransaction', _ask('getrawtransaction', txid))
    return (trade.address, trade.item, Decimal(1)) in list(_outputs(found))


def _follow_trades(now):
    waiting = SharedSwapTrade.objects.filter(
        status=SharedSwapTrade.STATUS_ASKED, created_at__lt=now - ANSWER_PATIENCE,
    )
    waiting.update(
        status=SharedSwapTrade.STATUS_UNANSWERED, updated_at=now,
        error='The other site did not confirm the swap. It can still go through if that site sends it later.',
    )
    # An answer can get lost after the swap was made, and a site that refused still has the signed
    # half. Then the item is simply there.
    silent = SharedSwapTrade.objects.filter(
        status__in=(SharedSwapTrade.STATUS_UNANSWERED, SharedSwapTrade.STATUS_FAILED),
        created_at__gte=now - WATCH_UNANSWERED,
    ).exclude(Exists(SharedSwapTrade.objects.filter(  # it came with another try
        user=OuterRef('user'), item=OuterRef('item'), network_mode=OuterRef('network_mode'),
        status=SharedSwapTrade.STATUS_COMPLETED, created_at__gt=OuterRef('created_at'),
    )))
    for trade in silent[:50]:
        if _is_resting(trade.network_mode) or not cache.add(f'shared-swap-look-{trade.pk}', 1, 60):
            continue
        with using_network_mode(trade.network_mode):
            try:
                if _holds(trade.address, trade.item):
                    SharedSwapTrade.objects.filter(pk=trade.pk).update(
                        status=SharedSwapTrade.STATUS_COMPLETED, error='', updated_at=now,
                    )
            except NodeAway as exc:
                _rest(trade.network_mode, exc)


# ---------- Messages between copies ----------

def _read_message(event):
    """Handle one private message. Returns the answer to send, if there is one."""
    from Listings import shared_markets
    now = time.time()
    if not now - ANSWER_PATIENCE.total_seconds() <= event['created_at'] <= now + 600:
        return None
    if not any(tag[0] == 'p' and tag[1] == _site() for tag in event['tags'] if len(tag) > 1):
        return None
    seen = f'shared-swap-message-{event["id"]}'
    if not cache.add(seen, 1, 3600):
        return None
    try:
        message = json.loads(nostr.decrypt(site_key(), event['pubkey'], event['content']))
    except (LightningError, ValueError, RecursionError):
        return None
    if not isinstance(message, dict) or message.get('v') != VERSION:
        return None
    if any(isinstance(part, str) and not part.isascii() for name, part in message.items() if name != 'error'):
        return None
    if isinstance(message.get('ask'), str):  # about a pool, lending or savings
        from Practice import elsewhere as practice
        try:
            is_done, answer = practice.read_message(
                event['pubkey'], message, is_old=event['created_at'] < now - ORDER_LIFETIME.total_seconds(),
            )
        except NodeAway:
            is_done, answer = False, None
        if not is_done:
            cache.delete(seen)  # look again in the next round
        return _message(event['pubkey'], json.dumps(answer)) if answer else None
    is_order = isinstance(message.get('fill'), str)  # about an order on a market, not a swap
    if not is_order and not isinstance(message.get('take'), str):
        return None
    if 'tx' not in message:
        try:
            is_read = (shared_markets.read_answer if is_order else _read_answer)(event['pubkey'], message)
        except NodeAway:
            is_read = False
        if not is_read:
            cache.delete(seen)  # look again in the next round
        return None
    if event['created_at'] < now - ORDER_LIFETIME.total_seconds():
        return None  # the buyer may have given up by now
    if is_order:
        answer = {'v': VERSION, 'fill': message['fill'], 'half': shared_markets.name_of_half(message['tx'])}
    else:
        answer = {'v': VERSION, 'take': message['take']}
    try:
        if is_order:
            answer['txid'] = shared_markets.settle(message['fill'], message.get('quantity'), message['tx'])
        else:
            answer['txid'] = settle(message['take'], message['tx'])
    except (SharedSwapError, BroadcastBlockedError) as exc:
        answer['error'] = str(exc)[:200]
    except Exception:
        logger.exception('Shared swaps: a request for %.40r failed.', message['fill' if is_order else 'take'])
        answer['error'] = 'The other site has a problem. Try again later.'
    return _message(event['pubkey'], json.dumps(answer))


def _read_answer(site, message):
    """Believe an answer once this site's own node agrees. False = it doesn't know the swap yet."""
    is_read = True
    for trade in SharedSwapTrade.objects.filter(
        site=site, offer_id=message['take'],
        status__in=(SharedSwapTrade.STATUS_ASKED, SharedSwapTrade.STATUS_UNANSWERED),
    ):
        if isinstance(message.get('txid'), str):
            with using_network_mode(trade.network_mode):
                if _arrived(trade, message['txid']):
                    trade.status, trade.txid, trade.error = SharedSwapTrade.STATUS_COMPLETED, message['txid'], ''
                    trade.save()
                else:
                    is_read = False
        elif isinstance(message.get('error'), str):
            reason = ''.join(char for char in message['error'] if char.isprintable())[:200]
            trade.status, trade.error = SharedSwapTrade.STATUS_FAILED, (
                f'The other site said: {reason} If it was sent after all, that shows here.'
            )
            trade.save()
    return is_read


# ---------- The seller's side ----------

def check_half(raw, offer, seller_address):
    """Refuse a swap that takes anything but the item, or brings less than the price.

    A stranger wrote it. The seller's key signs every input it fits, so each one is looked up.
    """
    swap = _decode(raw)
    taken, carried = [], Decimal(0)
    for spent in swap.get('vin') or []:
        output = _ask('gettxout', spent.get('txid'), spent.get('vout'), True) if spent.get('txid') else None
        if not output:
            raise SharedSwapError('Some of the coins in this swap were already spent.')
        if seller_address in ((output.get('scriptPubKey') or {}).get('addresses') or []):
            taken.append(_coin_of(output, is_spent=True))
            carried += Decimal(str(output.get('value') or 0))  # EVR that lies with the item stays the seller's
    if taken != [(seller_address, offer.offer_token, Decimal(1))]:
        raise SharedSwapError('That swap does not take exactly the item on offer.')
    want = normalize_asset_name(offer.request_token)
    received = {'EVR': Decimal(0), want: Decimal(0)}
    for address, coin, amount in _outputs(swap):
        if address == seller_address and coin in received:
            received[coin] += amount
    received['EVR'] -= carried
    if received[want] < offer.request_amount or received['EVR'] < 0:
        raise SharedSwapError('That swap does not pay the price of the offer.')


def settle(offer_id, raw):
    """Add the seller's half to a swap that a buyer elsewhere has signed, and send it. Returns its id."""
    from .views import _get_seller_amount
    gone = SharedSwapError('This offer has ended or was taken by someone else.')
    try:
        offer = SwapOffer.objects.select_related('initiator', 'hold__vault').get(reconciliation_id=uuid.UUID(offer_id))
    except (SwapOffer.DoesNotExist, ValueError) as exc:
        raise gone from exc
    if not can_send(offer.network_mode):
        raise SharedSwapError('This site can\'t send anything right now.')

    def is_open(record):
        return record.status == 'pending' and record.counterparty_id is None and not record.is_over

    if not is_open(offer):
        raise gone
    with using_network_mode(offer.network_mode):
        address = _seller_address(offer)
        try:
            check_half(raw, offer, address)
            if _get_seller_amount(offer, offer.network_mode) < 1:
                raise gone
            signed, is_complete = _sign(raw, _seller_key(offer, address))
        except (NodeAway, NodeUnavailable) as exc:
            raise SharedSwapError('The other site can\'t reach its Evrmore node right now.') from exc
        if not is_complete:
            raise SharedSwapError('That swap is not signed by the buyer.')
        txid = signed_transaction_id(signed)
        # Saved before it is sent, so that an interrupted swap can be found again.
        with transaction.atomic():
            offer = SwapOffer.objects.select_for_update().get(pk=offer.pk)
            if not is_open(offer):
                raise gone
            offer.status = 'settling'
            offer.settlement_error = ''
            offer.settlement_started_at = timezone.now()
            offer.settlement_temp_txid = txid
            offer.settlement_signed_tx = signed
            offer.settlement_offer_was_public = True
            offer.save()
        try:
            submit_signed_transaction(signed)
        except BroadcastUncertain:
            # It stays "settling" until it is found. The buyer's side looks for it by itself.
            logger.warning('Shared swaps: offer %s may or may not have been sent.', offer.pk)
            return txid
        except Exception as exc:
            release_swap_settlement(offer.pk, error=str(exc), started_at=offer.settlement_started_at)
            raise SharedSwapError('The Evrmore network did not accept the swap.') from exc
        complete_swap_settlement(offer.pk, txid)
        # The payment arrived where the item was. It goes on to the seller's wallet with the EVR that is left.
        holds.try_step(offer.hold)
    return txid
