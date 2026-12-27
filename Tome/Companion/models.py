import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.db import models, transaction
from django.utils import timezone


class CompanionLinkError(Exception):
    """A link request that cannot be completed; the message is safe to show."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class DiscordLink(models.Model):
    """Connects one DeFi Tome account to one Discord account."""

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='discord_link',
    )
    discord_user_id = models.CharField(max_length=20, unique=True)
    discord_username = models.CharField(max_length=100, blank=True)
    linked_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f'DiscordLink(user_id={self.user_id}, discord_user_id={self.discord_user_id})'


class DiscordLinkCode(models.Model):
    """Short-lived, single-use code proving that a Discord user owns an account."""

    # No 0/O or 1/I, because people retype these codes in Discord.
    ALPHABET = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    LENGTH = 8
    LIFETIME = timedelta(minutes=10)

    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='discord_link_code',
    )
    code_hash = models.CharField(max_length=64, unique=True)
    expires_at = models.DateTimeField()

    def __str__(self):
        return f'DiscordLinkCode(user_id={self.user_id})'

    @staticmethod
    def hash_code(code):
        normalized = str(code or '').strip().upper().replace('-', '').replace(' ', '')
        return hashlib.sha256(normalized.encode()).hexdigest()

    @classmethod
    def issue(cls, user):
        """Replace any earlier code for this user and return the new one."""
        code = ''.join(secrets.choice(cls.ALPHABET) for _ in range(cls.LENGTH))
        cls.objects.update_or_create(
            user=user,
            defaults={
                'code_hash': cls.hash_code(code),
                'expires_at': timezone.now() + cls.LIFETIME,
            },
        )
        return f'{code[:4]}-{code[4:]}'

    @classmethod
    def redeem(cls, code, discord_user_id, discord_username=''):
        """Spend a code and link its owner to the given Discord account."""
        with transaction.atomic():
            record = cls.objects.select_related('user').filter(
                code_hash=cls.hash_code(code),
                expires_at__gt=timezone.now(),
                user__is_active=True,
            ).first()
            if record is None:
                raise CompanionLinkError('invalid_code', 'That code is wrong or has expired.')

            if DiscordLink.objects.filter(
                discord_user_id=discord_user_id,
            ).exclude(user=record.user).exists():
                raise CompanionLinkError(
                    'already_linked',
                    'This Discord account is already linked to another DeFi Tome account.',
                )

            # The delete count decides the winner if two requests race.
            deleted, _details = cls.objects.filter(
                pk=record.pk,
                code_hash=record.code_hash,
            ).delete()
            if not deleted:
                raise CompanionLinkError('invalid_code', 'That code is wrong or has expired.')

            DiscordLink.objects.filter(user=record.user).delete()
            return DiscordLink.objects.create(
                user=record.user,
                discord_user_id=discord_user_id,
                discord_username=discord_username,
            )
