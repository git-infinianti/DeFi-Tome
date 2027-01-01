"""The table of the night district. models.py imports it."""
from django.db import models

from .models import Land, WholeField

__all__ = ('Night',)


class Night(models.Model):
    """The night district of a town: a casino of this site that uses the coin of the town (night.py, Lucky/district.py)."""

    land = models.OneToOneField(Land, on_delete=models.PROTECT, related_name='night')
    # Whether it takes quibs on shift. Only the deed 'night' changes it, so that a copy which does the deeds again knows it too.
    is_open = models.BooleanField(default=False)
    # What players read: the name of the casino.
    name = models.CharField(max_length=60, blank=True)
    # As Watch.wage_index: coins per unit of power, times night.SCALE, that quibs on shift have earned since the start.
    tips_index = WholeField()
    paid_until = models.BigIntegerField(default=0)
    # All rent that ever came, in satoshis, and when the last did. Town time.
    rent_sats = models.BigIntegerField(default=0)
    rent_at = models.BigIntegerField(null=True, blank=True)

    def __str__(self):
        return f'Night(land_id={self.land_id})'
