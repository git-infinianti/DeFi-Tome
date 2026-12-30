"""Markets and open orders shown on every copy of DeFi Tome, whoever runs it.

This works like DeFi/shared_swaps.py, on the same relays and with the same key. Each copy puts one
note per market on the relays: its open orders and its latest trade. Other copies check on their own
Evrmore node that whoever placed an order holds what the order promises.

Someone elsewhere fills an order by building the whole trade and signing their own half. The copy with
the order checks that nothing else leaves the address of whoever placed it, holds the amount so that it
can't be sold twice, adds the other half and sends it. The network takes both halves or neither.
"""
import hashlib
import json
import logging
import re
import time
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from DeFi import shared_swaps
from DeFi.shared_swaps import NodeAway, SharedSwapError
from Lightning import nostr, relays
from Settings.networks import site_network
from Tome.rpc_client import (
    BroadcastBlockedError,
    assert_broadcast_allowed,
    get_active_network_mode,
    using_network_mode,
)
from Wallet import rpc as wallet_rpc
from Wallet.asset_units import normalize_amount_for_asset
from Wallet.rpc import (
    TRANSACTION_FOUND,
    TRANSACTION_UNKNOWN,
    BroadcastUncertain,
    TransactionRejected,
    InsufficientSpendableBalance,
    lookup_transaction,
    require_evr_with_fees,
    signed_transaction_id,
    submit_signed_transaction,
)

from .fills import OPEN_ORDER_STATUSES, begin_fill, mark_fill_uncertain, release_fill, settle_fill, settle_reconciled_fill
from .models import (
    BalanceLock,
    LimitOrder,
    MarketFillSettlement,
    OrderExecution,
    SharedMarket,
    SharedMarketTrade,
    SharedOrder,
    TradingPair,
)

logger = logging.getLogger(__name__)

VERSION = 1
TOPIC = 'defi-tome-market'
TRADES_TOPIC = 'defi-tome-trades'
MAX_TRADES = 500  # of one market, for the chart: the newest ones
MAX_OWN_MARKETS = 100
MAX_ORDERS = 40  # of one side of one market: the best ones
MAX_CONTENT_CHARS = 48_000
MAX_MARKETS_FROM_ONE_SITE = 100
MAX_NEW_CHECKS = 300  # orders whose signature is checked in one round
MAX_ADDRESS_HISTORY = 200
SECONDS = 8  # for each part of a round: the same worker looks after bitcoin trades that can't wait
MAX_INPUTS = 130
MIN_EVR = Decimal('0.00000546')  # the network refuses to send less
NOTE_FIELDS = {'v', 'network', 'base', 'quote', 'orders', 'last'}


class CannotTell(Exception):
    """The node answers, but doesn't know this, for example without an index of all transactions."""


def _tag(network, base, quote):
    return 'defi-tome/market/' + hashlib.sha256(f'{network}\n{base}\n{quote}'.encode()).hexdigest()[:32]


def _statement(site, network, base, quote, order):
    """What the address of an order signs. The open quantity isn't in it, because it shrinks with each trade."""
    order_id, side, price, _quantity, address, _proof = order
    return '\n'.join(('DeFi Tome market order 1', site, network, base, quote, order_id, side, price, address))


def _gives_and_gets(side, base, quote, quantity, total):
    """What whoever has this side of a trade gives and gets."""
    return ((quote, total), (base, quantity)) if side == 'buy' else ((base, quantity), (quote, total))


def _balance(address, coin):
    if coin != 'EVR':
        balances = shared_swaps._ask('listassetbalancesbyaddress', address)
        return Decimal(str(balances.get(coin, 0))) if isinstance(balances, dict) else Decimal(0)
    found = shared_swaps._ask('getaddressbalance', {'addresses': [address]})
    return Decimal(int(found.get('balance') or 0)) / 10 ** 8 if isinstance(found, dict) else Decimal(0)


def _covered(orders, base, quote, balances):
    """The orders, best first, that what lies on their addresses is enough for.

    balances keeps what the node said, so that it is asked once per address and coin.
    """
    left, kept = {}, []
    for order in orders:
        _order_id, side, price, quantity, address, _proof = order
        price, quantity = Decimal(price), Decimal(quantity)
        coin, amount = _gives_and_gets(side, base, quote, quantity, price * quantity)[0]
        if (address, coin) not in left:
            if (address, coin) not in balances:
                balances[address, coin] = _balance(address, coin)
            left[address, coin] = balances[address, coin]
        if amount <= left[address, coin]:
            left[address, coin] -= amount
            kept.append(order)
    return kept


# ---------- What this copy tells the others ----------

def _open_orders(pair, side):
    orders = LimitOrder.objects.filter(
        trading_pair=pair, side=side, status__in=OPEN_ORDER_STATUSES,
    ).select_related('user').order_by('-price' if side == 'buy' else 'price', 'created_at')
    return [order for order in orders[:MAX_ORDERS * 2] if order.matchable_quantity > 0][:MAX_ORDERS]


