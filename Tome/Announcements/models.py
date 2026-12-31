import uuid

from django.conf import settings
from django.db import models

from Wallet.models import TrackedAsset


class Announcement(models.Model):
    """A public update from whoever controls an asset, published on the blockchain."""

    STATUS_SENDING = 'sending'
    STATUS_SENT = 'sent'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_SENDING, 'Sending, outcome not known yet'),
        (STATUS_SENT, 'Sent, waiting for a block'),
        (STATUS_CONFIRMED, 'Confirmed on the blockchain'),
        (STATUS_FAILED, 'Failed, never published'),
    )

    TITLE_LENGTH = 120
    BODY_LENGTH = 2000

    # Made by the form, so that submitting the same form twice publishes once.
    post_id = models.UUIDField(unique=True, default=uuid.uuid4, editable=False)
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='announcements',
    )
    network_mode = models.CharField(max_length=10, choices=TrackedAsset.NETWORK_MODE_CHOICES)
    # The asset without its owner mark: GOLD for messages sent with GOLD!.
    asset_name = models.CharField(max_length=64)
    # The news channel it was sent with, such as GOLD~NEWS. Empty when it was the owner token.
    channel = models.CharField(max_length=64, blank=True)
    # Read from the blockchain: it was posted on another copy of this site.
    is_from_elsewhere = models.BooleanField(default=False)
    title = models.CharField(max_length=TITLE_LENGTH)
    body = models.TextField()
    link = models.URLField(max_length=500, blank=True)
    payload_cid = models.CharField(max_length=100, blank=True)
    txid = models.CharField(max_length=64, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_SENDING)
    error = models.TextField(blank=True)
    is_hidden = models.BooleanField(
        default=False,
        help_text='Hide this from the site and Discord. It stays on the blockchain.',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
        indexes = [models.Index(fields=('network_mode', 'asset_name', '-id'))]

    def __str__(self):
        return f'Announcement(asset={self.asset_name}, status={self.status})'


class ReadPosition(models.Model):
    """How far the messages sent with an owner token or a news channel have been read."""

    network_mode = models.CharField(max_length=10, choices=TrackedAsset.NETWORK_MODE_CHOICES)
    token = models.CharField(max_length=64)
    height = models.PositiveIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('network_mode', 'token'), name='announcement_read_once'),
        ]

    def __str__(self):
        return f'{self.token} up to {self.height}'


class AnnouncementFollow(models.Model):
    """Someone who asked to hear about an asset's announcements."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='announcement_follows',
    )
    network_mode = models.CharField(max_length=10, choices=TrackedAsset.NETWORK_MODE_CHOICES)
    asset_name = models.CharField(max_length=64)
    # The newest announcement already sent to this person on Discord.
    last_delivered_id = models.PositiveBigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'network_mode', 'asset_name'),
                name='announcement_follow_unique',
            ),
        ]

    def __str__(self):
        return f'AnnouncementFollow(user_id={self.user_id}, asset={self.asset_name})'
