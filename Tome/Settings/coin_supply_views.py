"""The admin's setting for whether new coins can be added to later (coin_supply.py)."""
from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect
from django.views.decorators.http import require_http_methods

from User.password_check import password_required

from . import coin_supply


def _is_admin(user):
    return user.is_superuser


@login_required
@user_passes_test(_is_admin, login_url='settings', redirect_field_name=None)
@require_http_methods(['POST'])
@password_required('change whether new coins can be added to later', recent_ok=True)
def new_coin_supply(request):
    choice = request.POST.get('supply')
    if choice == 'fixed':
        coin_supply.set_fixed(True, request.user)
        messages.success(request, 'Coins the site makes from now on have a fixed supply. Coins that exist already stay as they are.')
    elif choice == 'reissuable':
        coin_supply.set_fixed(False, request.user)
        messages.success(request, 'Coins the site makes from now on can be added to later, and their details changed.')
    else:
        messages.error(request, 'Choose reissuable or fixed.')
    return redirect('settings')
