"""The casino of the arcade. An admin can open several, each with its own coin, options and money.

Who holds which coins on the network is always read from there. Between two payments the site counts: the bank is
what belongs to the casino itself, each seat has the chips of one player, each slot machine has a pool of the coin
that it pays, and purses hold what players won in other coins. All of it lies at one address, the pot, so the pot
holds of each coin as much as all of these together. Amounts are in satoshis, hundred-millionths of a coin.
"""
from decimal import Decimal
from functools import cached_property

from django.conf import settings
from django.db import models

from Chain.models import NetworkQuerySet, network_field

from . import bought, options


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
    # Holds the jackpot: most of the EVR that players paid for chips. Empty where chips are not sold.
    till = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    bank_sats = models.BigIntegerField(default=0)
    # The jackpot as it stands. What somebody won of it is in their purse.
    till_sats = models.BigIntegerField(default=0)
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
            models.CheckConstraint(condition=models.Q(till_sats__gte=0), name='lucky_till_not_below_zero'),
        ]

    def __str__(self):
        return self.title

    @cached_property
    def rules(self):
        """The options, with amounts as Decimal."""
        return options.from_json(self.options)

    @property
    def sells_chips(self):
        return self.rules['chip_price'] > 0


class Machine(models.Model):
    """One slot machine, looked after by the admins. It has a pool of its own, in the one coin that it pays, and never takes from another."""

    STATUS_SETTING_UP, STATUS_OPEN, STATUS_PAUSED, STATUS_CLOSED, STATUS_FAILED = 'setting_up', 'open', 'paused', 'closed', 'failed'
    STATUS_CHOICES = (
        (STATUS_SETTING_UP, 'Being set up'), (STATUS_OPEN, 'Open'), (STATUS_PAUSED, 'Paused'), (STATUS_CLOSED, 'Closed'),
        (STATUS_FAILED, 'Could not be set up'),
    )

    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='machines')
    title = models.CharField(max_length=40)
    # The slug of the slot game that it plays.
    game = models.CharField(max_length=20)
    # What it pays: the chips of the casino, or any other coin that was made on Evrmore.
    coin = models.CharField(max_length=32)
    coin_name = models.CharField(max_length=32)
    units = models.PositiveSmallIntegerField()
    pool_sats = models.BigIntegerField(default=0)
    # What the pool held when the machine was opened. Refilling (refill.py) aims for it, so that no admin has to.
    target_sats = models.BigIntegerField(default=0)
    # Bets on a machine that pays another coin, in chips, until they are traded for that coin.
    trade_sats = models.BigIntegerField(default=0)
    # Taken out of the pool and for sale at the counter (counter.py). It pays no prizes.
    sale_sats = models.BigIntegerField(default=0)
    # Whether the rate follows what the bets bring in when they are traded.
    follows_price = models.BooleanField(default=False)
    # {'day', 'sats': taken from the bank that day, 'prices': [the coins for one chip, once a day, newest last],
    # 'problem': {'text', 'at'} of the last time that the regular job couldn't look after it}.
    refilled = models.JSONField(default=dict)
    # {'min_bet', 'max_bet', 'rate'} as text. rate: how much of its coin it pays where a win is one chip. Always 1 with chips.
    terms = models.JSONField()
    # Earlier terms, oldest first: {'terms', 'until'}.
    past_terms = models.JSONField(default=list)
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_SETTING_UP, db_index=True)
    # Closed by itself, because the pool couldn't pay the biggest win any more. It opens again once it is refilled.
    ran_empty = models.BooleanField(default=False)
    # Whose wallet filled the pool, gets back what is left, and pays the network fees of trades. Empty with chips: they come from the bank.
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    open_action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.CheckConstraint(condition=models.Q(pool_sats__gte=0, trade_sats__gte=0, sale_sats__gte=0), name='lucky_pool_not_below_zero')]

    def __str__(self):
        return self.title

    @property
    def pays_chips(self):
        return self.coin == self.house.coin

    def term(self, name):
        return Decimal(self.terms[name])


