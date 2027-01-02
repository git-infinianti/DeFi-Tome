"""The tables of the Counting House: pools, lending, savings and prices on the network.

They were the tables of the practice area, and keep its table names, so that nothing changed in the database when they moved here.
Balances are never stored here. How much a pool or a lending market holds, and who owns which share of it, is always read from the
Evrmore network. These tables hold the names, the terms and the history that go with it.
"""
from decimal import Decimal

from django.conf import settings
from django.db import models

from Chain.models import AMOUNT_FIELD, COIN_FIELD, ChainAction, NetworkQuerySet, Placed, network_field

__all__ = ('TokenPool', 'PoolEntry', 'LendingMarket', 'Loan', 'LoanPayment', 'SavingsDesk', 'SavingsBond', 'PriceSource', 'PriceReport', 'TownPoolObservation')

class TokenPool(Placed, models.Model):
    """Two coins at one address. Whoever holds its share coin owns part of both."""

    network_mode = network_field()
    coin_a = models.CharField(**COIN_FIELD)
    coin_b = models.CharField(**COIN_FIELD)
    fee_percent = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.30'))
    share_asset = models.CharField(**COIN_FIELD, unique=True)
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    metadata_cid = models.CharField(max_length=100, blank=True)
    opened_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='house_pools')
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        db_table = 'Practice_tokenpool'
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(fields=('network_mode', 'coin_a', 'coin_b'), name='practice_one_pool_per_pair'),
        ]

    def __str__(self):
        return f'{self.coin_a}/{self.coin_b}'


class TownPoolObservation(models.Model):
    """A read-only observation of confirmed direct EVR pool liquidity for new town-credit decisions."""

    pool = models.ForeignKey(TokenPool, on_delete=models.CASCADE, related_name='credit_observations')
    observed_at = models.DateTimeField()
    height = models.PositiveBigIntegerField()
    block_hash = models.CharField(max_length=64)
    evr_reserve = models.DecimalField(**AMOUNT_FIELD)
    town_reserve = models.DecimalField(**AMOUNT_FIELD)

    class Meta:
        ordering = ('observed_at', 'id')
        indexes = [models.Index(fields=('pool', 'observed_at'), name='town_credit_pool_time')]


class PoolEntry(models.Model):
    """What one share was worth when this person put coins in, to tell fees from deposits."""

    pool = models.ForeignKey(TokenPool, on_delete=models.CASCADE, related_name='entries')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='house_pool_entries')
    share_value = models.DecimalField(max_digits=40, decimal_places=18)

    class Meta:
        db_table = 'Practice_poolentry'
        constraints = [
            models.UniqueConstraint(fields=('pool', 'user'), name='practice_one_entry_per_pool'),
        ]


class LendingMarket(Placed, models.Model):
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
        db_table = 'Practice_lendingmarket'
        ordering = ('coin',)
        constraints = [models.UniqueConstraint(fields=('network_mode', 'coin'), name='practice_one_market_per_coin')]

    def __str__(self):
        return self.coin


class Loan(Placed, models.Model):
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
    borrower = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='house_loans')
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
    # Of a loan whose locked coins were sold for less than it owed: what the lenders lost, in the borrowed coin.
    shortfall = models.DecimalField(**AMOUNT_FIELD, default=0)
    metadata_cid = models.CharField(max_length=100, blank=True)
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    close_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'Practice_loan'
        ordering = ('-id',)
        indexes = [
            models.Index(fields=('collateral_coin', 'status'), name='house_loan_collateral_status'),
            models.Index(fields=('market', 'status'), name='house_loan_market_status'),
        ]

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
        db_table = 'Practice_loanpayment'
        ordering = ('-id',)


class SavingsDesk(Placed, models.Model):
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
        db_table = 'Practice_savingsdesk'
        ordering = ('coin',)
        constraints = [models.UniqueConstraint(fields=('network_mode', 'coin'), name='practice_one_desk_per_coin')]

    def __str__(self):
        return self.coin


class SavingsBond(Placed, models.Model):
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
    buyer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='house_bonds')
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
        db_table = 'Practice_savingsbond'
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
    reporter = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='house_price_sources')
    channel_asset = models.CharField(**COIN_FIELD, unique=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    is_active = models.BooleanField(default=True)
    open_action = models.ForeignKey(ChainAction, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        db_table = 'Practice_pricesource'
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
        db_table = 'Practice_pricereport'
        ordering = ('-id',)
