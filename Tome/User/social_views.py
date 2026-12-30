"""Pages for signing in, signing up and connecting with Google or Discord."""

import re
import secrets
import time

from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .models import EmailVerification, SocialAccount
from .password_check import password_required
from .social_auth import (
    DISCORD_ROLE_SCOPE,
    PROVIDERS,
    SocialAuthError,
    authorization_url,
    fetch_identity,
    new_flow_secrets,
    send_role_facts,
)
from .next_url import requested_next_url
from .two_step import finish_sign_in


FLOW_SESSION_KEY = 'social_auth_flow'
SIGNUP_SESSION_KEY = 'social_auth_signup'
FLOW_SECONDS = 10 * 60
SIGNUP_SECONDS = 30 * 60
LOGIN_BACKEND = 'django.contrib.auth.backends.ModelBackend'


def _provider_or_404(key):
    provider = PROVIDERS.get(key)
    if provider is None or not provider.is_configured:
        raise Http404('This sign-in method is not available.')
    return provider


def _callback_url(request, provider):
    return request.build_absolute_uri(reverse('social_callback', args=[provider.key]))


def _is_fresh(record, seconds):
    return 0 <= time.time() - record['started_at'] < seconds


@require_POST
@password_required('connect another way to sign in', when=lambda request: request.user.is_authenticated)
def social_start(request, provider_key):
    """Send the person to the provider. Someone already signed in is connecting it."""
    provider = _provider_or_404(provider_key)
    return _send_to(request, provider, next=requested_next_url(request))


def _send_to(request, provider, scope=None, **details):
    flow = {
        **new_flow_secrets(),
        'provider': provider.key,
        'link_user_id': request.user.pk,
        'started_at': int(time.time()),
        **details,
    }
    request.session[FLOW_SESSION_KEY] = flow
    return redirect(authorization_url(provider, _callback_url(request, provider), flow, scope))


@require_GET
@never_cache
def social_callback(request, provider_key):
    provider = _provider_or_404(provider_key)
    flow = request.session.pop(FLOW_SESSION_KEY, None)
    for_role = flow is not None and flow.get('for_role', False)
    if for_role:
        back_to = 'discord_role'
    else:
        back_to = 'settings' if request.user.is_authenticated else 'login'

    if (
        flow is None
        or flow['provider'] != provider.key
        or flow['link_user_id'] != request.user.pk
        or not secrets.compare_digest(flow['state'].encode(), request.GET.get('state', '').encode())
        or not _is_fresh(flow, FLOW_SECONDS)
    ):
        messages.error(request, f'That {provider.name} sign-in has expired. Please try again.')
        return redirect(back_to)

    code = request.GET.get('code')
    if not code:
        messages.info(request, f'You did not finish with {provider.name}, so nothing changed.')
        return redirect(back_to)

    if for_role:
        return _finish_role(request, provider, code, flow)

    try:
        identity = fetch_identity(provider, code, _callback_url(request, provider), flow)
    except SocialAuthError:
        messages.error(request, f'{provider.name} could not confirm it was you. Please try again.')
        return redirect(back_to)

    if request.user.is_authenticated:
        return _connect(request, provider, identity)
    return _sign_in_or_sign_up(request, provider, identity, flow['next'])


@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def discord_role(request):
    """Where Discord sends people who want a server role that asks for a DeFi Tome account."""
    provider = PROVIDERS['discord']
    if request.method == 'POST' and provider.is_configured:
        return _send_to(request, provider, DISCORD_ROLE_SCOPE, for_role=True)
    return render(request, 'social_auth/discord_role.html', {'is_available': provider.is_configured})


def _finish_role(request, provider, code, flow):
    is_verified = EmailVerification.objects.filter(user=request.user, is_verified=True).exists()
    facts = {
        'email_confirmed': str(int(is_verified)),
        'member_since': request.user.date_joined.isoformat(),
    }
    try:
        send_role_facts(provider, code, _callback_url(request, provider), flow, facts)
    except SocialAuthError:
        messages.error(request, 'Discord did not accept that. Please try again.')
    else:
        messages.success(request, 'Discord knows about your account now. Go back to Discord to get your role.')
    return redirect('discord_role')


def _connect(request, provider, identity):
    try:
        with transaction.atomic():
            account, created = SocialAccount.objects.get_or_create(
                provider=provider.key,
                uid=identity.uid,
                defaults={'user': request.user, 'label': identity.label},
            )
    except IntegrityError:
        messages.error(request, f'Another {provider.name} account is already connected. Remove it first.')
        return redirect('settings')

    if account.user_id != request.user.pk:
        messages.error(request, f'That {provider.name} account already belongs to another DeFi Tome account.')
    elif created:
        messages.success(request, f'{provider.name} connected. You can now sign in with it.')
    else:
        messages.info(request, f'That {provider.name} account is already connected.')
    return redirect('settings')


