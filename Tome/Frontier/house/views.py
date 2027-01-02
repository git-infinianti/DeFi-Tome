"""Counting House home (Quib Frontier), first-time setup and history."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect

from User.password_check import password_required

from Frontier.house.models import LendingMarket, PriceSource, SavingsDesk
from Chain import elsewhere
from Chain import issuer as issuers
from Chain.models import ChainAction, OutsideRequest
from Chain.page import attempt, chain_page, chain_view
from Tome.rpc_client import get_current_network_mode


@chain_view
def home(request):
    def load():
        from .pools import list_pools
        return {
            'pools': list_pools(),
            'market_count': LendingMarket.objects.here().count() + len(elsewhere.markets()),
            'desk_count': SavingsDesk.objects.here().count() + len(elsewhere.desks()),
            'source_count': PriceSource.objects.here().filter(is_active=True).count(),
        }
    return chain_page(request, 'frontier/house/home.html', load)


@login_required
@user_passes_test(lambda user: user.is_staff)
@password_required('set up the Counting House', summarize=lambda request: (
    f"Reissue {request.POST.get('existing_root', '')} with Counting House metadata and one additional unit, "
    f"and transfer its control token to the site's own wallet on {get_current_network_mode()}. "
    f"Network burn: {issuers.existing_setup_cost()} EVR, plus the network fee."
    if request.POST.get('setup_mode') == 'existing' else
    f"Create a new main asset on {get_current_network_mode()} for 500 EVR plus the network fee."
))
@chain_view
def setup(request):
    if request.method == 'POST':
        mode = request.POST.get('setup_mode', 'new')
        network = request.POST.get('setup_network')
        if (network is not None or mode == 'existing') and network != get_current_network_mode():
            messages.error(request, 'The network changed. Choose your asset again on this network. Nothing was sent.')
            return redirect('house_setup')
        if mode == 'existing':
            result = attempt(request, issuers.adopt_existing, request.user, request.POST.get('existing_root'))
        elif mode == 'new':
            result = attempt(request, issuers.set_up, request.user, request.POST.get('root_name'))
        else:
            messages.error(request, 'Choose whether to use an existing asset or create a new one.')
            result = None
        if result:
            messages.success(request, 'The Counting House is being set up. It is ready after the next block.')
        return redirect('house_setup')
    def load():
        eligible, fixed = ([], []) if issuers.get_issuer() else issuers.owned_roots(request.user)
        return {
            'setup_network': get_current_network_mode(),
            'owned_roots': eligible,
            'fixed_roots': fixed,
            'reissue_cost': issuers.existing_setup_cost() if eligible else None,
        }
    return chain_page(request, 'frontier/house/setup.html', load)


@login_required
@chain_view
def transactions(request):
    return chain_page(request, 'frontier/house/transactions.html', lambda: {
        'actions': ChainAction.objects.here().filter(user=request.user)[:200],
        'requests': OutsideRequest.objects.here().filter(user=request.user).exclude(status=OutsideRequest.STATUS_DONE)[:50],
        'is_waiting': OutsideRequest.objects.filter(user=request.user, status__in=OutsideRequest.OPEN_STATUSES).exists(),
    })
