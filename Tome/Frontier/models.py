"""Quib Frontier, the trading town of the arcade. An admin can open several, each with its own coin and three goods.

The coin and the goods are assets on Evrmore. All that a town holds of them lies at one address, the pot. Who owns what
of it between two shipments is counted here, in Account: every satoshi belongs to exactly one owner, and only
Turn (turn.py) moves it. What the network holds is always read from there.

This file has what every part of the game shares. Each part keeps its own tables in models_<part>.py, imported below.
"""
from functools import cached_property

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models

from Chain.models import NetworkQuerySet, network_field

COIN, BERRY, TIMBER, CRYSTAL = 'coin', 'berry', 'timber', 'crystal'
GOODS = (BERRY, TIMBER, CRYSTAL)
UNITS = (COIN, *GOODS)
# EVR that players brought to pay artisans with (runes.py). Every town takes it, and it is none of its wares: it can't be traded at a stall.
EVR = 'evr'
CARGO = (*UNITS, EVR)


class WholeField(models.CharField):
    """An int of any size, kept as text: SQLite would round a large DecimalField. It can't be compared or added up in a query."""

    def __init__(self, *args, **kwargs):
        kwargs.setdefault('max_length', 80)
        kwargs.setdefault('default', 0)
        super().__init__(*args, **kwargs)

    def from_db_value(self, value, _expression, _connection):
        return None if value is None else int(value)

    def to_python(self, value):
        try:
            return None if value is None else int(value)
        except (TypeError, ValueError) as exc:
            raise ValidationError('This is not a whole number.') from exc

    def get_prep_value(self, value):
        return None if value is None else str(int(value))


class Land(models.Model):
    """One town with everything in it."""

    STATUS_SETTING_UP, STATUS_OPEN, STATUS_PAUSED, STATUS_FAILED = 'setting_up', 'open', 'paused', 'failed'
    STATUS_CHOICES = (
        (STATUS_SETTING_UP, 'Being set up'), (STATUS_OPEN, 'Open'), (STATUS_PAUSED, 'Paused'), (STATUS_FAILED, 'Could not be set up'),
    )

    network_mode = network_field()
    title = models.CharField(max_length=60)
    options = models.JSONField(default=dict)
    # SHA-256 of the options and the coins, which every statement of a shipment repeats.
    rules_hash = models.CharField(max_length=64, blank=True)
    pot = models.ForeignKey('Wallet.WalletAddress', on_delete=models.PROTECT, related_name='+')
    status = models.CharField(max_length=10, choices=STATUS_CHOICES, default=STATUS_SETTING_UP, db_index=True)
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='+')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    # See clock.py.
    paused_at = models.DateTimeField(null=True, blank=True)
    paused_seconds = models.PositiveBigIntegerField(default=0)
    # When other sites guard the town, how the pot is locked: the script that names their keys, in hex. Then its address is made from that.
    pot_script = models.TextField(blank=True)

    objects = NetworkQuerySet.as_manager()

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('network_mode', 'title'), name='frontier_one_title_per_network')]

    def __str__(self):
        return self.title

    @cached_property
    def rules(self):
        """The options, with amounts as Decimal."""
        from . import options
        return options.from_json(self.options)

    @cached_property
    def wares(self):
        """unit -> Ware, the coin first."""
        found = {ware.unit: ware for ware in self.ware_set.all()}
        return {unit: found[unit] for unit in UNITS if unit in found}

    @cached_property
    def cargo(self):
        """unit -> Ware of all that goes between a wallet and the town. The one for EVR is not in the database."""
        from Quibloom.network import evr_name
        return {**self.wares, EVR: Ware(land=self, unit=EVR, asset='EVR', name=evr_name(self.network_mode), units=8)}


