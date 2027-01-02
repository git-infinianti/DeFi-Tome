"""Quib Exchange: companies run by quibs, each around a coin that already has a purpose.

The coin is the stock. There is no share asset: whoever has the coin in a wallet is a shareholder, and it is bought and sold in
the market of the site (Listings). A company has one address of its own, its vault, where its earnings lie. What is in there is
always read from the network. These tables hold the terms, who works where, and who is owed what.
"""
from django.conf import settings
from django.db import models

from Chain.models import NetworkQuerySet, network_field

USER = settings.AUTH_USER_MODEL


class Company(models.Model):
    FARM, WORKSHOP, OBSERVATORY = 'berry', 'timber', 'crystal'
    # The keys are the talents of grown quibs, see Frontier.residents.TALENTS.
    TRADES = ((FARM, 'Farming and food'), (WORKSHOP, 'Building and crafts'), (OBSERVATORY, 'Games and discovery'))
    OPEN, CLOSING, CLOSED = 'open', 'closing', 'closed'
    STATUS_CHOICES = ((OPEN, 'Open'), (CLOSING, 'Closes on the next earnings day'), (CLOSED, 'Closed'))

    network_mode = network_field()
    coin = models.CharField(max_length=32)
    # Decimal places of the coin.
    units = models.PositiveSmallIntegerField(default=0)
    title = models.CharField(max_length=60)
    about = models.CharField(max_length=280, blank=True)
    trade = models.CharField(max_length=8, choices=TRADES, default=FARM)
    founder = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='exchange_founded')
    # Who sets the terms: the founder, or whoever has more than half of the coins in people's hands. See earnings.settle_control.
    manager = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='exchange_managed')
    vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    # A separately funded vault for wages in the company currency.
    # It never holds stock dividends or the company's growth budget.
    payroll_vault = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    payroll_coin = models.CharField(max_length=32, blank=True)
    payroll_units = models.PositiveSmallIntegerField(default=0)
    payroll_closed = models.BooleanField(default=False)
    # The manager who gave the company back although they have most of the coins. They can take charge again.
    stepped_down = models.ForeignKey(USER, on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    # Who had most of the coins in people's hands at the last look: {address, user (id or null), percent}.
    largest = models.JSONField(default=dict, blank=True)
    # The terms (rules.TERMS), and those that start after the next earnings day.
    terms = models.JSONField(default=dict)
    next_terms = models.JSONField(default=dict, blank=True)
    # EVR in the vault that was kept for growth: it buys the coin on the market. What is left stays for growth until the shareholders vote for none.
    growth_sats = models.PositiveBigIntegerField(default=0)
    # The quib in charge. It counts for more.
    chief = models.ForeignKey('Quibloom.Quib', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=OPEN, db_index=True)
    # A town of Quib Frontier whose coin this is: the company is listed for the town, and its metadata names the town and its rules.
    town = models.ForeignKey('Frontier.Land', on_delete=models.PROTECT, null=True, blank=True, related_name='exchange_companies')
    created_at = models.DateTimeField(auto_now_add=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('title', 'id')
        constraints = [models.UniqueConstraint(
            fields=('network_mode', 'coin'), condition=~models.Q(status='closed'), name='exchange_one_company_per_coin',
        )]

    def __str__(self):
        return self.title

    @property
    def is_running(self):
        return self.status != self.CLOSED

    @property
    def term(self):
        """The one that runs now, or None once the company closed."""
        return self.company_terms.filter(ended_at=None).order_by('-number').first()


class Term(models.Model):
    """The time between two earnings days."""

    CALM, BULL, BEAR = 'calm', 'bull', 'bear'
    SEASONS = ((CALM, 'Calm market'), (BULL, 'Bull market'), (BEAR, 'Bear market'))

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='company_terms')
    number = models.PositiveIntegerField()
    started_at = models.DateTimeField()
    # Its earnings day. ended_at is when the site really got to it.
    ends_at = models.DateTimeField(db_index=True)
    ended_at = models.DateTimeField(null=True, blank=True)
    # Drawn when it starts, see rules.py. The block is what decided on `wanted`.
    season = models.CharField(max_length=4, choices=SEASONS, default=CALM)
    wanted = models.CharField(max_length=8, choices=Company.TRADES)
    block = models.CharField(max_length=64)
    # The site looks who has the coin at moments that nobody knows before. address -> its part of rules.LOOK, added up over all looks.
    next_look_at = models.DateTimeField()
    looks = models.PositiveIntegerField(default=0)
    held = models.JSONField(default=dict)
    # Added up over all looks as well: 'hands', the satoshis in people's hands, and 'part', what they are of all coins there are, of rules.LOOK.
    seen = models.JSONField(default=dict)
    # Satoshis of EVR and of the coin that were divided, by what became of them, and what the market did. See earnings.close.
    result = models.JSONField(default=dict)

    class Meta:
        ordering = ('-number',)
        constraints = [
            models.UniqueConstraint(fields=('company', 'number'), name='exchange_one_term_per_number'),
            models.UniqueConstraint(fields=('company',), condition=models.Q(ended_at=None), name='exchange_one_term_at_once'),
        ]

    def __str__(self):
        return f'Term {self.number} of company {self.company_id}'


class Job(models.Model):
    """A grown quib that works for a company, or looks into it. The quib stays in the wallet of its owner."""

    WORK, RESEARCH = 'work', 'research'
    KINDS = ((WORK, 'Working'), (RESEARCH, 'Doing research'))

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='jobs')
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name='exchange_jobs')
    quib = models.ForeignKey('Quibloom.Quib', on_delete=models.PROTECT, related_name='exchange_jobs')
    kind = models.CharField(max_length=8, choices=KINDS, default=WORK)
    # Fixed when it starts: hundredths of a percent, 10000 is an average quib, and what it is best at.
    power = models.PositiveIntegerField()
    talent = models.CharField(max_length=8)
    started_at = models.DateTimeField()
    # Up to when its time is counted.
    counted_at = models.DateTimeField()
    ended_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('quib',), condition=models.Q(ended_at=None), name='exchange_one_job_per_quib')]

    def __str__(self):
        return f'Job {self.pk} of quib {self.quib_id}'


