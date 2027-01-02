"""Conservative admission control for *new* loans involving a town currency.

This is not a price oracle for liquidation or settlement. Neither a spot swap
nor a missing observation can change an existing loan's terms. Credit is
limited by independently confirmed price history, sustained direct EVR pool
depth and actual lending reserves. History starts when the job first observes
it; it is never backfilled from a current spot price.
"""
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from statistics import median

from decouple import config
from django.conf import settings
from django.db.models import Q
from django.utils import timezone

from Chain.chain import EVR, ChainError, call, spendable_outputs, to_amount
from Chain.models import ChainAction
from Frontier.models import COIN, Land, Ware
from Tome.rpc_client import get_current_network_mode
from .models import Loan, LoanPayment, PriceReport, TokenPool, TownPoolObservation

ZERO = Decimal(0)
MAX_GAP = timedelta(minutes=25)  # scheduled pool readings are ten minutes apart
MIN_SPACING = timedelta(minutes=5)
REPORT_AGE = timedelta(hours=24)
RETENTION = timedelta(days=3)


def _setting(name, default, least, most):
    value = getattr(settings, name, None)
    try:
        value = config(name, default=default, cast=int) if value is None else int(value)
    except (TypeError, ValueError):
        # Bad environment values must not turn off risk protection or interrupt old-loan servicing.
        value = default
    return max(least, min(most, value))


def minimum_window_hours():
    # Normally use 24 hours; only shorten when earlier history is not available.
    return _setting('TOWN_CREDIT_PRICE_HOURS', 6, 6, 24)


def sources_needed():
    # Town credit may demand more, never fewer than the existing site-wide minimum or three.
    from .prices import sources_needed as usual
    return max(3, usual(), _setting('TOWN_CREDIT_REPORT_SOURCES', 3, 3, 100))


def _fraction(name, default, least, most):
    return Decimal(_setting(name, default, least, most)) / 100


def ltv_percent():
    return Decimal(_setting('TOWN_CREDIT_LTV_PERCENT', 30, 1, 30))


def pool_fraction():
    return _fraction('TOWN_CREDIT_POOL_PERCENT', 10, 1, 10)


def utilization_fraction():
    return _fraction('TOWN_CREDIT_UTILIZATION_PERCENT', 80, 1, 80)


def divergence_fraction():
    return _fraction('TOWN_CREDIT_DIVERGENCE_PERCENT', 25, 1, 25)


def town_coins(coins=None):
    """Every non-EVR currency identified by this site's towns on this network."""
    rows = Ware.objects.filter(unit=COIN, land__network_mode=get_current_network_mode()).exclude(
        Q(asset=EVR) | Q(land__status=Land.STATUS_FAILED),
    )
    if coins is not None:
        rows = rows.filter(asset__in=coins)
    return set(rows.values_list('asset', flat=True))


def lock_town_coins(coins):
    """Serialize new exposure to the same town asset across different lending markets."""
    list(Ware.objects.select_for_update().filter(
        unit=COIN, land__network_mode=get_current_network_mode(), asset__in=coins,
    ).exclude(land__status=Land.STATUS_FAILED).order_by('pk').values_list('pk', flat=True))


def risk_coins(market, collateral):
    return set() if market.elsewhere else town_coins((market.coin, collateral))


class CreditUnavailable(ChainError):
    """New credit is suspended; this does not prevent an existing loan being paid back."""


class HistoryGap(CreditUnavailable):
    """Earlier observations aren't available. Try a shorter declared warm-up window."""


def _wait(coin, detail, *, gap=False):
    error = HistoryGap if gap else CreditUnavailable
    return error(f'New credit involving {coin} is paused: {detail}')


@dataclass(frozen=True)
class PriceHistory:
    current: Decimal
    average: Decimal
    lowest: Decimal
    highest: Decimal