class Seat(models.Model):
    """One player in one casino, with chips that are good for every game in it."""

    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='seats')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='lucky_seats')
    balance_sats = models.BigIntegerField(default=0)
    # The balance after the last time that chips were paid out. The next proof starts there.
    carried_sats = models.BigIntegerField(default=0)
    # Of the balance, the chips that were bought with EVR. Only they can win the jackpot (bought.py).
    bought_sats = models.BigIntegerField(default=0)
    # As carried_sats, for the bought chips.
    carried_bought_sats = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('house', 'user'), name='lucky_one_seat_per_player'),
            models.CheckConstraint(condition=models.Q(balance_sats__gte=0), name='lucky_balance_not_below_zero'),
            models.CheckConstraint(
                condition=models.Q(bought_sats__gte=0, bought_sats__lte=models.F('balance_sats')), name='lucky_bought_within_balance',
            ),
        ]

    def __str__(self):
        return f'Seat(house_id={self.house_id}, user_id={self.user_id})'

    def save(self, *args, **kwargs):
        """Chips that leave take the ones that were not bought first, whatever takes them."""
        fields = kwargs.get('update_fields')
        if fields is None or 'balance_sats' in fields or 'bought_sats' in fields:
            self.bought_sats = bought.capped(self.bought_sats, self.balance_sats)
            if fields is not None:
                kwargs['update_fields'] = {*fields, 'bought_sats'}
        super().save(*args, **kwargs)


class Purse(models.Model):
    """What a player won in a coin other than the chips, until they move it to their wallet. A jackpot is one in EVR."""

    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='purses')
    coin = models.CharField(max_length=32)
    coin_name = models.CharField(max_length=32)
    units = models.PositiveSmallIntegerField()
    balance_sats = models.BigIntegerField(default=0)
    # As for a seat.
    carried_sats = models.BigIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('coin',)
        constraints = [
            models.UniqueConstraint(fields=('seat', 'coin'), name='lucky_one_purse_per_coin'),
            models.CheckConstraint(condition=models.Q(balance_sats__gte=0), name='lucky_purse_not_below_zero'),
        ]


class Transfer(models.Model):
    """Coins or EVR that move between a wallet and a casino. Whether it went through is in its action."""

    KIND_BUY, KIND_BRING, KIND_CASH_OUT = 'buy', 'bring', 'cash_out'
    KIND_DEPOSIT, KIND_WITHDRAW, KIND_FILL, KIND_EMPTY = 'deposit', 'withdraw', 'fill', 'empty'
    KIND_TRADE, KIND_FEES, KIND_RENT = 'trade', 'fees', 'rent'
    KIND_CHOICES = (
        (KIND_BUY, 'Chips bought'), (KIND_BRING, 'Chips brought in'), (KIND_CASH_OUT, 'Moved to the wallet'),
        (KIND_DEPOSIT, 'Added to the bank'), (KIND_WITHDRAW, 'Taken from the bank'),
        (KIND_FILL, 'Added to a slot machine'), (KIND_EMPTY, 'Left in a closed slot machine'),
        (KIND_TRADE, 'Bets traded for the coin of a slot machine'), (KIND_FEES, 'EVR set aside for network fees'),
        (KIND_RENT, 'Rent paid to the town of the night district'),
    )
    # They count once they are in a block. Before that the sender could still take them back.
    INCOMING = (KIND_BUY, KIND_BRING, KIND_DEPOSIT, KIND_FILL, KIND_TRADE, KIND_FEES)

    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='transfers')
    # Empty for the bank.
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, null=True, blank=True, related_name='transfers')
    # Only for what goes in and out of a slot machine.
    machine = models.ForeignKey(Machine, on_delete=models.PROTECT, null=True, blank=True, related_name='transfers')
    # Only for prizes that go on and off the daily wheel.
    daily_pool = models.ForeignKey('DailyPool', on_delete=models.PROTECT, null=True, blank=True, related_name='transfers')
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    coin = models.CharField(max_length=32)
    amount = models.DecimalField(max_digits=20, decimal_places=8)
    # Only for a trade: how much of the other coin it brought.
    got = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    # What was paid for the chips. 0 where chips themselves moved.
    evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    # The part of that which went to the admins of the site. The rest went into the jackpot.
    to_admins_sats = models.BigIntegerField(default=0)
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
    KIND_WHEEL, KIND_COUNTER, KIND_FEES = 'wheel', 'counter', 'fees'
    KIND_CHOICES = (
        (KIND_BUY, 'Chips bought'), (KIND_BRING, 'Chips brought in'), (KIND_HOLDEM, "Hold'em"), (KIND_GIFT, 'Chips for a happy quib'),
        (KIND_WHEEL, 'Daily wheel'), (KIND_COUNTER, 'Traded at the counter'), (KIND_FEES, 'EVR set aside for network fees'),
    )

    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='entries')
    kind = models.CharField(max_length=8, choices=KIND_CHOICES)
    # Empty for chips.
    coin = models.CharField(max_length=32, blank=True)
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
    # Only for slots, which are played at a machine. Its rate then is kept, because an admin can change it.
    machine = models.ForeignKey(Machine, on_delete=models.PROTECT, null=True, blank=True, related_name='rounds')
    rate = models.CharField(max_length=24, default='1')
    bet_sats = models.BigIntegerField()
    moves = models.JSONField(default=list)
    staked_sats = models.BigIntegerField()
    # In the coin of the machine, in chips everywhere else.
    paid_sats = models.BigIntegerField(default=0)
    # How much of the bet was chips bought with EVR. Each of them was one chance at the jackpot (bought.py). Only for slots.
    bought_sats = models.BigIntegerField(default=0)
    # What the round won of the jackpot, in EVR. 0 when it hit while the jackpot was still too small to be won, empty when it didn't hit.
    jackpot_sats = models.BigIntegerField(null=True, blank=True)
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

    @property
    def paid_coin(self):
        """The coin that a win is paid in."""
        return self.machine.coin if self.machine else self.seat.house.coin

    @property
    def paid_coin_name(self):
        return self.machine.coin_name if self.machine else self.seat.house.coin_name

    @property
    def pays_chips(self):
        return self.machine is None or self.machine.pays_chips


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


