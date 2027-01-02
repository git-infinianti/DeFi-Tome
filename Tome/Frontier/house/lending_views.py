"""Pages for lending, borrowing and paying back."""
from decimal import Decimal, InvalidOperation

from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import Http404
from django.shortcuts import redirect
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required
from User.templatetags.site_tags import amount as plain

from Chain import service_fees
from Chain import elsewhere
from . import lending, risk
from Chain.chain import EVR, ChainError, balance, user_addresses
from .lending import money
from Frontier.house.models import LendingMarket, Loan, PriceReport
from Chain.page import announce, attempt, coin_choices, chain_page, chain_view

# Receipts gain value every second, so a deposit gets slightly fewer of them a minute later.
RECEIPT_TOLERANCE = Decimal('0.999')


def _is_confirm(request):
    return request.POST.get('step') == 'confirm'


def _limit(value):
    """The limit someone agreed to, carried along by the form."""
    try:
        limit = Decimal(str(value))
    except InvalidOperation as exc:
        raise ChainError('Check the numbers first, then confirm.') from exc
    if not limit.is_finite():
        raise ChainError('Check the numbers first, then confirm.')
    return limit


def _evr_value(value):
    return f'{plain(round(value, 4))} EVR'


def _percent(value):
    return f'{value:.2f}% a year'


# ---------- Overview ----------

def _home_page(request, quote_for=None):
    def load():
        user = request.user if request.user.is_authenticated else None
        states = lending.list_markets(user)
        coins = risk.town_coins()
        return {
            'markets': [(state, lending.current_price(state.market.coin, state.market), risk.status(state, coins)) for state in states],
            'unsafe_loans': lending.unsafe_loans(),
            'quote': attempt(request, _liquidation_quote, quote_for) if quote_for else None,
        }
    return chain_page(request, 'frontier/house/lending_home.html', load)


@chain_view
def lending_home(request):
    return _home_page(request)


@login_required
@user_passes_test(lambda user: user.is_staff)
@password_required('start lending a coin', recent_ok=True, summarize=service_fees.confirmation)
@chain_view
def open_market(request):
    if request.method == 'POST':
        action = attempt(request, lending.open_market, request.user, request.POST.get('coin'), request.POST, fee_quote=request.POST.get('root_service_fee', ''))
        if action:
            announce(request, action, 'The lending pot is being made.')
            return redirect('lending_home')
    defaults = {setting.name: LendingMarket._meta.get_field(setting.name).default for setting in lending.SETTINGS}
    values = request.POST or defaults
    return chain_page(request, 'frontier/house/lending_open.html', lambda: {
        'coin': request.POST.get('coin', ''),
        'service_fee': service_fees.quote(),
        # Each coin has one pot.
        'coins': coin_choices(request.user, skip=set(LendingMarket.objects.here().values_list('coin', flat=True))),
        'settings': [(setting, values.get(setting.name, '')) for setting in lending.SETTINGS],
    })


# ---------- Lending coins ----------

def _deposit_quote(form):
    state, amount, receipts = lending.quote_deposit(lending.get_market(form.get('market')), form.get('amount'))
    market = state.market
    least = lending.to_amount(int(lending.to_sats(receipts) * RECEIPT_TOLERANCE))
    return {
        'elsewhere': market.elsewhere, 'assets': (market.coin, ''),
        'title': f'Lend {money(amount, market.coin)}',
        'rows': [
            ('You put in', money(amount, market.coin)),
            ('You get', f'{plain(receipts)} receipt coins'),
            ('At least', f'{plain(least)} receipt coins'),
            ('Savers earn about', _percent(state.savings_rate)),
            ('In the pot to take out now', money(state.cash, market.coin)),
        ],
        'action': reverse('deposit_funds'),
        'fields': {'market': market.ref, 'amount': f'{amount:f}', 'min_receipts': f'{least:f}'},
        'button': f'Lend {money(amount, market.coin)}',
    }


