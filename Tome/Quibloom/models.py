"""Quibloom, the pet game of the arcade.

An admin can open several games. Each has its own coin, options, reward fund and pets. The
site keeps the pets and the bags. Coins are Evrmore assets: who holds how many is always read
from the network. Only what was earned and not collected yet is counted here, in satoshis
(hundred-millionths of a coin).
"""
from functools import cached_property

from django.conf import settings
from django.db import models

from Chain.models import NetworkQuerySet, network_field

from . import art, options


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

    network_mode = network_field()
    title = models.CharField(max_length=60)
    coin = models.CharField(max_length=32)
    # What players read: 'Spark' for PRACTICE/SPARK.
    coin_name = models.CharField(max_length=32)
    units = models.PositiveSmallIntegerField()
    # Made for this game, rather than a coin that already existed.
    is_new_coin = models.BooleanField(default=False)
    options = models.JSONField()
    # SHA-256 of everything that decides rewards, which every proof repeats.
    rules_hash = models.CharField(max_length=64)
    # Rules the game had before an admin changed them: rules_hash -> options. Proofs of rewards earned under them need them.
    past_rules = models.JSONField(default=dict, blank=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    pot = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    # Where upkeep in EVR goes: the interest fund of the quibs, see interest.py. Empty for a game from before that, whose
    # upkeep goes to the pot.
    upkeep_vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    # How much of its rewards the fund can pay, in hundredths of a percent, and when that was worked out. See fund.py.
    pace = models.PositiveSmallIntegerField(default=10_000)
    fund_seen_at = models.DateTimeField(null=True, blank=True)
    # What the two funds can still promise as interest, in satoshis, from the last look at them.
    interest_evr_left = models.PositiveBigIntegerField(default=0)
    interest_coin_left = models.PositiveBigIntegerField(default=0)
    # A game from before there was interest still pays one last dividend. See dividends.py.
    pays_dividends = models.BooleanField(default=False)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_SETTING_UP, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    # What made the coin, or put the first rewards in the fund.
    open_action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('network_mode', 'title'), name='quibloom_one_title_per_network')]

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

    # Interest that was earned and not collected, in satoshis, with the part of one that is left over, and how much
    # of the good care since care_from is counted in it. See interest.py.
    interest_evr = models.PositiveBigIntegerField(default=0)
    interest_coin = models.PositiveBigIntegerField(default=0)
    interest_evr_rest = models.FloatField(default=0)
    interest_coin_rest = models.FloatField(default=0)
    interest_points = models.FloatField(default=0)

    # The round being played.
    round_seed = models.CharField(max_length=64, blank=True)
    round_started_at = models.DateTimeField(null=True, blank=True)
    round_size = models.JSONField(default=list)
    round_net = models.BooleanField(default=False)
    # Lights that counted on this UTC day, for the daily limit.
    play_day = models.DateField(null=True, blank=True)
    play_today = models.PositiveIntegerField(default=0)

    # What was earned on a UTC day (days since 1970) before power and pace, in satoshis. See rewards.py.
    earned_day = models.PositiveIntegerField(default=0)
    earned_today = models.PositiveBigIntegerField(default=0)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('garden', 'user'), name='quibloom_one_keeper_per_game')]

    def __str__(self):
        return f'Keeper(garden_id={self.garden_id}, user_id={self.user_id})'


