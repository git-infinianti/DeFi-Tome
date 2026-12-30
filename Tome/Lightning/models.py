"""Selling and buying Evrmore assets for bitcoin over the Lightning Network (EvrLight).

A sale has two sides, and this site can be either one or both. LightningSale is the seller's
side, LightningPurchase the buyer's. Each is a small state machine: seller.py and buyer.py
look at the Evrmore node and the Lightning node, and move a record one step at a time.
Everything needed to finish or take back a trade is saved before anything is sent.

Every record belongs to one network. On testnet the bitcoin is test bitcoin, and on mainnet it is real.
"""
import secrets
from decimal import Decimal

from django.conf import settings
from django.db import models

from Practice.models import NetworkQuerySet, network_field
from Wallet.encryption import EncryptedTextField

ASSET_FIELD = {'max_length': 32}
AMOUNT_FIELD = {'max_digits': 20, 'decimal_places': 8}


def new_token():
    return secrets.token_urlsafe(9)


class LightningNode(models.Model):
    """A person's own LND node, where the bitcoin from their sales arrives."""

    network_mode = network_field()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='lightning_nodes')
    url = models.CharField(max_length=255)
    # Allows invoices only. It cannot spend from the node.
    macaroon = EncryptedTextField()
    certificate = models.TextField(blank=True)
    name = models.CharField(max_length=64, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=('user', 'network_mode'), name='one_lightning_node_per_network')]

    def __str__(self):
        return f'Lightning node of {self.user}'


class BitcoinAddress(models.Model):
    """A person's bitcoin address on one network. Its key comes from their wallet's words and is never stored."""

    network_mode = network_field()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='bitcoin_addresses')
    address = models.CharField(max_length=90)
    # What was on it when the node was last asked.
    sats = models.PositiveBigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        constraints = [models.UniqueConstraint(fields=('user', 'network_mode'), name='one_bitcoin_address_per_network')]

    def __str__(self):
        return self.address


class LightningListing(models.Model):
    """An asset for sale at a fixed price in satoshis."""

    STATUS_ACTIVE = 'active'
    STATUS_ENDED = 'ended'
    STATUS_CHOICES = ((STATUS_ACTIVE, 'For sale'), (STATUS_ENDED, 'Ended'))

    network_mode = network_field()
    token = models.CharField(max_length=20, unique=True, default=new_token, editable=False)
    seller = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='lightning_listings')
    asset_name = models.CharField(**ASSET_FIELD, db_index=True)
    price_sats = models.PositiveIntegerField(help_text='Satoshis for each one')
    min_quantity = models.PositiveBigIntegerField(default=1)
    max_quantity = models.PositiveBigIntegerField(default=1)
    # EVR that travels with the asset, so the buyer can pay to collect it and to use it later.
    evr_bundle = models.DecimalField(**AMOUNT_FIELD, default=Decimal('1'))
    # What the site keeps of each sale for running its node, as shown to the seller when they agreed.
    upkeep_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    note = models.CharField(max_length=280, blank=True)
    # Where the items wait. Empty for listings from before the site held them: those items are in the wallet.
    hold = models.OneToOneField(
        'DeFi.OfferHold', on_delete=models.PROTECT, null=True, blank=True, editable=False, related_name='listing',
    )
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_ACTIVE, db_index=True)
    ended_reason = models.CharField(max_length=255, blank=True)
    # Also show it in other EvrLight apps, through the relays in EVRLIGHT_RELAYS.
    is_shared = models.BooleanField(default=False)
    # The offer buyers can take now. Each sale uses one up, and a new one follows.
    offer_id = models.CharField(max_length=64, unique=True)
    refund_key = EncryptedTextField()
    # Signs the shared offer. It is used for nothing else and controls no money.
    nostr_key = EncryptedTextField()
    published_at = models.DateTimeField(null=True, blank=True)
    withdrawn_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'{self.asset_name} for {self.price_sats} sats'

    @property
    def is_active(self):
        return self.status == self.STATUS_ACTIVE


