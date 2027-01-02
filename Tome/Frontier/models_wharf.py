"""The tables of shipments between the network and a town. models.py imports them all."""
from django.db import models

__all__ = ('Shipment', 'Passage')


class Shipment(models.Model):
    """Coins or goods between a wallet and a town. Saved before it is sent. Whether it went through is in its action."""

    IN, OUT, SUPPLY, RENT, HIRE, FUND = 'in', 'out', 'supply', 'rent', 'hire', 'fund'
    KINDS = (
        (IN, 'Into town'), (OUT, 'To a wallet'), (SUPPLY, 'Given to the town by an admin'), (RENT, 'Rent of the night district'),
        (HIRE, 'Rent of the town helper'), (FUND, 'Given to the reserve of the Quibery by an admin'),
    )

    land = models.ForeignKey('Frontier.Land', on_delete=models.PROTECT, related_name='shipments')
    # Empty for what an admin gives to the town, and for rent.
    settler = models.ForeignKey('Frontier.Settler', on_delete=models.PROTECT, null=True, blank=True, related_name='shipments')
    kind = models.CharField(max_length=6, choices=KINDS)
    unit = models.CharField(max_length=8)
    sats = models.PositiveBigIntegerField()
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    # Only out: all that the player had and did here since the last one, and its CID, which the transfer carries.
    statement = models.JSONField(default=dict, blank=True)
    statement_cid = models.CharField(max_length=100, blank=True)
    # Where the settler's next statement started before this one, to go back to when it never happened.
    before = models.JSONField(default=dict, blank=True)
    # Only out of a guarded town: what the sites that guard it are asked to sign.
    raw = models.TextField(blank=True)
    # When it was counted in the town. Empty for what goes out: that is taken off before it is sent.
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'Shipment {self.pk} ({self.kind})'


class Passage(models.Model):
    """A quib on its way into a town, or out of it. Saved before it is sent."""

    IN, OUT = 'in', 'out'
    KINDS = ((IN, 'Into town'), (OUT, 'To a wallet'))

    resident = models.ForeignKey('Frontier.Resident', on_delete=models.PROTECT, related_name='passages')
    # Who moves it. A quib can get another owner at the lodge between the two.
    settler = models.ForeignKey('Frontier.Settler', on_delete=models.PROTECT, related_name='passages')
    kind = models.CharField(max_length=3, choices=KINDS)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'Passage {self.pk} ({self.kind})'