def _deposit(user, form):
    return lending.deposit(user, lending.get_market(form.get('market')), form.get('amount'), _limit(form.get('min_receipts')))


@login_required
@password_required('lend coins', recent_ok=True, when=_is_confirm)
@chain_view
def deposit_funds(request):
    if _is_confirm(request):
        action = attempt(request, _deposit, request.user, request.POST)
        if action:
            announce(request, action, f'{action.summary}.')
            return redirect('manage_positions')

    def load():
        addresses = user_addresses(request.user)
        return {
            'markets': [
                (state, balance(addresses, state.market.coin))
                for state in lending.list_markets() if state.is_ready and state.market.is_open
            ],
            'form': _form(request),
            'quote': _preview(request, _deposit_quote),
        }
    return chain_page(request, 'frontier/house/lending_deposit.html', load)


def _form(request):
    """What was typed, or the coin someone picked on the page before."""
    return request.POST if request.method == 'POST' else {'market': request.GET.get('market', '')}


def _preview(request, quote):
    if request.method == 'POST' and not _is_confirm(request):
        return attempt(request, quote, request.POST)
    return None


@login_required
@require_POST
@password_required('take out your coins', recent_ok=True)
@chain_view
def withdraw_deposit(request):
    def withdraw():
        return lending.withdraw(
            request.user, lending.get_market(request.POST.get('market')), request.POST.get('amount'),
            everything='everything' in request.POST,
        )
    action = attempt(request, withdraw)
    if action:
        announce(request, action, f'{action.summary}.')
    return redirect('manage_positions')


# ---------- Borrowing ----------

def _borrow_quote(form):
    terms = lending.quote_borrow(
        lending.get_market(form.get('market')), form.get('amount'), form.get('collateral_coin'), form.get('collateral_amount'),
    )
    market = terms.market
    a_month = round(terms.amount * terms.rate / 100 * 30 / 365, 4)
    return {
        'elsewhere': market.elsewhere, 'assets': (market.coin, terms.collateral_coin),
        'title': f'Borrow {money(terms.amount, market.coin)}',
        'rows': [
            ('You receive', money(terms.amount, market.coin)),
            ('You lock up', money(terms.collateral_amount, terms.collateral_coin)),
            ('Conservative collateral value' if terms.protected else 'Its value now', _evr_value(terms.collateral_value)),
            *([('New town-currency credit limit', f'{terms.borrow_limit}% of conservatively valued collateral'),
               ('Confirmed observation window', f'{terms.history_hours} hours')] if terms.protected else []),
            ('Yearly rate, fixed for this loan', f'{terms.rate}%'),
            ('Interest for 30 days, about', money(a_month, market.coin)),
            ('Others may pay it off if the locked coins fall below', _evr_value(terms.unsafe_below)),
            ('Cost of the loan ticket', '5 EVR'),
        ],
        'action': reverse('borrow_funds'),
        'fields': {
            'market': market.ref, 'amount': f'{terms.amount:f}', 'collateral_coin': terms.collateral_coin,
            'collateral_amount': f'{terms.collateral_amount:f}', 'max_rate': str(terms.rate),
        },
        'button': f'Lock up {money(terms.collateral_amount, terms.collateral_coin)} and borrow',
    }


def _borrow(user, form):
    return lending.borrow(
        user, lending.get_market(form.get('market')), form.get('amount'),
        form.get('collateral_coin'), form.get('collateral_amount'), max_rate=_limit(form.get('max_rate')),
    )


def _priced_coins():
    """Coins that may have a price right now. The exact check happens when a loan is worked out."""
    coins = PriceReport.objects.filter(
        expires_at__gt=timezone.now(), source__is_active=True, source__network_mode=get_current_network_mode(),
    ).order_by('coin').values_list('coin', flat=True).distinct()
    return [EVR, *sorted({*coins, *(price.coin for price in elsewhere.prices())} - {EVR})]


