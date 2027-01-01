from decimal import Decimal

from django.conf import settings
from django.db import models

from Practice.models import AMOUNT_FIELD, ChainAction, NetworkQuerySet, Placed, network_field


class Club(Placed, models.Model):
    """The page of a badge, and how people get it.

    Who has the badge is never stored here. The network knows, and is asked each time.
    """

    CLOSED, ASK, OPEN = 'closed', 'ask', 'open'
    JOINING = (
        (OPEN, 'Anyone can join right away'),
        (ASK, 'People ask, and I decide'),
        (CLOSED, 'Only I give out the badge'),
    )

    network_mode = network_field()
    badge = models.CharField(max_length=32)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='clubs')
    # Where the badge itself is. Other copies check that it is really there.
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    title = models.CharField(max_length=60)
    about = models.CharField(max_length=500, blank=True)
    joining = models.CharField(max_length=6, choices=JOINING, default=ASK)
    price = models.DecimalField(**AMOUNT_FIELD, default=Decimal(0))
    # Making the badge, when that was done here.
    action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('title', 'id')
        constraints = [
            models.UniqueConstraint(fields=('network_mode', 'badge'), name='clubs_one_page_per_badge'),
        ]

    def __str__(self):
        return self.badge


class JoinRequest(models.Model):
    """Someone who wants the badge of a club whose owner decides. They may be on another copy of the site."""

    WAITING, ACCEPTED, DECLINED = 'waiting', 'accepted', 'declined'
    STATUSES = ((WAITING, 'Waiting'), (ACCEPTED, 'Accepted'), (DECLINED, 'Declined'))

    club = models.ForeignKey(Club, on_delete=models.CASCADE, related_name='requests')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name='+')
    site = models.CharField(max_length=64, blank=True)
    address = models.CharField(max_length=40)  # what the owner sees
    addresses = models.JSONField(default=list)  # all that get the badge
    note = models.CharField(max_length=200, blank=True)
    status = models.CharField(max_length=8, choices=STATUSES, default=WAITING, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(fields=('club', 'address'), name='clubs_one_request_per_address'),
        ]

    def __str__(self):
        return f'{self.address} for {self.club_id} ({self.status})'
