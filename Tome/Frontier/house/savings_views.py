"""Pages for saving at a fixed or a changing rate."""
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import reverse
from django.utils import timezone

from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import savings
from Frontier.house.models import SavingsDesk
from Practice.chain import ISSUE_COSTS, PracticeError, call, to_amount
from Practice.page import announce, attempt, practice_page, practice_view
from .pool_views import coins_held

# A share of a lending market is worth a little more every minute, so the receipts for a
# deposit shrink slightly while someone reads the numbers.
RECEIPT_TOLERANCE = Decimal('0.999')
CERTIFICATE_COST = to_amount(ISSUE_COSTS['unique'][1])
sends_money = password_required(
    'do this', recent_ok=True, when=lambda request: request.POST.get('step') == 'confirm',
)


def forms_only(view):
    """These addresses only take forms. Someone who opens one goes to the savings page."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method != 'POST':
            return redirect('rates_marketplace')
        return view(request, *args, **kwargs)
    return wrapped


def _or_404(get, ref):
    try:
        return get(ref)
    except PracticeError as exc:
        raise Http404 from exc


def _posted_desk(request):
    return _or_404(savings.get_desk, request.POST.get('desk', ''))


def _posted_limit(request, name):
    """A limit the person agreed to, carried along in a hidden field."""
    try:
        limit = Decimal(request.POST.get(name, ''))
    except InvalidOperation as exc:
        raise PracticeError('Check the numbers first, then confirm.') from exc
    if not limit.is_finite():
        raise PracticeError('Check the numbers first, then confirm.')
    return limit


def _changing_rates(user):
    """The lending markets, or why they can't be shown. The rest of the page still works."""
    from .lending import list_markets
    try:
        return {'markets': list_markets(user)}
    except PracticeError as exc:
        return {'markets_problem': str(exc)}