def _order_row(order, pair):
    from .views import _derive_user_wif_for_address, _get_user_primary_address
    address = _get_user_primary_address(order.user)
    if not address:
        return None
    if order.share_id is None:
        order.share_id = uuid.uuid4()
        LimitOrder.objects.filter(pk=order.pk).update(share_id=order.share_id)
    plain = shared_swaps._plain
    row = [str(order.share_id), order.side, plain(order.price), plain(order.matchable_quantity), address, '']
    statement = _statement(shared_swaps._site(), pair.network_mode, pair.base_token, pair.quote_token, row)
    known = 'shared-market-proof-' + hashlib.sha256(statement.encode()).hexdigest()
    row[5] = cache.get(known)
    if not row[5]:
        try:
            wif = _derive_user_wif_for_address(order.user, address)
        except Exception:
            logger.exception('Shared markets: there is no key for order %s.', order.pk)
            return None
        try:
            row[5] = shared_swaps.RPC.signmessagewithprivkey(wif, statement)
        except Exception as exc:
            raise NodeAway(str(exc)) from exc
        cache.set(known, row[5], 24 * 3600)
    return row


def _note(content, tag, created_at):
    return nostr.make_event(
        shared_swaps.site_key(), shared_swaps.KIND_SWAP, json.dumps(content, separators=(',', ':')),
        [['d', tag], ['t', TOPIC], ['client', 'defi-tome']], created_at=created_at,
    )


def _market_content(pair, orders, last, balances):
    rows = [row for row in (_order_row(order, pair) for order in orders) if row]
    return {
        'v': VERSION, 'network': pair.network_mode, 'base': pair.base_token, 'quote': pair.quote_token,
        'orders': _covered(rows, pair.base_token, pair.quote_token, balances),
        'last': [last.tx_hash, shared_swaps._plain(last.price), shared_swaps._plain(last.quantity)] if last else None,
    }


def _can_share(pair):
    return pair.base_token != 'EVR' and shared_swaps._is_name(pair.base_token) and (
        pair.quote_token == 'EVR' or shared_swaps._is_name(pair.quote_token)
    )


def own_events():
    """Notes about markets that changed or must be repeated, and what to call with the ids that arrived."""
    network, events, state, balances, until = site_network(), [], {}, {}, time.monotonic() + SECONDS
    can_send = shared_swaps.can_send(network)
    for pair in TradingPair.objects.filter(network_mode=network).order_by('-is_active', 'pk')[:MAX_OWN_MARKETS]:
        # What the relays have now, and since when. Forgotten in time to repeat it.
        told_key, shown_key = f'shared-market-told-{pair.pk}', f'shared-market-shown-{pair.pk}'
        tag, at = _tag(network, pair.base_token, pair.quote_token), max(time.time(), (cache.get(shown_key) or 0) + 2)
        if not (pair.is_active and can_send and _can_share(pair)):
            if cache.get(shown_key):
                event = _note({'v': VERSION, 'ended': True}, tag, at)
                events.append(event)
                state[event['id']] = (told_key, None, shown_key, None)
            continue
        if shared_swaps._is_resting(network) or time.monotonic() > until:
            continue
        orders = [*_open_orders(pair, 'sell'), *_open_orders(pair, 'buy')]
        last = OrderExecution.objects.filter(trading_pair=pair).exclude(tx_hash='').order_by('-created_at').first()
        now_is = repr([
            [(order.pk, order.price, order.matchable_quantity) for order in orders], last.pk if last else None,
        ])
        if cache.get(told_key) == now_is:
            continue
        with using_network_mode(network):
            try:
                event = _note(_market_content(pair, orders, last, balances), tag, at)
            except NodeAway as exc:
                shared_swaps._rest(network, exc)
                continue
            except Exception:
                logger.exception('Shared markets: market %s could not be shared.', pair.pk)
                continue
        events.append(event)
        state[event['id']] = (told_key, now_is, shown_key, event['created_at'])

    def arrived(accepted):
        for event_id in accepted:
            if event_id in state:
                told_key, told, shown_key, shown = state[event_id]
                cache.set(told_key, told, shared_swaps.PUBLISH_AGAIN.total_seconds())
                cache.set(shown_key, shown, shared_swaps.OFFER_LIFETIME.total_seconds())

    return events, arrived


def own_trade_events():
    """Notes with the past prices of each market, for its chart elsewhere, and what to call with the ids that arrived."""
    network, events, state = site_network(), [], {}
    if not shared_swaps.can_send(network):
        return events, lambda accepted: None
    for pair in TradingPair.objects.filter(network_mode=network, is_active=True).order_by('pk')[:MAX_OWN_MARKETS]:
        trades = OrderExecution.objects.filter(trading_pair=pair).order_by('-created_at', '-pk')
        last, told_key = trades.values_list('pk', flat=True).first(), f'shared-trades-told-{pair.pk}'
        shown_key = f'shared-trades-shown-{pair.pk}'
        if last is None or cache.get(told_key) == last or not _can_share(pair):
            continue
        content = {'v': VERSION, 'network': network, 'base': pair.base_token, 'quote': pair.quote_token, 'trades': [
            [int(at.timestamp()), shared_swaps._plain(price)]
            for at, price in reversed(trades.values_list('created_at', 'price')[:MAX_TRADES])
        ]}
        event = nostr.make_event(
            shared_swaps.site_key(), shared_swaps.KIND_SWAP, json.dumps(content, separators=(',', ':')),
            [['d', _tag(network, pair.base_token, pair.quote_token) + '/trades'], ['t', TRADES_TOPIC], ['client', 'defi-tome']],
            # Of two notes from the same second, relays and other sites may keep the older one.
            created_at=max(time.time(), (cache.get(shown_key) or 0) + 2),
        )
        events.append(event)
        state[event['id']] = (told_key, last, shown_key, event['created_at'])

    def arrived(accepted):
        for event_id in accepted:
            if event_id in state:
                told_key, told, shown_key, shown = state[event_id]
                cache.set(told_key, told, shared_swaps.PUBLISH_AGAIN.total_seconds())
                cache.set(shown_key, shown, shared_swaps.OFFER_LIFETIME.total_seconds())
    return events, arrived


