"""The tables of artisans and runes. models.py imports them all."""
from django.core.validators import MinValueValidator
from django.db import models

from .models import Land, Resident, Settler

__all__ = ('Artisan', 'Craft', 'Repair', 'Rune', 'RunePassage')


class Artisan(models.Model):
    """What a quib has learned about runes in a town. It belongs to the quib, whoever that belongs to."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='artisans')
    quib = models.ForeignKey('Quibloom.Quib', on_delete=models.PROTECT, related_name='+')
    experience = models.PositiveIntegerField(default=0)
    # What its owner asks for one repair, in satoshis of the coin. Empty while it works for nobody else.
    repair_price = models.BigIntegerField(null=True, blank=True, validators=[MinValueValidator(1)])

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('land', 'quib'), name='frontier_one_artisan')]


class Rune(models.Model):
    """Something that makes a quib better at one job until it is worn out. It lies in the town, or in a wallet as an asset of its own."""

    # COMING: given up in a wallet, and not in a block yet. BROKEN and JOINED are over for good.
    HERE, IN_REPAIR, LEAVING, OUT, COMING, BROKEN, JOINED = 'here', 'repair', 'leaving', 'out', 'coming', 'broken', 'joined'
    STATUS_CHOICES = (
        (HERE, 'In town'), (IN_REPAIR, 'Being repaired'), (LEAVING, 'On its way to a wallet'), (OUT, 'In a wallet'),
        (COMING, 'On its way into town'), (BROKEN, 'Worn out'), (JOINED, 'Joined with another'),
    )

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='runes')
    # Empty while it is in a wallet: whoever holds it there can bring it.
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, null=True, blank=True, related_name='runes')
    status = models.CharField(max_length=7, choices=STATUS_CHOICES, default=HERE, db_index=True)
    # What it helps with (runes.KINDS). The rarest have a second one.
    kind = models.CharField(max_length=8)
    second = models.CharField(max_length=8, blank=True)
    # As the rarities of quibs, 0 to 4.
    level = models.PositiveSmallIntegerField()
    # Seconds of work that are left in it, and how many it has after a repair. That gets less with each.
    left = models.PositiveIntegerField()
    full = models.PositiveIntegerField()
    repairs = models.PositiveSmallIntegerField(default=0)
    # The artisan that made it, which repairs it best.
    maker = models.ForeignKey('Quibloom.Quib', on_delete=models.PROTECT, related_name='+')
    # The quib that uses it.
    on = models.ForeignKey(Resident, on_delete=models.PROTECT, null=True, blank=True, related_name='runes')
    # In a wallet. It gets a new asset each time it leaves, because the last one was given up when it came back.
    asset = models.CharField(max_length=32, blank=True, db_index=True)
    metadata_cid = models.CharField(max_length=100, blank=True)
    made_at = models.BigIntegerField()

    class Meta:
        ordering = ('id',)

    def __str__(self):
        return f'Rune({self.pk}, {self.kind} {self.level}, {self.status})'


class Drawn(models.Model):
    """Work of an artisan whose result is drawn from the hash of a block that nobody has mined when it starts, see draws.py."""

    secret = models.CharField(max_length=64, blank=True)
    draw_height = models.PositiveBigIntegerField(null=True, blank=True)
    # All that the result depends on besides, and its SHA-256. Fixed when it starts.
    facts = models.TextField(blank=True)
    word = models.CharField(max_length=64, blank=True)
    # Town time.
    began = models.BigIntegerField(null=True, blank=True)
    due = models.BigIntegerField(null=True, blank=True, db_index=True)

    class Meta:
        abstract = True


class Craft(Drawn):
    """An artisan that a player funds with EVR. It pays that to whoever brings the goods, and then makes a rune. All of it lies at craft:ID."""

    FUNDED, WORKING, DONE, OFF = 'funded', 'working', 'done', 'off'
    STATUS_CHOICES = ((FUNDED, 'Buying goods'), (WORKING, 'Making a rune'), (DONE, 'Done'), (OFF, 'Called off'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='crafts')
    # The investor, who gets the rune even if the quib is sold meanwhile.
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='crafts')
    resident = models.ForeignKey(Resident, on_delete=models.PROTECT, related_name='crafts')
    status = models.CharField(max_length=7, choices=STATUS_CHOICES, default=FUNDED, db_index=True)
    size = models.CharField(max_length=5)
    # Good -> satoshis that are still missing, and the satoshis of EVR that all of that brings.
    needs = models.JSONField(default=dict)
    pays = models.JSONField(default=dict)
    # All the EVR that was put in.
    funded = models.BigIntegerField(default=0)
    # The chance of each level in hundredths of a percent, fixed when it starts.
    odds = models.JSONField(default=list)
    rune = models.OneToOneField(Rune, on_delete=models.PROTECT, null=True, blank=True, related_name='craft')
    opened_at = models.BigIntegerField()

    class Meta:
        ordering = ('-id',)

    @property
    def owner(self):
        return f'craft:{self.pk}'


class Repair(Drawn):
    """An artisan at work on a rune, its own or that of another player."""

    WORKING, DONE = 'working', 'done'
    STATUS_CHOICES = ((WORKING, 'At work'), (DONE, 'Done'))
    # How it went. BETTER is the lucky accident that only the maker of a rune has.
    GOOD, POOR, BETTER = 'good', 'poor', 'better'
    RESULTS = ((GOOD, 'Good as new'), (POOR, 'Not very well'), (BETTER, 'Better than before'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='repairs')
    rune = models.ForeignKey(Rune, on_delete=models.PROTECT, related_name='all_repairs')
    # Whose rune it is.
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='repairs')
    resident = models.ForeignKey(Resident, on_delete=models.PROTECT, related_name='repairs')
    status = models.CharField(max_length=7, choices=STATUS_CHOICES, default=WORKING, db_index=True)
    is_maker = models.BooleanField(default=False)
    # In percent. better is 0 unless is_maker.
    good = models.PositiveSmallIntegerField()
    better = models.PositiveSmallIntegerField(default=0)
    price = models.BigIntegerField(default=0)
    result = models.CharField(max_length=6, choices=RESULTS, blank=True)

    class Meta:
        ordering = ('-id',)


class RunePassage(models.Model):
    """A rune on its way between a town and a wallet. Saved before it is sent. Of this site alone, like Passage."""

    IN, OUT = 'in', 'out'
    KINDS = ((IN, 'Into town'), (OUT, 'To a wallet'))

    rune = models.ForeignKey(Rune, on_delete=models.PROTECT, related_name='passages')
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='rune_passages')
    kind = models.CharField(max_length=3, choices=KINDS)
    asset = models.CharField(max_length=32)
    action = models.OneToOneField('Practice.ChainAction', on_delete=models.PROTECT, related_name='+')
    settled_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ('-id',)