def _seconds(delta):
    return Decimal(delta // timedelta(microseconds=1)) / 1_000_000


def _median_checked(coin, current):
    values = list(current.values())
    if len(values) < sources_needed():
        raise _wait(coin, f'at least {sources_needed()} different confirmed price reporters must cover the full price window.', gap=True)
    middle = median(values)
    if max(values) - min(values) > middle * divergence_fraction():
        raise _wait(coin, 'confirmed price reporters disagree too much.')
    return middle


def _confirmed_reports(coin, now, start):
    network = get_current_network_mode()
    confirmed = ChainAction.STATUS_CONFIRMED
    return list(PriceReport.objects.filter(
        coin=coin, source__network_mode=network, source__is_active=True,
        source__open_action__status=confirmed, source__open_action__network_mode=network,
        action__status=confirmed, action__network_mode=network,
        expires_at__gt=start, created_at__gte=start - REPORT_AGE, created_at__lte=now,
    ).select_related('source__open_action', 'action').order_by('pk'))


def report_history(coin, now, start, *, reports=None):
    """Time-weighted median with full continuous independent-quorum coverage.

    A report starts counting only at its own *observed confirmation* (or later
    source confirmation), not when someone submitted an unconfirmed report.
    The newest confirmed report of a person replaces their previous one, even
    when two active channels belong to that person; a report never revives
    after it has been superseded or expired.
    """
    if reports is None:
        reports = _confirmed_reports(coin, now, start)
    events = []
    for report in reports:
        value = report.price_evr
        when = max(report.created_at, report.action.updated_at, report.source.open_action.updated_at)
        end = min(report.expires_at, report.created_at + REPORT_AGE)
        if not value.is_finite() or value <= ZERO or not when < end or when > now or end <= start:
            continue
        # On a tie, apply expiry then newly confirmed prices, ordered by id.
        events += [(when, 1, report.pk, report.source.reporter_id, value),
                   (end, 0, report.pk, report.source.reporter_id, value)]
    events.sort()
    current, ids, newest, known = {}, {}, {}, []
    total, cursor = ZERO, start
    # Fill every elapsed interval from start to now; gaps never receive invented prices.
    for at, starts, pk, person, price in events:
        if at > now:
            break
        if at > cursor:
            value = _median_checked(coin, current)
            known.append(value)
            total += value * _seconds(at - cursor)
            cursor = at
        if starts:
            # A late-confirming older report must not replace a newer one.
            if pk > newest.get(person, 0):
                current[person], ids[person], newest[person] = price, pk, pk
        elif ids.get(person) == pk:
            current.pop(person, None)
            ids.pop(person, None)
    current_price = _median_checked(coin, current)
    if cursor < now:
        total += current_price * _seconds(now - cursor)
    known.append(current_price)
    return PriceHistory(current_price, total / _seconds(now - start), min(known), max(known))


def _direct_pools(coins):
    network = get_current_network_mode()
    return TokenPool.objects.here().filter(
        open_action__status=ChainAction.STATUS_CONFIRMED, open_action__network_mode=network, vault__network_mode=network,
    ).filter(Q(coin_a=EVR, coin_b__in=coins) | Q(coin_b=EVR, coin_a__in=coins)).select_related('vault', 'open_action')


def _pool_coin(pool):
    return pool.coin_b if pool.coin_a == EVR else pool.coin_a


def _confirmed_amount(address, coin, height):
    request = {'addresses': [address]}
    if coin != EVR:
        request['assetName'] = coin
    rows = call('getaddressutxos', request)
    if not isinstance(rows, list):
        raise ChainError('Could not read confirmed pool outputs.')
    total = 0
    for item in rows:
        try:
            sats, at = int(item['satoshis']), int(item['height'])
        except (KeyError, TypeError, ValueError) as exc:
            raise ChainError('Could not read confirmed pool outputs.') from exc
        if not 0 < at <= height or sats < 0:
            raise ChainError('Pool outputs did not match the confirmed chain.')
        total += sats
    return to_amount(total)


def observe_pool(pool):
    """Read direct EVR reserves at one confirmed tip, not mempool balance.

    A changing vault is deliberately not a historical observation. Missing
    observations leave gaps and cannot increase admissible credit.
    """
    from .pools import SHARE_SUPPLY
    coin = _pool_coin(pool)
    address = pool.vault.address
    try:
        height = int(call('getblockcount'))
        block = str(call('getbestblockhash'))
    except (ValueError, TypeError, ArithmeticError) as exc:
        raise _wait(coin, 'the node returned an invalid chain tip.') from exc
    if height <= 0 or len(block) != 64 or str(call('getblockhash', height)) != block:
        raise _wait(coin, 'the chain tip is changing; try again after a block.')
    pending = call('getaddressmempool', {'addresses': [address]}, True)
    if not isinstance(pending, list) or pending:
        raise _wait(coin, 'the pool vault has unsettled transactions.')
    evr = _confirmed_amount(address, EVR, height)
    other = _confirmed_amount(address, coin, height)
    shares = _confirmed_amount(address, pool.share_asset, height)
    # Empty pools may have been donated funds. They are not usable credit depth.
    if not ZERO <= shares < SHARE_SUPPLY:
        evr = other = ZERO
    pending = call('getaddressmempool', {'addresses': [address]}, True)
    if not isinstance(pending, list) or pending or str(call('getbestblockhash')) != block:
        raise _wait(coin, 'the pool changed while its reserves were being checked.')
    return height, block, evr, other


def refresh_observations(*, now=None):
    """Scheduled, network-local, read-only observations; keep a bounded history."""
    supplied_time = now
    now = now or timezone.now()
    network = get_current_network_mode()
    TownPoolObservation.objects.filter(pool__network_mode=network, observed_at__lt=now - RETENTION).delete()
    problems = 0
    for pool in _direct_pools(town_coins()):
        try:
            last = pool.credit_observations.order_by('-observed_at', '-id').first()
            if last and now - last.observed_at < MIN_SPACING:
                continue
            height, block, evr, other = observe_pool(pool)
            if last and (last.height > height or str(call('getblockhash', last.height)) != last.block_hash):
                # A reorganization invalidates our historical series. Rebuild from real new observations.
                pool.credit_observations.all().delete()
            TownPoolObservation.objects.create(
                pool=pool, observed_at=supplied_time or timezone.now(), height=height, block_hash=block, evr_reserve=evr, town_reserve=other,
            )
        except (ChainError, ValueError, TypeError, ArithmeticError):
            problems += 1
    return problems


@dataclass(frozen=True)
class PoolHistory:
    price: PriceHistory
    evr_depth: Decimal
    town_depth: Decimal


def _observations(pool, now, start):
    return list(pool.credit_observations.filter(observed_at__gte=start - MAX_GAP, observed_at__lte=now))


def pool_history(coin, now, start, *, live, pool=None, observations=None):
    if pool is None:
        pool = _direct_pools({coin}).first()
    if pool is None:
        raise _wait(coin, 'there is no confirmed direct EVR pool.')
    if observations is None:
        observations = _observations(pool, now, start)
    earlier = [row for row in observations if row.observed_at <= start]
    before = earlier[-1] if earlier else None
    if before is None or start - before.observed_at > MAX_GAP:
        raise _wait(coin, 'the funded EVR pool needs more continuous observed reserve history.', gap=True)
    samples = [before, *(row for row in observations if row.observed_at > start)]
    last = samples[-1]
    if len(samples) < 3 or now - last.observed_at > MAX_GAP or last.height <= before.height:
        raise _wait(coin, 'the confirmed pool observations are stale or the chain has not advanced.', gap=True)
    evr_depth = min(row.evr_reserve for row in samples)
    town_depth = min(row.town_reserve for row in samples)
    if min(evr_depth, town_depth) <= ZERO:
        raise _wait(coin, 'the EVR pool was empty during the price window.')
    weighted, values = ZERO, []
    for row, following in zip(samples, [*samples[1:], None], strict=True):
        ended = following.observed_at if following else now
        if ended - row.observed_at > MAX_GAP:
            raise _wait(coin, 'confirmed pool observations have a gap in the price window.', gap=True)
        value = row.evr_reserve / row.town_reserve
        values.append(value)
        weighted += value * _seconds(ended - max(start, row.observed_at))
    evr, other = last.evr_reserve, last.town_reserve
    if live:
        height, _block, evr, other = observe_pool(pool)
        if height < last.height or str(call('getblockhash', last.height)) != last.block_hash:
            raise _wait(coin, 'the chain was reorganized after the last observation.')
        if min(evr, other) <= ZERO:
            raise _wait(coin, 'the current EVR pool is empty.')
    current = evr / other
    values.append(current)
    return PoolHistory(
        PriceHistory(current, weighted / _seconds(now-start), min(values), max(values)),
        min(evr_depth, evr), min(town_depth, other),
    )


@dataclass(frozen=True)
class CoinRisk:
    coin: str
    report_price: Decimal
    low: Decimal
    high: Decimal
    evr_depth: Decimal
    town_depth: Decimal
    history_hours: int

    @property
    def unit_limit(self):
        # In both supported currencies, even with a stressed price.
        return min(self.town_depth, self.evr_depth / self.high) * pool_fraction()


def assess(coin, *, now=None, live=True):
    """Combine the independently confirmed report history with direct-market depth."""
    now = now or timezone.now()
    baseline = now - timedelta(hours=24)
    pool_ref = _direct_pools({coin}).first()
    if pool_ref is None:
        raise _wait(coin, 'there is no confirmed direct EVR pool.')
    rows = _confirmed_reports(coin, now, baseline)
    observed = _observations(pool_ref, now, baseline)
    # At most two historical queries per asset, including when the longest
    # covered window is still warming up. Try shorter gaps in memory.
    for hours in range(24, minimum_window_hours() - 1, -1):
        start = now - timedelta(hours=hours)
        try:
            reports = report_history(coin, now, start, reports=rows)
            pool = pool_history(coin, now, start, live=False, pool=pool_ref, observations=observed)
        except HistoryGap:
            if hours == minimum_window_hours():
                raise
            continue
        break
    # Re-read the live confirmed pool only once, after finding continuous history.
    if live:
        pool = pool_history(coin, now, start, live=True, pool=pool_ref, observations=observed)
    # Divergence or high volatility makes even a small position unreliable.
    side = (reports.current, reports.average, pool.price.current, pool.price.average)
    if max(side) - min(side) > min(side) * divergence_fraction():
        raise _wait(coin, 'the confirmed reports and direct EVR pool diverge too much.')
    low, high = min(reports.lowest, pool.price.lowest), max(reports.highest, pool.price.highest)
    if high - low > low * divergence_fraction():
        raise _wait(coin, 'the confirmed price has moved too far during the observation window.')
    return CoinRisk(coin, reports.current, low, high, pool.evr_depth, pool.town_depth, hours)


def _exposed_loans():
    """Until a close is confirmed, the position still consumes risk capacity."""
    return Loan.objects.filter(
        market__network_mode=get_current_network_mode(),
    ).exclude(open_action__status=ChainAction.STATUS_FAILED).filter(
        Q(status=Loan.STATUS_ACTIVE) | Q(close_action__status__in=ChainAction.OPEN_STATUSES),
    )


def borrowed_principal(loans):
    values = list(loans.values_list('principal', flat=True))
    # A repayment that has not settled does not free credit capacity.
    payments = LoanPayment.objects.filter(
        loan__in=loans, action__status__in=ChainAction.OPEN_STATUSES,
    ).values_list('principal_paid', flat=True)
    return sum(values, ZERO) + sum(payments, ZERO)


def exposure_left(protection):
    # Both borrowed and collateral units consume this coin's single shared
    # budget, even when they live in different lending markets.
    loans = _exposed_loans()
    locked = sum(loans.filter(collateral_coin=protection.coin).values_list('collateral_amount', flat=True), ZERO)
    borrowed = borrowed_principal(loans.filter(market__coin=protection.coin))
    return max(ZERO, protection.unit_limit - locked - borrowed)


def market_capacity(state, *, live=True):
    """Keep a share of actual capital liquid; accrued interest is not a reserve."""
    cash = state.cash
    if live:
        # Pending deposits (or unconfirmed change) do not inflate available capital.
        outputs = spendable_outputs([state.market.vault.address], state.market.coin)
        cash = min(cash, to_amount(sum(one.sats for one in outputs if one.height > 0)))
    principal = borrowed_principal(_exposed_loans().filter(market=state.market))
    limit = min(utilization_fraction(), state.market.optimal_use / 100)
    return max(ZERO, min(cash, (cash + principal) * limit - max(principal, state.lent)))


def check_capacity(state, amount, collateral_amount, loan_risk, collateral_risk):
    """Refuse new credit above reserve/depth capacity; never called to repay or close."""
    if amount > market_capacity(state):
        raise CreditUnavailable('New town-currency credit is paused for this amount: the lending pot must keep liquid reserves. Borrow less or wait for repayments.')
    if loan_risk and amount > exposure_left(loan_risk):
        raise _wait(loan_risk.coin, 'the sustained EVR pool depth cannot support that much outstanding borrowed exposure.')
    if collateral_risk and collateral_amount > exposure_left(collateral_risk):
        raise _wait(collateral_risk.coin, 'too much of the coin is already locked against loans for its sustained EVR pool depth.')


@dataclass(frozen=True)
class CreditStatus:
    available: Decimal = ZERO
    reason: str = ''
    history_hours: int = 0


def status(state, coins):
    """Read-only indicative capacity for a local market lending a town coin."""
    if not coins or not state.is_ready or state.market.elsewhere:
        return None
    if not state.market.is_open:
        return CreditStatus(reason='This lending market is closed for new loans.')
    try:
        if state.market.coin not in coins:
            available = market_capacity(state, live=False)
            return CreditStatus(available, '' if available > ZERO else 'Liquid reserves are at the new town-credit limit.')
        protection = assess(state.market.coin, live=False)
        available = min(market_capacity(state, live=False), exposure_left(protection))
        return CreditStatus(available, '' if available > ZERO else 'New credit capacity is exhausted.', protection.history_hours)
    except ChainError as exc:
        return CreditStatus(reason=str(exc))
