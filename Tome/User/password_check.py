"""Ask for the account password again before revealing or spending anything.

A signed-in browser proves little: it may be a stolen session or an unlocked
computer. Views that reveal wallet secrets or sign transactions use
``password_required``.
"""

import logging
import time
from datetime import timedelta
from functools import wraps

from django.db import transaction
from django.db.models import F
from django.shortcuts import render
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables

from .models import PasswordCheckState


logger = logging.getLogger(__name__)

PASSWORD_FIELD = 'confirm_password'
GUEST_FIELD = 'guest_agrees'
SESSION_KEY = 'password_confirmed_at'
RECENT_SECONDS = 15 * 60
MAX_FAILED_ATTEMPTS = 5
LOCK_MINUTES = 15

PASSWORD_OK = 'ok'
PASSWORD_WRONG = 'wrong'
PASSWORD_LOCKED = 'locked'

_ERRORS = {
    PASSWORD_WRONG: 'That password is not right. Please try again.',
    PASSWORD_LOCKED: f'Too many wrong passwords. Wait {LOCK_MINUTES} minutes, then try again.',
}
_STATUS_CODES = {PASSWORD_WRONG: 403, PASSWORD_LOCKED: 429}


def count_attempt(row):
    """Count a password attempt before it is checked, so parallel guesses cannot slip past.

    row: a queryset holding one attempt state. The caller clears it when the
    password turns out to be right.

    Returns PASSWORD_LOCKED or None, and whether this is the last attempt before
    the lock.
    """
    now = timezone.now()
    with transaction.atomic():
        row.update(failed_attempts=F('failed_attempts') + 1)
        state = row.get()
        if state.locked_until and state.locked_until > now:
            row.update(failed_attempts=0)
            return PASSWORD_LOCKED, False
        is_last_attempt = state.failed_attempts >= MAX_FAILED_ATTEMPTS
        if is_last_attempt:
            row.update(failed_attempts=0, locked_until=now + timedelta(minutes=LOCK_MINUTES))
    return None, is_last_attempt


@sensitive_variables('raw_password')
def check_account_password(user, raw_password):
    """Check a password, locking further checks after repeated failures."""
    PasswordCheckState.objects.get_or_create(user=user)
    row = PasswordCheckState.objects.filter(user=user)
    result, is_last_attempt = count_attempt(row)
    if result == PASSWORD_LOCKED:
        return PASSWORD_LOCKED

    if user.check_password(raw_password):
        row.update(failed_attempts=0, locked_until=None)
        return PASSWORD_OK

    logger.warning('Wrong password on a protected action for user_id=%s.', user.pk)
    return PASSWORD_LOCKED if is_last_attempt else PASSWORD_WRONG


def remember_password_confirmation(session):
    session[SESSION_KEY] = int(time.time())


def password_recently_confirmed(request):
    confirmed_at = request.session.get(SESSION_KEY)
    return isinstance(confirmed_at, int) and 0 <= time.time() - confirmed_at < RECENT_SECONDS


def is_guest(user):
    """Someone from another copy of this site. They have no password here: their own site signed them in, their wallet here
    only holds what they brought to play with, and it can only go into the games or to their own address (Lucky/guest_wallet.py)."""
    return bool(getattr(user, 'casino_guest', None)) and not user.has_usable_password()


def _password_prompt(request, purpose, summary='', error='', go_back=False):
    fields = [
        (name, value)
        for name, values in request.POST.lists()
        if name not in ('csrfmiddlewaretoken', PASSWORD_FIELD, GUEST_FIELD)
        for value in values
    ]
    response = render(
        request,
        'site/confirm_password.html',
        {
            'purpose': purpose,
            'summary': summary,
            'error': _ERRORS.get(error, ''),
            'fields': fields,
            'go_back': go_back,
            'can_use_password': request.user.has_usable_password(),
            'is_guest': is_guest(request.user),
        },
        status=_STATUS_CODES.get(error, 200),
    )
    add_never_cache_headers(response)
    return response


def password_required(purpose, *, recent_ok=False, on_get=False, when=None, summarize=None):
    """Run a view only after the account password has been entered.

    The password arrives with the submitted form. If it is missing or wrong, a
    prompt carries the submitted fields along, so nothing has to be typed twice.

    purpose: what the password allows, completing "Enter your password to ...".
    recent_ok: accept a password entered within the last 15 minutes. Used for
        trading, never for the recovery phrase or for sending.
    on_get: the page itself is secret, so opening it shows the prompt.
    when: limits the check to some submissions, given the request.
    summarize: returns one line describing what is about to happen.

    Guests from another copy of this site have no password. They are asked to agree instead, only where recent_ok is off.
    """
    def decorator(view):
        @sensitive_post_parameters(PASSWORD_FIELD)
        @sensitive_variables('raw_password')
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if request.method != 'POST':
                return _password_prompt(request, purpose) if on_get else view(request, *args, **kwargs)
            if when is not None and not when(request):
                return view(request, *args, **kwargs)

            if not on_get and is_guest(request.user) and (recent_ok or request.POST.get(GUEST_FIELD)):
                return view(request, *args, **kwargs)

            raw_password = request.POST.get(PASSWORD_FIELD, '')
            if not raw_password and recent_ok and password_recently_confirmed(request):
                return view(request, *args, **kwargs)

            result = check_account_password(request.user, raw_password) if raw_password else ''
            if result == PASSWORD_OK:
                remember_password_confirmation(request.session)
                return view(request, *args, **kwargs)

            return _password_prompt(
                request,
                purpose,
                summary=summarize(request) if summarize else '',
                error=result,
                # A prompt cannot carry a file along, and dropping it would change the request.
                go_back=bool(request.FILES),
            )
        return wrapped
    return decorator
