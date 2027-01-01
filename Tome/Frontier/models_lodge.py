"""The tables of loans, the granary and sales of quibs. models.py imports them all."""
from django.db import models

from .models import Land, Resident, Settler, WholeField

__all__ = ('Granary', 'Saver', 'Loan')


class Granary(models.Model):
    """The books of the savings of a town. The coins that are not lent out lie with the owner 'granary'. See granary.py for the sums."""

    land = models.OneToOneField(Land, on_delete=models.PROTECT, related_name='granary')
    # What one part of the debts has grown to, times 10**18, at the town time `at`.
    index = WholeField(default=10 ** 18)
    at = models.BigIntegerField(default=0)
    # The parts of all open loans together, times 10**18.
    parts = WholeField()
    # All '~granary' shares that somebody holds, and those of the lodge for its part of the interest, which nobody holds yet.
    shares = WholeField()
    cut_shares = WholeField()
    # Debts that nothing covered any more, in satoshis. Only for showing.
    lost = WholeField()
    # The Quibery rate that the town follows, as text ('4.5'), from its record. Empty in a town that keeps its own rates.
    reference = models.CharField(max_length=8, blank=True, default='')

    def __str__(self):
        return f'Granary(land_id={self.land_id})'


class Saver(models.Model):
    """What a player put into the savings, less what they took out, to show them what they earned."""

    settler = models.OneToOneField(Settler, on_delete=models.CASCADE, related_name='saver')
    put_in = models.BigIntegerField(default=0)

    def __str__(self):
        return f'Saver(settler_id={self.settler_id})'


class Loan(models.Model):
    """Coins lent to a player. Goods given as security lie with the owner 'pledge:ID'."""

    OPEN, SALE, PAID, LOST = 'open', 'sale', 'paid', 'lost'
    STATUS_CHOICES = (
        (OPEN, 'Open'), (SALE, 'The quib is for sale'), (PAID, 'Paid back'), (LOST, 'Nothing left that covers it'),
    )
    RUNNING = (OPEN, SALE)

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='loans')
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='loans')
    # The quib given as security, if any, and what it counts for in satoshis. Empty again when it was sold.
    resident = models.ForeignKey(Resident, on_delete=models.PROTECT, null=True, blank=True, related_name='loans')
    worth = models.BigIntegerField(default=0)
    # The debt as parts of Granary.index, and how much of it is what was borrowed. The rest is interest.
    parts = WholeField()
    taken = models.BigIntegerField(default=0)
    status = models.CharField(max_length=6, choices=STATUS_CHOICES, default=OPEN)
    # Town time when the sale began.
    turns_at = models.BigIntegerField(null=True, blank=True)
    began = models.BigIntegerField(default=0)
    ended = models.BigIntegerField(null=True, blank=True)

    class Meta:
        ordering = ('id',)
        indexes = [models.Index(fields=('land', 'status'), name='frontier_loans_running')]
        constraints = [models.UniqueConstraint(
            fields=('resident',), condition=models.Q(status__in=('open', 'sale')), name='frontier_one_loan_per_quib',
        )]

    def __str__(self):
        return f'Loan({self.pk}, {self.status})'

    @property
    def owner(self):
        return f'pledge:{self.pk}'
