"""The casino of the arcade. An admin can open several, each with its own coin, options and money.

Who holds which coins on the network is always read from there. Between two payments the site counts: the bank is
what belongs to the casino itself, and each seat has the chips of one player. All of it lies at one address, the pot,
so the pot holds at least the bank and all seats together. Amounts are in satoshis, hundred-millionths of a coin.
"""
from functools import cached_property

from django.conf import settings
from django.db import models

from Practice.models import NetworkQuerySet, network_field

from . import options


class House(models.Model):
    """One casino."""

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
    # Where the first chips of the bank came from.
    FROM_NEW, FROM_WALLET, FROM_GARDEN = 'new', 'existing', 'garden'
    SOURCES = ((FROM_NEW, 'A new coin'), (FROM_WALLET, 'A wallet'), (FROM_GARDEN, 'The reward fund of a Quibloom game'))

    network_mode = network_field()
    title = models.CharField(max_length=60)
    coin = models.CharField(max_length=32)
    # What players read: 'Chip' for PRACTICE/CHIP.
    coin_name = models.CharField(max_length=32)
    units = models.PositiveSmallIntegerField()
    source = models.CharField(max_length=8, choices=SOURCES)
    # The Quibloom game that shares its coin and its quibs with this casino.
    garden = models.ForeignKey('Quibloom.Garden', on_delete=models.PROTECT, null=True, blank=True, related_name='houses')
    options = models.JSONField()
    # SHA-256 of everything that decides results, which every proof repeats.
    rules_hash = models.CharField(max_length=64)
    metadata_cid = models.CharField(max_length=100, blank=True)
    pot = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    # EVR that players paid for chips. Empty where chips are not sold.
    reserve = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    bank_sats = models.BigIntegerField(default=0)
    reserve_sats = models.BigIntegerField(default=0)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_SETTING_UP, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    open_action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(fields=('network_mode', 'title'), name='lucky_one_title_per_network'),
            models.CheckConstraint(condition=models.Q(bank_sats__gte=0), name='lucky_bank_not_below_zero'),
            models.CheckConstraint(condition=models.Q(reserve_sats__gte=0), name='lucky_reserve_not_below_zero'),
        ]

    def __str__(self):
        return self.title

    @cached_property
    def rules(self):
        """The options, with amounts as Decimal."""
        return options.from_json(self.options)

    @property
    def sells_chips(self):
        return self.reserve_id is not None


class Seat(models.Model):
    """One player in one casino, with chips that are good for every game in it."""

    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='seats')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, null=True, blank=True, related_name='lucky_seats')
    # The wallet address of a player who has no account here, but plays from another copy of this site.
    guest = models.CharField(max_length=64, blank=True)
    balance_sats = models.BigIntegerField(default=0)
    # The balance after the last time that chips were paid out. The next proof starts there.
    carried_sats = models.BigIntegerField(default=0)
    # Chips bought for EVR and not sold back, and what was lost on the games on balance: below zero is a win.
    bought_sats = models.BigIntegerField(default=0)
    lost_sats = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('house', 'user'), name='lucky_one_seat_per_player'),
            models.UniqueConstraint(fields=('house', 'guest'), condition=~models.Q(guest=''), name='lucky_one_seat_per_guest'),
            models.CheckConstraint(condition=models.Q(user__isnull=False) | ~models.Q(guest=''), name='lucky_seat_has_a_player'),
            models.CheckConstraint(condition=models.Q(balance_sats__gte=0), name='lucky_balance_not_below_zero'),
        ]

    def __str__(self):
        return f'Seat(house_id={self.house_id}, user_id={self.user_id}, guest={self.guest})'

    @property
    def refundable_sats(self):
        """Chips that can be sold back for what was paid: those that were bought and not lost since."""
        return max(0, self.bought_sats - max(0, self.lost_sats))


class Transfer(models.Model):
    """Coins or EVR that move between a wallet and a casino. Whether it went through is in its action."""

    KIND_BUY, KIND_BRING, KIND_CASH_OUT, KIND_SELL = 'buy', 'bring', 'cash_out', 'sell'
    KIND_DEPOSIT, KIND_WITHDRAW = 'deposit', 'withdraw'
    KIND_CHOICES = (
        (KIND_BUY, 'Chips bought'), (KIND_BRING, 'Chips brought in'), (KIND_CASH_OUT, 'Cashed out'), (KIND_SELL, 'Chips sold back'),
        (KIND_DEPOSIT, 'Added to the bank'), (KIND_WITHDRAW, 'Taken from the bank'),
    )
    # They count once they are in a block. Before that the sender could still take them back.
    INCOMING = (KIND_BUY, KIND_BRING, KIND_DEPOSIT)
    # They leave the balance at once, and carry a proof.
    PROVEN = (KIND_CASH_OUT, KIND_SELL)

    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='transfers')
    # Empty for the bank.
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, null=True, blank=True, related_name='transfers')
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    amount = models.DecimalField(max_digits=20, decimal_places=8)
    # What was paid for the chips. 0 where chips themselves moved.
    evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    settled_at = models.DateTimeField(null=True, blank=True)
    # The proof on IPFS, which the payment carries too, and a copy for when IPFS is off.
    proof_cid = models.CharField(max_length=100, blank=True)
    proof = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'{self.kind} {self.pk}'


