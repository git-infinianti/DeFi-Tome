from django.db import models
from django.contrib.auth.models import User
import uuid

from Wallet.encryption import EncryptedTextField

# Create your models here.
class EmailVerification(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='email_verification')
    is_verified = models.BooleanField(default=False)
    verification_token = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    verified_at = models.DateTimeField(null=True, blank=True)
    
    def __str__(self):
        return f"EmailVerification(user={self.user.username}, verified={self.is_verified})"


class EvrmoreAuthenticationAddress(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='evrmore_authentication_addresses')
    address = models.CharField(max_length=128, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_authenticated_at = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"EvrmoreAuthenticationAddress(address={self.address}, user={self.user.username})"


class PasswordCheckState(models.Model):
    """Wrong-password count for actions that ask for the password again."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='password_check_state')
    failed_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"PasswordCheckState(user_id={self.user_id}, failed_attempts={self.failed_attempts})"


class SignInAttemptState(models.Model):
    """Wrong-password count for signing in, kept apart for browsers the account has used."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='sign_in_attempt_states')
    known_browser = models.BooleanField()
    failed_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'known_browser'], name='unique_sign_in_attempt_state'),
        ]

    def __str__(self):
        return f"SignInAttemptState(user_id={self.user_id}, known_browser={self.known_browser})"


class SocialAccount(models.Model):
    """A Google or Discord account that can sign in to a DeFi Tome account."""

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='social_accounts')
    provider = models.CharField(max_length=20)
    # The provider's permanent id. Emails and usernames can change hands, so never match on them.
    uid = models.CharField(max_length=255)
    label = models.CharField(max_length=254, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    last_authenticated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['provider', 'uid'], name='unique_social_identity'),
            models.UniqueConstraint(fields=['user', 'provider'], name='one_social_account_per_provider'),
        ]

    def __str__(self):
        return f"SocialAccount(provider={self.provider}, user_id={self.user_id})"


class TwoStepSignIn(models.Model):
    """The authenticator app of an account. It exists only while two-step sign-in is on."""

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='two_step')
    secret = EncryptedTextField()
    # Each code belongs to a 30-second step. Codes up to this step are used up.
    last_used_step = models.BigIntegerField(default=0)
    failed_attempts = models.PositiveIntegerField(default=0)
    locked_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"TwoStepSignIn(user_id={self.user_id})"


class BackupCode(models.Model):
    """A one-time sign-in code for someone without their phone. Deleted once used."""

    two_step = models.ForeignKey(TwoStepSignIn, on_delete=models.CASCADE, related_name='backup_codes')
    digest = models.CharField(max_length=64)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['two_step', 'digest'], name='unique_backup_code'),
        ]

    def __str__(self):
        return f"BackupCode(two_step_id={self.two_step_id})"
