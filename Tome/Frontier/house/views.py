"""Counting House home (Quib Frontier), first-time setup and history."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect

from User.password_check import password_required

from Frontier.house.models import LendingMarket, PriceSource, SavingsDesk
from Chain import elsewhere
from Chain import issuer as issuers
from Chain.chain import ChainError, NodeUnavailable
from Chain.models import ChainAction, OutsideRequest
from Chain.page import announce, attempt, chain_page, chain_view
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


def _setup_summary(request):
    post = request.POST
    mode, network = post.get('setup_mode', 'new'), get_current_network_mode()
    if mode == 'existing':
        return (
            f"Reissue {post.get('existing_root', '')} with Counting House metadata and "
            f"{post.get('quantity', '0')} additional unit(s), and transfer its control token to the site's own wallet "
            f"on {network}. Network burn: {issuers.existing_setup_cost()} EVR, plus the network fee."
        )
    if mode == 'fund':
        return (f"Transfer {post.get('quantity', '')} {post.get('setup_root', '')} from your admin wallet to the "
                f"site treasury on {network}. You pay the network fee and any asset toll in EVR.")
    if mode == 'distribute':
        return (f"Transfer {post.get('quantity', '')} {post.get('setup_root', '')} from the site treasury to your "
                f"admin wallet on {network}. You pay the network fee and any asset toll in EVR.")
    if mode == 'mint':
        return (f"Reissue {post.get('quantity', '')} {post.get('setup_root', '')} to the site treasury on {network}. "
                f"Network burn: {issuers.existing_setup_cost()} EVR, plus the network fee.")
    return (f"Create {post.get('root_name', '')} on {network}, with {post.get('quantity', '1')} units in the site treasury "
            f"and {post.get('units', '0')} decimal places, for 500 EVR plus the network fee.")


@login_required
@user_passes_test(lambda user: user.is_staff)
@password_required('manage the Counting House main asset', summarize=_setup_summary)
@chain_view
def setup(request):
    if request.method == 'POST':
        mode = request.POST.get('setup_mode', 'new')
        network = request.POST.get('setup_network')
        if (network is not None or mode != 'new') and network != get_current_network_mode():
            messages.error(request, 'The network changed. Choose your asset again on this network. Nothing was sent.')
            return redirect('house_setup')
        if mode == 'fund':
            action = attempt(request, issuers.fund_root, request.user, request.POST.get('setup_root'), request.POST.get('quantity'))
            if action:
                announce(request, action, 'Your existing units are on their way to the site treasury.')
            return redirect('house_setup')
        if mode == 'distribute':
            action = attempt(request, issuers.distribute_root, request.user, request.POST.get('setup_root'), request.POST.get('quantity'))
            if action:
                announce(request, action, 'The ordinary units are on their way to your wallet.')
            return redirect('house_setup')
        if mode == 'mint':
            action = attempt(request, issuers.mint_root, request.user, request.POST.get('setup_root'), request.POST.get('quantity'))
            if action:
                announce(request, action, 'The additional units are being made.')
            return redirect('house_setup')
        if mode == 'existing':
            quantity = request.POST.get('quantity', '0')
            if quantity.strip() and set(quantity.strip()) == {'0'}:
                cost = issuers.existing_setup_cost(quantity)
                if request.POST.get('metadata_only_cost') != str(cost):
                    messages.error(request, 'The metadata-only reissue cost changed. Review the fee again. Nothing was sent.')
                    return redirect('house_setup')
            result = attempt(request, issuers.adopt_existing, request.user, request.POST.get('existing_root'), quantity)
        elif mode == 'new':
            result = attempt(request, issuers.set_up, request.user, request.POST.get('root_name'),
                             request.POST.get('quantity', '1'), request.POST.get('units', '0'))
        else:
            messages.error(request, 'Choose whether to use an existing asset or create a new one.')
            result = None
        if result:
            messages.success(request, 'The Counting House is being set up. It is ready after the next block.')
        return redirect('house_setup')
    def load():
        selected = issuers.get_issuer()
        eligible, fixed = ([], []) if selected else issuers.owned_roots(request.user)
        root_state, root_problem = None, ''
        if selected and (not selected.action or selected.action.status == ChainAction.STATUS_CONFIRMED):
            try:
                root_state = issuers.root_state(selected, request.user)
            except NodeUnavailable:
                raise
            except ChainError as exc:
                root_problem = str(exc)
        return {
            'setup_network': get_current_network_mode(),
            'owned_roots': eligible,
            'fixed_roots': fixed,
            'reissue_cost': issuers.existing_setup_cost(),
            'metadata_only_cost': issuers.existing_setup_cost(0) if eligible else None,
            'default_root_supply': issuers.DEFAULT_ROOT_SUPPLY,
            'max_root_supply': issuers.MAX_ROOT_SUPPLY,
            'root_state': root_state,
            'root_problem': root_problem,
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
