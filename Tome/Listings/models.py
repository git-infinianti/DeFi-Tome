import hashlib
import re
import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils.text import slugify

from Wallet.asset_names import normalize_asset_name

# Create your models here.
''' 
The Listings app is where all the logic related to the peer-to-peer DEX will reside. This includes models for items, categories, and transactions.
The listings will be mainly focused on listing other coins to buy/sell/trade using DeFi Tome's wallet system. As well as NFTs.
'''
# Create ListingItem model
class ListingItem(models.Model):
    title = models.CharField(max_length=200)
    description = models.TextField()
    quantity = models.DecimalField(max_digits=20, decimal_places=8, default=1)
    individual_price = models.DecimalField(max_digits=20, decimal_places=8)
    total_price = models.DecimalField(max_digits=20, decimal_places=8)
    created_at = models.DateTimeField(auto_now_add=True)
    
    # NFT fields
    is_nft = models.BooleanField(default=False)
    nft_image_ipfs_cid = models.CharField(max_length=100, blank=True, null=True, help_text="IPFS CID for NFT image")
    
    def __str__(self):
        return self.title

# Create ListingCategory model
class ListingCategory(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    
    def __str__(self):
        return self.name

# Create relationship between ListingItem and ListingCategory
class ItemCategory(models.Model):
    item = models.ForeignKey(ListingItem, on_delete=models.CASCADE, related_name='categories')
    category = models.ForeignKey(ListingCategory, on_delete=models.CASCADE, related_name='items')
    
    def __str__(self):
        return f"{self.item.title} in {self.category.name}"
    
# Create ListingTransaction model
class ListingTransaction(models.Model):
    item = models.ForeignKey(ListingItem, on_delete=models.CASCADE, related_name='transactions')
    buyer = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='purchases')
    seller = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='sales')
    quantity = models.DecimalField(max_digits=20, decimal_places=8, default=1)
    individual_price = models.DecimalField(max_digits=20, decimal_places=8)
    total_price = models.DecimalField(max_digits=20, decimal_places=8)
    transaction_date = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"Transaction of {self.item.title} by {self.buyer}"

# Create ListingReview model
class ListingReview(models.Model):
    item = models.ForeignKey(ListingItem, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='reviews')
    rating = models.PositiveIntegerField()
    comment = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"Review of {self.item.title} by {self.user.username}"

# Create Listing model
class Listing(models.Model):
    NETWORK_MODE_CHOICES = [
        ('testnet', 'Testnet'),
        ('mainnet', 'Mainnet'),
    ]

    item = models.ForeignKey(ListingItem, on_delete=models.CASCADE, related_name='listings')
    seller = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='listings')
    price = models.DecimalField(max_digits=20, decimal_places=8)
    quantity_available = models.DecimalField(max_digits=20, decimal_places=8, default=1)
    network_mode = models.CharField(max_length=10, choices=NETWORK_MODE_CHOICES, default='testnet', db_index=True)
    listing_date = models.DateTimeField(auto_now_add=True)
    
    # Atomic swap fields
    token_offered = models.CharField(max_length=255)
    preferred_token = models.CharField(max_length=255)
    
    def __str__(self):
        return f"Listing of {self.item.title} by {self.seller.username}"

class ListingOrder(models.Model):
    transaction = models.ForeignKey(ListingTransaction, on_delete=models.CASCADE, related_name='orders')
    order_date = models.DateTimeField(auto_now_add=True)
    status = models.CharField(max_length=50, default='Pending')
    
    def __str__(self):
        return f"Order for {self.transaction.item.title} - Status: {self.status}"

# Order Book DEX Models
class TradingPair(models.Model):
    """Native Evrmore asset pair traded through the market order book."""
    NETWORK_MODE_CHOICES = [
        ('testnet', 'Testnet'),
        ('mainnet', 'Mainnet'),
    ]
    INSTRUMENT_TOKEN = 'token'
    INSTRUMENT_SECURITY_CAPABLE = 'security_capable'
    INSTRUMENT_TYPE_CHOICES = [
        (INSTRUMENT_TOKEN, 'Token'),
        (INSTRUMENT_SECURITY_CAPABLE, 'Restricted / Security-capable'),
    ]

    base_token = models.CharField(max_length=255)
    quote_token = models.CharField(max_length=255)
    network_mode = models.CharField(max_length=10, choices=NETWORK_MODE_CHOICES, default='testnet', db_index=True)
    instrument_type = models.CharField(
        max_length=24,
        choices=INSTRUMENT_TYPE_CHOICES,
        default=INSTRUMENT_TOKEN,
        db_index=True,
    )
    pair_key = models.CharField(max_length=64, null=True, blank=True, editable=False)
    pair_slug = models.SlugField(max_length=255, editable=False, db_index=True)
    is_active = models.BooleanField(default=True)
    created_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True, related_name='created_pairs')
    created_at = models.DateTimeField(auto_now_add=True)
    last_price = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    high_24h = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    low_24h = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    volume_24h = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    amount_24h = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    price_change_24h = models.DecimalField(max_digits=10, decimal_places=2, default=0)  # percentage
    
    class Meta:
        unique_together = ['base_token', 'quote_token', 'network_mode']
        constraints = [
            models.UniqueConstraint(
                fields=('network_mode', 'pair_key'),
                name='trading_pair_unordered_unique_per_network',
            ),
            models.UniqueConstraint(
                fields=('network_mode', 'pair_slug'),
                name='trading_pair_slug_unique_per_network',
            ),
        ]
    
    def __str__(self):
        return f"{self.base_token}/{self.quote_token}"

    @staticmethod
    def build_pair_key(base_token, quote_token):
        canonical = '\x1f'.join(sorted((
            str(base_token or '').strip().upper(),
            str(quote_token or '').strip().upper(),
        )))
        return hashlib.sha256(canonical.encode('utf-8')).hexdigest()

    @staticmethod
    def build_pair_slug(base_token, quote_token):
        base = str(base_token or '').strip().upper()
        quote = str(quote_token or '').strip().upper()
        base_slug = slugify(re.sub(r'[/~#$!]+', '-', base))[:100] or 'asset'
        quote_slug = slugify(re.sub(r'[/~#$!]+', '-', quote))[:100] or 'asset'
        pair_slug = f'{base_slug}-{quote_slug}'
        if not re.fullmatch(r'[A-Z0-9]+', base) or not re.fullmatch(r'[A-Z0-9]+', quote):
            identity = hashlib.sha256(f'{base}\x1f{quote}'.encode('utf-8')).hexdigest()[:10]
            pair_slug = f'{pair_slug}-{identity}'
        return pair_slug

    def save(self, *args, **kwargs):
        self.instrument_type = (
            self.INSTRUMENT_SECURITY_CAPABLE
            if str(self.base_token or '').startswith('$')
            else self.INSTRUMENT_TOKEN
        )
        self.pair_key = self.build_pair_key(self.base_token, self.quote_token)
        self.pair_slug = self.build_pair_slug(self.base_token, self.quote_token)
        super().save(*args, **kwargs)
    
    def get_24h_stats(self):
        """Calculate 24h statistics from order executions"""
        from django.utils import timezone
        from datetime import timedelta
        from django.db.models import Sum, Min, Max, Count
        
        since = timezone.now() - timedelta(hours=24)
        executions = self.executions.filter(created_at__gte=since)
        
        if executions.exists():
            stats = executions.aggregate(
                high=Max('price'),
                low=Min('price'),
                volume=Sum('quantity'),
                amount=Count('id')
            )
            last_execution = self.executions.order_by('-created_at').first()
            first_price = executions.order_by('created_at').first().price if executions.exists() else self.last_price
            
            if last_execution:
                self.last_price = last_execution.price
                if first_price and first_price > 0:
                    self.price_change_24h = ((self.last_price - first_price) / first_price) * 100
            
            self.high_24h = stats['high'] or 0
            self.low_24h = stats['low'] or 0
            self.volume_24h = stats['volume'] or 0
            self.amount_24h = stats['amount'] or 0
            self.save()
        
        return {
            'last_price': self.last_price,
            'price_change_24h': self.price_change_24h,
            'high_24h': self.high_24h,
            'low_24h': self.low_24h,
            'volume_24h': self.volume_24h,
            'amount_24h': self.amount_24h,
        }