def is_listening():
    """Whether someone elsewhere could ask for an order, or an answer is still to come."""
    # Others can still see an order that just ended. Without an answer, they would wait for nothing.
    may_be_seen = Q(status__in=OPEN_ORDER_STATUSES) | Q(updated_at__gte=timezone.now() - shared_swaps.OFFER_LIFETIME)
    return LimitOrder.objects.filter(may_be_seen).exclude(share_id=None).exists() or (
        SharedMarketTrade.objects.filter(status=SharedMarketTrade.STATUS_ASKED).exists()
    )


# ---------- What the others tell this copy ----------

def _is_amount(text):
    return isinstance(text, str) and shared_swaps.PRICE.fullmatch(text) and 0 < Decimal(text) <= shared_swaps.MAX_AMOUNT


def _is_order(order):
    if not isinstance(order, list) or len(order) != 6 or not all(isinstance(part, str) for part in order):
        return False
    order_id, side, price, quantity, address, proof = order
    try:
        same_id = str(uuid.UUID(order_id)) == order_id
    except ValueError:
        return False
    return bool(
        same_id and side in ('buy', 'sell') and _is_amount(price) and _is_amount(quantity)
        and re.fullmatch('[1-9A-HJ-NP-Za-km-z]{26,36}', address) and len(proof) <= 120
        and Decimal(price) * Decimal(quantity) <= shared_swaps.MAX_AMOUNT
    )


def parse_note(text):
    """Check the form of a note about a market. What it claims is checked on the node afterwards."""
    wrong = SharedSwapError('That note makes no sense.')
    if len(text) > MAX_CONTENT_CHARS:
        raise wrong
    try:
        note = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise wrong from exc
    if not isinstance(note, dict) or set(note) != NOTE_FIELDS or note['v'] != VERSION:
        raise wrong
    base, quote, orders, last = note['base'], note['quote'], note['orders'], note['last']
    if note['network'] not in shared_swaps.NETWORKS or not isinstance(base, str) or not isinstance(quote, str):
        raise wrong
    if base == quote or not _can_share(SimpleNamespace(base_token=base, quote_token=quote)):
        raise wrong
    if not isinstance(orders, list) or len(orders) > 2 * MAX_ORDERS or not all(map(_is_order, orders)):
        raise wrong
    if len({order[0] for order in orders}) != len(orders):
        raise wrong
    if last is not None and not (
        isinstance(last, list) and len(last) == 3 and nostr.is_hex(last[0], 64) and all(map(_is_amount, last[1:]))
    ):
        raise wrong
    return note


def _units(coin):
    """The decimal places of a coin, or None if there is no such coin."""
    if coin == 'EVR':
        return 8
    data = shared_swaps._ask('getassetdata', coin)
    if not isinstance(data, dict) or data.get('name') != coin:
        return None
    return int(data.get('units') or 0)


def _fits(amount, units):
    return -Decimal(amount).normalize().as_tuple().exponent <= units


def _signed(note, site, order):
    try:
        return shared_swaps.RPC.verifymessage(
            order[4], order[5], _statement(site, note['network'], note['base'], note['quote'], order),
        ) is True
    except Exception:  # the node refuses a proof that is not even a signature
        return False


def _last_trade(note, at):
    """(price, time) of the latest trade, if a transaction with both sides of it is on the network.

    People can trade with themselves at any price, so this is only what other sites say.
    """
    if not note['last']:
        return None, None
    txid, price, quantity = note['last']
    price, quantity = Decimal(price), Decimal(quantity)
    if lookup_transaction(txid) != TRANSACTION_FOUND:
        return None, None
    found = shared_swaps._ask('getrawtransaction', txid, True)
    outputs = list(shared_swaps._outputs(found))
    buyers = {address for address, coin, amount in outputs if (coin, amount) == (note['base'], quantity)}
    sellers = {address for address, coin, amount in outputs if (coin, amount) == (note['quote'], price * quantity)}
    if not any(buyer != seller for buyer in buyers for seller in sellers):
        return None, None
    seconds = found.get('blocktime')
    return price, min(datetime.fromtimestamp(seconds, tz=UTC), at) if isinstance(seconds, int) else at


