"""Ask for the account password again before revealing or spending anything.

A signed-in browser proves little: it may be a stolen session or an unlocked
computer. Views that reveal wallet secrets or sign transactions use
``password_required``.

Accounts with two-step sign-in also enter a code from their app, in the same
form, wherever the password is asked: every time where the password is asked
every time, and within the same 15 minutes where a recent password is enough.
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
CODE_FIELD = 'confirm_code'
GUEST_FIELD = 'guest_agrees'
SESSION_KEY = 'password_confirmed_at'
CODE_SESSION_KEY = 'two_step_code_confirmed_at'
RECENT_SECONDS = 15 * 60
MAX_FAILED_ATTEMPTS = 5
LOCK_MINUTES = 15

PASSWORD_OK = 'ok'
PASSWORD_WRONG = 'wrong'
PASSWORD_LOCKED = 'locked'
CODE_WRONG = 'code_wrong'
CODE_LOCKED = 'code_locked'

_ERRORS = {
    PASSWORD_WRONG: 'That password is not right. Please try again.',
    PASSWORD_LOCKED: f'Too many wrong passwords. Wait {LOCK_MINUTES} minutes, then try again.',
    CODE_WRONG: 'That code is not right, or it was already used. Wait for the next one and try again.',
    CODE_LOCKED: f'Too many wrong codes. Wait {LOCK_MINUTES} minutes, then try again.',
}
_STATUS_CODES = {PASSWORD_WRONG: 403, PASSWORD_LOCKED: 429, CODE_WRONG: 403, CODE_LOCKED: 429}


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


def two_step_of(user):
    """The account's authenticator app, or None when two-step sign-in is off."""
    if not user.is_authenticated:
        return None
    from .models import TwoStepSignIn
    return TwoStepSignIn.objects.filter(user=user).first()


@sensitive_variables('raw_code')
def check_confirmation_code(two_step, raw_code):
    """CODE_WRONG, CODE_LOCKED or PASSWORD_OK for a code from the app or a backup code."""
    from .two_step import check_code  # two_step imports this module.
    result = check_code(two_step, raw_code)
    return {PASSWORD_OK: PASSWORD_OK, PASSWORD_LOCKED: CODE_LOCKED}.get(result, CODE_WRONG)


def remember_password_confirmation(session, with_code=False):
    now = int(time.time())
    session[SESSION_KEY] = now
    if with_code:
        session[CODE_SESSION_KEY] = now


def _recent(session, key):
    confirmed_at = session.get(key)
    return isinstance(confirmed_at, int) and 0 <= time.time() - confirmed_at < RECENT_SECONDS


def password_recently_confirmed(request, two_step=False):
    """A password, and a code too for accounts with two-step sign-in, entered in the last 15 minutes."""
    if two_step is False:
        two_step = two_step_of(request.user)
    return _recent(request.session, SESSION_KEY) and (two_step is None or _recent(request.session, CODE_SESSION_KEY))


def is_guest(user):
    """Someone from another copy of this site. They have no password here: their own site signed them in, their wallet here
    only holds what they brought to play with, and it can only go into the games or to their own address (Lucky/guest_wallet.py)."""
    return bool(getattr(user, 'casino_guest', None)) and not user.has_usable_password()


def _password_prompt(request, purpose, summary='', error='', go_back=False, ask_password=True, two_step=None):
    fields = [
        (name, value)
        for name, values in request.POST.lists()
        if name not in ('csrfmiddlewaretoken', PASSWORD_FIELD, CODE_FIELD, GUEST_FIELD)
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
            'can_use_password': request.user.has_usable_password() or not ask_password,
            'ask_password': ask_password,
            'asks_code': two_step is not None,
            'is_guest': is_guest(request.user),
        },
        status=_STATUS_CODES.get(error, 200),
    )
    add_never_cache_headers(response)
    return response


def password_required(purpose, *, recent_ok=False, on_get=False, when=None, summarize=None, ask_password=True):
    """Run a view only after the account password has been entered.

    The password arrives with the submitted form. If it is missing or wrong, a
    prompt carries the submitted fields along, so nothing has to be typed twice.

    purpose: what the password allows, completing "Enter your password to ...".
    recent_ok: accept a password entered within the last 15 minutes. Used for
        trading, never for the recovery phrase or for sending.
    on_get: the page itself is secret, so opening it shows the prompt.
    when: limits the check to some submissions, given the request.
    summarize: returns one line describing what is about to happen.
    ask_password: False asks only for the two-step code, and lets accounts
        without two-step sign-in through with nothing to enter.

    Accounts with two-step sign-in enter a code from their app as well.

    Guests from another copy of this site have no password. They are asked to agree instead, only where recent_ok is off.
    """
    def decorator(view):
        @sensitive_post_parameters(PASSWORD_FIELD, CODE_FIELD)
        @sensitive_variables('raw_password', 'raw_code')
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            two_step = two_step_of(request.user)
            if not ask_password and two_step is None:
                return view(request, *args, **kwargs)

            def prompt(error=''):
                return _password_prompt(
                    request,
                    purpose,
                    summary=summarize(request) if summarize and request.method == 'POST' else '',
                    error=error,
                    # A prompt cannot carry a file along, and dropping it would change the request.
                    go_back=bool(request.FILES),
                    ask_password=ask_password,
                    two_step=two_step,
                )

            if request.method != 'POST':
                return prompt() if on_get else view(request, *args, **kwargs)
            if when is not None and not when(request):
                return view(request, *args, **kwargs)

            if not on_get and is_guest(request.user) and (recent_ok or request.POST.get(GUEST_FIELD)):
                return view(request, *args, **kwargs)

            raw_password = request.POST.get(PASSWORD_FIELD, '') if ask_password else ''
            raw_code = request.POST.get(CODE_FIELD, '')
            if not raw_password and not raw_code and recent_ok and password_recently_confirmed(request, two_step):
                return view(request, *args, **kwargs)

            if ask_password:
                result = check_account_password(request.user, raw_password) if raw_password else ''
                if result != PASSWORD_OK:
                    return prompt(result)
            if two_step is not None:
                # Checked after the password, so a wrong password never uses up a code.
                result = check_confirmation_code(two_step, raw_code) if raw_code else ''
                if result != PASSWORD_OK:
                    return prompt(result)

            if ask_password:
                remember_password_confirmation(request.session, with_code=two_step is not None)
            return view(request, *args, **kwargs)
        return wrapped
    return decorator