class SwapRecord(models.Model):
    """What both sides of a trade remember."""

    network_mode = network_field()
    quantity = models.PositiveBigIntegerField()
    sats = models.PositiveBigIntegerField()
    evr_bundle = models.DecimalField(**AMOUNT_FIELD)
    asset_name = models.CharField(**ASSET_FIELD, db_index=True)
    offer_id = models.CharField(max_length=64, db_index=True)
    # The lock is on the Evrmore address made from these four.
    payment_hash = models.CharField(max_length=64, unique=True)
    buyer_pubkey = models.CharField(max_length=66)
    refund_pubkey = models.CharField(max_length=66)
    timelock = models.PositiveIntegerField()
    lock_address = models.CharField(max_length=64, db_index=True)
    invoice = models.TextField(blank=True)
    invoice_expires_at = models.DateTimeField(null=True, blank=True)
    funding_txid = models.CharField(max_length=64, blank=True)
    preimage = EncryptedTextField(blank=True)
    # The transaction that collects the asset or takes it back, saved before it is sent.
    spend_tx = models.TextField(blank=True, editable=False)
    spend_txid = models.CharField(max_length=64, blank=True)
    error = models.CharField(max_length=255, blank=True)
    # One worker at a time: a step only runs while it holds this.
    busy_until = models.DateTimeField(null=True, blank=True, editable=False)
    lease = models.CharField(max_length=16, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        abstract = True
        ordering = ('-id',)

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES


class LightningSale(SwapRecord):
    """The seller's side of one trade."""

    WAITING = 'waiting'          # invoice made, not paid yet
    SENDING = 'sending'          # payment is held; the asset is being locked for the buyer
    LOCKED = 'locked'            # asset locked; the buyer can collect it
    SETTLING = 'settling'        # buyer collected; the payment is being accepted
    REFUNDING = 'refunding'      # buyer never collected; the asset is on its way back
    CANCELLING = 'cancelling'    # nothing will be locked any more; the payment is being sent back
    COMPLETED = 'completed'
    CANCELLED = 'cancelled'      # nothing was locked, and any payment went back
    REFUNDED = 'refunded'        # the asset came back, and the payment went back
    ATTENTION = 'attention'      # the asset is gone but the payment could not be accepted
    STATUS_CHOICES = (
        (WAITING, 'Waiting for payment'),
        (SENDING, 'Paid, sending the asset'),
        (LOCKED, 'Waiting for the buyer to collect'),
        (SETTLING, 'Collected, accepting the payment'),
        (REFUNDING, 'Taking the asset back'),
        (CANCELLING, 'Sending the payment back'),
        (COMPLETED, 'Sold'),
        (CANCELLED, 'Cancelled'),
        (REFUNDED, 'Not collected, asset returned'),
        (ATTENTION, 'Needs attention'),
    )
    OPEN_STATUSES = (WAITING, SENDING, LOCKED, SETTLING, REFUNDING, CANCELLING)

    listing = models.ForeignKey(LightningListing, on_delete=models.PROTECT, related_name='sales')
    refund_key = EncryptedTextField()
    # Set when the buyer came through a relay instead of this site.
    buyer_nostr_pubkey = models.CharField(max_length=64, blank=True)
    funding_tx = models.TextField(blank=True, editable=False)
    # The node that holds the payment. The seller may connect another one before the sale is over.
    node_url = models.CharField(max_length=300, blank=True, editable=False)
    node_macaroon = EncryptedTextField(blank=True, editable=False)
    node_certificate = models.TextField(blank=True, editable=False)
    node_is_private = models.BooleanField(default=False, editable=False)
    # The payment arrives at the site's own node, which owes it to the seller. See earnings.py.
    is_held_by_site = models.BooleanField(default=False, editable=False)
    # The part of the payment that stays with the site.
    upkeep_sats = models.PositiveBigIntegerField(default=0)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=WAITING, db_index=True)

    @property
    def for_seller(self):
        return self.sats - self.upkeep_sats

    def __str__(self):
        return f'Sale of {self.quantity} {self.asset_name} ({self.status})'