class Quib(models.Model):
    """One pet as a one-of-a-kind asset with its own look, paid for by a player.

    The draw is fixed before anybody can see it: commitment is shown first, the player adds a word,
    and secret and word together decide the look. See draw.py.
    """

    STATUS_OFFERED = 'offered'
    STATUS_NEXT = 'next'
    STATUS_MAKING = 'making'
    STATUS_PLAYING = 'playing'
    STATUS_LEFT = 'left'
    STATUS_BURNED = 'burned'
    STATUS_OUT = 'out'
    STATUS_RETIRED = 'retired'
    STATUS_CHOICES = (
        (STATUS_OFFERED, 'Not paid for yet'),
        (STATUS_NEXT, 'Not paid for yet, while another one plays'),
        (STATUS_MAKING, 'Being made'),
        (STATUS_PLAYING, 'In the game'),
        (STATUS_LEFT, 'Left, about to be burned'),
        (STATUS_BURNED, 'Left and burned'),
        (STATUS_OUT, 'In a wallet'),
        (STATUS_RETIRED, 'Retired as a keepsake'),
    )
    # Nobody paid for these, so nothing about them is public.
    UNPAID_STATUSES = (STATUS_OFFERED, STATUS_NEXT)
    # A player has at most one of these in a game.
    CURRENT_STATUSES = (STATUS_OFFERED, STATUS_MAKING, STATUS_PLAYING)

    # The game it plays in, or played in last.
    garden = models.ForeignKey(Garden, on_delete=models.PROTECT, related_name='quibs')
    # The game it was made in. Empty as long as that is the same one.
    origin = models.ForeignKey(Garden, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    # Who looks after it, or did last. While it is out, its owner can be anyone.
    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='quibs')
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=STATUS_OFFERED, db_index=True)

    secret = models.CharField(max_length=64)
    commitment = models.CharField(max_length=64)
    # Fixed with the offer, even before a player supplies a word, so an update to
    # the lists cannot redraw an offered egg. Existing rows were created under v1.
    catalogue_version = models.PositiveSmallIntegerField(default=art.CATALOGUE_VERSION)
    # A v2 offer also fixes the latest six-confirmation block before anyone
    # adds a word. Old offers and minted quibs had no block in their draw.
    draw_block = models.JSONField(default=dict, blank=True)
    # Set once, by the first attempt to pay, so that trying again never gives another draw.
    word = models.CharField(max_length=64, blank=True)
    # Its level where that was won on a daily wheel of a casino (Lucky.QuibClaim). Then only the look is drawn.
    won_level = models.PositiveSmallIntegerField(null=True, blank=True)
    # The rest is empty until the draw.
    rarity = models.PositiveSmallIntegerField(null=True, blank=True)
    traits = models.JSONField(default=dict)
    # Fingerprint of what can be seen of the traits. No two quibs share one.
    looks_key = models.CharField(max_length=64, unique=True, null=True, blank=True)
    asset = models.CharField(max_length=32, unique=True, null=True, blank=True)
    # Where the asset is while it plays, with the EVR its player put there for the fee of the next move or of
    # the burn. What that does not use goes back to them.
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    image_cid = models.CharField(max_length=100, blank=True)
    metadata_cid = models.CharField(max_length=100, blank=True)

    # The pet while it is out: time stands still for it. Also of one that was burned for a new one, as it was then.
    pet = models.JSONField(default=dict)
    left_at = models.DateTimeField(null=True, blank=True)
    # The care in which it left, which is played again before the asset is burned.
    left_entry = models.ForeignKey('ProofEntry', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    # What it left for. Empty while it has not.
    LEFT_NEGLECT, LEFT_UNPAID, LEFT_REROLL, LEFT_RETIRED = 'neglect', 'unpaid', 'reroll', 'retired'
    left_reason = models.CharField(
        max_length=7, blank=True,
        choices=(
            (LEFT_NEGLECT, 'Neglect'), (LEFT_UNPAID, 'Unpaid upkeep'), (LEFT_REROLL, 'Its player burned it for a new one'),
            (LEFT_RETIRED, 'It retired and its holder burned it for a reward'),
        ),
    )
    # Until when its upkeep is paid, in seconds since 1970. Empty for an egg, and where nothing has to be paid.
    paid_until = models.FloatField(null=True, blank=True)
    # What paid_until adds up from: [time, what, seconds, ...]. See upkeep.py.
    upkeep_log = models.JSONField(default=list)
    # What is still paid in other games: game id -> {"log", "since"}. It waits there until the quib comes back.
    upkeep_kept = models.JSONField(default=dict)
    # Seconds of good care so far, wherever it played. The more, the higher its interest.
    cared_for = models.FloatField(default=0)
    # Its record from when it was last taken out, which the transfer to the wallet carries.
    saved_cid = models.CharField(max_length=100, blank=True)
    saved = models.JSONField(default=dict)
    burn_proof_cid = models.CharField(max_length=100, blank=True)
    burn_proof = models.JSONField(default=dict)
    # An egg that two grown quibs had (families.py). Fixed before its draw, whose chances they change.
    parent_a = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    parent_b = models.ForeignKey('self', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    # The record of the family, with its price, which the transfers of both parents carry.
    family = models.JSONField(default=dict)
    family_cid = models.CharField(max_length=100, blank=True)
    # When and how it retired (retirement.py), with the record that its last transfer carries.
    retired_at = models.DateTimeField(null=True, blank=True)
    retired = models.JSONField(default=dict)
    retired_cid = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(
            fields=('keeper',), condition=models.Q(status__in=('offered', 'making', 'playing')),
            name='quibloom_one_current_quib',
        ), models.UniqueConstraint(
            fields=('keeper',), condition=models.Q(status='next'), name='quibloom_one_next_quib',
        )]

    def __str__(self):
        return self.asset or f'Quib {self.pk}'

    @property
    def catalogue_hash(self):
        return art.catalogue_hash(self.catalogue_version)

    @property
    def home(self):
        """The game it was made in, whose chances its draw used."""
        return self.origin or self.garden

    @property
    def parents(self):
        """The two quibs that it hatched from, or () for one that somebody simply paid for."""
        return tuple(parent for parent in (self.parent_a, self.parent_b) if parent) if self.parent_a_id else ()

    def children(self):
        """Its eggs that were paid for, oldest first. An egg whose payment failed for good is none of them."""
        return Quib.objects.filter(models.Q(parent_a=self) | models.Q(parent_b=self)).exclude(
            status__in=self.UNPAID_STATUSES,
        ).order_by('id')


class Upkeep(models.Model):
    """A payment to keep a quib, from a wallet or from coins that were earned and not collected yet."""

    quib = models.ForeignKey(Quib, on_delete=models.PROTECT, related_name='upkeep_payments')
    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='upkeep_payments')
    # A key of upkeep.PERIODS, and how many of them.
    period = models.CharField(max_length=5)
    count = models.PositiveSmallIntegerField(default=1)
    amount = models.DecimalField(max_digits=20, decimal_places=8)
    # What was paid in the game's coin on top of that.
    coin_amount = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    # Of coin_amount, what went to the burn address (upkeep_burn_percent).
    coin_burned = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    # The payment from a wallet, or else the entry that takes it from what was earned.
    action = models.OneToOneField(
        'Practice.ChainAction', on_delete=models.PROTECT, null=True, blank=True, related_name='+',
    )
    entry = models.OneToOneField('ProofEntry', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    # When its time was added to the quib.
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)


