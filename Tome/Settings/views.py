import logging

from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required, user_passes_test
from django.contrib.auth.models import User
from django.views.decorators.http import require_http_methods
from django.contrib import messages
from django.core.mail import send_mail
from django.conf import settings as django_settings
from django.urls import reverse
from django.http import JsonResponse
from User.models import EmailVerification, TwoStepSignIn
from User.password_check import PASSWORD_FIELD, password_required
from User.social_auth import PROVIDERS
from User.two_step import staff_two_step_required
from DeFi.message_channels import get_active_atomic_swap_policy
from Lightning import relays

from .mail import what_to_check
from .models import UserProfile
from .networks import left_open, node_problem, set_site_network, waiting_on
from API.models import APIKey

logger = logging.getLogger(__name__)


# Helper function to send verification email
def send_verification_email(request, user):
    """Send email verification link to the user
    
    Note: This function uses get_or_create which means the verification token 
    remains the same across multiple calls for the same user. The token is only 
    created once when the EmailVerification record is first created.
    """
    email_verification, created = EmailVerification.objects.get_or_create(user=user)
    
    # Generate verification link
    verification_url = request.build_absolute_uri(
        reverse('verify_email', kwargs={'token': email_verification.verification_token})
    )
    
    # Send email
    subject = 'Verify Your Email - DeFi Tome'
    message = f"""
    Hello {user.username},
    
    Thank you for registering with DeFi Tome!
    
    Please verify your email address by clicking the link below:
    {verification_url}
    
    If you did not create an account, please ignore this email.
    
    Best regards,
    The DeFi Tome Team
    """
    
    send_mail(
        subject,
        message,
        django_settings.DEFAULT_FROM_EMAIL,
        [user.email],
        fail_silently=False,
    )


@login_required
def settings(request):
    # Get or create email verification record
    email_verification, created = EmailVerification.objects.get_or_create(user=request.user)
    
    # Get or create user profile for theme preference
    user_profile, created = UserProfile.objects.get_or_create(user=request.user)
    
    # Get user's API keys
    api_keys = APIKey.objects.filter(user=request.user, is_active=True).order_by('-created_at')
    
    # Check for newly created API key in session
    new_api_key = request.session.pop('new_api_key', None)
    
    connected_accounts = {account.provider: account for account in request.user.social_accounts.all()}
    sign_in_methods = [
        {'provider': provider, 'account': connected_accounts.get(provider.key)}
        for provider in PROVIDERS.values()
        if provider.is_configured or provider.key in connected_accounts
    ]

    two_step = TwoStepSignIn.objects.filter(user=request.user).first()
    from .pause import current as current_pause
    from . import coin_supply

    context = {
        'two_step': two_step,
        'backup_codes_left': two_step.backup_codes.count() if two_step else 0,
        'two_step_required': staff_two_step_required(request.user),
        'sign_in_methods': sign_in_methods,
        'email_verification': email_verification,
        'user_profile': user_profile,
        'api_keys': api_keys,
        'new_api_key': new_api_key,
        'sending_pause': current_pause() if request.user.is_superuser else None,
        'new_coin_supply': coin_supply.current() if request.user.is_superuser else None,
        'env_paused': django_settings.CHAIN_BROADCAST_PAUSED,
    }
    return render(request, 'settings/index.html', context)


@login_required
@require_http_methods(["POST"])
def resend_verification_email(request):
    """Resend email verification link"""
    email_verification, created = EmailVerification.objects.get_or_create(user=request.user)
    
    if email_verification.is_verified:
        messages.info(request, 'Your email is already verified.')
    else:
        try:
            send_verification_email(request, request.user)
            messages.success(request, 'Verification email has been resent. Please check your inbox.')
        except Exception as e:
            logger.error('Failed to send verification email to %s: %s %s', request.user.email, e, what_to_check(e))
            messages.error(request, f'Failed to send verification email. Please try again later.')
    
    return redirect('settings')