class DailyWheel(models.Model):
    """The wheel that every player can spin once a day, at no cost. Whether it can pay what is on it is worked out when somebody looks (daily.py)."""

    house = models.OneToOneField(House, on_delete=models.PROTECT, related_name='daily_wheel')
    # What the admins want. It also closes by itself while it can't pay every prize on it.
    is_open = models.BooleanField(default=False)
    # [{'id', 'coin', 'coin_name', 'sats', 'weight', 'sprite', 'is_single', 'waits', 'level'}]. coin is '' where nothing is won, or a quib.
    # level: of that quib, from 0 to 4, and otherwise None.
    # is_single: one of a kind, so it leaves the wheel with whoever wins it. waits: its coins are not here yet, so nobody sees it.
    places = models.JSONField(default=list)
    # The most chips that it gives away in a day, and the most spins of all players together.
    chips_a_day_sats = models.BigIntegerField(default=0)
    spins_a_day = models.PositiveIntegerField(default=200)
    quibs_a_day = models.PositiveIntegerField(default=1)
    # The Quibloom game whose quibs can be won while the one of the casino isn't open, or where it has none.
    garden = models.ForeignKey('Quibloom.Garden', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f'DailyWheel(house_id={self.house_id})'


class DailyPool(models.Model):
    """What a daily wheel has to give away of one coin other than the chips."""

    wheel = models.ForeignKey(DailyWheel, on_delete=models.PROTECT, related_name='pools')
    coin = models.CharField(max_length=32)
    coin_name = models.CharField(max_length=32)
    units = models.PositiveSmallIntegerField()
    is_single = models.BooleanField(default=False)
    pool_sats = models.BigIntegerField(default=0)
    # Whose wallet filled it and gets back what is left.
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ('coin',)
        constraints = [
            models.UniqueConstraint(fields=('wheel', 'coin'), name='lucky_one_daily_pool_per_coin'),
            models.CheckConstraint(condition=models.Q(pool_sats__gte=0), name='lucky_daily_pool_not_below_zero'),
        ]

    def __str__(self):
        return f'DailyPool({self.coin})'


class DailySpin(models.Model):
    """One spin of a daily wheel, with the places as they were, so that it can be checked once the book is shown."""

    wheel = models.ForeignKey(DailyWheel, on_delete=models.PROTECT, related_name='spins')
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='daily_spins')
    book = models.ForeignKey(Book, on_delete=models.PROTECT, related_name='daily_spins')
    # Days since 1970, UTC.
    day = models.PositiveIntegerField()
    places = models.JSONField()
    # The index of the one where it stopped.
    place = models.PositiveSmallIntegerField()
    # What was won. Empty and 0 for nothing.
    coin = models.CharField(max_length=32, blank=True)
    coin_name = models.CharField(max_length=32, blank=True)
    amount_sats = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
        constraints = [models.UniqueConstraint(fields=('seat', 'day'), name='lucky_one_daily_spin')]
        indexes = [models.Index(fields=('wheel', 'day'), name='lucky_daily_spins_of_a_day')]


class WheelDeposit(models.Model):
    """Someone whose wallet once received enough EVR from outside for the daily wheel. Kept, so that the node is only asked until then (deposits.py)."""

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='+')
    # Test EVR never counts for real.
    network_mode = network_field()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('user', 'network_mode'), name='lucky_one_deposit_per_network')]

    def __str__(self):
        return f'WheelDeposit(user_id={self.user_id}, {self.network_mode})'


