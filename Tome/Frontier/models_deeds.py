"""The tables of the public record and of the sites that guard a town. models.py imports them all."""
from django.db import models

__all__ = ('Deed', 'Guard', 'Keeping', 'KeptPayment')


class Deed(models.Model):
    """One change in a town, as JSON with everything that it takes to do it again. See deeds.py. Never changed, never deleted."""

    land = models.ForeignKey('Frontier.Land', on_delete=models.PROTECT, related_name='deeds')
    number = models.PositiveBigIntegerField()
    body = models.TextField()
    # SHA-256 of the body, which has the one of the deed before.
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ('number',)
        constraints = [models.UniqueConstraint(fields=('land', 'number'), name='frontier_one_deed_per_number')]

    def __str__(self):
        return f'Deed({self.land_id}, {self.number})'


class Guard(models.Model):
    """Another copy of DeFi Tome that offered to guard a town of this site, or does so."""

    OFFERED, ACTIVE, GONE = 'offered', 'active', 'gone'
    STATUS_CHOICES = ((OFFERED, 'Offered to help'), (ACTIVE, 'Guards the town'), (GONE, 'No longer'))

    land = models.ForeignKey('Frontier.Land', on_delete=models.CASCADE, related_name='guards')
    site = models.CharField(max_length=64)
    # Its public key for this town, in hex.
    key = models.CharField(max_length=66)
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=OFFERED)
    # The last deed that it did again with the same result.
    number = models.PositiveBigIntegerField(default=0)
    problem = models.CharField(max_length=300, blank=True)
    seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('land', 'site'), name='frontier_one_guard_per_site')]

    def __str__(self):
        return f'Guard({self.land_id}, {self.site[:8]}, {self.status})'


class Keeping(models.Model):
    """A town of another copy that this site guards."""

    network_mode = models.CharField(max_length=10)
    site = models.CharField(max_length=64)
    # The number of the town there.
    town = models.PositiveIntegerField()
    title = models.CharField(max_length=60)
    # The key that this site signs with. Used for this town alone.
    key = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    public_key = models.CharField(max_length=66)
    # The last deed that was done again here, and its digest.
    number = models.PositiveBigIntegerField(default=0)
    digest = models.CharField(max_length=64, blank=True)
    # unit -> asset, for looking at payments.
    wares = models.JSONField(default=dict)
    # Where the coins lie and how they are locked, once this site has a say.
    pot = models.CharField(max_length=64, blank=True)
    script = models.TextField(blank=True)
    # What did not add up. From then on this site signs nothing for the town.
    problem = models.CharField(max_length=300, blank=True)
    signed = models.PositiveIntegerField(default=0)
    heard_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('network_mode', 'site', 'town'), name='frontier_one_keeping_per_town')]

    def __str__(self):
        return self.title


class KeptPayment(models.Model):
    """A payment of a guarded town that this site has checked: one that came in, or one that may go out."""

    keeping = models.ForeignKey(Keeping, on_delete=models.CASCADE, related_name='payments')
    # The transaction of what came in, or out:NUMBER for a shipment.
    name = models.CharField(max_length=80)
    # Only out: the transaction as it is to be signed, and the output of the town that every other version of it has to spend too, so
    # that the network never takes two of them.
    raw = models.TextField(blank=True)
    pin = models.CharField(max_length=80, blank=True)
    # What, how much and to whom.
    terms = models.CharField(max_length=120, blank=True)
    deed = models.PositiveBigIntegerField()

    class Meta:
        constraints = [models.UniqueConstraint(fields=('keeping', 'name'), name='frontier_one_kept_payment')]