class Entry(models.Model):
    """Something other than a round that changed the chips of a seat."""

    KIND_BUY, KIND_BRING, KIND_HOLDEM, KIND_GIFT = 'buy', 'bring', 'holdem', 'gift'
    KIND_CHOICES = (
        (KIND_BUY, 'Chips bought'), (KIND_BRING, 'Chips brought in'), (KIND_HOLDEM, "Hold'em"), (KIND_GIFT, 'Chips for a happy quib'),
    )

    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='entries')
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    amount_sats = models.BigIntegerField()
    # What a reader needs to look it up: {"txid": ...} or {"table": ..., "what": ...}.
    data = models.JSONField(default=dict)
    # The payment whose proof tells of it. A seat that has run empty needs none: then it is only closed.
    transfer = models.ForeignKey(Transfer, on_delete=models.SET_NULL, null=True, blank=True, related_name='entries')
    is_closed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)


class Book(models.Model):
    """A row of rounds with one secret. Its fingerprint is shown first, the secret only when the book is full or paid out."""

    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='books')
    secret = models.CharField(max_length=64)
    commitment = models.CharField(max_length=64)
    # Chosen by the player with the first round, after they could see the commitment.
    word = models.CharField(max_length=64, blank=True)
    rounds_count = models.PositiveIntegerField(default=0)
    revealed_at = models.DateTimeField(null=True, blank=True)
    transfer = models.ForeignKey(Transfer, on_delete=models.SET_NULL, null=True, blank=True, related_name='books')
    is_closed = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(
            fields=('seat',), condition=models.Q(revealed_at__isnull=True), name='lucky_one_open_book',
        )]


class Round(models.Model):
    """One round of a game, as the moves that were made. Playing them again gives the rest."""

    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='rounds')
    book = models.ForeignKey(Book, on_delete=models.PROTECT, related_name='rounds')
    # Its place in the book, from 1 on.
    number = models.PositiveIntegerField()
    game = models.CharField(max_length=20, db_index=True)
    bet_sats = models.BigIntegerField()
    moves = models.JSONField(default=list)
    staked_sats = models.BigIntegerField()
    paid_sats = models.BigIntegerField(default=0)
    # The most that the bank can still lose on it. 0 when it is done.
    at_risk_sats = models.BigIntegerField(default=0)
    is_done = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(fields=('book', 'number'), name='lucky_round_number'),
            models.UniqueConstraint(fields=('seat',), condition=models.Q(is_done=False), name='lucky_one_open_round'),
        ]

    def __str__(self):
        return f'{self.game} {self.pk}'


class Trophy(models.Model):
    """A rare result, which its player can have made into a one-of-a-kind asset with its own picture."""

    STATUS_WON, STATUS_MAKING, STATUS_MADE = 'won', 'making', 'made'
    STATUS_CHOICES = ((STATUS_WON, 'Ready to be made'), (STATUS_MAKING, 'Being made'), (STATUS_MADE, 'Made'))

    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='trophies')
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='trophies')
    round = models.OneToOneField(Round, on_delete=models.PROTECT, related_name='trophy')
    # From 0 to 3.
    level = models.PositiveSmallIntegerField()
    title = models.CharField(max_length=120)
    status = models.CharField(max_length=6, choices=STATUS_CHOICES, default=STATUS_WON, db_index=True)
    asset = models.CharField(max_length=32, unique=True, null=True, blank=True)
    image_cid = models.CharField(max_length=100, blank=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
        verbose_name_plural = 'trophies'

    def __str__(self):
        return self.asset or self.title


class QuibGift(models.Model):
    """Chips or a treat that a quib brought its player, at most once a day for each quib, whoever holds it."""

    KIND_CHIPS, KIND_TREAT = 'chips', 'treat'
    KIND_CHOICES = ((KIND_CHIPS, 'Chips'), (KIND_TREAT, 'A treat'))

    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='quib_gifts')
    quib = models.ForeignKey('Quibloom.Quib', on_delete=models.PROTECT, related_name='casino_gifts')
    kind = models.CharField(max_length=5, choices=KIND_CHOICES)
    # Days since 1970, UTC.
    day = models.PositiveIntegerField()
    amount_sats = models.BigIntegerField(default=0)
    item = models.CharField(max_length=20, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('quib', 'kind', 'day'), name='lucky_one_gift_a_day')]
