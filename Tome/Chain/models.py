"""What the site remembers about the transactions that every game shares, and about other copies of the site.

The pools, lending, savings and prices that used to be here are the Counting House of Quib Frontier now (Frontier/house/models.py).
"""
import uuid

from django.conf import settings
from django.db import models

from Tome.rpc_client import get_current_network_mode

COIN_FIELD = {'max_length': 32}
AMOUNT_FIELD = {'max_digits': 20, 'decimal_places': 8}


class NetworkQuerySet(models.QuerySet):
    def here(self):
        """Only what belongs to the network in use. Real and test coins never show up together."""
        return self.filter(network_mode=get_current_network_mode())


class Placed:
    """Something that is here, or on another copy of the site (elsewhere.py). One from there is never saved here."""

    elsewhere = None  # the SharedItem it was read from

    @property
    def ref(self):
        """How forms and links name it."""
        return self.elsewhere.ref if self.elsewhere else str(self.pk)


def network_field():
    """The network a record was made on. It never changes."""
    return models.CharField(max_length=10, default=get_current_network_mode, editable=False)


class ChainAction(models.Model):
    """One transaction made by the site for someone, saved before it is sent."""

    STATUS_SENDING = 'sending'
    STATUS_SENT = 'sent'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_SENDING, 'Checking with the network'),
        (STATUS_SENT, 'Waiting for the next block'),
        (STATUS_CONFIRMED, 'Confirmed'),
        (STATUS_FAILED, 'Did not go through'),
    )
    OPEN_STATUSES = (STATUS_SENDING, STATUS_SENT)

    network_mode = network_field()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='chain_actions')
    kind = models.CharField(max_length=40, db_index=True)
    summary = models.CharField(max_length=255)
    details = models.JSONField(default=dict, blank=True)
    txid = models.CharField(max_length=64, unique=True)
    signed_tx = models.TextField(blank=True, editable=False)
    fee_evr = models.DecimalField(**AMOUNT_FIELD, default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_SENDING, db_index=True)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'{self.kind} {self.txid[:12]} ({self.status})'

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES


class MainAsset(models.Model):
    """The main asset of the site, and who holds its owner token. Pool shares, loan tickets, certificates and the new coins of
    towns and games are issued under it."""

    network_mode = network_field()
    root_name = models.CharField(max_length=16)
    treasury = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        db_table = 'Practice_practiceissuer'  # its name from before, when it was called PracticeIssuer
        constraints = [
            models.UniqueConstraint(fields=('network_mode',), name='practice_one_issuer_per_network'),
        ]

    def __str__(self):
        return self.root_name


# ---------- Other copies of the site ----------

class SharedItem(models.Model):
    """A pool, lending market, loan, savings desk, certificate, price or club on another copy of DeFi Tome, as that copy describes it."""

    POOL, MARKET, LOAN, DESK, BOND, PRICE, CLUB = KINDS = ('pool', 'market', 'loan', 'desk', 'bond', 'price', 'club')

    site = models.CharField(max_length=64)
    network_mode = network_field()
    kind = models.CharField(max_length=10, choices=[(kind, kind) for kind in KINDS])
    key = models.CharField(max_length=32)  # what that copy calls it
    note = models.PositiveSmallIntegerField()  # which of its notes this came with
    data = models.JSONField()
    seen_at = models.DateTimeField(db_index=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(fields=('site', 'network_mode', 'kind', 'key'), name='practice_one_shared_item'),
        ]

    def __str__(self):
        return f'{self.kind} {self.key} of {self.site[:8]}'

    @property
    def ref(self):
        return f'x{self.pk}'


class OutsidePerson(models.Model):
    """Someone from another copy who uses what is on this one. Their keys stay there, so they have no wallet here."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='outside_person')
    site = models.CharField(max_length=64)
    network_mode = network_field()
    person = models.CharField(max_length=64)  # what their copy calls them, which is not their name
    addresses = models.JSONField(default=list)  # the first one gets what they are paid

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('site', 'network_mode', 'person'), name='practice_one_outside_person'),
        ]


class OutsideRequest(models.Model):
    """Something a person here asked another copy to do."""

    STATUS_ASKED, STATUS_SIGNED, STATUS_DONE, STATUS_FAILED, STATUS_UNANSWERED = (
        'asked', 'signed', 'done', 'failed', 'unanswered',
    )
    STATUS_CHOICES = (
        (STATUS_ASKED, 'Waiting for the other site'),
        (STATUS_SIGNED, 'Signed, waiting for the other site to send it'),
        (STATUS_DONE, 'Done'),
        (STATUS_FAILED, 'Did not happen'),
        (STATUS_UNANSWERED, 'No answer'),
    )
    OPEN_STATUSES = (STATUS_ASKED, STATUS_SIGNED)

    network_mode = network_field()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='outside_requests')
    site = models.CharField(max_length=64)
    number = models.UUIDField(default=uuid.uuid4, unique=True)
    kind = models.CharField(max_length=20)
    summary = models.CharField(max_length=255)
    # What the person agreed to: at most this goes out, and at least this comes in, by coin.
    gives = models.JSONField(default=dict)
    gets = models.JSONField(default=dict)
    ticket = models.CharField(max_length=10, blank=True)  # part of the name of the new one-of-a-kind item they get
    details = models.JSONField(default=dict, blank=True)
    address = models.CharField(max_length=40)
    half = models.TextField(blank=True, editable=False)  # the transaction with only their signatures
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_ASKED, db_index=True)
    error = models.CharField(max_length=300, blank=True)
    action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'{self.kind} {self.number} ({self.status})'


class OutsideEntry(models.Model):
    """What one share of a pool elsewhere was worth when this person put coins in. See PoolEntry."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    share_asset = models.CharField(**COIN_FIELD)
    share_value = models.DecimalField(max_digits=40, decimal_places=18)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('user', 'share_asset'), name='practice_one_outside_entry'),
        ]


class LedgerEntry(models.Model):
    """One line of the money record (ledger.py): coins made, coins destroyed, or a rule that an admin changed.

    Each line has the digest of the one before it on the same network, so no line can be changed or left out later
    without every line after it changing too. The facts of each line are also a file on IPFS (cid), and a burn carries
    that file in its transfer on the network.
    """

    KIND_MINT = 'mint'
    KIND_BURN = 'burn'
    KIND_RULE = 'rule'
    KIND_CHOICES = ((KIND_MINT, 'Coins made'), (KIND_BURN, 'Coins destroyed'), (KIND_RULE, 'Rule changed'))

    network_mode = network_field()
    number = models.PositiveIntegerField()
    kind = models.CharField(max_length=4, choices=KIND_CHOICES)
    # Empty for a rule of the whole site.
    coin = models.CharField(blank=True, **COIN_FIELD)
    amount = models.DecimalField(**AMOUNT_FIELD, null=True, blank=True)
    # Where it happened, such as 'quibloom:3', 'frontier:2' or 'site'.
    place = models.CharField(max_length=40)
    what = models.CharField(max_length=200)
    # The exact JSON of the facts, as stored on IPFS.
    statement = models.TextField()
    cid = models.CharField(max_length=100, blank=True)
    # The transaction that did it, for mints and burns.
    action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='ledger_entries')
    # As it was when the line was written. A failed action can later give its id up (actions.py), the line keeps it.
    txid = models.CharField(max_length=64, blank=True)
    previous = models.CharField(max_length=64, blank=True)
    digest = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('network_mode', 'number')
        constraints = [models.UniqueConstraint(fields=('network_mode', 'number'), name='ledger_one_number_per_network')]

    def __str__(self):
        return f'{self.number}: {self.what}'
