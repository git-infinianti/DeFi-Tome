"""Quibloom, the pet game of the casino.

An admin can open several games. Each has its own coin, options, reward fund and pets. The
site keeps the pets and the bags. Coins are Evrmore assets: who holds how many is always read
from the network. Only what was earned and not collected yet is counted here, in satoshis
(hundred-millionths of a coin).
"""
from functools import cached_property

from django.conf import settings
from django.db import models

from . import options


class Garden(models.Model):
    """One Quibloom game, with its coin and the address that rewards are paid from."""

    STATUS_SETTING_UP = 'setting_up'
    STATUS_OPEN = 'open'
    STATUS_PAUSED = 'paused'
    STATUS_FAILED = 'failed'
    STATUS_CHOICES = (
        (STATUS_SETTING_UP, 'Being set up'),
        (STATUS_OPEN, 'Open'),
        (STATUS_PAUSED, 'Paused'),
        (STATUS_FAILED, 'Could not be set up'),
    )

    title = models.CharField(max_length=60, unique=True)
    coin = models.CharField(max_length=32)
    # What players read: 'Spark' for PRACTICE/SPARK.
    coin_name = models.CharField(max_length=32)
    units = models.PositiveSmallIntegerField()
    # Made for this game, rather than a coin that already existed.
    is_new_coin = models.BooleanField(default=False)
    options = models.JSONField()
    # SHA-256 of everything that decides rewards, which every proof repeats.
    rules_hash = models.CharField(max_length=64)
    metadata_cid = models.CharField(max_length=100, blank=True)
    pot = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_SETTING_UP, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    # What made the coin, or put the first rewards in the fund.
    open_action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)

    def __str__(self):
        return self.title

    @cached_property
    def rules(self):
        """The options, with amounts as Decimal."""
        return options.from_json(self.options)

    def price(self, item):
        return self.rules[f'price_{item}']


class Keeper(models.Model):
    """One player in one game: their pet, their bag, and what they earned but have not collected."""

    garden = models.ForeignKey(Garden, on_delete=models.PROTECT, related_name='keepers')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='quibloom_keepers')
    # The pet in the format of Pet.to_dict() in the game. Only Quibloom.care and game read it.
    pet = models.JSONField(default=dict)
    # Which baby hatches from the current egg.
    next_baby = models.CharField(max_length=20, blank=True)
    # Item id -> how many.
    bag = models.JSONField(default=dict)
    net_armed = models.BooleanField(default=False)
    # The last day a free gift was given, as days since 1970 that begin at 07:00 for the player.
    gift_day = models.PositiveIntegerField(default=0)

    # Proven and ready to collect.
    earned_sats = models.PositiveBigIntegerField(default=0)
    # The care since care_from: the pet as it was then, and [time, action, argument] for all that was done.
    # It becomes a ProofEntry when the player collects, or when it gets long.
    care_from = models.JSONField(default=dict)
    care_log = models.JSONField(default=list)
    care_sats = models.PositiveBigIntegerField(default=0)

    # The round being played.
    round_seed = models.CharField(max_length=64, blank=True)
    round_started_at = models.DateTimeField(null=True, blank=True)
    round_size = models.JSONField(default=list)
    round_net = models.BooleanField(default=False)
    # Lights that counted on this UTC day, for the daily limit.
    play_day = models.DateField(null=True, blank=True)
    play_today = models.PositiveIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('garden', 'user'), name='quibloom_one_keeper_per_game')]

    def __str__(self):
        return f'Keeper(garden_id={self.garden_id}, user_id={self.user_id})'


class Payout(models.Model):
    """Earned coins sent to a player's wallet. Whether it went through is in its action."""

    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='payouts')
    amount = models.DecimalField(max_digits=20, decimal_places=8)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    # The proof of game on IPFS, which the payment carries too.
    proof_cid = models.CharField(max_length=100)
    # The same proof, so that it can be checked while IPFS is off.
    proof = models.JSONField(default=dict)
    # The game paid the network fee, rather than the player.
    fee_paid_by_game = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'Payout {self.pk} to keeper {self.keeper_id}'


class ProofEntry(models.Model):
    """One thing that earned coins, with all that is needed to play it again and get the same result."""

    KIND_CARE = 'care'
    KIND_ROUND = 'round'
    KIND_GROWN = 'grown'
    KIND_CHOICES = ((KIND_CARE, 'Care'), (KIND_ROUND, 'Round'), (KIND_GROWN, 'Grown up'))

    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='proof_entries')
    kind = models.CharField(max_length=5, choices=KIND_CHOICES)
    amount_sats = models.PositiveBigIntegerField()
    data = models.JSONField()
    # Empty until it is collected.
    payout = models.ForeignKey(Payout, on_delete=models.SET_NULL, null=True, blank=True, related_name='entries')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)

    def __str__(self):
        return f'{self.kind} entry {self.pk} of keeper {self.keeper_id}'


class Order(models.Model):
    """Items bought with coins from a wallet. Part is burned, the rest goes back to the fund."""

    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='orders')
    # Item id -> how many.
    items = models.JSONField()
    total = models.DecimalField(max_digits=20, decimal_places=8)
    burned = models.DecimalField(max_digits=20, decimal_places=8)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    fee_paid_by_game = models.BooleanField(default=False)
    # When the items were put in the bag. Empty while nobody knows whether the payment went through.
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'Order {self.pk} of keeper {self.keeper_id}'