def remember(events):
    """Keep the newest note about each market from each copy, as far as it is true."""
    now, seen, checks, balances, until = time.time(), set(), 0, {}, time.monotonic() + SECONDS
    # Sites that are known already go first, so that a flood from new ones can't crowd them out.
    known_sites = set(SharedMarket.objects.filter(
        site__in={event['pubkey'] for event in events}, is_open=True,
    ).values_list('site', flat=True))
    for event in sorted(events, key=lambda event: event['pubkey'] not in known_sites):  # else newest first
        if time.monotonic() > until:
            break  # the rest comes by again
        site = event['pubkey']
        tag = next((tag[1] for tag in event['tags'] if len(tag) > 1 and tag[0] == 'd'), '')
        if site == shared_swaps._site() or (site, tag) in seen or event['created_at'] > now + 600:
            continue
        seen.add((site, tag))
        done = f'shared-market-read-{site}-{hashlib.sha256(tag.encode()).hexdigest()[:32]}'
        if cache.get(done, 0) >= event['created_at']:
            continue
        at = datetime.fromtimestamp(event['created_at'], tz=UTC)
        try:
            note = parse_note(event['content'])
        except SharedSwapError:
            # Also how a copy says that a market has closed.
            for market in SharedMarket.objects.filter(site=site, seen_at__lt=at):
                if _tag(market.network_mode, market.base_token, market.quote_token) == tag:
                    _store(market, [], at, is_open=False)
            continue
        network, base, quote = note['network'], note['base'], note['quote']
        if tag != _tag(network, base, quote) or network != site_network():
            continue
        market = SharedMarket.objects.filter(site=site, network_mode=network, base_token=base, quote_token=quote).first()
        if market and market.seen_at >= at:
            continue
        if not market and SharedMarket.objects.filter(site=site).count() >= MAX_MARKETS_FROM_ONE_SITE:
            continue
        known = {
            order.order_id: [order.side, order.price, order.address] for order in SharedOrder.objects.filter(
                site=site, network_mode=network, base_token=base, quote_token=quote,
            )
        }
        new = [order[0] for order in note['orders'] if known.get(order[0]) != [order[1], Decimal(order[2]), order[4]]]
        if shared_swaps._is_resting(network) or (checks and checks + len(new) > MAX_NEW_CHECKS):
            continue  # it comes by again
        checks += len(new)
        with using_network_mode(network):
            try:
                base_units, quote_units = _units(base), _units(quote)
                if base_units is None or quote_units is None:
                    continue
                orders = _covered([
                    order for order in note['orders']
                    if _fits(order[3], base_units) and _fits(order[2], quote_units)
                    and (order[0] not in new or _signed(note, site, order))
                ], base, quote, balances)
                price, traded_at = _last_trade(note, at)
            except NodeAway as exc:
                shared_swaps._rest(network, exc)
                continue
        market = market or SharedMarket(site=site, network_mode=network, base_token=base, quote_token=quote)
        if price is not None:
            if market.last_txid != note['last'][0] or traded_at < market.last_trade_at:
                market.last_txid, market.last_price, market.last_trade_at = note['last'][0], price, traded_at
        _store(market, orders, at)
        cache.set(done, event['created_at'], 3600)
    old = timezone.now() - timedelta(days=1)
    SharedMarket.objects.filter(seen_at__lt=old).delete()
    SharedOrder.objects.filter(seen_at__lt=old).delete()


def _parse_trades(text):
    """The content of a note with past prices, or None when its form is wrong."""
    try:
        note = json.loads(text) if len(text) <= MAX_CONTENT_CHARS else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(note, dict) or set(note) != {'v', 'network', 'base', 'quote', 'trades'} or note['v'] != VERSION:
        return None
    trades = note['trades']
    if not all(isinstance(note[name], str) for name in ('network', 'base', 'quote')) or not isinstance(trades, list):
        return None
    latest = time.time() + 600
    if len(trades) > MAX_TRADES or not all(
        isinstance(trade, list) and len(trade) == 2 and type(trade[0]) is int and 0 < trade[0] <= latest and _is_amount(trade[1])
        for trade in trades
    ):
        return None
    return note


def remember_trades(events):
    """Keep the past prices of markets that are known already. Nobody can check them, so they are only for the chart."""
    now = time.time()
    for event in events:  # newest first
        note = _parse_trades(event['content']) if event['created_at'] <= now + 600 else None
        if note is None or note['network'] != site_network():
            continue
        at = datetime.fromtimestamp(event['created_at'], tz=UTC)
        SharedMarket.objects.filter(
            Q(trades_at=None) | Q(trades_at__lt=at), site=event['pubkey'], network_mode=note['network'],
            base_token=note['base'], quote_token=note['quote'],
        ).update(trades=sorted(note['trades'], key=lambda trade: trade[0]), trades_at=at)


def past_prices(network_mode, base, quote):
    """[second, price] of trades on other copies, oldest first. From one that says little, at least the latest one."""
    if not relays.is_configured():
        return []
    found = []
    for market in SharedMarket.objects.filter(
        network_mode=network_mode, base_token=base, quote_token=quote, is_open=True,
        seen_at__gte=timezone.now() - shared_swaps.OFFER_LIFETIME,
    ):
        found += market.trades
        if not market.trades and market.last_trade_at:
            found.append([int(market.last_trade_at.timestamp()), str(market.last_price)])
    return sorted(found, key=lambda trade: trade[0])


@transaction.atomic
def _store(market, orders, at, is_open=True):
    market.is_open, market.seen_at = is_open, at
    market.save()
    same = {
        'site': market.site, 'network_mode': market.network_mode,
        'base_token': market.base_token, 'quote_token': market.quote_token,
    }
    SharedOrder.objects.filter(**same).exclude(order_id__in=[order[0] for order in orders]).update(is_open=False)
    for order_id, side, price, quantity, address, _proof in orders:
        SharedOrder.objects.update_or_create(site=market.site, order_id=order_id, defaults={
            **same, 'side': side, 'price': Decimal(price), 'quantity': Decimal(quantity), 'address': address,
            'is_open': True, 'seen_at': at,
        })


