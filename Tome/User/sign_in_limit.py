"""Limit wrong passwords at sign-in, on the site and in the admin.

Each account allows a few wrong passwords before password sign-in is locked for
a while. Browsers that have signed in to the account before are counted apart
from all others, so a stranger guessing passwords cannot lock the owner out of
a browser they already use.

Each network address also allows a set number of failed sign-ins, over all
accounts, so one password cannot be tried across many accounts. Browsers an
account has used before skip that limit too, so a flood from a shared address,
or from every visitor looking like one address behind a misconfigured tunnel,
never locks people out of their own browsers.
"""

import ipaddress
import logging

from django.conf import settings
from django.contrib.admin.forms import AdminAuthenticationForm
from django.contrib.auth import get_user_model
from django.contrib.auth.signals import user_logged_in, user_login_failed
from django.core.cache import cache
from django.core.exceptions import PermissionDenied, ValidationError
from django.dispatch import receiver
from django.urls import reverse
from django.utils import timezone
from django.utils.html import format_html

from .models import SignInAttemptState
from .password_check import LOCK_MINUTES, PASSWORD_LOCKED, count_attempt
from .two_step import staff_two_step_required, uses_two_step


logger = logging.getLogger(__name__)

KNOWN_BROWSER_SALT = 'User.known_browser'
KNOWN_BROWSER_SECONDS = 365 * 24 * 60 * 60
LOCKED_MESSAGE = (
    f'Too many wrong passwords for this account. Wait {LOCK_MINUTES} minutes, then try again. '
    'If you linked an Evrmore wallet, you can sign in with it now.'
)
ADDRESS_LOCKED_MESSAGE = (
    f'Too many failed sign-ins from your network. Wait {LOCK_MINUTES} minutes, then try again. '
    'A browser you have signed in with before still works, and so does a linked Evrmore wallet.'
)
ADDRESS_WINDOW_SECONDS = LOCK_MINUTES * 60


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


def visitor_address(request):
    """The visitor's own address, also behind the Cloudflare tunnel.

    The tunnel runs on the same computer (loopback) or, in deploy/compose.yaml, in
    another container on the private Docker network, so its header is trusted
    only from those. Anyone else could write any address in it.
    """
    seen = request.META.get('REMOTE_ADDR', '') if request is not None else ''
    try:
        address = ipaddress.ip_address(seen)
    except ValueError:
        return seen
    if address.is_loopback or address.is_private:
        forwarded = request.META.get('HTTP_CF_CONNECTING_IP', '').strip()[:45]
        try:
            return str(ipaddress.ip_address(forwarded))
        except ValueError:
            pass
    return seen


def _address_keys(request):
    address = visitor_address(request)
    return f'sign-in-failures:{address}', f'sign-in-locked:{address}'


def is_address_locked(request, user=None):
    """Too many failed sign-ins from this address, unless this browser has signed in to user before."""
    if not settings.SIGN_IN_FAILURES_PER_ADDRESS or request is None:
        return False
    if user is not None and is_known_browser(request, user):
        return False
    return bool(cache.get(_address_keys(request)[1]))


def count_address_failure(request):
    """Count a failed sign-in from this address, and lock the address at the limit."""
    limit = settings.SIGN_IN_FAILURES_PER_ADDRESS
    if not limit or request is None:
        return
    failures_key, locked_key = _address_keys(request)
    if cache.get(locked_key):
        return
    # The count starts with the first failure and ends ADDRESS_WINDOW_SECONDS later.
    cache.add(failures_key, 0, ADDRESS_WINDOW_SECONDS)
    try:
        failures = cache.incr(failures_key)
    except ValueError:
        return
    if failures >= limit and cache.add(locked_key, True, ADDRESS_WINDOW_SECONDS):
        cache.delete(failures_key)
        logger.warning('Sign-in failure limit reached for address %s.', visitor_address(request))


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
        if is_address_locked(request, user):
            raise PermissionDenied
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


@receiver(user_login_failed, dispatch_uid='User.sign_in_limit.address')
def _after_failed_sign_in(sender, credentials, request=None, **kwargs):
    # Only password sign-ins: the wallet check fails on its own and cannot be guessed.
    if 'password' in credentials:
        count_address_failure(request)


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
        username = self.cleaned_data.get('username')
        if is_sign_in_locked(self.request, username):
            return ValidationError(LOCKED_MESSAGE, code='locked')
        if is_address_locked(self.request, _find_user(username) if username else None):
            return ValidationError(ADDRESS_LOCKED_MESSAGE, code='locked')
        return super().get_invalid_login_error()

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        # This form cannot ask for the code, so it must not let these accounts in.
        if uses_two_step(user):
            reason = 'This account uses two-step sign-in.'
        elif staff_two_step_required(user):
            reason = 'Staff accounts must use two-step sign-in, and this one has not set it up yet.'
        else:
            return
        raise ValidationError(
            format_html(
                '{} <a href="{}?next={}">Sign in on the main site</a> and you will come back here.',
                reason, reverse('login'), reverse('admin:index'),
            ),
            code='two_step',
        )