@login_required
@require_http_methods(["POST"])
def change_theme(request):
    """Change user's theme preference"""
    theme = request.POST.get('theme', 'default')
    
    # Validate theme choice against model choices
    valid_themes = [choice[0] for choice in UserProfile.THEME_CHOICES]
    if theme not in valid_themes:
        messages.error(request, 'Invalid theme selection.')
        return redirect('settings')
    
    # Get or create user profile
    user_profile, created = UserProfile.objects.get_or_create(user=request.user)
    user_profile.theme = theme
    user_profile.save()
    
    messages.success(request, f'Theme changed to {dict(UserProfile.THEME_CHOICES)[theme]}.')
    return redirect('settings')


@login_required
@user_passes_test(lambda user: user.is_superuser, login_url='settings', redirect_field_name=None)
@require_http_methods(['POST'])
@password_required(
    'switch the whole site to Mainnet, where coins are real',
    # Without a password, the page below says first what the switch does.
    when=lambda request: request.POST.get('network_mode') == 'mainnet' and request.POST.get(PASSWORD_FIELD),
)
def change_network_mode(request):
    """Move the whole site to the other network. Going to real coins shows what that means first."""
    network = request.POST.get('network_mode')
    if network not in ('testnet', 'mainnet'):
        messages.error(request, 'Choose Testnet or Mainnet.')
        return redirect('settings')
    if network == 'mainnet' and not request.POST.get(PASSWORD_FIELD):
        return render(request, 'settings/switch_network.html', {
            'account_count': User.objects.filter(is_active=True).count(),
            'waiting': waiting_on('mainnet'),
            'left_open': left_open('testnet'),
            'is_blocked': not django_settings.MAINNET_BROADCAST_ENABLED,
            'is_sharing': relays.is_configured(),
            'needs_channel': get_active_atomic_swap_policy('mainnet') is None,
        })
    # Going back to test coins always works, also when a node is down.
    problem = node_problem(network) if network == 'mainnet' else ''
    if problem:
        messages.error(request, f'Nothing was changed. {problem}')
        return redirect('settings')
    set_site_network(network, request.user)
    logger.warning('User %s switched the site to %s.', request.user.pk, network)
    messages.success(request, f'The whole site is on {network.title()} now.')
    return redirect('settings')


@login_required
@require_http_methods(["POST"])
# Asked every time, with a two-step code where that is on: a key keeps working until it is revoked.
@password_required('create an API key')
def create_api_key(request):
    """Create a new API key for the user"""
    name = request.POST.get('name', '').strip()
    
    if not name:
        messages.error(request, 'Please provide a name for the API key.')
        return redirect('settings')
    
    # Generate a new API key
    api_key_string = APIKey.generate_key()
    key_hash = APIKey.hash_key(api_key_string)
    key_prefix = api_key_string[:8]
    
    # Create the API key record
    api_key = APIKey.objects.create(
        user=request.user,
        name=name,
        key_hash=key_hash,
        key_prefix=key_prefix,
        is_active=True
    )
    
    # Store the full key in session temporarily to display it once
    request.session['new_api_key'] = api_key_string
    request.session['new_api_key_name'] = name
    
    messages.success(request, f'API key "{name}" created successfully! Make sure to copy it now - you won\'t be able to see it again.')
    return redirect('settings')


@login_required
@require_http_methods(["POST"])
def revoke_api_key(request, key_id):
    """Revoke (deactivate) an API key"""
    try:
        api_key = APIKey.objects.get(id=key_id, user=request.user)
        api_key.is_active = False
        api_key.save()
        messages.success(request, f'API key "{api_key.name}" has been revoked.')
    except APIKey.DoesNotExist:
        messages.error(request, 'API key not found.')
    
    return redirect('settings')


@login_required
@require_http_methods(["POST"])
def delete_api_key(request, key_id):
    """Delete an API key permanently"""
    try:
        api_key = APIKey.objects.get(id=key_id, user=request.user)
        key_name = api_key.name
        api_key.delete()
        messages.success(request, f'API key "{key_name}" has been deleted.')
    except APIKey.DoesNotExist:
        messages.error(request, 'API key not found.')
    
    return redirect('settings')