def current_orders(network_mode, base=None, quote=None):
    """Open orders of other copies."""
    if not relays.is_configured():
        return SharedOrder.objects.none()
    found = SharedOrder.objects.filter(
        network_mode=network_mode, is_open=True, seen_at__gte=timezone.now() - shared_swaps.OFFER_LIFETIME,
    )
    if base is not None:
        found = found.filter(base_token=base, quote_token=quote)
    return found


def markets(network_mode):
    """The markets of other copies, one for each pair of coins."""
    if not relays.is_configured():
        return []
    found = {}
    for market in SharedMarket.objects.filter(
        network_mode=network_mode, is_open=True, seen_at__gte=timezone.now() - shared_swaps.OFFER_LIFETIME,
    ):
        row = found.setdefault((market.base_token, market.quote_token), SimpleNamespace(
            base_token=market.base_token, quote_token=market.quote_token,
            slug=TradingPair.build_pair_slug(market.base_token, market.quote_token),
            sell_count=0, buy_count=0, best_sell=None, best_buy=None, last_price=None, last_trade_at=None,
        ))
        if market.last_trade_at and (not row.last_trade_at or market.last_trade_at > row.last_trade_at):
            row.last_price, row.last_trade_at = market.last_price, market.last_trade_at
    for order in current_orders(network_mode):
        row = found.get((order.base_token, order.quote_token))
        if row is None:
            continue
        if order.side == 'sell':
            row.sell_count += 1
            row.best_sell = min(order.price, row.best_sell or order.price)
        else:
            row.buy_count += 1
            row.best_buy = max(order.price, row.best_buy or order.price)
    return [found[key] for key in sorted(found)]


# ---------- Filling an order from here ----------

def _total(base, quote, network_mode, price, quantity):
    """(quantity, price for all of it), refusing what the coins can't express."""
    try:
        quantity = normalize_amount_for_asset(quantity, base, network_mode, field_label='Amount', strict=True)
        total = normalize_amount_for_asset(price * quantity, quote, network_mode, field_label='Total', strict=True)
    except ValueError as exc:
        raise SharedSwapError(str(exc)) from exc
    if quote == 'EVR' and total < MIN_EVR:
        raise SharedSwapError('That amount is too small to trade.')
    return quantity, total


def _build(order, quantity, total, address):
    """The whole trade, in which the person here pays the network fee."""
    if order.side == 'buy' and order.quote_token == 'EVR':
        return wallet_rpc.create_raw_atomic_evr_asset_swap_transaction(
            payer_address=order.address, seller_address=address, asset_name=order.base_token,
            asset_quantity=quantity, payment_evr=total,
        )
    if order.quote_token == 'EVR':
        return wallet_rpc.create_raw_atomic_asset_evr_swap_transaction(
            seller_address=order.address, buyer_address=address, asset_name=order.base_token,
            asset_quantity=quantity, payment_evr=total,
        )
    (gives, given), (gets, got) = _gives_and_gets(order.side, order.base_token, order.quote_token, quantity, total)
    # Here "buyer" is only the one who pays the fee.
    return wallet_rpc.create_raw_atomic_asset_asset_swap_transaction(
        seller_address=order.address, buyer_address=address, seller_asset_name=gives, seller_asset_quantity=given,
        buyer_asset_name=gets, buyer_asset_quantity=got,
    )


def name_of_half(half):
    return hashlib.sha256(str(half).encode()).hexdigest()


