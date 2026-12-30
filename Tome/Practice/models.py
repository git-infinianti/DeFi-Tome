"""What the site remembers about the practice area.

Balances are never stored here. How much a pool or a lending market holds, and who owns
which share of it, is always read from the Evrmore network. These tables hold the names,
the terms and the history that go with it.
"""
from decimal import Decimal

from django.conf import settings
from django.db import models

from Tome.rpc_client import get_current_network_mode

COIN_FIELD = {'max_length': 32}
AMOUNT_FIELD = {'max_digits': 20, 'decimal_places': 8}


class NetworkQuerySet(models.QuerySet):
    def here(self):
        """Only what belongs to the network in use. Real and test coins never show up together."""
        return self.filter(network_mode=get_current_network_mode())


def network_field():
    """The network a record was made on. It never changes."""
    return models.CharField(max_length=10, default=get_current_network_mode, editable=False)


class ChainAction(models.Model):
    """One transaction made by the practice area, saved before it is sent."""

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
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='practice_actions')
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


class PracticeIssuer(models.Model):
    """The asset everything in the practice area is issued under, and who holds its owner token."""

    network_mode = network_field()
    root_name = models.CharField(max_length=16)
    treasury = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('network_mode',), name='practice_one_issuer_per_network'),
        ]

    def __str__(self):
        return self.root_name


class TokenPool(models.Model):
    """Two coins at one address. Whoever holds its share coin owns part of both."""

    network_mode = network_field()
    coin_a = models.CharField(**COIN_FIELD)
    coin_b = models.CharField(**COIN_FIELD)
    fee_percent = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.30'))
    share_asset = models.CharField(**COIN_FIELD, unique=True)
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    metadata_cid = models.CharField(max_length=100, blank=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='practice_pools')
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(fields=('network_mode', 'coin_a', 'coin_b'), name='practice_one_pool_per_pair'),
        ]

    def __str__(self):
        return f'{self.coin_a}/{self.coin_b}'


class PoolEntry(models.Model):
    """What one share was worth when this person put coins in, to tell fees from deposits."""

    pool = models.ForeignKey(TokenPool, on_delete=models.CASCADE, related_name='entries')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='practice_pool_entries')
    share_value = models.DecimalField(max_digits=40, decimal_places=18)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('pool', 'user'), name='practice_one_entry_per_pool'),
        ]


class LendingMarket(models.Model):
    """One coin that people lend together. Its receipt coin is a claim on the shared pot."""

    network_mode = network_field()
    coin = models.CharField(**COIN_FIELD)
    receipt_asset = models.CharField(**COIN_FIELD, unique=True)
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    # Yearly rates and ratios, all in percent.
    base_rate = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('2'))
    optimal_use = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('80'))
    slope_low = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('4'))
    slope_high = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('75'))
    borrow_limit = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('60'))
    liquidation_limit = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('75'))
    liquidation_bonus = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('10'))
    metadata_cid = models.CharField(max_length=100, blank=True)
    is_open = models.BooleanField(default=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('coin',)
        constraints = [models.UniqueConstraint(fields=('network_mode', 'coin'), name='practice_one_market_per_coin')]

    def __str__(self):
        return self.coin


class Loan(models.Model):
    """A loan. Its ticket is a one-of-a-kind asset, and whoever holds that can repay it."""

    STATUS_ACTIVE = 'active'
    STATUS_REPAID = 'repaid'
    STATUS_LIQUIDATED = 'liquidated'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_ACTIVE, 'Open'),
        (STATUS_REPAID, 'Repaid'),
        (STATUS_LIQUIDATED, 'Collateral sold'),
        (STATUS_FAILED, 'Did not go through'),
    )

    market = models.ForeignKey(LendingMarket, on_delete=models.PROTECT, related_name='loans')
    borrower = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='practice_loans')
    ticket_asset = models.CharField(**COIN_FIELD, unique=True)
    escrow = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    collateral_coin = models.CharField(**COIN_FIELD)
    collateral_amount = models.DecimalField(**AMOUNT_FIELD)
    principal = models.DecimalField(**AMOUNT_FIELD)
    # Interest that was already due at interest_from, and is still unpaid.
    unpaid_interest = models.DecimalField(**AMOUNT_FIELD, default=0)
    interest_from = models.DateTimeField()
    rate = models.DecimalField(max_digits=6, decimal_places=2)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE, db_index=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    close_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return self.ticket_asset


class LoanPayment(models.Model):
    """One repayment, with what the loan looked like before it so it can be undone."""

    loan = models.ForeignKey(Loan, on_delete=models.PROTECT, related_name='payments')
    action = models.OneToOneField(ChainAction, on_delete=models.PROTECT, related_name='+')
    interest_paid = models.DecimalField(**AMOUNT_FIELD)
    principal_paid = models.DecimalField(**AMOUNT_FIELD)
    previous_unpaid_interest = models.DecimalField(**AMOUNT_FIELD)
    previous_interest_from = models.DateTimeField()

    class Meta:
        ordering = ('-id',)


class SavingsDesk(models.Model):
    """Fixed-rate savings in one coin. The interest must already be in the vault."""

    network_mode = network_field()
    coin = models.CharField(**COIN_FIELD)
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    # Yearly rate in percent for each length in days, such as {"30": "4.5"}.
    rates = models.JSONField(default=dict)
    is_open = models.BooleanField(default=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('coin',)
        constraints = [models.UniqueConstraint(fields=('network_mode', 'coin'), name='practice_one_desk_per_coin')]

    def __str__(self):
        return self.coin


class SavingsBond(models.Model):
    """Fixed-rate savings. Whoever holds the certificate asset is paid at the end."""

    STATUS_ACTIVE = 'active'
    STATUS_REDEEMED = 'redeemed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_ACTIVE, 'Saving'),
        (STATUS_REDEEMED, 'Paid out'),
        (STATUS_FAILED, 'Did not go through'),
    )

    desk = models.ForeignKey(SavingsDesk, on_delete=models.PROTECT, related_name='bonds')
    buyer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='practice_bonds')
    certificate_asset = models.CharField(**COIN_FIELD, unique=True)
    principal = models.DecimalField(**AMOUNT_FIELD)
    interest = models.DecimalField(**AMOUNT_FIELD)
    rate = models.DecimalField(max_digits=6, decimal_places=2)
    term_days = models.PositiveIntegerField()
    matures_at = models.DateTimeField()
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE, db_index=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    close_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return self.certificate_asset

    @property
    def payout(self):
        return self.principal + self.interest


class PriceSource(models.Model):
    """Someone who reports prices. Only the holder of the channel asset can speak on it."""

    network_mode = network_field()
    name = models.CharField(max_length=60)
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='practice_price_sources')
    channel_asset = models.CharField(**COIN_FIELD, unique=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('name', 'id')

    def __str__(self):
        return self.name


class PriceReport(models.Model):
    """One price in EVR, published on the network as a channel message that expires."""

    source = models.ForeignKey(PriceSource, on_delete=models.PROTECT, related_name='reports')
    coin = models.CharField(**COIN_FIELD, db_index=True)
    price_evr = models.DecimalField(**AMOUNT_FIELD)
    metadata_cid = models.CharField(max_length=100)
    action = models.OneToOneField(ChainAction, on_delete=models.PROTECT, related_name='+')
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
