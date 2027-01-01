"""The tables of storm insurance. models.py imports them all. See insurance.py."""
from django.db import models

from .models import Land, Resident, Settler

__all__ = ('Cover', 'Policy')


class Policy(models.Model):
    """Cover that a player bought: so many coins of the trips of the quibs that they had then, from `starts` until `ends`. The premium
    went to the pool at once."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='policies')
    settler = models.ForeignKey(Settler, on_delete=models.CASCADE, related_name='policies')
    # Satoshis of the coin: the cover that was bought, what trips used of it, the premium and what claims paid out.
    value = models.BigIntegerField()
    used = models.BigIntegerField(default=0)
    premium = models.BigIntegerField()
    paid = models.BigIntegerField(default=0)
    # The rate that it was bought at, in millionths of the value.
    rate = models.PositiveIntegerField()
    # Town time: when it was bought, and the time in which trips that leave use it.
    bought = models.BigIntegerField()
    starts = models.BigIntegerField()
    ends = models.BigIntegerField()
    # The ids of the Residents that the player had when they bought it: only their trips use it (insurance.py).
    quibs = models.JSONField(default=list)

    class Meta:
        ordering = ('id',)
        indexes = [models.Index(fields=('land', 'settler', 'ends'), name='frontier_policy_open')]


class Cover(models.Model):
    """A trip out gathering in a town with insurance, insured or not: what it was worth when it left, how much cover it needed, how much
    it got, and what storms took and the pool paid. All trips together are the experience that prices new policies."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='covers')
    settler = models.ForeignKey(Settler, on_delete=models.CASCADE, related_name='covers')
    resident = models.ForeignKey(Resident, on_delete=models.CASCADE, related_name='covers')
    good = models.CharField(max_length=8)
    # Town time: when the trip left, and when it is back.
    began = models.BigIntegerField()
    ends = models.BigIntegerField()
    # Satoshis of the good that it set out with.
    sats = models.BigIntegerField()
    # Satoshis of the coin: what that was worth, the cover that the trip needs for it (its worth times its hours out of 8), the cover
    # that it got, what storms took of its worth, what its policies owed for that, and what the pool could pay.
    value = models.BigIntegerField()
    needs = models.BigIntegerField()
    covered = models.BigIntegerField(default=0)
    lost = models.BigIntegerField(default=0)
    claimed = models.BigIntegerField(default=0)
    paid = models.BigIntegerField(default=0)
    # policy id as text -> satoshis of its cover that this trip used.
    policies = models.JSONField(default=dict)

    class Meta:
        ordering = ('id',)
        indexes = [models.Index(fields=('land', 'ends'), name='frontier_cover_ends')]