def take(user, order, quantity):
    """Sign this person's half of a trade that fills (part of) an order elsewhere, and pass it on."""
    from .views import _derive_user_wif_for_address, _get_user_primary_address, _get_verified_available_token_balance
    network = order.network_mode
    if network != get_active_network_mode():
        raise SharedSwapError('This order is on the other network.')
    mine = SharedMarketTrade.objects.filter(user=user)
    if mine.filter(status=SharedMarketTrade.STATUS_ASKED).exists():
        raise SharedSwapError('Another trade of yours is still waiting for an answer. Give it a moment.')
    if mine.filter(site=order.site, order_id=order.order_id, status__in=SharedMarketTrade.LOOSE_STATUSES).exists():
        raise SharedSwapError(
            'You already tried this order, and that trade could still go through. Withdraw it under My orders first.'
        )
    with using_network_mode(network):
        order = current_orders(network).filter(pk=order.pk).first()
        if order is None:
            raise SharedSwapError('This order has ended, or the site it is on has gone offline.')
        try:
            assert_broadcast_allowed('sendrawtransaction', network)
        except BroadcastBlockedError as exc:
            raise SharedSwapError(str(exc)) from exc
        address = _get_user_primary_address(user)
        if not address:
            raise SharedSwapError('Create your wallet first.')
        if address == order.address:
            raise SharedSwapError('This is your own order.')
        quantity, total = _total(order.base_token, order.quote_token, network, order.price, quantity)
        if quantity > order.quantity:
            raise SharedSwapError(f'Only {shared_swaps._plain(order.quantity)} of this order is still open.')
        try:
            (coin, amount), _gets = _gives_and_gets(
                order.side_here, order.base_token, order.quote_token, quantity, total,
            )
            if _get_verified_available_token_balance(user, coin) < amount:
                raise SharedSwapError(f'You don\'t have {shared_swaps._plain(amount)} {coin} free for this.')
            require_evr_with_fees(address, amount if coin == 'EVR' else 0, transactions=1)
            built = _build(order, quantity, total, address)
            half, _complete = shared_swaps._sign(built['raw_tx'], _derive_user_wif_for_address(user, address))
        except NodeAway as exc:
            raise SharedSwapError('The Evrmore node of this site did not answer. Try again in a moment.') from exc
        except InsufficientSpendableBalance as exc:
            raise SharedSwapError(
                'Not all coins for this trade are ready. Coins that just moved need a new block first, '
                'which takes about a minute.'
            ) from exc
        except SharedSwapError:
            raise
        except Exception as exc:
            raise SharedSwapError(str(exc)) from exc
    if len(half) > shared_swaps.MAX_TX_CHARS:
        raise SharedSwapError('The coins for this trade are in too many small pieces. Try a smaller amount.')
    try:
        with transaction.atomic():
            trade = SharedMarketTrade.objects.create(
                user=user, site=order.site, order_id=order.order_id, network_mode=network,
                base_token=order.base_token, quote_token=order.quote_token, side=order.side_here, price=order.price,
                quantity=quantity, maker_address=order.address, address=address, half=half,
            )
    except IntegrityError as exc:
        raise SharedSwapError('Another trade of yours is still waiting for an answer. Give it a moment.') from exc
    text = json.dumps({
        'v': VERSION, 'fill': order.order_id, 'quantity': shared_swaps._plain(quantity), 'tx': half,
    })
    if not relays.exchange([shared_swaps._message(order.site, text)], []).accepted:
        # Still watched: the note may have arrived although nobody said so.
        trade.status = SharedMarketTrade.STATUS_UNANSWERED
        trade.error = 'The other site could not be reached.'
        trade.save()
        raise SharedSwapError(trade.error)
    return trade


def _essence(transaction_):
    """What a transaction spends and pays, which stays the same when the other half is added."""
    return (
        [(spent.get('txid'), spent.get('vout')) for spent in transaction_.get('vin') or []],
        [
            (str(output.get('value')), (output.get('scriptPubKey') or {}).get('hex'))
            for output in transaction_.get('vout') or []
        ],
    )


def _is_same(half, txid):
    """Whether this transaction is on the network and is the one that this half belongs to."""
    if not nostr.is_hex(txid, 64):
        return False
    state = lookup_transaction(txid)
    if state == TRANSACTION_UNKNOWN:
        raise CannotTell
    if state != TRANSACTION_FOUND:
        return False
    ask = shared_swaps._ask
    return _essence(ask('getrawtransaction', txid, True)) == _essence(ask('decoderawtransaction', half))


def _finish(trade, status, txid='', error=''):
    SharedMarketTrade.objects.filter(pk=trade.pk).update(
        status=status, txid=txid, error=error[:300], updated_at=timezone.now(),
    )
    trade.status, trade.txid, trade.error = status, txid, error


def read_answer(site, message):
    """Believe an answer once this site's own node agrees. False = it doesn't know the trade yet."""
    is_read = True
    for trade in SharedMarketTrade.objects.filter(
        site=site, order_id=message['fill'],
        status__in=(SharedMarketTrade.STATUS_ASKED, SharedMarketTrade.STATUS_UNANSWERED),
    ):
        if message.get('half') != name_of_half(trade.half):
            continue  # about an earlier try
        if isinstance(message.get('txid'), str):
            with using_network_mode(trade.network_mode):
                try:
                    is_read = _is_same(trade.half, message['txid'])
                except CannotTell:
                    is_read = False
                if is_read:
                    _finish(trade, SharedMarketTrade.STATUS_COMPLETED, message['txid'])
        elif isinstance(message.get('error'), str):
            reason = ''.join(char for char in message['error'] if char.isprintable())[:200]
            _finish(trade, SharedMarketTrade.STATUS_FAILED, error=f'The other site said: {reason}')
    return is_read


def _is_gone_for_good(spent):
    """Whether another transaction that is in a block has used this coin. One that only waits can still vanish."""
    ask = shared_swaps._ask
    if ask('gettxout', spent['txid'], spent['vout'], False):
        return False
    made_in = lookup_transaction(spent['txid'])
    if made_in == TRANSACTION_UNKNOWN:
        raise CannotTell
    return made_in == TRANSACTION_FOUND and bool(ask('getrawtransaction', spent['txid'], True).get('confirmations'))


def _fate(raw, address):
    """What became of a trade of this address: its id, '' if it can never happen, or None if it still can."""
    ask = shared_swaps._ask
    spends = ask('decoderawtransaction', raw).get('vin') or []
    if all(ask('gettxout', spent['txid'], spent['vout'], True) for spent in spends):
        return None
    pending = ask('getaddressmempool', {'addresses': [address]}) or []
    mined = ask('getaddresstxids', {'addresses': [address]}) or []
    for txid in dict.fromkeys([*(item.get('txid') for item in pending), *reversed(mined[-MAX_ADDRESS_HISTORY:])]):
        if _is_same(raw, txid):
            return txid
    return '' if any(map(_is_gone_for_good, spends)) else None


