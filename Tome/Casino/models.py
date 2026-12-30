from django.conf import settings
from django.db import models
from django.utils import timezone


class PlayerSettings(models.Model):
    """What a player has chosen for themselves. No row means no limits and shown on the leaderboard.

    Change the limits only through Casino.limits, which enforces the waiting times.
    """

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='casino_settings')
    # The most EVR to spend in any 24 hours. Empty means no limit.
    daily_cap_evr = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    # A looser limit waits here until raise_at. An empty next_cap_evr then removes the limit.
    next_cap_evr = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    raise_at = models.DateTimeField(null=True, blank=True)
    break_until = models.DateTimeField(null=True, blank=True)
    hide_from_leaderboard = models.BooleanField(default=False)
    # When they confirmed that they are 18 or older. Asked once, before the first bet.
    adult_since = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = 'player settings'

    def __str__(self):
        return f'PlayerSettings(user_id={self.user_id})'


class SpendReservation(models.Model):
    """A payment that was allowed a moment ago and may not be recorded as a bet yet."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='casino_reservations')
    amount_evr = models.DecimalField(max_digits=20, decimal_places=8)
    created_at = models.DateTimeField(default=timezone.now)

    def __str__(self):
        return f'SpendReservation(user_id={self.user_id}, amount_evr={self.amount_evr})'
