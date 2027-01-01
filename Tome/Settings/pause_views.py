"""The admin's switch that pauses sending to the network (pause.py)."""
import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required, user_passes_test
from django.shortcuts import redirect
from django.views.decorators.http import require_http_methods

from User.password_check import password_required

from . import pause

logger = logging.getLogger(__name__)


def _is_admin(user):
    return user.is_superuser


@login_required
@user_passes_test(_is_admin, login_url='settings', redirect_field_name=None)
@require_http_methods(['POST'])
@password_required(
    'start sending to the network again',
    recent_ok=True,
    # Pausing needs no password: in an emergency every second counts, and it only stops things.
    when=lambda request: request.POST.get('action') == 'resume',
)
def sending_pause(request):
    action = request.POST.get('action')
    if action == 'pause':
        pause.set_paused(True, request.user, request.POST.get('reason', ''))
        messages.success(request, 'Nothing new is sent to the network now. Every process follows within a second.')
    elif action == 'resume':
        pause.set_paused(False, request.user)
        messages.success(request, 'The site sends to the network again.')
    else:
        messages.error(request, 'Choose to pause or to start again.')
    return redirect('settings')