def _look_for(trade):
    """Whether a trade without a good answer went through after all, or never can any more."""
    if cache.get(f'shared-market-gone-{trade.pk}'):
        return
    txid = _fate(trade.half, trade.address)
    if txid:
        _finish(trade, SharedMarketTrade.STATUS_COMPLETED, txid)
    elif txid == '':
        cache.set(f'shared-market-gone-{trade.pk}', 1, 48 * 3600)
        if trade.status == SharedMarketTrade.STATUS_WITHDRAWN:
            return
        _finish(
            trade, SharedMarketTrade.STATUS_ENDED,
            error=f'{trade.error} Its coins have moved, so this trade can no longer happen. Nothing was paid.'.strip(),
        )


def follow_trades(now):
    """Give up on silent sites, and find out what became of trades without an answer."""
    SharedMarketTrade.objects.filter(
        status=SharedMarketTrade.STATUS_ASKED, created_at__lt=now - shared_swaps.ANSWER_PATIENCE,
    ).update(
        status=SharedMarketTrade.STATUS_UNANSWERED, updated_at=now, error='The other site did not confirm the trade.',
    )
    loose = SharedMarketTrade.objects.filter(status__in=SharedMarketTrade.LOOSE_STATUSES)
    withdrawn = SharedMarketTrade.objects.filter(
        status=SharedMarketTrade.STATUS_WITHDRAWN, updated_at__gte=now - timedelta(days=1),
    ).order_by('-updated_at')
    until = time.monotonic() + SECONDS
    for trade in [*loose.order_by('-created_at')[:50], *withdrawn[:20]]:
        if time.monotonic() > until:
            return
        if shared_swaps._is_resting(trade.network_mode) or not cache.add(f'shared-market-look-{trade.pk}', 1, 60):
            continue
        with using_network_mode(trade.network_mode):
            try:
                _look_for(trade)
            except CannotTell:
                pass
            except NodeAway as exc:
                shared_swaps._rest(trade.network_mode, exc)
    # Trades sent from here whose arrival was not certain.
    uncertain = MarketFillSettlement.objects.filter(
        status__in=MarketFillSettlement.OPEN_STATUSES, created_at__lt=now - timedelta(minutes=2),
    ).exclude(txid='').exclude(buyer__isnull=False, seller__isnull=False).select_related('trading_pair', 'buyer', 'seller')
    for settlement in uncertain[:50]:
        network = settlement.trading_pair.network_mode
        if time.monotonic() > until:
            return
        if shared_swaps._is_resting(network) or not cache.add(f'shared-market-fill-{settlement.pk}', 1, 60):
            continue
        with using_network_mode(network):
            try:
                _clear_up(settlement)
            except CannotTell:
                pass
            except NodeAway as exc:
                shared_swaps._rest(network, exc)
            except Exception:  # an operator may have settled it at the same moment
                logger.exception('Shared markets: fill %s could not be cleared up.', settlement.pk)


def _clear_up(settlement):
    """Find out what became of a trade that was held here, and send it again if it never arrived."""
    from .views import _get_user_primary_address
    if lookup_transaction(settlement.txid) == TRANSACTION_FOUND:
        settle_reconciled_fill(settlement, settlement.txid)
        return
    if not settlement.signed_tx:
        return
    # Whoever filled the order can sign again, which gives the same trade another id.
    txid = _fate(settlement.signed_tx, _get_user_primary_address(settlement.buyer or settlement.seller))
    if txid:
        settle_reconciled_fill(settlement, txid)
    elif txid == '':
        release_fill(settlement, 'Its coins were used for something else.')
    elif shared_swaps.can_send(settlement.trading_pair.network_mode):
        try:
            settle_reconciled_fill(settlement, submit_signed_transaction(settlement.signed_tx))
        except (BroadcastUncertain, TransactionRejected) as exc:
            logger.info('Shared markets: fill %s is still open: %s', settlement.pk, exc)


def withdraw(user, trade):
    """Send a coin that an unanswered trade needs back to its owner. Then the trade can't happen any more."""
    from .views import _derive_user_wif_for_address
    with using_network_mode(trade.network_mode):
        try:
            _look_for(trade)
            if not trade.can_withdraw:
                if trade.status == SharedMarketTrade.STATUS_COMPLETED:
                    raise SharedSwapError('This trade has gone through after all.')
                return
            assert_broadcast_allowed('sendrawtransaction', trade.network_mode)
            coins = []
            for spent in shared_swaps._ask('decoderawtransaction', trade.half).get('vin') or []:
                output = shared_swaps._ask('gettxout', spent['txid'], spent['vout'], True)
                address, coin, amount = shared_swaps._coin_of(output or {})
                if (address, coin) == (trade.address, 'EVR'):
                    coins.append(({'txid': spent['txid'], 'vout': spent['vout']}, amount))
            if not coins:
                raise SharedSwapError('This trade can\'t be withdrawn. Moving your coins to a new address also ends it.')
            raw = wallet_rpc.create_raw_return_transaction(trade.address, coins)
            signed = wallet_rpc.sign_raw_transaction(raw, [_derive_user_wif_for_address(user, trade.address)])
            txid = submit_signed_transaction(signed)
        except NodeAway as exc:
            raise SharedSwapError('The Evrmore node of this site did not answer. Try again in a moment.') from exc
        except CannotTell as exc:
            raise SharedSwapError('The Evrmore node of this site can\'t say what became of this trade.') from exc
        except SharedSwapError:
            raise
        except BroadcastUncertain as exc:
            raise SharedSwapError('We could not confirm that this worked. Look again in a minute.') from exc
        except Exception as exc:
            raise SharedSwapError(str(exc)) from exc
    _finish(trade, SharedMarketTrade.STATUS_WITHDRAWN, txid)


