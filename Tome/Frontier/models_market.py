"""The tables of the stalls. models.py imports them all.

What lies in a stall is in the accounts of 'stall:GOOD', and who has which part of it in those of '~stall:GOOD'.
"""
from django.db import models

from .models import WholeField

__all__ = ('Stall', 'StallShare')


class Stall(models.Model):
    """Where one good is traded for the coin."""

    land = models.ForeignKey('Frontier.Land', on_delete=models.PROTECT, related_name='stalls')
    good = models.CharField(max_length=8)
    # All shares together, those of the town too. They are never 0, because the town keeps its own.
    shares = models.BigIntegerField()
    # Coins that ever came to one share, times market.SCALE: from the fees that stayed in the stall, and as a bonus.
    fees_each = WholeField()
    bonus_each = WholeField()
    # A bonus is paid out evenly from bonus_at to bonus_ends. This much of it is still to come.
    bonus_left = models.BigIntegerField(default=0)
    bonus_at = models.BigIntegerField(default=0)
    bonus_ends = models.BigIntegerField(default=0)
    # [[since when, price times market.SCALE], ...] of the last day. Each price stood until the next one.
    samples = models.JSONField(default=list)
    # A price that follows slowly, times market.SCALE, up to the moment slow_at. See market._slow.
    slow = WholeField()
    slow_at = models.BigIntegerField(default=0)
    # The price at the last market.POINTS half hours, oldest first, for the chart. The next one is due at next_point.
    history = models.JSONField(default=list)
    next_point = models.BigIntegerField(db_index=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('land', 'good'), name='frontier_one_stall_per_good')]

    def __str__(self):
        return f'Stall({self.good}, land_id={self.land_id})'


class StallShare(models.Model):
    """What a player put into a stall, and what it earned. How many shares that is stands in their account."""

    stall = models.ForeignKey(Stall, on_delete=models.PROTECT, related_name='owners')
    settler = models.ForeignKey('Frontier.Settler', on_delete=models.CASCADE, related_name='stall_shares')
    coins_in = models.BigIntegerField(default=0)
    goods_in = models.BigIntegerField(default=0)
    # Coins earned up to the moment when Stall.fees_each and bonus_each were as here. Fees lie in the stall, a bonus is collected.
    fees = models.BigIntegerField(default=0)
    bonus = models.BigIntegerField(default=0)
    fees_seen = WholeField()
    bonus_seen = WholeField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=('stall', 'settler'), name='frontier_one_share_per_stall')]
