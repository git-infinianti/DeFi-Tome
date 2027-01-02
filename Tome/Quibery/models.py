"""The tables of the Quibery. Its coins, shares, receipts, loan tickets and certificates are those of the Counting House, and
live on the Evrmore network. Here is only the game around them: each player's vault and its record."""
from django.conf import settings
from django.db import models

from Chain.models import ChainAction, NetworkQuerySet, network_field


class Vault(models.Model):
    """One player's vault on one network."""

    network_mode = network_field()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='quibery_vaults')
    # The hash of the last entry of its record.
    head = models.CharField(max_length=64, blank=True)
    # Only transactions after this one count as work: those made since the vault was opened (ChainAction ids).
    counts_after = models.PositiveBigIntegerField(default=0)
    # The last entry that the ledger told the player about.
    seen_entry = models.PositiveIntegerField(default=0)
    # The key of the last thing that the player did, and its result. If the answer got lost, the game sends the same again.
    last_key = models.CharField(max_length=40, blank=True)
    last_result = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField(null=True, blank=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=('network_mode', 'user'), name='quibery_one_vault')]

    def __str__(self):
        return f'Vault({self.pk}, user_id={self.user_id})'


class Entry(models.Model):
    """One line of a vault's record. Each one holds the hash of the one before, so that none can be changed or left out."""

    vault = models.ForeignKey(Vault, on_delete=models.CASCADE, related_name='entries')
    number = models.PositiveIntegerField()
    kind = models.CharField(max_length=10)
    data = models.JSONField(default=dict)
    before = models.CharField(max_length=64, blank=True)
    hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('vault', 'number')
        constraints = [models.UniqueConstraint(fields=('vault', 'number'), name='quibery_one_entry_per_number')]

    def __str__(self):
        return f'{self.kind} #{self.number} of vault {self.vault_id}'


class Clerk(models.Model):
    """A grown quib that works at a desk. It stays in its owner's wallet. The record says the same; this is for quick lookups."""

    vault = models.ForeignKey(Vault, on_delete=models.CASCADE, related_name='clerks')
    quib = models.ForeignKey('Quibloom.Quib', on_delete=models.PROTECT, related_name='quibery_clerks')
    desk = models.CharField(max_length=10)
    seated_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('quib',), name='quibery_one_desk_per_quib'),
            models.UniqueConstraint(fields=('vault', 'desk'), name='quibery_one_clerk_per_desk'),
        ]

    def __str__(self):
        return f'Clerk {self.quib_id} at {self.desk}'


class Seal(models.Model):
    """The one-of-a-kind item that proves a rank. Its details on IPFS list the work behind it."""

    vault = models.ForeignKey(Vault, on_delete=models.PROTECT, related_name='seals')
    rank = models.PositiveSmallIntegerField()
    asset = models.CharField(max_length=32, unique=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    # The hash of the record when it was made, which the details repeat.
    head = models.CharField(max_length=64)
    action = models.OneToOneField(ChainAction, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('vault', 'rank'), name='quibery_one_seal_per_rank')]

    def __str__(self):
        return self.asset


class ReferenceRate(models.Model):
    """The Quibery rate as the site's admins set it, one row for each change. The newest row of a network is the rate now.

    Like a central bank's rate, it is what the games' own rates follow: town savings and loans, fixed savings in towns and
    Quibloom interest, each with a margin chosen when the game opened (bank.py). Every change is written down with who made it,
    why, and the digest of the one before, so that the history can't be changed quietly.
    """

    network_mode = network_field()
    percent = models.DecimalField(max_digits=6, decimal_places=2)
    set_at = models.DateTimeField()
    set_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    reason = models.CharField(max_length=200, blank=True)
    # The document that was written for this change (bank.document), its SHA-256, and where it was published when it was.
    document = models.JSONField(default=dict)
    digest = models.CharField(max_length=64)
    cid = models.CharField(max_length=100, blank=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('network_mode', 'set_at', 'id')

    def __str__(self):
        return f'{self.percent}% from {self.set_at:%Y-%m-%d %H:%M}'
