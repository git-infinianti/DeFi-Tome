"""Indicative wallet/explorer values. Never used for trading or lending.

Use confirmed, current local Counting House reports first. If there are not
enough, a currently funded direct EVR pool offers an indicative spot quote.
Pool snapshots are collected by the scheduler, not by a wallet page request.
"""
import json
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation

from django.db.models import Q
from django.utils import timezone

from Chain.chain import EVR, ChainError
from Chain.models import ChainAction
from Settings.evr_price import display_amount, snapshot_path, write_snapshot
from Tome.rpc_client import get_current_network_mode
from . import pools, prices
from .models import PriceReport, TokenPool

POOL_FRESH_FOR = timedelta(minutes=30)
NETWORKS = ('mainnet', 'testnet')


def _ordinary(coin):
    return bool(coin and not any(mark in coin for mark in '#~!$'))


def pool_path(network):
    if network not in NETWORKS:
        raise ValueError('Unknown network')
    common = snapshot_path()
    return common.with_name(f'counting-house-values-{network}.json') if common else None


def refresh_pools(*, now=None, path=None):
    network = get_current_network_mode()
    path = path if path is not None else pool_path(network)
    if path is None:
        raise ValueError('A persistent site database is required for pool prices')
    now = now or timezone.now()
    quotes, problems = {}, 0
    # Never copy other-node or other-site pool data into the local valuation.
    found = TokenPool.objects.here().filter(open_action__status=ChainAction.STATUS_CONFIRMED,
                                            open_action__network_mode=network, vault__network_mode=network).filter(
        Q(coin_a=EVR) | Q(coin_b=EVR),
    ).select_related('vault', 'open_action')
    for pool in found:
        try:
            state = pools.load_state(pool)
            if not state.is_ready or not state.has_coins:
                continue
            coin = pool.coin_b if pool.coin_a == EVR else pool.coin_a
            evr = state.reserve_a if pool.coin_a == EVR else state.reserve_b
            other = state.reserve_b if pool.coin_a == EVR else state.reserve_a
            if _ordinary(coin) and evr > 0 and other > 0:
                quotes[coin] = {'evr': str(evr), 'asset': str(other), 'checked_at': now.isoformat()}
        except (ChainError, InvalidOperation, ValueError, ArithmeticError):
            problems += 1
    write_snapshot(path, {'network': network, 'quotes': quotes})
    return problems


def _pool_quotes(network, *, now=None, path=None):
    now = now or timezone.now()
    path = path if path is not None else pool_path(network)
    if path is None:
        return {}
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if data['network'] != network:
            return {}
        result = {}
        for coin, item in data['quotes'].items():
            try:
                when = datetime.fromisoformat(item['checked_at'])
                if timezone.is_naive(when) or not timedelta(0) <= now - when <= POOL_FRESH_FOR:
                    continue
                evr, asset = Decimal(item['evr']), Decimal(item['asset'])
                if not _ordinary(coin) or not all(v.is_finite() and 0 < v <= Decimal(21_000_000_000) for v in (evr, asset)):
                    continue
                result[coin] = (evr / asset, when, evr)
            except (KeyError, TypeError, ValueError, InvalidOperation, ArithmeticError):
                continue
        return result
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return {}


def _reports(coins, network):
    # Do not allow a pending or failed chain action to establish a valuation.
    rows = PriceReport.objects.filter(
        coin__in=coins, source__network_mode=network, source__is_active=True,
        source__open_action__status=ChainAction.STATUS_CONFIRMED, source__open_action__network_mode=network,
        action__status=ChainAction.STATUS_CONFIRMED, action__network_mode=network, expires_at__gt=timezone.now(),
    ).order_by('id')
    latest = {}
    for report in rows:
        if report.price_evr.is_finite() and report.price_evr > 0:
            latest.setdefault(report.coin, {})[report.source_id] = report
    return latest


def estimates(coins, network, market):
    """Read all requested estimates in one DB query and one snapshot read."""
    ordinary = {coin for coin in coins if _ordinary(coin)}
    if not ordinary:
        return {}
    if network not in NETWORKS:
        return {}
    reports = _reports(ordinary - {EVR}, network) if ordinary - {EVR} else {}
    pool_quotes = _pool_quotes(network)
    available = {EVR: {'rate': Decimal(1), 'source': 'Real EVR reference'}} if EVR in ordinary else {}
    for coin in ordinary - {EVR}:
        current = tuple(reports.get(coin, {}).values())
        if len(current) >= prices.sources_needed():
            available[coin] = {'rate': prices.combine(current), 'source': 'Counting House report',
                               'sources': len(current), 'updated': max(row.created_at for row in current)}
        elif coin in pool_quotes:
            rate, updated, reserve = pool_quotes[coin]
            available[coin] = {'rate': rate, 'source': 'Counting House EVR pool spot',
                               'updated': updated, 'pool_reserve': display_amount(reserve)}
    usd_rate = market.get('usd_rate')
    for value in available.values():
        rate = value['rate']
        value['unit_evr'] = display_amount(rate)
        value['unit_usd'] = display_amount(rate * usd_rate) if usd_rate is not None else None
    return available


def holding(estimate, quantity, market):
    if estimate is None:
        return None
    total = estimate['rate'] * Decimal(quantity)
    usd = market.get('usd_rate')
    return {**estimate, 'total_evr': display_amount(total),
            'total_usd': display_amount(total * usd) if usd is not None else None}
