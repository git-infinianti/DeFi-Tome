"""The tables of guards, scouts and prices. models.py imports them all."""
from django.db import models

from .models import Land, Resident, Settler, WholeField

__all__ = ('Watch', 'ScoutRound', 'Report')


class Watch(models.Model):
    """What the guards of a town have earned so far. See watch.py."""

    land = models.OneToOneField(Land, on_delete=models.PROTECT, related_name='watch')
    # What one hundredth of a percent of power has earned since the town opened, in satoshis times 10**18. A guard remembers what it
    # was when it began, so it earns exactly what was added since.
    wage_index = WholeField()
    # Town time up to which wages were set aside.
    paid_until = models.BigIntegerField()


class ScoutRound(models.Model):
    """The hours in which reports are taken, and what came of them. It is only made for the first report."""

    OPEN, COUNTED, VOID = 'open', 'counted', 'void'
    STATUS_CHOICES = ((OPEN, 'Taking reports'), (COUNTED, 'Counted'), (VOID, 'Did not count'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='scout_rounds')
    status = models.CharField(max_length=7, choices=STATUS_CHOICES, default=OPEN)
    # Town time.
    starts_at = models.BigIntegerField()
    ends_at = models.BigIntegerField()
    # Good -> the middle price of the reports, in satoshis for one whole good. Empty until it is over.
    middle = models.JSONField(default=dict)
    # How many players reported.
    settlers = models.PositiveIntegerField(default=0)

    class Meta:
        ordering = ('ends_at',)
        constraints = [models.UniqueConstraint(fields=('land', 'ends_at'), name='frontier_one_scout_round_at_once')]
        indexes = [models.Index(fields=('land', 'status', 'ends_at'), name='frontier_scout_rounds')]


class Report(models.Model):
    """The three prices that one quib brought, and the coins behind them, which lie at bond:ID. Secret until the round is over."""

    OPEN, CLOSE, FAIR, WRONG, VOID = 'open', 'close', 'fair', 'wrong', 'void'
    RESULTS = (
        (OPEN, 'Secret until the round ends'), (CLOSE, 'Close to the middle'), (FAIR, 'Not quite close'),
        (WRONG, 'Far from the middle'), (VOID, 'Not judged'),
    )

    round = models.ForeignKey(ScoutRound, on_delete=models.PROTECT, related_name='reports')
    # Who gets the coins, even if the quib has another owner by then.
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='reports')
    resident = models.ForeignKey(Resident, on_delete=models.PROTECT, related_name='reports')
    # Good -> satoshis for one whole good.
    prices = models.JSONField()
    bond_sats = models.BigIntegerField()
    # Power times the seconds that it was out: what its share goes by.
    weight = models.BigIntegerField()
    result = models.CharField(max_length=5, choices=RESULTS, default=OPEN)
    back_sats = models.BigIntegerField(default=0)
    earned_sats = models.BigIntegerField(default=0)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('round', 'resident'), name='frontier_one_report_per_round')]

    @property
    def owner(self):
        return f'bond:{self.pk}'