class MarketFavorite(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='market_favorites',
    )
    trading_pair = models.ForeignKey(
        TradingPair,
        on_delete=models.CASCADE,
        related_name='favorited_by',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('user', 'trading_pair'),
                name='unique_market_favorite_per_user',
            ),
        ]

    def __str__(self):
        return f'{self.user} - {self.trading_pair}'

class LimitOrder(models.Model):
    """Limit order in the order book"""
    ORDER_SIDE_CHOICES = [
        ('buy', 'Buy'),
        ('sell', 'Sell'),
    ]
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('partial', 'Partially Filled'),
        ('filled', 'Filled'),
        ('cancelled', 'Cancelled'),
    ]
    
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='limit_orders')
    trading_pair = models.ForeignKey(TradingPair, on_delete=models.CASCADE, related_name='limit_orders', db_index=True)
    side = models.CharField(max_length=4, choices=ORDER_SIDE_CHOICES, db_index=True)
    price = models.DecimalField(max_digits=20, decimal_places=8, db_index=True)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    filled_quantity = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    held_quantity = models.DecimalField(
        max_digits=20,
        decimal_places=8,
        default=0,
        help_text='Unfilled quantity committed to settlements whose outcome is not known yet.',
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending', db_index=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)
    # Its name on other copies of DeFi Tome, once they have been told about it (shared_markets.py).
    share_id = models.UUIDField(null=True, blank=True, unique=True, editable=False)
    
    def __str__(self):
        return f"{self.side.upper()} {self.quantity} {self.trading_pair.base_token} @ {self.price}"
    
    @property
    def remaining_quantity(self):
        return self.quantity - self.filled_quantity

    @property
    def matchable_quantity(self):
        """Quantity that may be matched now, excluding settlements in flight."""
        return max(self.remaining_quantity - self.held_quantity, 0)

class MarketOrder(models.Model):
    """Market order for instant execution"""
    ORDER_SIDE_CHOICES = [
        ('buy', 'Buy'),
        ('sell', 'Sell'),
    ]
    STATUS_CHOICES = [
        ('executed', 'Executed'),
        ('failed', 'Failed'),
    ]
    
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='market_orders')
    trading_pair = models.ForeignKey(TradingPair, on_delete=models.CASCADE, related_name='market_orders')
    side = models.CharField(max_length=4, choices=ORDER_SIDE_CHOICES)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    executed_price = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='executed')
    tx_hash = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    
    def __str__(self):
        return f"Market {self.side.upper()} {self.quantity} {self.trading_pair.base_token}"

class StopLossOrder(models.Model):
    """Stop-loss order that triggers when price reaches a threshold"""
    ORDER_SIDE_CHOICES = [
        ('buy', 'Buy'),
        ('sell', 'Sell'),
    ]
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('triggered', 'Triggered'),
        ('executed', 'Executed'),
        ('failed', 'Failed'),
        ('cancelled', 'Cancelled'),
    ]
    
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='stop_loss_orders')
    trading_pair = models.ForeignKey(TradingPair, on_delete=models.CASCADE, related_name='stop_loss_orders')
    side = models.CharField(max_length=4, choices=ORDER_SIDE_CHOICES)
    trigger_price = models.DecimalField(max_digits=20, decimal_places=8)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    filled_quantity = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    executed_price = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='pending')
    tx_hash = models.CharField(max_length=100, blank=True)
    last_error = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    triggered_at = models.DateTimeField(null=True, blank=True)
    
    @property
    def executable_quantity(self):
        """Quantity still to execute, excluding settlements in flight."""
        in_flight = self.settlements.filter(
            status__in=MarketFillSettlement.OPEN_STATUSES,
        ).aggregate(total=models.Sum('quantity'))['total'] or 0
        return max(self.quantity - self.filled_quantity - in_flight, 0)

    def __str__(self):
        return f"Stop-Loss {self.side.upper()} {self.quantity} {self.trading_pair.base_token} @ {self.trigger_price}"

