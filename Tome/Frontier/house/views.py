"""Counting House home (Quib Frontier), first-time setup and history."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect

from User.password_check import password_required

from Frontier.house.models import LendingMarket, PriceSource, SavingsDesk
from Practice import elsewhere
from Practice import issuer as issuers
from Practice.models import ChainAction, OutsideRequest
from Practice.page import attempt, practice_page, practice_view


@practice_view
def testnet_home(request):
    def load():
        from .pools import list_pools
        return {
            'pools': list_pools(),
            'market_count': LendingMarket.objects.here().count() + len(elsewhere.markets()),
            'desk_count': SavingsDesk.objects.here().count() + len(elsewhere.desks()),
            'source_count': PriceSource.objects.here().filter(is_active=True).count(),
        }
    return practice_page(request, 'frontier/house/home.html', load)


@login_required
@user_passes_test(lambda user: user.is_staff)
@password_required('set up the Counting House', recent_ok=True)
@practice_view
def practice_setup(request):
    if request.method == 'POST':
        if attempt(request, issuers.set_up, request.user, request.POST.get('root_name')):
            messages.success(request, 'The Counting House is being set up. It is ready after the next block.')
        return redirect('practice_setup')
    return practice_page(request, 'frontier/house/setup.html', dict)


@login_required
@practice_view
def transactions(request):
    return practice_page(request, 'frontier/house/transactions.html', lambda: {
        'actions': ChainAction.objects.here().filter(user=request.user)[:200],
        'requests': OutsideRequest.objects.here().filter(user=request.user).exclude(status=OutsideRequest.STATUS_DONE)[:50],
        'is_waiting': OutsideRequest.objects.filter(user=request.user, status__in=OutsideRequest.OPEN_STATUSES).exists(),
    })