class Payout(models.Model):
    """Bitcoin from sales on its way from the site's node to the seller's own address.

    What a person still has here is never stored. It is the sum of their sales minus these.
    """

    SENDING = 'sending'
    SENT = 'sent'
    STATUS_CHOICES = ((SENDING, 'On the way'), (SENT, 'Sent'))
    OPEN_STATUSES = (SENDING,)

    network_mode = network_field()
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='bitcoin_payouts')
    # Counts up for each person on each network, so that two requests at once cannot both be saved.
    number = models.PositiveIntegerField()
    # Taken from the balance. The network fee comes out of it.
    sats = models.PositiveBigIntegerField()
    fee_sats = models.PositiveBigIntegerField()
    address = models.CharField(max_length=90)
    # The node's coins that pay for it, as txid:index. The same coins can't be spent twice.
    coins = models.JSONField(default=list, editable=False)
    # The signed transaction, saved before it is sent. Every attempt sends the same one.
    raw_tx = models.TextField(blank=True, editable=False)
    signed_at = models.DateTimeField(null=True, blank=True, editable=False)
    txid = models.CharField(max_length=64, blank=True)
    error = models.CharField(max_length=255, blank=True)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=SENDING, db_index=True)
    busy_until = models.DateTimeField(null=True, blank=True, editable=False)
    lease = models.CharField(max_length=16, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('-id',)
        constraints = [models.UniqueConstraint(fields=('user', 'network_mode', 'number'), name='one_payout_per_number')]

    def __str__(self):
        return f'Payout of {self.sats} sats to {self.user} ({self.status})'

    @property
    def is_open(self):
        return self.status in self.OPEN_STATUSES

    @property
    def arrives(self):
        return self.sats - self.fee_sats


class LightningPurchase(SwapRecord):
    """The buyer's side of one trade."""

    ASKING = 'asking'            # waiting for the seller to send an invoice
    WAITING = 'waiting'          # invoice shown, waiting for the asset to be locked
    LOCKED = 'locked'            # asset locked, waiting for a block before collecting
    COLLECTING = 'collecting'    # collection sent, not in a block yet
    COMPLETED = 'completed'
    EXPIRED = 'expired'          # nothing was collected; a payment returns by itself
    FAILED = 'failed'            # the seller refused, or never answered
    STATUS_CHOICES = (
        (ASKING, 'Asking the seller'),
        (WAITING, 'Waiting for your payment'),
        (LOCKED, 'Paid, waiting for the network'),
        (COLLECTING, 'Being delivered'),
        (COMPLETED, 'Delivered'),
        (EXPIRED, 'Not completed'),
        (FAILED, 'Not started'),
    )
    OPEN_STATUSES = (ASKING, WAITING, LOCKED, COLLECTING)

    token = models.CharField(max_length=20, unique=True, default=new_token, editable=False)
    buyer = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='lightning_purchases')
    # The seller's side, when the seller uses this site too. Otherwise the relay offer's author.
    sale = models.OneToOneField(
        LightningSale, on_delete=models.PROTECT, null=True, blank=True, related_name='purchase',
    )
    seller_nostr_pubkey = models.CharField(max_length=64, blank=True)
    nostr_key = EncryptedTextField(blank=True)
    lock_key = EncryptedTextField()
    destination = models.CharField(max_length=64)
    asked_at = models.DateTimeField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=ASKING, db_index=True)

    def __str__(self):
        return f'Purchase of {self.quantity} {self.asset_name} ({self.status})'


class SharedOffer(models.Model):
    """The newest offer each seller elsewhere has put on a relay. Checked before it is saved."""

    network_mode = network_field()
    author = models.CharField(max_length=64, unique=True)
    offer_id = models.CharField(max_length=64, unique=True)
    asset_name = models.CharField(**ASSET_FIELD, db_index=True)
    content = models.JSONField()
    is_open = models.BooleanField(default=True)
    event_at = models.DateTimeField(db_index=True)
    # The newest thing the seller's app said about this offer, such as offer_taken.
    status = models.CharField(max_length=40, blank=True)
    status_at = models.DateTimeField(null=True, blank=True)
    expires_at = models.DateTimeField(null=True, blank=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('asset_name', '-event_at')

    def __str__(self):
        return f'{self.asset_name} from {self.author[:12]}'


class WorkerState(models.Model):
    """Keeps two copies of the site from doing the Lightning work twice."""

    name = models.CharField(max_length=20, unique=True)
    holder = models.CharField(max_length=40, blank=True)
    held_until = models.DateTimeField(null=True, blank=True)