class OrderExecution(models.Model):
    """Record of an executed order (trade)"""
    trading_pair = models.ForeignKey(TradingPair, on_delete=models.CASCADE, related_name='executions', db_index=True)
    # Empty for someone on another copy of DeFi Tome.
    buyer = models.ForeignKey('auth.User', on_delete=models.CASCADE, null=True, blank=True, related_name='buy_executions', db_index=True)
    seller = models.ForeignKey('auth.User', on_delete=models.CASCADE, null=True, blank=True, related_name='sell_executions', db_index=True)
    price = models.DecimalField(max_digits=20, decimal_places=8)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    buyer_order = models.ForeignKey(LimitOrder, on_delete=models.SET_NULL, null=True, blank=True, related_name='buy_executions')
    seller_order = models.ForeignKey(LimitOrder, on_delete=models.SET_NULL, null=True, blank=True, related_name='sell_executions')
    tx_hash = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    
    def __str__(self):
        return f"Trade: {self.quantity} {self.trading_pair.base_token} @ {self.price}"

class BalanceLock(models.Model):
    """
    Tracks asset reservations for open limit orders.

    Buy orders reserve quote assets and sell orders reserve base assets.
    The amount follows the order's remaining quantity until fill or cancellation.
    """
    STATUS_CHOICES = [
        ('locked', 'Locked'),
        ('released', 'Released'),
        ('consumed', 'Consumed'),
    ]
    
    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='balance_locks', db_index=True)
    asset_symbol = models.CharField(max_length=255, default='EVR', db_index=True)
    amount = models.DecimalField(max_digits=20, decimal_places=8, db_index=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default='locked', db_index=True)
    
    # Reference to the order that triggered the lock
    limit_order = models.ForeignKey(LimitOrder, on_delete=models.CASCADE, related_name='balance_lock', null=True, blank=True)
    market_order = models.ForeignKey(MarketOrder, on_delete=models.CASCADE, related_name='balance_lock', null=True, blank=True)
    
    # Timestamps
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    released_at = models.DateTimeField(null=True, blank=True)
    
    def __str__(self):
        return f"BalanceLock({self.user.username}, {self.amount} {self.asset_symbol}, {self.status})"
    
    def get_total_locked(user, asset_symbol='EVR', *, network_mode):
        """Get the reserved amount of one asset for a user on one network."""
        from django.db.models import Q, Sum
        of_network = BalanceLock.objects.filter(
            Q(limit_order__trading_pair__network_mode=network_mode)
            | Q(market_order__trading_pair__network_mode=network_mode)
            | Q(settlements__trading_pair__network_mode=network_mode)
            # Not tied to anything yet, so count it to be safe.
            | Q(limit_order=None, market_order=None, settlements=None),
            user=user,
        )
        total = BalanceLock.objects.filter(
            pk__in=of_network.values('pk'),
            user=user,
            asset_symbol=normalize_asset_name(asset_symbol),
            status='locked'
        ).aggregate(total=Sum('amount'))['total']
        return total or 0


class MarketFillSettlement(models.Model):
    """
    Durable record of one order-book fill, written before its broadcast.

    An open row holds the matched quantity so it cannot be matched twice while the
    on-chain outcome is unknown, including after a crash during the broadcast.
    """
    STATUS_BROADCASTING = 'broadcasting'
    STATUS_UNCERTAIN = 'uncertain'
    STATUS_SETTLED = 'settled'
    STATUS_RELEASED = 'released'
    STATUS_CHOICES = [
        (STATUS_BROADCASTING, 'Broadcasting'),
        (STATUS_UNCERTAIN, 'Outcome uncertain'),
        (STATUS_SETTLED, 'Settled'),
        (STATUS_RELEASED, 'Released'),
    ]
    OPEN_STATUSES = (STATUS_BROADCASTING, STATUS_UNCERTAIN)

    trading_pair = models.ForeignKey(TradingPair, on_delete=models.CASCADE, related_name='settlements')
    # Empty for someone on another copy of DeFi Tome.
    buyer = models.ForeignKey('auth.User', on_delete=models.CASCADE, null=True, blank=True, related_name='buy_settlements')
    seller = models.ForeignKey('auth.User', on_delete=models.CASCADE, null=True, blank=True, related_name='sell_settlements')
    price = models.DecimalField(max_digits=20, decimal_places=8)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    buyer_order = models.ForeignKey(LimitOrder, on_delete=models.CASCADE, null=True, blank=True, related_name='buy_settlements')
    seller_order = models.ForeignKey(LimitOrder, on_delete=models.CASCADE, null=True, blank=True, related_name='sell_settlements')
    stop_loss_order = models.ForeignKey(StopLossOrder, on_delete=models.CASCADE, null=True, blank=True, related_name='settlements')
    taker_lock = models.ForeignKey(BalanceLock, on_delete=models.SET_NULL, null=True, blank=True, related_name='settlements')
    execution = models.OneToOneField(OrderExecution, on_delete=models.SET_NULL, null=True, blank=True, related_name='settlement')
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_BROADCASTING, db_index=True)
    txid = models.CharField(max_length=100, blank=True, default='')
    # Only for a trade with someone on another copy of DeFi Tome, to send it again if it never arrived.
    signed_tx = models.TextField(blank=True, default='')
    error = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'Settlement {self.pk}: {self.quantity} {self.trading_pair.base_token} ({self.status})'


class SharedMarket(models.Model):
    """A market on another copy of DeFi Tome, with its latest trade as this site's own node confirms it."""

    site = models.CharField(max_length=64)
    network_mode = models.CharField(max_length=10)
    base_token = models.CharField(max_length=255)
    quote_token = models.CharField(max_length=255)
    last_txid = models.CharField(max_length=64, blank=True)
    last_price = models.DecimalField(max_digits=20, decimal_places=8, null=True, blank=True)
    last_trade_at = models.DateTimeField(null=True, blank=True)
    # [second, price] of each trade there, oldest first, for the chart. Only what that site says.
    trades = models.JSONField(default=list)
    trades_at = models.DateTimeField(null=True, blank=True)
    is_open = models.BooleanField(default=True)
    seen_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ['base_token', 'quote_token']
        constraints = [models.UniqueConstraint(
            fields=['site', 'network_mode', 'base_token', 'quote_token'], name='one_shared_market_per_site',
        )]

    def __str__(self):
        return f'SharedMarket({self.base_token}/{self.quote_token})'


