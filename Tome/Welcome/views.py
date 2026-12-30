"""The page where admins fill the pool for new accounts and set its terms."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render

from Practice.chain import EVR, NodeUnavailable, balance, user_addresses
from Practice.page import announce, attempt, practice_view
from User.password_check import password_required

from . import gifts


def plain(number):
    """A number for a form field: without needless zeros, and never as 1E+1."""
    return f'{number.normalize():f}'


@login_required
@user_passes_test(lambda user: user.is_staff)
@password_required('change the pool for new accounts', recent_ok=True)
@practice_view
def welcome_pool(request):
    if request.method == 'POST':
        step = request.POST.get('step')
        if step == 'fill':
            action = attempt(request, gifts.fill, request.user, request.POST.get('amount'))
            if action:
                announce(request, action, 'The EVR is on its way to the pool.')
        elif not request.user.is_superuser:
            # Staff can add their own EVR. What happens with everyone's is up to the site's admins.
            raise PermissionDenied
        elif step == 'take_back':
            action = attempt(request, gifts.take_back, request.user)
            if action:
                announce(request, action, 'The EVR in the pool is on its way to your wallet.')
            return redirect('welcome_pool')
        elif step == 'terms':
            terms = (request.POST.get('is_on') == 'on', request.POST.get('amount'), request.POST.get('a_day'))
            if attempt(request, lambda: gifts.set_terms(*terms) or True):
                messages.success(request, 'Saved.')
        gifts.pay_soon()
        return redirect('welcome_pool')

    pool = gifts.ready_pool()
    page = {
        'pool': pool, 'left_today': gifts.left_today(pool), 'recent': gifts.recent(), 'per_domain': gifts.PER_DOMAIN,
        'domain_days': gifts.DOMAIN_TIME.days, 'most_a_day': gifts.MOST_A_DAY, 'smallest': plain(gifts.SMALLEST),
        'amount': plain(pool.amount), **gifts.counts(),
    }
    try:
        page['held'] = balance(pool.vault.address, EVR)
        page['enough_for'] = gifts.affordable(pool, page['held'])
        page['yours'] = balance(user_addresses(request.user), EVR)
    except NodeUnavailable as exc:
        page['node_problem'] = str(exc)
    return render(request, 'welcome/pool.html', page)
