"""The table of quibs that work for somebody else. models.py imports it."""
from django.db import models

from .models import Land, Resident, Settler

__all__ = ('Lease',)


class Lease(models.Model):
    """An offer to rent out a quib, and the time that it then works for somebody else.

    While it runs, Resident.settler is the renter and Resident.hold is 'rented'. The quib always goes back to `owner`.
    """

    OFFERED, RUNNING, OVER, WITHDRAWN = 'offered', 'running', 'over', 'withdrawn'
    STATUS_CHOICES = ((OFFERED, 'Offered'), (RUNNING, 'Rented'), (OVER, 'Over'), (WITHDRAWN, 'Taken down'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='leases')
    owner = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='lent')
    renter = models.ForeignKey(Settler, on_delete=models.PROTECT, null=True, blank=True, related_name='rented')
    resident = models.ForeignKey(Resident, on_delete=models.PROTECT, related_name='leases')
    # Coins for a day, in satoshis, all paid when it begins. And the part of every haul that the owner gets, in percent.
    price = models.BigIntegerField(default=0)
    share = models.PositiveSmallIntegerField(default=0)
    # The most days that it can be rented for, and how many it was.
    most_days = models.PositiveSmallIntegerField()
    days = models.PositiveSmallIntegerField(default=0)
    # Town time. worked_at: when its last whole trip ended, or when the lease began.
    began = models.BigIntegerField(null=True, blank=True)
    ends = models.BigIntegerField(null=True, blank=True, db_index=True)
    worked_at = models.BigIntegerField(null=True, blank=True)
    # Good -> satoshis that the owner got as their share.
    brought = models.JSONField(default=dict)
    status = models.CharField(max_length=9, choices=STATUS_CHOICES, default=OFFERED, db_index=True)

    class Meta:
        ordering = ('-id',)
        constraints = [
            models.UniqueConstraint(fields=('resident',), condition=models.Q(status='running'), name='frontier_one_lease_at_once'),
            models.UniqueConstraint(fields=('resident',), condition=models.Q(status='offered'), name='frontier_one_offer_per_quib'),
        ]

    def __str__(self):
        return f'Lease({self.pk}, {self.status})'