class SharedOrder(models.Model):
    """An open order on another copy of DeFi Tome, checked on this site's own node before it was saved."""

    site = models.CharField(max_length=64)
    order_id = models.CharField(max_length=36)
    network_mode = models.CharField(max_length=10)
    base_token = models.CharField(max_length=255)
    quote_token = models.CharField(max_length=255)
    side = models.CharField(max_length=4, choices=LimitOrder.ORDER_SIDE_CHOICES)  # of whoever placed it
    price = models.DecimalField(max_digits=20, decimal_places=8)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)  # still open
    address = models.CharField(max_length=100)
    is_open = models.BooleanField(default=True)
    seen_at = models.DateTimeField(db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['price', 'created_at']
        constraints = [models.UniqueConstraint(fields=['site', 'order_id'], name='one_shared_order_per_order')]

    def __str__(self):
        return f'SharedOrder({self.side} {self.quantity} {self.base_token} at {self.price} {self.quote_token})'

    @property
    def side_here(self):
        """What someone here does to fill it."""
        return 'buy' if self.side == 'sell' else 'sell'

    @property
    def total(self):
        return self.price * self.quantity


class SharedMarketTrade(models.Model):
    """Someone here filling an order on another copy of DeFi Tome."""

    STATUS_ASKED = 'asked'
    STATUS_COMPLETED = 'completed'
    STATUS_FAILED = 'failed'
    STATUS_UNANSWERED = 'unanswered'
    STATUS_ENDED = 'ended'
    STATUS_WITHDRAWN = 'withdrawn'
    STATUS_CHOICES = [
        (STATUS_ASKED, 'Waiting for the other site'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_FAILED, 'Refused'),
        (STATUS_UNANSWERED, 'No answer'),
        (STATUS_ENDED, 'Did not go through'),
        (STATUS_WITHDRAWN, 'Withdrawn'),
    ]
    # The other site has the signed half, so the trade can still go through.
    LOOSE_STATUSES = (STATUS_FAILED, STATUS_UNANSWERED)

    user = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='shared_market_trades')
    site = models.CharField(max_length=64)
    order_id = models.CharField(max_length=36, db_index=True)
    network_mode = models.CharField(max_length=10)
    base_token = models.CharField(max_length=255)
    quote_token = models.CharField(max_length=255)
    side = models.CharField(max_length=4, choices=LimitOrder.ORDER_SIDE_CHOICES)  # of the person here
    price = models.DecimalField(max_digits=20, decimal_places=8)
    quantity = models.DecimalField(max_digits=20, decimal_places=8)
    maker_address = models.CharField(max_length=100)
    address = models.CharField(max_length=100)
    half = models.TextField()  # the transaction with the signatures of the person here
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_ASKED, db_index=True)
    txid = models.CharField(max_length=64, blank=True)
    error = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']
        # Two at once could promise the same coins twice.
        constraints = [models.UniqueConstraint(
            fields=['user'], condition=models.Q(status='asked'), name='one_shared_market_trade_at_a_time',
        )]

    def __str__(self):
        return f'SharedMarketTrade({self.side} {self.quantity} {self.base_token}, {self.status})'

    @property
    def total(self):
        return self.price * self.quantity

    @property
    def can_withdraw(self):
        return self.status in self.LOOSE_STATUSES


class NFT(models.Model):
    """
    NFT model for tracking 1 of 1 unique digital assets.
    Each NFT is associated with a ListingItem that has is_nft=True and quantity=1.
    """
    listing_item = models.OneToOneField(ListingItem, on_delete=models.CASCADE, related_name='nft')
    owner = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='owned_nfts')
    creator = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='created_nfts')
    
    # IPFS image CID
    image_ipfs_cid = models.CharField(max_length=100, help_text="IPFS CID for NFT image")
    metadata_ipfs_cid = models.CharField(max_length=255, blank=True, default='', help_text="IPFS CID for standardized NFT metadata JSON")
    metadata_version = models.PositiveIntegerField(default=1, help_text="Version of the standardized NFT metadata schema")
    metadata_json = models.JSONField(default=dict, blank=True, help_text="Normalized NFT metadata payload")
    
    # Metadata
    # Not unique: each offer has its own record, and an item can be offered again.
    token_id = models.CharField(max_length=100, db_index=True, help_text="Asset name of the NFT, such as ROOT#TAG")
    contract_address = models.CharField(max_length=100, blank=True, null=True, help_text="Blockchain contract address if minted on-chain")
    tx_hash = models.CharField(max_length=100, blank=True, null=True, help_text="Transaction hash for on-chain minting")
    
    # Status
    is_listed = models.BooleanField(default=False, help_text="Whether this NFT is currently listed for sale")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        ordering = ['-created_at']
    
    def __str__(self):
        return f"NFT: {self.listing_item.title} (Owner: {self.owner.username})"
    
    def get_ipfs_url(self):
        """Get IPFS gateway URL for the image"""
        if self.image_ipfs_cid:
            return f"https://ipfs.io/ipfs/{self.image_ipfs_cid}"
        return None