class Ware(models.Model):
    """The coin of a town, or one of its goods: an asset on Evrmore."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT)
    unit = models.CharField(max_length=8, choices=[(unit, unit) for unit in UNITS])
    asset = models.CharField(max_length=32)
    # What players read.
    name = models.CharField(max_length=32)
    # Decimal places on the network. In the town everything is counted in satoshis.
    units = models.PositiveSmallIntegerField(default=0)
    is_new = models.BooleanField(default=False)
    # What the town starts with.
    amount_sats = models.PositiveBigIntegerField(default=0)
    metadata_cid = models.CharField(max_length=100, blank=True)
    # The metadata that an imported town currency had before the zero-unit reissue.
    previous_metadata_cid = models.CharField(max_length=100, blank=True)
    # For a new one: whether more can be made later, as the site's setting for new coins said when the town was planned.
    reissuable = models.BooleanField(default=True)
    # What made it, or put it in the pot. Empty until that was sent.
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, null=True, blank=True, related_name='+')

    class Meta:
        ordering = ('id',)
        constraints = [
            models.UniqueConstraint(fields=('land', 'unit'), name='frontier_one_ware_per_unit'),
            models.UniqueConstraint(fields=('land', 'asset'), name='frontier_one_unit_per_asset'),
        ]

    def __str__(self):
        return self.name


class Account(models.Model):
    """What one owner has of one unit. Only Turn changes it. Owners are listed in turn.py."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='accounts')
    owner = models.CharField(max_length=40)
    # A unit of CARGO, or a share such as '~stall:berry', which only exists here.
    unit = models.CharField(max_length=40)
    sats = models.BigIntegerField(default=0)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=('land', 'owner', 'unit'), name='frontier_one_account'),
            models.CheckConstraint(condition=models.Q(sats__gte=0), name='frontier_account_not_below_zero'),
        ]

    def __str__(self):
        return f'{self.owner} {self.unit}'


class Settler(models.Model):
    """One player in one town."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='settlers')
    user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='frontier_settlers')
    # Where what they take out of a guarded town goes. Another address counts at once with a signature of this one, else after a wait.
    home = models.CharField(max_length=64, blank=True)
    next_home = models.CharField(max_length=64, blank=True)
    next_home_at = models.BigIntegerField(null=True, blank=True)
    # Building -> level. See build.py.
    buildings = models.JSONField(default=dict)
    # Which steps of the introduction are done, and what else only the screen remembers.
    notes = models.JSONField(default=dict)
    # unit -> sats after the last shipment to the wallet, and the last Line that it told of. The next statement starts there.
    carried = models.JSONField(default=dict)
    carried_line = models.PositiveBigIntegerField(default=0)
    # The key of the last thing that the player did, and its result. If the answer got lost, the game sends the same again.
    last_key = models.CharField(max_length=40, blank=True)
    last_result = models.JSONField(default=dict)
    # Whether a grown quib of their own arrived, in a town where a player starts with one (hire.py).
    started = models.BooleanField(default=False)
    # The one owner in a town that is no player: the system, whose quibs work for the town (civic.py). Never counts as a player.
    is_town = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    seen_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('land', 'user'), name='frontier_one_settler_per_player')]

    def __str__(self):
        return f'Settler(land_id={self.land_id}, user_id={self.user_id})'

    @property
    def owner(self):
        return f'settler:{self.pk}'


class Resident(models.Model):
    """A grown quib of a player in a town. In a town with a daycare also an egg or a baby quib that is raised there (young).

    Without a quib: a quib of the system, working for the town (civic.py), whose settler is the town's (Settler.is_town). Or, in towns
    that opened before there were none, the town helper (hire.py): free there, or rented for EVR for some days."""

    ARRIVING, HERE, LEAVING, GONE = 'arriving', 'here', 'leaving', 'gone'
    STATUS_CHOICES = ((ARRIVING, 'On its way here'), (HERE, 'In town'), (LEAVING, 'On its way to a wallet'), (GONE, 'Gone'))
    # What it is doing. '' is idle.
    IDLE, GATHER, SALVAGE, GUARD, STANDING_DOWN, SCOUT, VOYAGE = '', 'gather', 'salvage', 'guard', 'standing_down', 'scout', 'voyage'
    CRAFT, REPAIR, SHIFT, NURSE = 'craft', 'repair', 'shift', 'nurse'
    JOBS = (
        (IDLE, 'Resting'), (GATHER, 'Gathering'), (SALVAGE, 'Salvaging in a storm'), (GUARD, 'On guard'),
        (STANDING_DOWN, 'Coming back from guard'), (SCOUT, 'Scouting prices'), (VOYAGE, 'On an expedition'), (CRAFT, 'Making a rune'), (REPAIR, 'Repairing a rune'),
        (SHIFT, 'On a night shift'), (NURSE, 'Caring for quiblings'),
    )
    # Whether it can leave town or work. Only lodge.py and rentals.py change this. While it is rented, settler is who rents it.
    FREE, PLEDGED, FOR_SALE, RENTED = '', 'pledged', 'for_sale', 'rented'
    HOLDS = ((FREE, 'Free'), (PLEDGED, 'Security for a loan'), (FOR_SALE, 'For sale to pay the loan'), (RENTED, 'Rented from another player'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='residents')
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='residents')
    # Empty for a helper.
    quib = models.ForeignKey('Quibloom.Quib', on_delete=models.PROTECT, null=True, blank=True, related_name='frontier_stays')
    status = models.CharField(max_length=8, choices=STATUS_CHOICES, default=ARRIVING, db_index=True)
    # What it earns, in hundredths of a percent: 10000 is an average quib. Fixed when it arrives.
    power = models.PositiveIntegerField(default=10_000)
    # The good that it is best at.
    talent = models.CharField(max_length=8, default=BERRY)
    job = models.CharField(max_length=13, choices=JOBS, default=IDLE, blank=True)
    # Town time (clock.py), in seconds. job_ends is empty for a job without an end.
    job_began = models.BigIntegerField(default=0)
    job_ends = models.BigIntegerField(null=True, blank=True, db_index=True)
    # What only the part that gave the job reads.
    job_data = models.JSONField(default=dict)
    hold = models.CharField(max_length=8, choices=HOLDS, default=FREE, blank=True)
    # Only for a rented helper: the town time when its rent ends (hire.py). Empty for the free helper and for quibs.
    until = models.BigIntegerField(null=True, blank=True)
    # An egg or a baby that came to be raised in the daycare (daycare.py). It can't work until it is grown.
    young = models.BooleanField(default=False)
    # How many quiblings it raised to maturity in the daycare of this town, which makes it a better caretaker.
    raised = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(
            fields=('quib',), condition=~models.Q(status='gone') & models.Q(quib__isnull=False), name='frontier_one_stay_at_once',
        )]

    def __str__(self):
        return f'Resident({self.pk}, quib_id={self.quib_id})'

    @property
    def is_helper(self):
        """No quib of a player: the town helper of an older town, or a quib that the town owns. Neither is an asset."""
        return self.quib_id is None

    @property
    def is_civic(self):
        """A quib that the system owns, working for the town (civic.py)."""
        return self.quib_id is None and self.settler.is_town


class Event(models.Model):
    """Something that happened in a town. What moved with it is in its lines."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='events')
    # Who did it. Empty when time did.
    settler = models.ForeignKey(Settler, on_delete=models.SET_NULL, null=True, blank=True, related_name='events')
    kind = models.CharField(max_length=24, db_index=True)
    # For whoever reads it later. Never a username: it can become part of a public statement.
    data = models.JSONField(default=dict)
    at = models.BigIntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('id',)