class QuibMove(models.Model):
    """A transaction that makes, moves or burns the asset of a quib."""

    KIND_MAKE = 'make'
    KIND_BURN = 'burn'
    KIND_TAKE_OUT = 'take_out'
    KIND_BRING_IN = 'bring_in'
    # Its holder kept it as a keepsake. A parent moves with this kind too, when it has an egg.
    KIND_RETIRE = 'retire'
    KIND_PARENT = 'parent'
    KIND_CHOICES = (
        (KIND_MAKE, 'Made'), (KIND_BURN, 'Burned'), (KIND_TAKE_OUT, 'Taken out'), (KIND_BRING_IN, 'Brought in'),
        (KIND_RETIRE, 'Retired as a keepsake'), (KIND_PARENT, 'Had an egg'),
    )

    quib = models.ForeignKey(Quib, on_delete=models.PROTECT, related_name='moves')
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    # Who takes care of it after bring_in, and who asked for the move otherwise.
    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='+')
    # Two moves share one when a quib is swapped for another.
    action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    # For a quib that came from another game: that game and its upkeep there, should the move not happen after all.
    before = models.JSONField(default=dict)
    # When its result was put into effect in the game.
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)


class Heartbeat(models.Model):
    """The last moment that players of a network are known to have had the site. One row for each network."""

    network_mode = models.CharField(max_length=10, unique=True)
    beat_at = models.DateTimeField()


class Outage(models.Model):
    """A time in which the site was not running, or was on the other network.

    Time stands still for every pet of this network, so nobody loses a quib to it.
    """

    network_mode = network_field()
    start = models.DateTimeField()
    end = models.DateTimeField()


class Payout(models.Model):
    """Earned coins sent to a player's wallet. Whether it went through is in its action."""

    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='payouts')
    amount = models.DecimalField(max_digits=20, decimal_places=8)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    # The proof of game on IPFS, which the payment carries too.
    proof_cid = models.CharField(max_length=100)
    # The same proof, so that it can be checked while IPFS is off.
    proof = models.JSONField(default=dict)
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
    # The only kind whose amount is spent rather than earned.
    KIND_UPKEEP = 'upkeep'
    KIND_CHOICES = (
        (KIND_CARE, 'Care'), (KIND_ROUND, 'Round'), (KIND_GROWN, 'Grown up'), (KIND_UPKEEP, 'Upkeep paid'),
    )

    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='proof_entries')
    kind = models.CharField(max_length=6, choices=KIND_CHOICES)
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
    # When the items were put in the bag. Empty while nobody knows whether the payment went through.
    delivered_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'Order {self.pk} of keeper {self.keeper_id}'


class InterestPayout(models.Model):
    """Interest that a player collected."""

    keeper = models.ForeignKey(Keeper, on_delete=models.PROTECT, related_name='interest_payouts')
    evr = models.DecimalField(max_digits=20, decimal_places=8)
    coin = models.DecimalField(max_digits=20, decimal_places=8)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)


class Dividend(models.Model):
    """EVR from upkeep, divided at one moment among the holders of the game's coin. Games no longer pay these."""

    garden = models.ForeignKey(Garden, on_delete=models.PROTECT, related_name='dividends')
    total = models.DecimalField(max_digits=20, decimal_places=8)
    # How many coins all these holders had together.
    counted = models.DecimalField(max_digits=20, decimal_places=8)
    holders = models.PositiveIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)


class DividendShare(models.Model):
    dividend = models.ForeignKey(Dividend, on_delete=models.PROTECT, related_name='shares')
    address = models.CharField(max_length=64, db_index=True)
    held = models.DecimalField(max_digits=20, decimal_places=8)
    amount_sats = models.BigIntegerField()
    # What sent it. Empty while the holder is still owed it.
    action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