class QuibClaim(models.Model):
    """A quib of a level that somebody won on a daily wheel, and pays for themselves when they collect it.

    It has no status of its own. Its quib says it: without one, or while that is only on offer, the claim is open, until it runs out.
    So a payment that fails gives the claim back by itself, and one quib can never be collected twice.
    """

    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='quib_claims')
    house = models.ForeignKey(House, on_delete=models.PROTECT, related_name='quib_claims')
    garden = models.ForeignKey('Quibloom.Garden', on_delete=models.PROTECT, related_name='claims')
    level = models.PositiveSmallIntegerField()
    spin = models.OneToOneField(DailySpin, on_delete=models.PROTECT, related_name='claim')
    # Empty again when that quib makes room for another before it was paid for.
    quib = models.OneToOneField('Quibloom.Quib', on_delete=models.SET_NULL, null=True, blank=True, related_name='claim')
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.CheckConstraint(condition=models.Q(level__lte=4), name='lucky_claim_has_a_level')]

    def __str__(self):
        return f'QuibClaim {self.pk}'


class District(models.Model):
    """A casino that is the night district of a town of Quib Frontier. Both use one coin. See district.py."""

    house = models.OneToOneField(House, on_delete=models.PROTECT, related_name='district')
    land = models.OneToOneField('Frontier.Land', on_delete=models.PROTECT, related_name='district')
    # Taken away again: players move coins through their wallets, and the town gets no more rent. The casino itself goes on.
    is_open = models.BooleanField(default=True)
    # The part of all chips bet here that the bank pays the town each day, in percent.
    rent_percent = models.DecimalField(max_digits=4, decimal_places=2, default=Decimal('0.5'))
    # Rounds up to this id have paid their rent.
    rent_round = models.BigIntegerField(default=0)
    # Rent that was due but that the bank could not spare yet. It stays owed, like arrears, and is paid first the next time.
    rent_owed_sats = models.BigIntegerField(default=0)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.CheckConstraint(
            condition=models.Q(rent_percent__gte=0, rent_percent__lte=5), name='lucky_district_rent_in_range',
        )]

    def __str__(self):
        return f'District(house_id={self.house_id}, land_id={self.land_id})'


# ---------- Players of other copies of this site ----------

class Guest(models.Model):
    """Someone who plays here with the wallet that they have on another copy. Their account here has no password and no wallet."""

    user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='casino_guest')
    network_mode = models.CharField(max_length=10)
    # They showed that this address is theirs. Whatever they take out goes there.
    address = models.CharField(max_length=64)
    home = models.CharField(max_length=200)
    # When their last pass was written, in milliseconds. Each pass lets them in once.
    last_pass = models.BigIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('network_mode', 'address'), name='lucky_one_guest_per_address')]

    def __str__(self):
        return f'Guest({self.address})'


class Bill(models.Model):
    """What a guest is asked to pay from their own site. It counts once the network has a payment that carries its token."""

    token = models.CharField(max_length=32, unique=True)
    seat = models.ForeignKey(Seat, on_delete=models.PROTECT, related_name='bills')
    kind = models.CharField(max_length=8, choices=Transfer.KIND_CHOICES)
    amount = models.DecimalField(max_digits=20, decimal_places=8)
    evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    to_admins_sats = models.BigIntegerField(default=0)
    # EVR for the network fees of what the guest takes out later. It stays theirs.
    fees_sats = models.BigIntegerField(default=0)
    # [[address, coin, amount as text], ...]
    outputs = models.JSONField()
    transfer = models.OneToOneField(Transfer, on_delete=models.PROTECT, null=True, blank=True, related_name='bill')
    expires_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'Bill({self.token})'


class SharedCasino(models.Model):
    """A casino on another copy of this site, as it describes itself. Its pot has signed that."""

    site = models.CharField(max_length=64)
    number = models.PositiveIntegerField()
    network_mode = models.CharField(max_length=10)
    title = models.CharField(max_length=60)
    url = models.CharField(max_length=200)
    pot = models.CharField(max_length=64, unique=True)
    coin = models.CharField(max_length=32)
    coin_name = models.CharField(max_length=32)
    games = models.PositiveIntegerField(default=0)
    # What the site says. Nobody can check it from here.
    jackpot = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    chip_price = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    seen_at = models.DateTimeField(db_index=True)

    class Meta:
        ordering = ('title', 'id')
        constraints = [models.UniqueConstraint(fields=('site', 'network_mode', 'number'), name='lucky_shared_casino_once')]

    def __str__(self):
        return f'SharedCasino({self.title}, {self.url})'