class Line(models.Model):
    """Coins, goods or shares that went from one owner to another. An empty side is outside of the town."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='lines')
    event = models.ForeignKey(Event, on_delete=models.PROTECT, related_name='lines')
    source = models.CharField(max_length=40, blank=True, db_index=True)
    target = models.CharField(max_length=40, blank=True, db_index=True)
    unit = models.CharField(max_length=40)
    sats = models.BigIntegerField()

    class Meta:
        ordering = ('id',)


# ---------- The tables of each part ----------
from .models_board import *  # noqa: E402,F401,F403
from .models_bonds import *  # noqa: E402,F401,F403
from .models_daycare import *  # noqa: E402,F401,F403
from .models_budget import *  # noqa: E402,F401,F403
from .models_deeds import *  # noqa: E402,F401,F403
from .models_guilds import *  # noqa: E402,F401,F403
from .models_land import *  # noqa: E402,F401,F403
from .models_runes import *  # noqa: E402,F401,F403
from .models_lodge import *  # noqa: E402,F401,F403
from .models_market import *  # noqa: E402,F401,F403
from .models_night import *  # noqa: E402,F401,F403
from .models_rentals import *  # noqa: E402,F401,F403
from .models_upkeep import *  # noqa: E402,F401,F403
from .models_voyages import *  # noqa: E402,F401,F403
from .models_watch import *  # noqa: E402,F401,F403
from .models_wharf import *  # noqa: E402,F401,F403
from .models_work import *  # noqa: E402,F401,F403