class UniqueAssetMintRequest(models.Model):
    STATUS_PENDING = 'pending'
    STATUS_BROADCAST = 'broadcast'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_BROADCAST, 'Broadcast'),
        (STATUS_CONFIRMED, 'Confirmed'),
        (STATUS_FAILED, 'Failed'),
    ]

    NETWORK_MODE_CHOICES = [
        ('testnet', 'Testnet'),
        ('mainnet', 'Mainnet'),
    ]

    creator = models.ForeignKey('auth.User', on_delete=models.CASCADE, related_name='unique_mint_requests')
    network_mode = models.CharField(max_length=10, choices=NETWORK_MODE_CHOICES, default='testnet', db_index=True)
    admin_asset_symbol = models.CharField(max_length=255)
    root_name = models.CharField(max_length=255)
    asset_tag = models.CharField(max_length=255)
    unique_asset_name = models.CharField(max_length=255)
    metadata_ipfs_cid = models.CharField(max_length=255)
    metadata_version = models.PositiveIntegerField(default=1)
    metadata_json = models.JSONField(default=dict, blank=True)
    mint_txid = models.CharField(max_length=255, blank=True, default='')
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_PENDING)
    confirmation_depth = models.PositiveIntegerField(default=0)
    last_checked_at = models.DateTimeField(blank=True, null=True)
    error_message = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('network_mode', 'unique_asset_name'),
                name='unique_mint_request_network_asset_unique',
            ),
        ]
        ordering = ('-created_at',)

    def __str__(self):
        return f"UniqueAssetMintRequest(asset={self.unique_asset_name}, status={self.status})"


class DecPokerAuditAuthority(models.Model):
    STATUS_DRAFT = 'draft'
    STATUS_ACTIVE = 'active'
    STATUS_SUSPENDED = 'suspended'
    STATUS_CHOICES = [
        (STATUS_DRAFT, 'Draft'),
        (STATUS_ACTIVE, 'Active'),
        (STATUS_SUSPENDED, 'Suspended'),
    ]

    NETWORK_MODE_CHOICES = [
        ('testnet', 'Testnet'),
        ('mainnet', 'Mainnet'),
    ]

    network_mode = models.CharField(
        max_length=10,
        choices=NETWORK_MODE_CHOICES,
        default='testnet',
        unique=True,
    )
    authority_account = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='dec_poker_audit_authorities',
    )
    authority_address = models.CharField(max_length=128)
    restricted_asset_name = models.CharField(max_length=30)
    required_qualifier_name = models.CharField(max_length=64)
    required_verifier_string = models.CharField(max_length=255)
    minimum_restricted_asset_balance = models.DecimalField(
        max_digits=30,
        decimal_places=8,
        default=1,
    )
    enforce_settlement_writes = models.BooleanField(default=False)
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=STATUS_DRAFT)
    last_verified_at = models.DateTimeField(null=True, blank=True)
    last_verification_evidence = models.JSONField(default=dict)
    last_verification_error = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('network_mode',)

    def __str__(self):
        return (
            f"DecPokerAuditAuthority(network={self.network_mode}, "
            f"asset={self.restricted_asset_name}, status={self.status})"
        )


class DecPokerGameInstance(models.Model):
    RECONCILIATION_STATUS_PENDING = 'pending'
    RECONCILIATION_STATUS_SYNCED = 'synced'
    RECONCILIATION_STATUS_REJECTED = 'rejected'
    RECONCILIATION_STATUS_CHOICES = [
        (RECONCILIATION_STATUS_PENDING, 'Pending'),
        (RECONCILIATION_STATUS_SYNCED, 'Synced'),
        (RECONCILIATION_STATUS_REJECTED, 'Rejected'),
    ]
    STATUS_PENDING = 'pending'
    STATUS_ACTIVE = 'active'
    STATUS_PAUSED = 'paused'
    STATUS_RETIRED = 'retired'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_ACTIVE, 'Active'),
        (STATUS_PAUSED, 'Paused'),
        (STATUS_RETIRED, 'Retired'),
        (STATUS_FAILED, 'Failed'),
    ]

    NETWORK_MODE_CHOICES = [
        ('testnet', 'Testnet'),
        ('mainnet', 'Mainnet'),
    ]

    creator = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='dec_created_games')
    manager_account = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='dec_managed_games')
    network_mode = models.CharField(max_length=10, choices=NETWORK_MODE_CHOICES, default='testnet', db_index=True)
    title = models.CharField(max_length=120)
    reward_asset_name = models.CharField(max_length=30)
    reward_asset_units = models.PositiveSmallIntegerField(default=2)
    reward_supply = models.DecimalField(max_digits=30, decimal_places=8, default=0)
    entry_fee_evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    reward_per_win = models.DecimalField(max_digits=30, decimal_places=8, default=0)
    instance_fee_evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    instance_fee_txid = models.CharField(max_length=100, blank=True, default='')
    system_fee_address = models.CharField(max_length=128)
    wager_treasury_bps = models.PositiveIntegerField(default=5000)
    hand_cooldown_seconds = models.PositiveIntegerField(default=30)
    hand_cooldown_until = models.DateTimeField(null=True, blank=True)

    vault_profile = models.ForeignKey('Wallet.WalletProfile', on_delete=models.PROTECT, related_name='dec_vault_instances')
    channel_policy = models.ForeignKey(
        'API.MessageChannelPolicy',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='dec_game_instances',
    )

    reward_metadata_cid = models.CharField(max_length=255, blank=True, default='')
    reward_issue_txid = models.CharField(max_length=100, blank=True, default='')
    owner_transfer_txid = models.CharField(max_length=100, blank=True, default='')
    profile_tag_asset_name = models.CharField(max_length=64, blank=True, default='')
    profile_tag_txid = models.CharField(max_length=100, blank=True, default='')
    profile_tag_error = models.TextField(blank=True, default='')
    active_server_seed_hash = models.CharField(max_length=64, blank=True, default='')
    active_server_seed_secret = models.CharField(max_length=128, blank=True, default='')
    active_house_rule = models.CharField(
        max_length=64,
        default='dealer_best_two_of_three_wins_ties',
    )
    active_payout_policy = models.ForeignKey(
        'DecPokerPayoutPolicy',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='active_for_instances',
    )
    next_hand_nonce = models.PositiveIntegerField(default=1)

    reconciliation_status = models.CharField(
        max_length=16,
        choices=RECONCILIATION_STATUS_CHOICES,
        default=RECONCILIATION_STATUS_PENDING,
        db_index=True,
    )
    reconciliation_error = models.TextField(blank=True, default='')
    reconciliation_evidence = models.JSONField(default=dict)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_PENDING)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('-created_at',)
        constraints = [
            models.UniqueConstraint(
                fields=('network_mode', 'reward_asset_name'),
                name='dec_game_reward_asset_unique_per_network',
            ),
        ]

    def __str__(self):
        return f"DecPokerGameInstance(title={self.title}, reward={self.reward_asset_name}, status={self.status})"