def _certificates(user):
    now = timezone.now()
    return [
        # A part of a day still counts as a day to wait.
        {'bond': bond, 'is_due': bond.matures_at <= now, 'days_left': -((now - bond.matures_at) // timedelta(days=1))}
        for bond in savings.certificates_of(user)
    ]


def _marketplace(request, quote=None):
    def load():
        # When the node is off, say so once instead of waiting for it at every desk.
        call('getblockcount')
        changing = _changing_rates(request.user)
        return {
            'desks': savings.list_desks(),
            'certificates': _certificates(request.user),
            **changing,
            'my_markets': [state for state in changing.get('markets', ()) if state.user_receipts],
            'certificate_cost': CERTIFICATE_COST,
            'quote': quote,
            'typed': request.POST,
        }
    return practice_page(request, 'frontier/house/savings.html', load)


@login_required
@practice_view
def rates_marketplace(request):
    return _marketplace(request)


@login_required
@user_passes_test(lambda user: user.is_staff)
@practice_view
def open_desk(request):
    """Start a savings desk, or change what one offers. Neither sends a transaction."""
    if request.method == 'POST':
        rates = {days: request.POST.get(f'rate_{days}') for days in savings.DEFAULT_RATES}
        if request.POST.get('desk'):
            number = request.POST['desk']
            desk = get_object_or_404(SavingsDesk.objects.here(), pk=number if number.isdecimal() else 0)
            attempt(request, _change_desk, request, desk, rates)
        else:
            desk = attempt(request, savings.open_desk, request.user, request.POST.get('coin'), rates)
            if desk:
                messages.success(
                    request, f'{desk.coin} savings are open. Add coins to the interest fund before anyone can save.',
                )
        return redirect('open_savings_desk')
    return practice_page(request, 'frontier/house/open_desk.html', lambda: {
        'desks': [savings.desk_state(desk) for desk in savings.own_desks()],
        'coins': coins_held(request.user),
        'default_terms': [
            {'days': days, 'label': savings.term_label(days), 'rate': rate}
            for days, rate in savings.DEFAULT_RATES.items()
        ],
    })


def _change_desk(request, desk, rates):
    savings.change_desk(desk, rates, is_open=request.POST.get('is_open') == 'on')
    messages.success(request, f'Saved. The new {desk.coin} rates only apply to new certificates.')


@login_required
@forms_only
@sends_money
@practice_view
def fund_desk(request):
    desk = _posted_desk(request)
    action = attempt(request, savings.fund_desk, request.user, desk, request.POST.get('amount'))
    if action:
        announce(request, action, f'You added to the {desk.coin} interest fund.')
    return redirect('rates_marketplace')


@login_required
@forms_only
@sends_money
@practice_view
def purchase_fixed_bond(request):
    desk = _posted_desk(request)
    amount, days = request.POST.get('amount'), request.POST.get('term_days')
    if request.POST.get('step') == 'confirm':
        action = attempt(request, lambda: savings.buy_bond(
            request.user, desk, amount, days, min_rate=_posted_limit(request, 'min_rate'),
        ))
        if action:
            announce(request, action, 'Your savings certificate is on its way to your wallet.')
        return redirect('rates_marketplace')

    bond = attempt(request, savings.quote_bond, desk, amount, days)
    return _marketplace(request, quote=bond and {
        'elsewhere': desk.elsewhere, 'title': f'Save {desk.coin} for {savings.term_label(bond.days)}',
        'rows': (
            ('You put in', f'{shown_amount(bond.principal)} {desk.coin}'),
            ('Rate, fixed until the end', f'{shown_amount(bond.rate)}% a year'),
            ('Interest you earn', f'{shown_amount(bond.interest)} {desk.coin}'),
            ('You get back', f'{shown_amount(bond.payout)} {desk.coin}'),
            ('On', f'{bond.matures_at:%B %d, %Y}'),
            ('Cost of the certificate', f'{shown_amount(CERTIFICATE_COST)} EVR, plus a small network fee'),
        ),
        'action': reverse('purchase_fixed_bond'),
        'fields': {
            'desk': desk.ref, 'amount': f'{bond.principal:f}', 'term_days': bond.days, 'min_rate': f'{bond.rate:f}',
        },
        'button': f'Save {shown_amount(bond.principal)} {desk.coin}',
    })


@login_required
@forms_only
@sends_money
@practice_view
def redeem_bond(request, bond_id):
    bond = _or_404(savings.get_bond, bond_id)
    action = attempt(request, savings.redeem_bond, request.user, bond)
    if action:
        announce(request, action, f'{shown_amount(bond.payout)} {bond.desk.coin} is on its way to your wallet.')
    return redirect('rates_marketplace')


@login_required
@forms_only
@sends_money
@practice_view
def open_variable_savings(request):
    from . import lending
    market = _or_404(lending.get_market, request.POST.get('market', ''))
    if request.POST.get('step') == 'confirm':
        action = attempt(request, lambda: lending.deposit(
            request.user, market, request.POST.get('amount'), min_receipts=_posted_limit(request, 'min_receipts'),
        ))
        if action:
            announce(request, action, f'Your {market.coin} is on its way to savings.')
        return redirect('rates_marketplace')
    return _marketplace(request, quote=attempt(request, _quote_deposit, market, request.POST.get('amount')))


def _quote_deposit(market, typed):
    from .lending import quote_deposit
    state, amount, receipts = quote_deposit(market, typed)
    return {
        'elsewhere': market.elsewhere, 'title': f'Save {market.coin} at a changing rate',
        'rows': (
            ('You put in', f'{shown_amount(amount)} {market.coin}'),
            ('Rate today', f'{state.savings_rate:.2f}% a year'),
            ('The rate can change', 'Yes, at any time'),
            ('You can take it out', 'When you like, unless everything is lent out at that moment'),
        ),
        'action': reverse('open_variable_savings'),
        'fields': {
            'market': market.ref, 'amount': f'{amount:f}', 'min_receipts': f'{receipts * RECEIPT_TOLERANCE:.8f}',
        },
        'button': f'Save {shown_amount(amount)} {market.coin}',
    }


@login_required
@forms_only
@sends_money
@practice_view
def withdraw_variable_savings(request, market_id):
    from . import lending
    market = _or_404(lending.get_market, market_id)
    action = attempt(request, lambda: lending.withdraw(
        request.user, market, request.POST.get('amount'), everything=bool(request.POST.get('everything')),
    ))
    if action:
        announce(request, action, f'Your {market.coin} is on its way back to your wallet.')
    return redirect('rates_marketplace')