@login_required
@password_required('take a loan', recent_ok=True, when=_is_confirm)
@chain_view
def borrow_funds(request):
    if _is_confirm(request):
        action = attempt(request, _borrow, request.user, request.POST)
        if action:
            announce(request, action, f'{action.summary}.')
            return redirect('manage_positions')
    return chain_page(request, 'frontier/house/lending_borrow.html', lambda: {
        'markets': [state for state in lending.list_markets() if state.is_ready and state.market.is_open],
        'collateral_coins': _priced_coins(),
        'town_ltv': risk.ltv_percent(),
        'town_sources': risk.sources_needed(),
        'town_warmup': risk.minimum_window_hours(),
        'form': _form(request),
        'quote': _preview(request, _borrow_quote),
    })


@login_required
@require_POST
@password_required('pay back a loan', recent_ok=True)
@chain_view
def repay_loan(request):
    def repay():
        return lending.repay(
            request.user, lending.get_loan(request.POST.get('loan', '')), request.POST.get('amount'), everything='everything' in request.POST,
        )
    action = attempt(request, repay)
    if action:
        announce(request, action, f'{action.summary}.')
    return redirect('manage_positions')


@login_required
@chain_view
def manage_positions(request):
    return chain_page(request, 'frontier/house/lending_manage.html', lambda: {
        'deposits': [state for state in lending.list_markets(request.user) if state.user_receipts],
        'loans': lending.held_loans(request.user),
        'ended_loans': Loan.objects.filter(
            borrower=request.user, market__network_mode=get_current_network_mode(),
            status__in=(Loan.STATUS_REPAID, Loan.STATUS_LIQUIDATED),
        ).select_related('market', 'close_action')[:20],
    })


# ---------- Paying off an unsafe loan ----------

def _liquidation_quote(loan):
    terms = lending.quote_liquidation(loan)
    loan_coin, coin = terms.loan.market.coin, terms.loan.collateral_coin
    if terms.shortfall:
        rows = [
            ('The loan owes', money(terms.debt, loan_coin)),
            ('You pay what the locked coins cover', money(terms.pay, loan_coin)),
        ]
    else:
        rows = [('You pay the whole loan', money(terms.pay, loan_coin))]
    rows += [
        ('Worth of what you pay', _evr_value(terms.pay_value)),
        ('You get', money(terms.receive, coin)),
        ('Worth of what you get', _evr_value(terms.receive_value)),
    ]
    if terms.rest:
        rows.append(('Goes back to the borrower', money(terms.rest, coin)))
    if terms.shortfall:
        rows.append(('Lost to the lenders', money(terms.shortfall, loan_coin)))
    if terms.receive_value <= terms.pay_value:
        rows.append(('Careful', 'You would get less than you pay'))
    return {
        'elsewhere': terms.loan.elsewhere, 'assets': (loan_coin, terms.loan.collateral_coin),
        'title': 'Pay off an unsafe loan',
        'rows': rows,
        'action': reverse('liquidate_loan', args=[terms.loan.ref]),
        'fields': {'min_receive': f'{terms.receive:f}'},
        'button': f'Pay {money(terms.pay, loan_coin)}',
    }


@login_required
@password_required('pay off this loan', recent_ok=True, when=_is_confirm)
@chain_view
def liquidate_loan(request, loan_id):
    if request.method != 'POST':
        return redirect('lending_home')
    try:
        loan = lending.get_loan(loan_id)
    except ChainError as exc:
        raise Http404 from exc
    if not _is_confirm(request):
        return _home_page(request, quote_for=loan)

    def liquidate():
        return lending.liquidate(request.user, loan, _limit(request.POST.get('min_receive')))
    action = attempt(request, liquidate)
    if action:
        announce(request, action, f'{action.summary}.')
        return redirect('manage_positions')
    return redirect('lending_home')
