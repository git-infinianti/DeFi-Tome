import uuid

from django.conf import settings
from django.db import models


class PokerTable(models.Model):
    """One winner-takes-all Hold'em game between 2 to 6 people."""

    STATUS_WAITING = 'waiting'
    STATUS_CONFIRMING = 'confirming'
    STATUS_PLAYING = 'playing'
    STATUS_FINISHED = 'finished'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = (
        (STATUS_WAITING, 'Waiting for players'),
        (STATUS_CONFIRMING, 'Confirming entry payments'),
        (STATUS_PLAYING, 'Playing'),
        (STATUS_FINISHED, 'Finished'),
        (STATUS_CANCELLED, 'Cancelled'),
    )

    PRIZE_NONE = 'none'
    PRIZE_DUE = 'due'
    PRIZE_SENDING = 'sending'
    PRIZE_PAID = 'paid'
    PRIZE_CHECK = 'check'
    PRIZE_CHOICES = (
        (PRIZE_NONE, 'No prize'),
        (PRIZE_DUE, 'Waiting to be paid'),
        (PRIZE_SENDING, 'Being paid'),
        (PRIZE_PAID, 'Paid'),
        (PRIZE_CHECK, 'Needs a person to check'),
    )

    name = models.CharField(max_length=60)
    host = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='hosted_poker_tables')
    network_mode = models.CharField(max_length=10, default='testnet')
    # The casino that the table stands in. Its players buy in with chips of that casino.
    house = models.ForeignKey('Lucky.House', on_delete=models.PROTECT, null=True, blank=True, related_name='poker_tables')
    # What each player puts in, in hundred-millionths of a chip. Only at a table in a casino.
    buy_in_sats = models.BigIntegerField(default=0)
    # Older tables could be played for EVR. New ones can't, and those that are open still finish and pay.
    entry_evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    seat_count = models.PositiveSmallIntegerField(default=6)
    starting_chips = models.PositiveIntegerField(default=1000)
    turn_seconds = models.PositiveSmallIntegerField(default=30)
    status = models.CharField(max_length=12, choices=STATUS_CHOICES, default=STATUS_WAITING, db_index=True)

    # The hand in progress, including hidden cards. Never send it to a browser as is.
    state = models.JSONField(default=dict, blank=True)
    # Goes up with every change, so browsers know when to redraw.
    version = models.PositiveIntegerField(default=0)
    hand_number = models.PositiveIntegerField(default=0)
    turn_deadline = models.DateTimeField(null=True, blank=True)

    escrow_address = models.ForeignKey(
        'Wallet.WalletAddress', on_delete=models.PROTECT, null=True, blank=True, related_name='poker_tables',
    )
    winner = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='won_poker_tables',
    )
    prize_evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    prize_status = models.CharField(max_length=8, choices=PRIZE_CHOICES, default=PRIZE_NONE)
    prize_txid = models.CharField(max_length=100, blank=True)
    payment_error = models.TextField(blank=True)
    prize_sent_at = models.DateTimeField(null=True, blank=True)
    # When the blockchain was last asked about this table's payments.
    checked_at = models.DateTimeField(null=True, blank=True)

    created_at = models.DateTimeField(auto_now_add=True)
    started_at = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('-created_at',)

    def __str__(self):
        return f'{self.name} ({self.status})'

    @property
    def is_free(self):
        """Nothing is paid, and there is no prize."""
        return self.entry_evr == 0 and self.buy_in_sats == 0

    @property
    def was_shared(self):
        """Everyone stopped playing, so there is no winner and the pot was shared out."""
        return self.status == self.STATUS_CANCELLED and self.started_at is not None


class PokerSeat(models.Model):
    """One person's place at a table, and what happened to their entry payment."""

    ENTRY_FREE = 'free'
    ENTRY_CHIPS = 'chips'
    ENTRY_SENDING = 'sending'
    ENTRY_SENT = 'sent'
    ENTRY_CONFIRMED = 'confirmed'
    ENTRY_FAILED = 'failed'
    ENTRY_REFUND_DUE = 'refund_due'
    ENTRY_REFUNDING = 'refunding'
    ENTRY_REFUNDED = 'refunded'
    ENTRY_CHECK = 'check'
    ENTRY_CHOICES = (
        (ENTRY_FREE, 'Free game'),
        (ENTRY_CHIPS, 'Chips are on the table'),
        (ENTRY_SENDING, 'Paying'),
        (ENTRY_SENT, 'Waiting for the network'),
        (ENTRY_CONFIRMED, 'Paid'),
        (ENTRY_FAILED, 'Not paid'),
        (ENTRY_REFUND_DUE, 'Refund waiting'),
        (ENTRY_REFUNDING, 'Being refunded'),
        (ENTRY_REFUNDED, 'Refunded'),
        (ENTRY_CHECK, 'Needs a person to check'),
    )
    # Entries that count as EVR spent by the player.
    SPENT_STATUSES = (ENTRY_SENDING, ENTRY_SENT, ENTRY_CONFIRMED, ENTRY_CHECK)

    table = models.ForeignKey(PokerTable, on_delete=models.CASCADE, related_name='seats')
    player = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='poker_seats')
    position = models.PositiveSmallIntegerField()
    chips = models.PositiveIntegerField(default=0)
    # 1 for the winner; empty while the person is still in the game.
    place = models.PositiveSmallIntegerField(null=True, blank=True)
    lucky_text = models.CharField(max_length=64, blank=True)
    # What a player got back out of the pot of a casino table, in hundred-millionths of a chip.
    paid_sats = models.BigIntegerField(default=0)
    entry_status = models.CharField(max_length=12, choices=ENTRY_CHOICES, default=ENTRY_FREE)
    entry_txid = models.CharField(max_length=100, blank=True)
    # Where the entry came from, so a refund goes back to the same address.
    entry_address = models.CharField(max_length=128, blank=True)
    # Which output of the entry payment reached the table's address, once confirmed.
    entry_output = models.PositiveIntegerField(null=True, blank=True)
    refund_txid = models.CharField(max_length=100, blank=True)
    refund_sent_at = models.DateTimeField(null=True, blank=True)
    # Set when someone with a paid entry leaves before the start. Free seats are deleted instead.
    left_at = models.DateTimeField(null=True, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('position',)
        constraints = [
            models.UniqueConstraint(
                fields=('table', 'player'), condition=models.Q(left_at__isnull=True), name='poker_seat_one_per_player',
            ),
            models.UniqueConstraint(
                fields=('table', 'position'), condition=models.Q(left_at__isnull=True), name='poker_seat_position_unique',
            ),
        ]

    def __str__(self):
        return f'{self.player_id} at table {self.table_id}'


class PokerHandRecord(models.Model):
    """A finished Hold'em hand, with everything needed to deal it again."""

    record_id = models.UUIDField(default=uuid.uuid4, editable=False, unique=True)
    table = models.ForeignKey(PokerTable, on_delete=models.CASCADE, related_name='hand_records')
    number = models.PositiveIntegerField()
    rule_version = models.CharField(max_length=32)
    server_seed_hash = models.CharField(max_length=64)
    server_seed = models.CharField(max_length=128)
    client_seed = models.TextField(blank=True)
    # Player ids in the order cards were dealt, hole cards, board, actions, pots and chip changes.
    detail = models.JSONField(default=dict)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-number',)
        constraints = [
            models.UniqueConstraint(fields=('table', 'number'), name='poker_hand_number_unique'),
        ]

    def __str__(self):
        return f'Hand {self.number} at table {self.table_id}'