# ---------- Filling an order that was placed here ----------

def check_half(raw, address, gives, gets):
    """Refuse a trade that takes more from this address than agreed, or brings less.

    A stranger wrote it. The key of this address signs every input it fits, so each one is looked up.
    """
    trade = shared_swaps._decode(raw)
    change = {'EVR': Decimal(0), gives[0]: Decimal(0), gets[0]: Decimal(0)}
    is_part = False
    if len(trade.get('vin') or []) > MAX_INPUTS:
        raise SharedSwapError('The coins for this trade are in too many small pieces.')
    for spent in trade.get('vin') or []:
        output = shared_swaps._ask('gettxout', spent.get('txid'), spent.get('vout'), True) if spent.get('txid') else None
        if not output:
            raise SharedSwapError('Some of the coins in this trade were just used for another one. Try again in a minute.')
        if address not in ((output.get('scriptPubKey') or {}).get('addresses') or []):
            continue
        owner, coin, amount = shared_swaps._coin_of(output, is_spent=True)
        if owner != address or coin != gives[0]:
            raise SharedSwapError('That trade takes something that is not for sale.')
        is_part = True
        change[coin] -= amount
        if coin != 'EVR':  # EVR that lies with a coin stays with its owner
            change['EVR'] -= Decimal(str(output.get('value') or 0))
    paid = [(coin, amount) for owner, coin, amount in shared_swaps._outputs(trade) if owner == address]
    if len({coin for coin, _amount in paid}) != len(paid):
        # Many tiny pieces would cost their owner more to spend than they are worth.
        raise SharedSwapError('That trade pays in more pieces than needed.')
    for coin, amount in paid:
        if coin in change:
            change[coin] += amount
    agreed = {'EVR': Decimal(0), gives[0]: Decimal(0), gets[0]: Decimal(0)}
    agreed[gives[0]] -= gives[1]
    agreed[gets[0]] += gets[1]
    if not is_part or any(change[coin] < agreed[coin] for coin in agreed):
        raise SharedSwapError('That trade does not match the order.')


def _uncommitted(order, address, coin):
    """What this address has for this order, after everything else its owner has promised."""
    own = BalanceLock.objects.filter(limit_order=order, status='locked').first()
    locked = BalanceLock.get_total_locked(order.user, coin, network_mode=order.trading_pair.network_mode)
    return _balance(address, coin) - Decimal(locked) + (own.amount if own else 0)


def settle(order_id, quantity, raw):
    """Add the half of whoever placed an order to a trade from elsewhere, and send it. Returns its id."""
    from .views import _derive_user_wif_for_address, _get_user_primary_address
    gone = SharedSwapError('This order has ended, or someone else was faster.')
    if not _is_amount(quantity):
        raise SharedSwapError('That trade could not be read.')
    quantity = Decimal(quantity)
    try:
        order = LimitOrder.objects.select_related('trading_pair', 'user').get(share_id=uuid.UUID(order_id))
    except (LimitOrder.DoesNotExist, ValueError) as exc:
        raise gone from exc
    pair = order.trading_pair
    if not shared_swaps.can_send(pair.network_mode):
        raise SharedSwapError('This site can\'t send anything right now.')
    if not pair.is_active or order.status not in OPEN_ORDER_STATUSES or order.matchable_quantity < quantity:
        raise gone
    with using_network_mode(pair.network_mode):
        address = _get_user_primary_address(order.user)
        quantity, total = _total(pair.base_token, pair.quote_token, pair.network_mode, order.price, quantity)
        gives, gets = _gives_and_gets(order.side, pair.base_token, pair.quote_token, quantity, total)
        try:
            check_half(raw, address, gives, gets)
            if _uncommitted(order, address, gives[0]) < gives[1]:
                raise gone
            signed, is_complete = shared_swaps._sign(raw, _derive_user_wif_for_address(order.user, address))
        except NodeAway as exc:
            raise SharedSwapError('The other site can\'t reach its Evrmore node right now.') from exc
        if not is_complete:
            raise SharedSwapError('That trade is not signed.')
        txid = signed_transaction_id(signed)
        # Held before it is sent, so that nobody else gets the same amount, here or elsewhere.
        is_buy = order.side == 'buy'
        settlement = begin_fill(
            trading_pair=pair, buyer=order.user if is_buy else None, seller=None if is_buy else order.user,
            price=order.price, quantity=quantity, buyer_order=order if is_buy else None,
            seller_order=None if is_buy else order, txid=txid, signed_tx=signed,
        )
        if settlement is None:
            raise gone
        try:
            submit_signed_transaction(signed)
        except BroadcastUncertain as exc:
            # The amount stays on hold until the trade is found. The other side looks for it by itself.
            logger.warning('Shared markets: fill %s may or may not have been sent.', settlement.pk)
            mark_fill_uncertain(settlement, txid, str(exc))
            return txid
        except Exception as exc:
            release_fill(settlement, str(exc))
            raise SharedSwapError('The Evrmore network did not accept the trade.') from exc
        settle_fill(settlement, txid)
    return txid
