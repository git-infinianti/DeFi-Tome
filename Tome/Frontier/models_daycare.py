"""The table of the daycare. models.py imports it."""
from django.db import models

from .models import Land, Resident

__all__ = ('Quibling',)


class Quibling(models.Model):
    """An egg or a baby quib in a town, from when it arrives until it is grown or leaves again (daycare.py).

    Its upkeep, paid ahead, lies with the owner 'nursery:ID' in EVR, and goes from there to the owner of its caretaker, second by second of care.
    """

    WAITING, CARED, GROWN, LEFT = 'waiting', 'cared', 'grown', 'left'
    STATUS_CHOICES = ((WAITING, 'Waiting for a caretaker'), (CARED, 'Cared for'), (GROWN, 'Grown'), (LEFT, 'Left town'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='quiblings')
    resident = models.OneToOneField(Resident, on_delete=models.PROTECT, related_name='quibling')
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=WAITING, db_index=True)
    # The baby it is or hatches as.
    baby = models.CharField(max_length=20)
    # Seconds that a baby takes to grow up in the Quibloom game that it comes from, and how old it was when it came: 0 for an egg.
    grows = models.BigIntegerField()
    age = models.BigIntegerField(default=0)
    # Seconds of care that it needs here to be grown: twice what it had left to grow in Quibloom, and a day. And how many it has had.
    needs = models.BigIntegerField()
    # Its upkeep a day with an unskilled caretaker, in satoshis of EVR: a little more in all than raising it in its game would cost.
    base = models.BigIntegerField(default=0)
    cared = models.BigIntegerField(default=0)
    caretaker = models.ForeignKey(Resident, on_delete=models.PROTECT, null=True, blank=True, related_name='cared_for')
    # Since when the caretaker has been with it, as far as it is paid up: town time. What its upkeep costs a day with this caretaker,
    # in satoshis of EVR, how much care it had when they began, and how much upkeep went to them since.
    since = models.BigIntegerField(default=0)
    price = models.BigIntegerField(default=0)
    began_at = models.BigIntegerField(default=0)
    paid = models.BigIntegerField(default=0)
    # When it is grown or its upkeep runs out, as things are now. Empty without a caretaker.
    due = models.BigIntegerField(null=True, blank=True, db_index=True)

    class Meta:
        ordering = ('id',)

    def __str__(self):
        return f'Quibling({self.pk}, resident_id={self.resident_id})'

    @property
    def owner(self):
        return f'nursery:{self.pk}'
