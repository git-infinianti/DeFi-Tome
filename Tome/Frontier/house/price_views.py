"""Prices that people report over the network."""
from decimal import Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect
from django.utils import timezone

from Settings.access import FEATURE_PRICE_REPORTING, user_has_feature_access
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required
from Wallet.asset_names import normalize_asset_name

from Chain import service_fees
from Chain import elsewhere
from . import prices
from Frontier.house.models import PriceReport, PriceSource
from Chain.chain import EVR, ChainError
from Chain.page import announce, attempt, coin_choices, chain_page, chain_view

CHART_WIDTH, CHART_HEIGHT, CHART_MARGIN = 640, 200, 10


def price_reporter_required(view):
    """Only trusted people may change prices, because they decide who can borrow."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not user_has_feature_access(request.user, FEATURE_PRICE_REPORTING):
            messages.error(request, 'Only site staff can report prices or manage price sources.')
            return redirect('price_feeds')
        return view(request, *args, **kwargs)
    return wrapped


@chain_view
def price_feeds(request):
    return chain_page(request, 'frontier/house/prices.html', lambda: {
        'prices': prices.list_prices(),
        'other_prices': elsewhere.prices(),
        'sources': PriceSource.objects.here().select_related('open_action'),
        'can_report': user_has_feature_access(request.user, FEATURE_PRICE_REPORTING),
    })


@login_required
@price_reporter_required
@password_required('report a price', recent_ok=True)
@chain_view
def submit_price(request):
    coin = (request.POST.get('coin') or request.GET.get('coin') or '').strip()
    price = request.POST.get('price', '').strip()
    unusual = ''
    if request.method == 'POST':
        def report():
            nonlocal unusual
            try:
                return prices.report_price(
                    request.user, coin, price,
                    # Names what was confirmed, so changing the form asks again.
                    accept_unusual=request.POST.get('accept_unusual') == f'{coin} {price}',
                )
            except prices.UnusualPrice as exc:
                unusual = str(exc)
                return None
        action = attempt(request, report)
        if action:
            announce(request, action, f'{action.summary}.')
            return redirect('price_feeds')
    return chain_page(request, 'frontier/house/report_price.html', lambda: {
        'source': prices.active_source(request.user),
        'coins': coin_choices(request.user, skip={EVR}, chosen=coin),
        'coin': coin,
        'price': price,
        'unusual': unusual,
        'confirmation': f'{coin} {price}',
    })


@chain_view
def price_history(request, coin):
    coin = normalize_asset_name(coin)

    def load():
        reports, changes = prices.coin_history(coin)
        combined = {change.report.pk: change.price for change in changes if change.report}
        for report in reports:
            report.combined = combined.get(report.pk)
        now = timezone.now()
        return {
            'summary': prices.PriceSummary(coin, prices.live_reports(coin).get(coin, ())),
            'reports': reports,
            'now': now,
            'chart': price_chart(changes, now),
            **check_context(request, coin),
        }
    return chain_page(request, 'frontier/house/price_history.html', lambda: {'coin': coin, **load()})


def check_context(request, coin):
    """The report a visitor wants to compare with the network, and the result."""
    number = request.GET.get('check', '')
    if not (number.isascii() and number.isdigit() and len(number) < 19):
        return {}
    report = get_object_or_404(
        PriceReport.objects.select_related('source', 'action'),
        pk=number, coin=coin, source__network_mode=get_current_network_mode(),
    )
    try:
        findings = prices.verify_report(report)
    except ChainError as exc:
        return {'checked': report, 'check_problem': str(exc)}
    return {
        'checked': report,
        'findings': findings,
        'check_ok': all(finding.matches for finding in findings),
    }


def price_chart(changes, now):
    """Coordinates of a step line, or None when there are fewer than two prices to draw.

    A price holds until the next change, and the line is broken while there was none.
    """
    known = [change for change in changes if change.price is not None]
    if len(known) < 2:
        return None
    low, high = min(change.price for change in known), max(change.price for change in known)
    start = changes[0].at
    length = max((now - start).total_seconds(), 1)

    def x(moment):
        part = Decimal((moment - start).total_seconds() / length)
        return round(CHART_MARGIN + part * (CHART_WIDTH - 2 * CHART_MARGIN), 1)

    def y(price):
        part = (price - low) / (high - low) if high > low else Decimal('0.5')
        return round(CHART_HEIGHT - CHART_MARGIN - part * (CHART_HEIGHT - 2 * CHART_MARGIN), 1)

    steps, drawing = [], False
    for change, following in zip(changes, [*changes[1:], None], strict=True):
        if change.price is None:
            drawing = False
            continue
        steps.append(f'{"L" if drawing else "M"}{x(change.at)} {y(change.price)}')
        steps.append(f'H{x(following.at if following else now)}')
        drawing = True
    return {
        'path': ' '.join(steps),
        'points': [{'x': x(change.at), 'y': y(change.price), 'change': change} for change in known if change.report],
        'low': low, 'high': high, 'start': start,
        'width': CHART_WIDTH, 'height': CHART_HEIGHT,
        'top': CHART_MARGIN, 'bottom': CHART_HEIGHT - CHART_MARGIN,
    }


@login_required
@price_reporter_required
@password_required('register a price source', recent_ok=True, when=lambda request: request.POST.get('action') == 'register', summarize=service_fees.confirmation)
@chain_view
def manage_oracle(request):
    if request.method == 'POST':
        if request.POST.get('action') == 'register':
            action = attempt(
                request, prices.register_source, request.user,
                request.POST.get('name'), request.POST.get('description'),
                fee_quote=request.POST.get('root_service_fee', ''),
            )
            if action:
                announce(request, action, f'{action.summary}.')
        elif request.POST.get('action') in ('turn_on', 'turn_off'):
            _turn(request, request.POST['action'] == 'turn_on')
        return redirect('manage_oracle')
    return chain_page(request, 'frontier/house/price_sources.html', lambda: {
        'sources': PriceSource.objects.here().select_related('reporter', 'open_action'),
        'own_source': prices.active_source(request.user),
        'service_fee': service_fees.quote(),
    })


def _turn(request, is_active):
    number = request.POST.get('source', '')
    source = get_object_or_404(PriceSource.objects.here(), pk=number if number.isascii() and number.isdigit() and len(number) < 19 else 0)

    def change():
        prices.set_source_active(source, is_active)
        return True
    if attempt(request, change):
        messages.success(request, (
            f'{source.name} is on. Its prices count again.' if is_active
            else f'{source.name} is off. Its prices no longer count.'
        ))
