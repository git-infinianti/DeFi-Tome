"""Town bonds: what a town owes to the players who lent it coins against its taxes, and the rate that the Quibery sets. See bonds.py."""
from django.db import models

from .models import Land, Settler


class TownBond(models.Model):
    """Coins that a player lent to the town, paid back from its treasury: a coupon each week and the face at the end.

    The terms are fixed on the day it is sold. Whoever holds it when a payment is due gets it. In a wallet it is a unique asset whose
    metadata holds these terms (bond_wharf.py), and what falls due then waits for it in 'townbond:ID'.
    """

    HERE, LEAVING, OUT, COMING, PAID = 'here', 'leaving', 'out', 'coming', 'paid'
    STATUS_CHOICES = (
        (HERE, 'In town'), (LEAVING, 'On its way to a wallet'), (OUT, 'In a wallet'), (COMING, 'On its way into town'), (PAID, 'Paid back'),
    )

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='bonds')
    # Empty while the Quibery holds it, or while it is in a wallet.
    holder = models.ForeignKey(Settler, on_delete=models.PROTECT, null=True, blank=True, related_name='bonds')
    at_quibery = models.BooleanField(default=False)
    # Who lent the coins first. It never changes.
    lender = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='bonds_lent')
    face = models.BigIntegerField()
    # Basis points a year: what it pays, and the Quibery rate on the day it was sold.
    rate = models.PositiveIntegerField()
    reference = models.PositiveIntegerField()
    coupon = models.BigIntegerField()
    weeks = models.PositiveSmallIntegerField()
    # In the time of the town.
    began = models.BigIntegerField()
    ends = models.BigIntegerField()
    # Payments that fell due so far, paid or not, and when the next one does.
    due_count = models.PositiveSmallIntegerField(default=0)
    next_due = models.BigIntegerField(db_index=True)
    # What fell due and the treasury could not pay yet. It is paid before anything else.
    owed = models.BigIntegerField(default=0)
    late_since = models.BigIntegerField(null=True, blank=True)
    status = models.CharField(max_length=7, choices=STATUS_CHOICES, default=HERE, db_index=True)
    # Only while it is, or is becoming, an asset.
    asset = models.CharField(max_length=32, blank=True)
    metadata_cid = models.CharField(max_length=100, blank=True)

    class Meta:
        ordering = ('ends', 'id')

    def __str__(self):
        return f'TownBond({self.pk}, {self.status})'

    @property
    def owner(self):
        return f'townbond:{self.pk}'

    @property
    def is_over(self):
        return self.status == self.PAID


class RateNote(models.Model):
    """The reference rate of the Quibery as a town knows it, with where it came from. Each one is a deed, so that a Replay needs
    no setting from outside the record."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='rate_notes')
    rate = models.PositiveIntegerField()  # basis points a year
    at = models.BigIntegerField()
    # What the Quibery published: the kind of source, and its proof (the digest of its record, a txid, a CID).
    source = models.JSONField(default=dict)

    class Meta:
        ordering = ('-at', '-id')

    def __str__(self):
        return f'RateNote({self.rate} bp)'


class BondPassage(models.Model):
    """A bond on its way between a town and a wallet. Saved before it is sent. Of this site alone, like RunePassage."""

    IN, OUT = 'in', 'out'
    KINDS = ((IN, 'Into town'), (OUT, 'To a wallet'))

    bond = models.ForeignKey(TownBond, on_delete=models.PROTECT, related_name='passages')
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='bond_passages')
    kind = models.CharField(max_length=3, choices=KINDS)
    asset = models.CharField(max_length=32)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
