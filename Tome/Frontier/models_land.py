"""The plots of land in a town. models.py imports it. See land.py."""
from django.db import models

from .models import Land, Settler

__all__ = ('Plot',)


class Plot(models.Model):
    """One plot in the meadow, the wood or the caves: who owns it, what they say it is worth, and what they owe on it.

    The town owns a plot while owner is empty. It then sells it at the first price, or, after it took it back for unpaid tax, in a sale
    whose price falls from sale_from to sale_floor over a few days.
    """

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='plots')
    # The good of its region: berry for the meadow, timber for the wood, crystal for the caves.
    good = models.CharField(max_length=8)
    number = models.PositiveSmallIntegerField()
    owner = models.ForeignKey(Settler, on_delete=models.PROTECT, null=True, blank=True, related_name='plots')
    # What the owner says it is worth, in satoshis of the coin. Anybody can buy it for that. Land tax is on it.
    value = models.BigIntegerField(default=0)
    # The highest value that it had since the last day of tax was charged, which the next day is charged on. And the value of the last
    # day whose tax was paid in full: a sale after the town took it back starts there at most.
    taxed_value = models.BigIntegerField(default=0)
    paid_value = models.BigIntegerField(default=0)
    # Town time: when the owner last said what it is worth, and when it last changed hands. It can't be bought again for a day after that.
    valued_at = models.BigIntegerField(null=True, blank=True)
    changed_at = models.BigIntegerField(null=True, blank=True)
    # Town time up to which its land tax is paid. Each day is charged when it begins.
    paid_until = models.BigIntegerField(default=0, db_index=True)
    # Land tax that its owner could not pay yet, and since when they owe some.
    arrears = models.BigIntegerField(default=0)
    owing_since = models.BigIntegerField(null=True, blank=True)
    # Only while the town sells a plot that it took back: when the sale began, its first and its lowest price, what the former owner
    # still owes on it (the price pays that first), and who gets the rest.
    sale_began = models.BigIntegerField(null=True, blank=True)
    sale_from = models.BigIntegerField(default=0)
    sale_floor = models.BigIntegerField(default=0)
    debt = models.BigIntegerField(default=0)
    former = models.ForeignKey(Settler, on_delete=models.PROTECT, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('land', 'good', 'number'), name='frontier_one_plot')]
