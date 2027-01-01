from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from User.password_check import password_required

from .models import DiscordLink, DiscordLinkCode

SESSION_CODE_KEY = 'companion_link_code'


@login_required
@never_cache
@require_GET
def companion(request):
    return render(request, 'companion/index.html', {
        'companion_enabled': bool(settings.COMPANION_BOT_KEY),
        'invite_url': settings.COMPANION_BOT_INVITE_URL,
        'discord_link': DiscordLink.objects.filter(user=request.user).first(),
        'link_code': request.session.pop(SESSION_CODE_KEY, None),
        'code_minutes': int(DiscordLinkCode.LIFETIME.total_seconds() // 60),
    })


@login_required
@require_POST
# The code lets a Discord account see this one. With two-step sign-in on, it takes a code from the app.
@password_required('connect your Discord account', ask_password=False)
def create_code(request):
    if settings.COMPANION_BOT_KEY:
        request.session[SESSION_CODE_KEY] = DiscordLinkCode.issue(request.user)
    return redirect('companion')


@login_required
@require_POST
def disconnect(request):
    DiscordLink.objects.filter(user=request.user).delete()
    DiscordLinkCode.objects.filter(user=request.user).delete()
    messages.success(request, 'Discord disconnected. The bot can no longer see this account.')
    return redirect('companion')