class Effort(models.Model):
    """What a job came to in one term: power times seconds."""

    term = models.ForeignKey(Term, on_delete=models.PROTECT, related_name='efforts')
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name='efforts')
    points = models.PositiveBigIntegerField(default=0)
    # The payment for lunch, which makes the quib work harder until the earnings day.
    lunch = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, null=True, blank=True, related_name='+')

    class Meta:
        constraints = [models.UniqueConstraint(fields=('term', 'job'), name='exchange_one_effort_per_term')]

    def __str__(self):
        return f'{self.points} points of job {self.job_id}'


class Ballot(models.Model):
    """What a shareholder wants. It counts by the coins they have, on every earnings day until they change it."""

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='ballots')
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name='exchange_ballots')
    # How much of the shareholders' part should go into growth.
    growth_percent = models.PositiveSmallIntegerField(default=0)
    chief = models.ForeignKey('Quibloom.Quib', on_delete=models.SET_NULL, null=True, blank=True, related_name='+')
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('company', 'user'), name='exchange_one_ballot')]

    def __str__(self):
        return f'Ballot of user {self.user_id} in company {self.company_id}'


class Payout(models.Model):
    """A part of the earnings for one address. It is owed until it has an action that did not fail."""

    HOLDER, WORKER, REFUND = 'holder', 'worker', 'refund'
    KINDS = ((HOLDER, 'Dividend'), (WORKER, 'Wages'), (REFUND, 'Unused payroll funds'))

    term = models.ForeignKey(Term, on_delete=models.PROTECT, related_name='payouts')
    kind = models.CharField(max_length=6, choices=KINDS)
    address = models.CharField(max_length=64, db_index=True)
    # EVR or company stock from the earnings vault; the funded wages/refunds use the separate payroll vault.
    payroll = models.BooleanField(default=False)
    coin = models.CharField(max_length=32)
    sats = models.PositiveBigIntegerField()
    action = models.ForeignKey('Practice.ChainAction', on_delete=models.PROTECT, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ('id',)

    def __str__(self):
        return f'{self.sats} of {self.coin} for {self.address}'


class WageFunding(models.Model):
    """A real manager-funded transfer to the payroll vault. Only confirmed deposits count."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='wage_fundings')
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    refund_address = models.CharField(max_length=64)
    # In the company's pinned payroll currency.
    root_sats = models.PositiveBigIntegerField(default=0)
    evr_sats = models.PositiveBigIntegerField(default=0)

    class Meta:
        ordering = ('id',)


class TradeFee(models.Model):
    """What a trade in the market brings the company. It is part of the trade's own transaction."""

    term = models.ForeignKey(Term, on_delete=models.PROTECT, related_name='fees')
    settlement = models.OneToOneField('Listings.MarketFillSettlement', on_delete=models.PROTECT, related_name='company_fee')
    sats = models.PositiveBigIntegerField()

    def __str__(self):
        return f'{self.sats} of trade {self.settlement_id}'


class Purchase(models.Model):
    """Coins that a company bought back on the market with what it kept for growth."""

    term = models.ForeignKey(Term, on_delete=models.PROTECT, related_name='purchases')
    settlement = models.OneToOneField('Listings.MarketFillSettlement', on_delete=models.PROTECT, null=True, related_name='company_purchase')
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    evr_sats = models.PositiveBigIntegerField()

    def __str__(self):
        return f'Purchase {self.pk}'


class Bet(models.Model):
    """A bet on a falling price: coins that were borrowed (a loan of the Counting House in Quib Frontier) to sell now and buy back later."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='bets')
    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name='exchange_bets')
    loan = models.OneToOneField('CountingHouse.Loan', on_delete=models.CASCADE, related_name='exchange_bet')
    # What was sold and bought back so far, and for how much EVR, fees included.
    sold = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    got_evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    bought = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    paid_evr = models.DecimalField(max_digits=20, decimal_places=8, default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'Bet {self.pk}'


class Handover(models.Model):
    """The coin itself changed hands: its administrator token went to somebody else, who is the founder from then on."""

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name='handovers')
    old = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='+')
    new = models.ForeignKey(USER, on_delete=models.PROTECT, related_name='+')
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')

    def __str__(self):
        return f'Handover of company {self.company_id}'


class Notice(models.Model):
    """Something that a person has to know. Shown on every page until they close it, and sent by email when it is urgent."""

    user = models.ForeignKey(USER, on_delete=models.CASCADE, related_name='exchange_notices')
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='notices')
    # The same key is never told twice to the same person.
    key = models.CharField(max_length=60)
    text = models.CharField(max_length=400)
    is_urgent = models.BooleanField(default=False)
    mailed_at = models.DateTimeField(null=True, blank=True)
    seen_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
        constraints = [models.UniqueConstraint(fields=('user', 'company', 'key'), name='exchange_one_notice_per_key')]

    def __str__(self):
        return self.key
