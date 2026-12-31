"""The tables of food and wear. models.py imports them all."""
from django.db import models

from .models import Resident, Settler

__all__ = ('Pantry', 'Wear')


class Pantry(models.Model):
    """Until when a quib has eaten, in town time. A quib without a row has not worked here yet, and its first day is on the house."""

    resident = models.OneToOneField(Resident, on_delete=models.PROTECT, related_name='pantry')
    fed_until = models.BigIntegerField()

    def __str__(self):
        return f'Pantry(resident_id={self.resident_id})'


class Wear(models.Model):
    """How much a building of a player was used since it was built or repaired: seconds of trips."""

    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='wear')
    # As in build.NAMES.
    what = models.CharField(max_length=8)
    seconds = models.BigIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('settler', 'what'), name='frontier_one_wear_per_building')]

    def __str__(self):
        return f'Wear({self.settler_id}, {self.what})'
