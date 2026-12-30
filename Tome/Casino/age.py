"""The one question about age, asked before a player's first bet and then never again."""
from functools import wraps

from django.contrib.auth.decorators import login_required
from django.http import HttpResponseRedirect
from django.shortcuts import render
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme, urlencode
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .limits import confirm_adult, is_adult


def adults_only(view):
    """Send a signed-in player to the question first. The payments themselves check it too, in limits."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.user.is_authenticated and not is_adult(request.user):
            # A form can't be sent again after the question, so go back to the page that it was on.
            back = request.get_full_path() if request.method == 'GET' else request.META.get('HTTP_REFERER', '')
            return HttpResponseRedirect(f'{reverse("arcade_age")}?{urlencode({"next": back})}')
        return view(request, *args, **kwargs)
    return wrapped


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def age(request):
    wanted = request.POST.get('next') or request.GET.get('next') or ''
    if not url_has_allowed_host_and_scheme(wanted, {request.get_host()}, require_https=request.is_secure()):
        wanted = reverse('dec_poker_lobby')
    if request.method == 'POST':
        confirm_adult(request.user)
    if is_adult(request.user):
        return HttpResponseRedirect(wanted)
    return render(request, 'casino/age.html', {'next': wanted})