class DecPokerPayoutPolicy(models.Model):
    RTP_STATUS_VALUATION_REQUIRED = 'valuation_required'
    RTP_STATUS_DISCLOSED = 'disclosed'
    RTP_STATUS_CHOICES = [
        (RTP_STATUS_VALUATION_REQUIRED, 'External valuation required'),
        (RTP_STATUS_DISCLOSED, 'Disclosed percentage'),
    ]

    game_instance = models.ForeignKey(
        DecPokerGameInstance,
        on_delete=models.CASCADE,
        related_name='payout_policies',
    )
    market_valuation = models.ForeignKey(
        'DecPokerMarketValuation',
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='payout_policies',
    )
    version = models.PositiveIntegerField()
    game_rule_version = models.CharField(max_length=64)
    house_rule = models.CharField(max_length=64)
    wager_currency = models.CharField(max_length=30, default='EVR')
    payout_currency = models.CharField(max_length=30)
    minimum_wager_evr = models.DecimalField(max_digits=20, decimal_places=8)
    reward_per_win = models.DecimalField(max_digits=30, decimal_places=8)
    payout_cap_amount = models.DecimalField(max_digits=30, decimal_places=8)
    win_probability_numerator = models.PositiveIntegerField()
    win_probability_denominator = models.PositiveIntegerField()
    expected_reward_per_wager = models.DecimalField(max_digits=30, decimal_places=8)
    rtp_status = models.CharField(
        max_length=32,
        choices=RTP_STATUS_CHOICES,
        default=RTP_STATUS_VALUATION_REQUIRED,
    )
    rtp_percent = models.DecimalField(max_digits=20, decimal_places=6, null=True, blank=True)
    rtp_disclosure = models.TextField()
    payout_table = models.JSONField(default=dict)
    authority_evidence = models.JSONField(default=dict)
    policy_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('game_instance_id', '-version')
        constraints = [
            models.UniqueConstraint(
                fields=('game_instance', 'version'),
                name='dec_poker_payout_policy_version_unique',
            ),
        ]

    def __str__(self):
        return f"DecPokerPayoutPolicy(game={self.game_instance_id}, version={self.version})"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError('DEC payout policies are immutable after publication.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('DEC payout policies cannot be deleted.')


class DecPokerMarketValuation(models.Model):
    SOURCE_VWAP = 'execution_vwap'
    SOURCE_CHOICES = [
        (SOURCE_VWAP, 'Settled execution VWAP'),
    ]

    game_instance = models.ForeignKey(
        DecPokerGameInstance,
        on_delete=models.PROTECT,
        related_name='market_valuations',
    )
    trading_pair = models.ForeignKey(
        TradingPair,
        on_delete=models.PROTECT,
        related_name='dec_poker_market_valuations',
    )
    source_type = models.CharField(max_length=32, choices=SOURCE_CHOICES, default=SOURCE_VWAP)
    source_execution_count = models.PositiveIntegerField()
    source_volume = models.DecimalField(max_digits=30, decimal_places=8)
    source_started_at = models.DateTimeField()
    source_ended_at = models.DateTimeField()
    price_evr_per_reward_asset = models.DecimalField(max_digits=30, decimal_places=8)
    expected_return_evr = models.DecimalField(max_digits=30, decimal_places=8)
    rtp_percent = models.DecimalField(max_digits=12, decimal_places=6)
    market_evidence = models.JSONField(default=dict)
    authority_evidence = models.JSONField(default=dict)
    valuation_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)
        constraints = [
            models.UniqueConstraint(
                fields=('game_instance', 'valuation_hash'),
                name='dec_poker_market_valuation_hash_unique',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError('DEC market valuations are immutable after publication.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('DEC market valuations cannot be deleted.')

    def __str__(self):
        return (
            f"DecPokerMarketValuation(game={self.game_instance_id}, "
            f"price={self.price_evr_per_reward_asset}, executions={self.source_execution_count})"
        )


class DecPokerValuationBid(models.Model):
    game_instance = models.ForeignKey(
        DecPokerGameInstance,
        on_delete=models.PROTECT,
        related_name='valuation_bids',
    )
    trading_pair = models.ForeignKey(
        TradingPair,
        on_delete=models.PROTECT,
        related_name='dec_poker_valuation_bids',
    )
    limit_order = models.OneToOneField(
        LimitOrder,
        on_delete=models.PROTECT,
        related_name='dec_poker_valuation_bid',
    )
    requested_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name='dec_poker_valuation_bids',
    )
    audit_authority = models.ForeignKey(
        DecPokerAuditAuthority,
        on_delete=models.PROTECT,
        related_name='valuation_bids',
    )
    price_evr_per_reward_asset = models.DecimalField(max_digits=30, decimal_places=8)
    reward_asset_quantity = models.DecimalField(max_digits=30, decimal_places=8)
    reserved_evr = models.DecimalField(max_digits=30, decimal_places=8)
    post_only = models.BooleanField(default=True)
    authority_evidence = models.JSONField(default=dict)
    intent_hash = models.CharField(max_length=64, unique=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError('DEC valuation bids are immutable after creation.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('DEC valuation bids cannot be deleted.')

    def __str__(self):
        return (
            f"DecPokerValuationBid(game={self.game_instance_id}, "
            f"order={self.limit_order_id}, price={self.price_evr_per_reward_asset})"
        )


class DecPokerHand(models.Model):
    RECONCILIATION_STATUS_PENDING = 'pending'
    RECONCILIATION_STATUS_SYNCED = 'synced'
    RECONCILIATION_STATUS_REJECTED = 'rejected'
    RECONCILIATION_STATUS_CHOICES = [
        (RECONCILIATION_STATUS_PENDING, 'Pending'),
        (RECONCILIATION_STATUS_SYNCED, 'Synced'),
        (RECONCILIATION_STATUS_REJECTED, 'Rejected'),
    ]
    RESULT_WIN = 'win'
    RESULT_LOSE = 'lose'
    RESULT_PUSH = 'push'
    RESULT_CHOICES = [
        (RESULT_WIN, 'Win'),
        (RESULT_LOSE, 'Lose'),
        (RESULT_PUSH, 'Push'),
    ]

    MESSAGE_STATUS_BROADCASTED = 'broadcasted'
    MESSAGE_STATUS_FAILED = 'failed'
    MESSAGE_STATUS_SKIPPED = 'skipped'
    MESSAGE_STATUS_CHOICES = [
        (MESSAGE_STATUS_BROADCASTED, 'Broadcasted'),
        (MESSAGE_STATUS_FAILED, 'Failed'),
        (MESSAGE_STATUS_SKIPPED, 'Skipped'),
    ]

    SETTLEMENT_STATUS_ACCEPTED = 'accepted'
    SETTLEMENT_STATUS_AWAITING_CHOICE = 'awaiting_choice'
    SETTLEMENT_STATUS_SETTLING = 'settling'
    SETTLEMENT_STATUS_SETTLED = 'settled'
    SETTLEMENT_STATUS_RECONCILIATION_REQUIRED = 'reconciliation_required'
    SETTLEMENT_STATUS_FAILED = 'failed'
    SETTLEMENT_STATUS_CHOICES = [
        (SETTLEMENT_STATUS_ACCEPTED, 'Accepted'),
        (SETTLEMENT_STATUS_AWAITING_CHOICE, 'Waiting for the player to choose'),
        (SETTLEMENT_STATUS_SETTLING, 'Settling'),
        (SETTLEMENT_STATUS_SETTLED, 'Settled'),
        (SETTLEMENT_STATUS_RECONCILIATION_REQUIRED, 'Reconciliation required'),
        (SETTLEMENT_STATUS_FAILED, 'Failed'),
    ]

    CHOICE_CHOICES = [
        ('stand', 'Stand'),
        ('swap', 'Swap a card'),
        ('double', 'Double'),
    ]

    PAYMENT_DUE = 'due'
    PAYMENT_SENDING = 'sending'
    PAYMENT_SENT = 'sent'
    PAYMENT_FAILED = 'failed'
    PAYMENT_UNCERTAIN = 'uncertain'
    PAYMENT_CHOICES = [
        (PAYMENT_DUE, 'Waiting to be sent'),
        (PAYMENT_SENDING, 'Being sent'),
        (PAYMENT_SENT, 'Sent'),
        (PAYMENT_FAILED, 'Not sent'),
        (PAYMENT_UNCERTAIN, 'Outcome unknown'),
    ]

    game_instance = models.ForeignKey(DecPokerGameInstance, on_delete=models.CASCADE, related_name='hands')
    player = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='dec_poker_hands')
    payout_policy = models.ForeignKey(
        DecPokerPayoutPolicy,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name='hands',
    )
    payout_policy_version = models.PositiveIntegerField(default=0)
    payout_policy_hash = models.CharField(max_length=64, blank=True, default='')
    payout_policy_snapshot = models.JSONField(default=dict)
    settlement_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    idempotency_key = models.CharField(max_length=64, blank=True, default='')
    settlement_status = models.CharField(
        max_length=32,
        choices=SETTLEMENT_STATUS_CHOICES,
        default=SETTLEMENT_STATUS_SETTLED,
    )
    settlement_error = models.TextField(blank=True, default='')
    settled_at = models.DateTimeField(null=True, blank=True)
    # Everything the player staked, including the second bet of a double.
    wager_evr = models.DecimalField(max_digits=20, decimal_places=8)
    opening_wager_evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    reward_amount = models.DecimalField(max_digits=30, decimal_places=8, default=0)
    reward_asset_name = models.CharField(max_length=30, blank=True, default='')
    # Empty until the hand is over.
    result = models.CharField(max_length=10, choices=RESULT_CHOICES, blank=True, default='')
    # The two cards dealt at first. player_cards holds the two that counted in the end.
    dealt_cards = models.JSONField(default=list, blank=True)
    player_cards = models.JSONField(default=list)
    dealer_cards = models.JSONField(default=list)
    outcome_detail = models.JSONField(default=dict)
    client_seed = models.CharField(max_length=128, blank=True, default='')
    server_seed_hash = models.CharField(max_length=64, blank=True, default='')
    # Decides the cards nobody may see yet. Emptied when server_seed_revealed is filled.
    server_seed_secret = models.CharField(max_length=128, blank=True, default='')
    server_seed_revealed = models.CharField(max_length=128, blank=True, default='')
    fairness_nonce = models.PositiveIntegerField(default=1)
    fairness_digest = models.CharField(max_length=64, blank=True, default='')

    choice = models.CharField(max_length=10, choices=CHOICE_CHOICES, blank=True, default='')
    swapped_index = models.PositiveSmallIntegerField(null=True, blank=True)
    # True when the player ran out of time and the hand stood by itself.
    chosen_automatically = models.BooleanField(default=False)
    choose_by = models.DateTimeField(null=True, blank=True)
    last_step_at = models.DateTimeField(null=True, blank=True)
    double_status = models.CharField(max_length=10, choices=PAYMENT_CHOICES, blank=True, default='')
    double_txid = models.CharField(max_length=100, blank=True, default='')
    reward_status = models.CharField(max_length=10, choices=PAYMENT_CHOICES, blank=True, default='')
    # Reward tokens kept aside in the vault for this hand.
    reserved_reward = models.DecimalField(max_digits=30, decimal_places=8, default=0)

    reconciliation_status = models.CharField(
        max_length=16,
        choices=RECONCILIATION_STATUS_CHOICES,
        default=RECONCILIATION_STATUS_PENDING,
        db_index=True,
    )
    reconciliation_error = models.TextField(blank=True, default='')
    reconciliation_evidence = models.JSONField(default=dict)
    spend_txid = models.CharField(max_length=100, blank=True, default='')
    reward_txid = models.CharField(max_length=100, blank=True, default='')
    spend_message_txid = models.CharField(max_length=100, blank=True, default='')
    reward_message_txid = models.CharField(max_length=100, blank=True, default='')
    spend_message_status = models.CharField(max_length=16, choices=MESSAGE_STATUS_CHOICES, default=MESSAGE_STATUS_SKIPPED)
    reward_message_status = models.CharField(max_length=16, choices=MESSAGE_STATUS_CHOICES, default=MESSAGE_STATUS_SKIPPED)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-created_at',)
        constraints = [
            models.UniqueConstraint(
                fields=('game_instance', 'player', 'idempotency_key'),
                condition=~models.Q(idempotency_key=''),
                name='dec_poker_hand_idempotency_key_unique',
            ),
            models.UniqueConstraint(
                fields=('game_instance', 'player'),
                condition=~models.Q(server_seed_secret=''),
                name='dec_poker_one_open_hand_per_player',
            ),
        ]

    @property
    def is_revealed(self):
        """False while the dealer's cards and the seed must stay secret."""
        return bool(self.server_seed_revealed)

    def __str__(self):
        return f"DecPokerHand(game={self.game_instance_id}, player={self.player_id}, result={self.result})"


class DecPokerPayoutLedgerEntry(models.Model):
    EVENT_WAGER_ACCEPTED = 'wager_accepted'
    EVENT_WAGER_SPEND_SETTLED = 'wager_spend_settled'
    EVENT_CHOICE_MADE = 'choice_made'
    EVENT_DOUBLE_SPEND_SETTLED = 'double_spend_settled'
    EVENT_DOUBLE_NOT_PAID = 'double_not_paid'
    EVENT_HAND_RESOLVED = 'hand_resolved'
    EVENT_REWARD_PAYOUT_SETTLED = 'reward_payout_settled'
    EVENT_RECONCILIATION_REQUIRED = 'reconciliation_required'
    EVENT_TYPE_CHOICES = [
        (EVENT_WAGER_ACCEPTED, 'Wager accepted'),
        (EVENT_WAGER_SPEND_SETTLED, 'Wager spend settled'),
        (EVENT_CHOICE_MADE, 'Choice made'),
        (EVENT_DOUBLE_SPEND_SETTLED, 'Second bet settled'),
        (EVENT_DOUBLE_NOT_PAID, 'Second bet not paid'),
        (EVENT_HAND_RESOLVED, 'Hand resolved'),
        (EVENT_REWARD_PAYOUT_SETTLED, 'Reward payout settled'),
        (EVENT_RECONCILIATION_REQUIRED, 'Reconciliation required'),
    ]

    game_instance = models.ForeignKey(
        DecPokerGameInstance,
        on_delete=models.PROTECT,
        related_name='payout_ledger_entries',
    )
    hand = models.ForeignKey(
        DecPokerHand,
        on_delete=models.PROTECT,
        related_name='payout_ledger_entries',
    )
    payout_policy = models.ForeignKey(
        DecPokerPayoutPolicy,
        on_delete=models.PROTECT,
        related_name='ledger_entries',
    )
    sequence = models.PositiveIntegerField()
    event_type = models.CharField(max_length=40, choices=EVENT_TYPE_CHOICES)
    correlation_id = models.UUIDField()
    idempotency_key = models.CharField(max_length=64)
    player_identifier = models.CharField(max_length=64)
    currency = models.CharField(max_length=30)
    stake_amount = models.DecimalField(max_digits=30, decimal_places=8, default=0)
    payout_amount = models.DecimalField(max_digits=30, decimal_places=8, default=0)
    balance_delta = models.DecimalField(max_digits=30, decimal_places=8, default=0)
    result = models.CharField(max_length=10, blank=True, default='')
    payout_policy_version = models.PositiveIntegerField()
    payout_policy_hash = models.CharField(max_length=64)
    odds_snapshot = models.JSONField(default=dict)
    rng_evidence = models.JSONField(default=dict)
    external_txid = models.CharField(max_length=100, blank=True, default='')
    event_data = models.JSONField(default=dict)
    occurred_at = models.DateTimeField()
    previous_entry_hash = models.CharField(max_length=64, blank=True, default='')
    entry_hash = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('game_instance_id', 'sequence')
        constraints = [
            models.UniqueConstraint(
                fields=('game_instance', 'sequence'),
                name='dec_poker_ledger_sequence_unique',
            ),
            models.UniqueConstraint(
                fields=('hand', 'event_type'),
                name='dec_poker_ledger_hand_event_unique',
            ),
        ]

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError('DEC payout ledger entries are append-only.')
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError('DEC payout ledger entries cannot be deleted.')

    def __str__(self):
        return f"DecPokerPayoutLedgerEntry(hand={self.hand_id}, event={self.event_type}, sequence={self.sequence})"


class PracticeBankroll(models.Model):
    """Pretend chips for the practice table. They are never worth anything."""

    STARTING_CHIPS = 1000

    player = models.OneToOneField(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='practice_bankroll',
    )
    chips = models.PositiveIntegerField(default=STARTING_CHIPS)

    def __str__(self):
        return f'{self.player_id}: {self.chips} practice chips'


class PracticeHand(models.Model):
    """A hand against the dealer for pretend chips. Kept apart from DecPokerHand on purpose."""

    player = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='practice_hands',
    )
    opening_bet = models.PositiveIntegerField()
    # Includes the second bet of a double.
    bet = models.PositiveIntegerField()
    prize = models.PositiveIntegerField(default=0)
    # Hidden cards follow from the seed, so it must not leave the server while is_open.
    server_seed = models.CharField(max_length=128)
    is_open = models.BooleanField(default=True)
    choice = models.CharField(max_length=10, choices=DecPokerHand.CHOICE_CHOICES, blank=True)
    swapped_index = models.PositiveSmallIntegerField(null=True, blank=True)
    result = models.CharField(max_length=10, choices=DecPokerHand.RESULT_CHOICES, blank=True)
    bonus = models.CharField(max_length=20, blank=True)
    dealt_cards = models.JSONField(default=list)
    player_cards = models.JSONField(default=list)
    dealer_cards = models.JSONField(default=list, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
        constraints = [
            models.UniqueConstraint(
                fields=('player',), condition=models.Q(is_open=True), name='practice_one_open_hand',
            ),
        ]

    def __str__(self):
        return f'Practice hand {self.pk} by {self.player_id}'