def _sign_in_or_sign_up(request, provider, identity, next_url):
    account = SocialAccount.objects.select_related('user').filter(
        provider=provider.key,
        uid=identity.uid,
    ).first()
    if account is not None:
        if not account.user.is_active:
            messages.error(request, 'This account has been turned off.')
            return redirect('login')
        account.label = identity.label
        account.last_authenticated_at = timezone.now()
        account.save(update_fields=['label', 'last_authenticated_at'])
        account.user.backend = LOGIN_BACKEND
        return finish_sign_in(request, account.user, next_url)

    if not identity.email or not identity.email_verified:
        messages.error(request, f'Verify your email address with {provider.name} first, then try again.')
        return redirect('login')

    if _email_is_taken(identity.email):
        _explain_existing_account(request, provider)
        return redirect('login')

    request.session[SIGNUP_SESSION_KEY] = {
        'provider': provider.key,
        'uid': identity.uid,
        'email': identity.email,
        'label': identity.label,
        'suggested_username': re.sub(r'[^\w.+-]', '', identity.suggested_username)[:150],
        'next': next_url,
        'started_at': int(time.time()),
    }
    return redirect('social_signup')


def _email_is_taken(email):
    return User.objects.filter(email__iexact=email).exists()


def _explain_existing_account(request, provider):
    # Joining the accounts automatically would be unsafe: an address on an existing
    # account may never have been verified, so someone else could have typed it.
    messages.info(
        request,
        f'You already have an account with this email. Sign in with your password, '
        f'then connect {provider.name} in Settings.',
    )


@sensitive_post_parameters('password', 'confirm_password')
@sensitive_variables('password')
@never_cache
@require_http_methods(['GET', 'POST'])
def social_signup(request):
    """Choose a username and wallet password to finish a new account."""
    signup = request.session.get(SIGNUP_SESSION_KEY)
    if request.user.is_authenticated:
        return redirect('home')
    if signup is None or not _is_fresh(signup, SIGNUP_SECONDS):
        request.session.pop(SIGNUP_SESSION_KEY, None)
        messages.error(request, 'That sign-up has expired. Please start again.')
        return redirect('register')

    provider = _provider_or_404(signup['provider'])
    username = signup['suggested_username']
    errors = []

    if request.method == 'POST':
        username = request.POST.get('username', '').strip()
        password = request.POST.get('password', '')
        user = User(username=username, email=signup['email'])

        if _email_is_taken(user.email):
            request.session.pop(SIGNUP_SESSION_KEY)
            _explain_existing_account(request, provider)
            return redirect('login')

        errors = _signup_errors(user, password, request.POST.get('confirm_password', ''))
        if not errors:
            user.set_password(password)
            try:
                _create_account(user, signup)
            except IntegrityError:
                errors = ['That username was just taken. Please choose another.']
            else:
                request.session.pop(SIGNUP_SESSION_KEY)
                auth_login(request, user, backend=LOGIN_BACKEND)
                messages.success(request, 'Your account is ready.')
                return redirect(signup['next'] or 'home')

    return render(request, 'social_auth/signup.html', {
        'provider': provider,
        'email': signup['email'],
        'username': username,
        'errors': errors,
    }, status=400 if errors else 200)


@sensitive_variables('password', 'confirm_password')
def _signup_errors(user, password, confirm_password):
    errors = []
    try:
        user.clean_fields(exclude=['password'])
    except ValidationError as error:
        errors += error.messages
    if user.username and User.objects.filter(username__iexact=user.username).exists():
        errors.append('That username is taken. Please choose another.')
    if password != confirm_password:
        errors.append('The two passwords are different.')
    else:
        try:
            validate_password(password, user)
        except ValidationError as error:
            errors += error.messages
    return errors


def _create_account(user, signup):
    now = timezone.now()
    with transaction.atomic():
        user.save()
        EmailVerification.objects.create(user=user, is_verified=True, verified_at=now)
        SocialAccount.objects.create(
            user=user,
            provider=signup['provider'],
            uid=signup['uid'],
            label=signup['label'],
            last_authenticated_at=now,
        )


@login_required
@require_POST
@password_required('remove a way to sign in')
def social_disconnect(request, provider_key):
    provider = PROVIDERS.get(provider_key)
    if provider is None:
        raise Http404('Unknown sign-in method.')
    deleted, _details = SocialAccount.objects.filter(user=request.user, provider=provider.key).delete()
    if deleted:
        messages.success(request, f'{provider.name} removed. Use your username and password to sign in.')
    return redirect('settings')
