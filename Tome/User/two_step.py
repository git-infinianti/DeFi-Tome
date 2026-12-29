"""Two-step sign-in: a code from an authenticator app after the first way of signing in.

Codes follow the TOTP standard (RFC 6238) with the settings every app supports:
SHA-1, 6 digits, a new code every 30 seconds.
"""

import base64
import hashlib
import logging
import secrets
import time

from cryptography.hazmat.primitives.hashes import SHA1
from cryptography.hazmat.primitives.twofactor.totp import TOTP
from django.contrib import messages
from django.contrib.auth import login as auth_login
from django.db import transaction
from django.shortcuts import redirect
from django.views.decorators.debug import sensitive_variables

from .models import BackupCode, TwoStepSignIn
from .password_check import PASSWORD_LOCKED, PASSWORD_OK, PASSWORD_WRONG, count_attempt


logger = logging.getLogger(__name__)

ISSUER = 'DeFi Tome'
SECRET_BYTES = 20
CODE_DIGITS = 6
STEP_SECONDS = 30
BACKUP_CODE_COUNT = 10
BACKUP_CODE_LENGTH = 12
# No 0, 1, i, l or o, which are easy to misread.
BACKUP_CODE_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'

PENDING_SESSION_KEY = 'two_step_pending'
PENDING_SECONDS = 10 * 60


def uses_two_step(user):
    return TwoStepSignIn.objects.filter(user=user).exists()


def new_secret():
    return base64.b32encode(secrets.token_bytes(SECRET_BYTES)).decode('ascii')


def _totp(secret):
    return TOTP(base64.b32decode(secret), CODE_DIGITS, SHA1(), STEP_SECONDS)


def setup_uri(user, secret):
    """The address inside the QR code, which every authenticator app understands."""
    uri = _totp(secret).get_provisioning_uri(user.get_username(), ISSUER)
    # Some apps show a plus sign as it is instead of as a space.
    return uri.replace('+', '%20')


def app_code(secret, step):
    return _totp(secret).generate(step * STEP_SECONDS).decode('ascii')


@sensitive_variables()
def matching_step(secret, code):
    """Return the time step a code belongs to, or None. Allows a clock 30 seconds off."""
    now = int(time.time()) // STEP_SECONDS
    for step in (now, now - 1, now + 1):
        if secrets.compare_digest(app_code(secret, step).encode(), code.encode()):
            return step
    return None


def _digest(backup_code):
    # A plain hash is enough: these codes are random, not chosen by a person.
    return hashlib.sha256(backup_code.encode()).hexdigest()


@sensitive_variables()
def replace_backup_codes(two_step):
    """Make new backup codes, voiding the old ones. They cannot be shown again."""
    codes = [
        ''.join(secrets.choice(BACKUP_CODE_ALPHABET) for _ in range(BACKUP_CODE_LENGTH))
        for _ in range(BACKUP_CODE_COUNT)
    ]
    with transaction.atomic():
        two_step.backup_codes.all().delete()
        BackupCode.objects.bulk_create(BackupCode(two_step=two_step, digest=_digest(code)) for code in codes)
    return ['-'.join(code[i:i + 4] for i in range(0, BACKUP_CODE_LENGTH, 4)) for code in codes]


@sensitive_variables()
def check_code(two_step, raw_code):
    """Check an app or backup code. Each works once, and repeated failures lock the check."""
    row = TwoStepSignIn.objects.filter(pk=two_step.pk)
    result, is_last_attempt = count_attempt(row)
    if result == PASSWORD_LOCKED:
        return PASSWORD_LOCKED

    code = ''.join(raw_code.split()).replace('-', '').lower()
    if len(code) == BACKUP_CODE_LENGTH:
        deleted, _details = two_step.backup_codes.filter(digest=_digest(code)).delete()
        is_right = deleted > 0
    else:
        step = matching_step(two_step.secret, code)
        is_right = step is not None and row.filter(last_used_step__lt=step).update(last_used_step=step) > 0

    if is_right:
        row.update(failed_attempts=0, locked_until=None)
        return PASSWORD_OK
    logger.warning('Wrong two-step code for user_id=%s.', two_step.user_id)
    return PASSWORD_LOCKED if is_last_attempt else PASSWORD_WRONG


def finish_sign_in(request, user, next_url, message='Login successful!'):
    """Sign in someone who passed the first step, or send them to enter their code.

    Every way of signing in to an existing account must end here, never in
    Django's login(). user.backend must be set, as authenticate() does.
    """
    if uses_two_step(user):
        request.session[PENDING_SESSION_KEY] = {
            'user_id': user.pk,
            'backend': user.backend,
            'next': next_url,
            'started_at': int(time.time()),
        }
        return redirect('two_step_code')
    auth_login(request, user)
    messages.success(request, message)
    return redirect(next_url or 'home')
