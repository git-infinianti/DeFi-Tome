"""Pages for two-step sign-in: setting it up, entering a code, and turning it off."""

import time

from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods, require_POST

from Tome.qr import build_qr_data_uri
from Wallet.encryption import decrypt_secret, encrypt_secret

from .models import TwoStepSignIn
from .next_url import requested_next_url
from .password_check import LOCK_MINUTES, PASSWORD_LOCKED, PASSWORD_OK, password_required
from .sign_in_limit import ADDRESS_LOCKED_MESSAGE, count_address_failure, is_address_locked
from .two_step import (
    PENDING_SECONDS,
    PENDING_SESSION_KEY,
    check_code,
    mark_two_step_passed,
    matching_step,
    new_secret,
    replace_backup_codes,
    setup_uri,
    staff_needs_code,
    staff_two_step_required,
    uses_two_step,
)


SETUP_SESSION_KEY = 'two_step_setup'
SETUP_SECONDS = 30 * 60
WRONG_CODE = 'That code is not right, or it was already used. Wait for the next one and try again.'
LOCKED = f'Too many wrong codes. Wait {LOCK_MINUTES} minutes, then try again.'


def _fresh_record(request, key, seconds):
    record = request.session.get(key)
    if record is not None and 0 <= time.time() - record['started_at'] < seconds:
        return record
    request.session.pop(key, None)
    return None


@sensitive_post_parameters('code')
@never_cache
@require_http_methods(['GET', 'POST'])
def sign_in_code(request):
    """The second step of signing in."""
    if request.user.is_authenticated:
        return redirect('home')
    pending = _fresh_record(request, PENDING_SESSION_KEY, PENDING_SECONDS)
    two_step = pending and TwoStepSignIn.objects.select_related('user').filter(
        user_id=pending['user_id'], user__is_active=True,
    ).first()
    if not two_step:
        # Also covers two-step sign-in being turned off meanwhile: start over with the password.
        request.session.pop(PENDING_SESSION_KEY, None)
        messages.error(request, 'That sign-in has expired. Please start again.')
        return redirect('login')

    error, status = '', 200
    if request.method == 'POST':
        if is_address_locked(request, two_step.user):
            error, status = ADDRESS_LOCKED_MESSAGE, 429
        else:
            result = check_code(two_step, request.POST.get('code', ''))
            if result == PASSWORD_OK:
                del request.session[PENDING_SESSION_KEY]
                auth_login(request, two_step.user, backend=pending['backend'])
                mark_two_step_passed(request, two_step.user)
                messages.success(request, 'Login successful!')
                return redirect(pending['next'] or 'home')
            count_address_failure(request)
            error, status = (LOCKED, 429) if result == PASSWORD_LOCKED else (WRONG_CODE, 403)

    return render(request, 'two_step/code.html', {
        'error': error,
        'backup_open': 'backup' in request.POST,
    }, status=status)


@login_required
@require_POST
@password_required('set up two-step sign-in')
def start(request):
    """Begin setup. The password is asked here, so a borrowed screen cannot lock the owner out."""
    if uses_two_step(request.user):
        messages.info(request, 'Two-step sign-in is already on.')
        return redirect('settings')
    request.session[SETUP_SESSION_KEY] = {
        # Sessions are stored in the database, so keep the secret encrypted there too.
        'secret': encrypt_secret(new_secret()),
        'started_at': int(time.time()),
    }
    return redirect('two_step_setup')


@sensitive_post_parameters('code')
@sensitive_variables('secret', 'record', 'codes')
@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def setup(request):
    """Scan the QR code, then prove that the app works before anything is turned on."""
    record = _fresh_record(request, SETUP_SESSION_KEY, SETUP_SECONDS)
    if record is None or uses_two_step(request.user):
        request.session.pop(SETUP_SESSION_KEY, None)
        return redirect('settings')

    secret = decrypt_secret(record['secret'])
    error = ''
    if request.method == 'POST':
        step = matching_step(secret, ''.join(request.POST.get('code', '').split()))
        if step is not None:
            with transaction.atomic():
                two_step, created = TwoStepSignIn.objects.get_or_create(
                    user=request.user, defaults={'secret': secret, 'last_used_step': step},
                )
                codes = replace_backup_codes(two_step) if created else None
            del request.session[SETUP_SESSION_KEY]
            # The working code proves this session holds the app.
            mark_two_step_passed(request, request.user)
            if created:
                return _show_backup_codes(request, codes, just_turned_on=True)
            return redirect('settings')
        error = 'That code is not right. Check that your phone sets its time automatically, then try the newest code.'

    uri = setup_uri(request.user, secret)
    return render(request, 'two_step/setup.html', {
        'error': error,
        'uri': uri,
        'qr': build_qr_data_uri(uri),
        'secret': ' '.join(secret[i:i + 4] for i in range(0, len(secret), 4)),
    }, status=400 if error else 200)


def _show_backup_codes(request, codes, just_turned_on=False):
    return render(request, 'two_step/backup_codes.html', {'codes': codes, 'just_turned_on': just_turned_on})


@login_required
@never_cache
@require_POST
@password_required('make new backup codes')
def new_backup_codes(request):
    two_step = TwoStepSignIn.objects.filter(user=request.user).first()
    if two_step is None:
        return redirect('settings')
    return _show_backup_codes(request, replace_backup_codes(two_step))


@login_required
@require_POST
@password_required('turn off two-step sign-in')
def turn_off(request):
    """Needs the password and a code, or a backup code, so a stolen password cannot remove the code from sending."""
    if staff_two_step_required(request.user):
        messages.error(
            request,
            'Staff accounts must keep two-step sign-in on. To move it to a new phone, '
            'ask the person who runs this site to turn it off for you, then set it up again.',
        )
        return redirect('settings')
    TwoStepSignIn.objects.filter(user=request.user).delete()
    messages.success(request, 'Two-step sign-in is off. Your password is now enough to sign in.')
    return redirect('settings')


@sensitive_post_parameters('code')
@login_required
@never_cache
@require_http_methods(['GET', 'POST'])
def staff(request):
    """Where staff sessions wait until they pass a code: set up an app, or enter a code from one."""
    next_url = requested_next_url(request)
    if not staff_needs_code(request):
        return redirect(next_url or 'home')

    two_step = TwoStepSignIn.objects.filter(user=request.user).first()
    error, status = '', 200
    if request.method == 'POST' and two_step is not None:
        result = check_code(two_step, request.POST.get('code', ''))
        if result == PASSWORD_OK:
            mark_two_step_passed(request, request.user)
            return redirect(next_url or 'home')
        error, status = (LOCKED, 429) if result == PASSWORD_LOCKED else (WRONG_CODE, 403)

    return render(request, 'two_step/staff.html', {
        'two_step': two_step,
        'error': error,
        'next_url': next_url,
        'backup_open': 'backup' in request.POST,
    }, status=status)
