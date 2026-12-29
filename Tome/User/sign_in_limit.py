"""Limit wrong passwords at sign-in, on the site and in the admin.

Each account allows a few wrong passwords before password sign-in is locked for
a while. Browsers that have signed in to the account before are counted apart
from all others, so a stranger guessing passwords cannot lock the owner out of
a browser they already use.
"""

import logging

from django.conf import settings
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in
from django.core.exceptions import PermissionDenied, ValidationError
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .models import SignInAttemptState
from .password_check import LOCK_MINUTES, PASSWORD_LOCKED, count_attempt
from .two_step import uses_two_step


logger = logging.getLogger(__name__)

KNOWN_BROWSER_SALT = 'User.known_browser'
KNOWN_BROWSER_SECONDS = 365 * 24 * 60 * 60
LOCKED_MESSAGE = (
    f'Too many wrong passwords for this account. Wait {LOCK_MINUTES} minutes, then try again. '
    'If you linked an Evrmore wallet, you can sign in with it now.'
)


def _cookie_name(user):
    return f'known_browser_{user.pk}'


def is_known_browser(request, user):
    if request is None:
        return False
    value = request.get_signed_cookie(
        _cookie_name(user), default=None, salt=KNOWN_BROWSER_SALT, max_age=KNOWN_BROWSER_SECONDS,
    )
    return value == str(user.pk)


def _attempts(request, user):
    return SignInAttemptState.objects.filter(user=user, known_browser=is_known_browser(request, user))


def _find_user(username):
    user_model = get_user_model()
    try:
        return user_model._default_manager.get_by_natural_key(username)
    except user_model.DoesNotExist:
        return None


def is_sign_in_locked(request, username):
    user = _find_user(username)
    return user is not None and _attempts(request, user).filter(locked_until__gt=timezone.now()).exists()


class SignInLimitBackend:
    """Counts password sign-ins and refuses them while locked.

    It never signs anyone in. It must come before the backend that checks the
    password, because refusing here stops the later backends from running. It has
    no get_user, so that Django never picks it as the backend of a session.
    """

    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None or password is None:
            return None
        user = _find_user(username)
        if user is None:
            return None

        known_browser = is_known_browser(request, user)
        SignInAttemptState.objects.get_or_create(user=user, known_browser=known_browser)
        result, is_last_attempt = count_attempt(_attempts(request, user))
        if result == PASSWORD_LOCKED:
            raise PermissionDenied
        if is_last_attempt:
            logger.warning(
                'Sign-in attempt limit reached for user_id=%s (known browser: %s).', user.pk, known_browser,
            )
        return None


@receiver(user_logged_in, dispatch_uid='User.sign_in_limit')
def _after_sign_in(sender, request, user, **kwargs):
    _attempts(request, user).update(failed_attempts=0, locked_until=None)
    if request is not None:
        request.signed_in_user = user


class KnownBrowserMiddleware:
    """Mark the browser as known to an account after it signs in."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        user = getattr(request, 'signed_in_user', None)
        if user is not None:
            response.set_signed_cookie(
                _cookie_name(user),
                str(user.pk),
                salt=KNOWN_BROWSER_SALT,
                max_age=KNOWN_BROWSER_SECONDS,
                secure=settings.SESSION_COOKIE_SECURE,
                httponly=True,
                samesite='Lax',
            )
        return response


class LimitedAdminAuthenticationForm(AdminAuthenticationForm):
    def get_invalid_login_error(self):
        if is_sign_in_locked(self.request, self.cleaned_data.get('username')):
            return ValidationError(LOCKED_MESSAGE, code='locked')
        return super().get_invalid_login_error()

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if uses_two_step(user):
            # This form cannot ask for the code, so it must not let the account in.
            raise ValidationError(
                format_html(
                    'This account uses two-step sign-in. <a href="{}?next={}">Sign in on the main site</a> '
                    'and you will come back here.',
                    reverse('login'), reverse('admin:index'),
                ),
                code='two_step',
            )
