"""The tables of guilds, councils and the war for regions. models.py imports them all."""
from django.db import models

from .models import GOODS, Land, Settler, WholeField

__all__ = ('Guild', 'GuildMember', 'GuildRequest', 'War', 'Front', 'Banner', 'Council', 'CouncilVote', 'GuildBadge')


class Guild(models.Model):
    """Its treasury is the owner guild:ID. One that ended stays, because past rounds tell of it."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='guilds')
    name = models.CharField(max_length=24)
    # The name without what tells look-alikes apart. See guilds.key_of.
    name_key = models.CharField(max_length=24)
    crest = models.PositiveSmallIntegerField(default=0)
    # Whether anybody can join without being accepted.
    is_open = models.BooleanField(default=False)
    # Settlers that a leader sent away. They can only come back by asking.
    sent_away = models.JSONField(default=list)
    # Town time.
    began = models.BigIntegerField()
    ended = models.BigIntegerField(null=True, blank=True)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(
            fields=('land', 'name_key'), condition=models.Q(ended__isnull=True), name='frontier_one_guild_per_name',
        )]

    def __str__(self):
        return self.name

    @property
    def owner(self):
        return f'guild:{self.pk}'


class GuildMember(models.Model):
    guild = models.ForeignKey(Guild, on_delete=models.PROTECT, related_name='members')
    # The database itself makes sure that nobody is in two guilds of a town.
    settler = models.OneToOneField(Settler, on_delete=models.CASCADE, related_name='guild_member')
    is_leader = models.BooleanField(default=False)
    joined = models.BigIntegerField()

    class Meta:
        # Whoever has been there longest comes first, and follows the leader.
        ordering = ('joined', 'id')
        constraints = [models.UniqueConstraint(fields=('guild',), condition=models.Q(is_leader=True), name='frontier_one_leader')]


class GuildRequest(models.Model):
    """Somebody asks to join. All that a settler asked for goes away when they join any guild."""

    guild = models.ForeignKey(Guild, on_delete=models.PROTECT, related_name='requests')
    settler = models.ForeignKey(Settler, on_delete=models.CASCADE, related_name='guild_requests')

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('guild', 'settler'), name='frontier_ask_a_guild_once')]


class War(models.Model):
    """One round of the war for the regions."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='wars')
    # Counted since the town opened. Rounds in which nothing happened are missing.
    number = models.PositiveIntegerField(default=1)
    began = models.BigIntegerField()
    ends = models.BigIntegerField()
    is_over = models.BooleanField(default=False)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('land',), condition=models.Q(is_over=False), name='frontier_one_war')]


class Front(models.Model):
    """One region during one round."""

    war = models.ForeignKey(War, on_delete=models.PROTECT, related_name='fronts')
    region = models.CharField(max_length=8)
    # Who holds it during this round, because of the banners in the war before.
    holder = models.ForeignKey(Guild, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    won_in = models.ForeignKey(War, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    # Known when the round is over: who holds it in the next one, and what it paid during this one.
    winner = models.ForeignKey(Guild, on_delete=models.PROTECT, null=True, blank=True, related_name='+')
    strength_sats = models.BigIntegerField(default=0)
    paid_sats = models.BigIntegerField(default=0)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('war', 'region'), name='frontier_one_front_per_region')]


class Banner(models.Model):
    """Coins that somebody locked for a guild in a region. They lie at banner:ID, and so does its part of the fees until collected."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='banners')
    war = models.ForeignKey(War, on_delete=models.PROTECT, related_name='banners')
    region = models.CharField(max_length=8)
    guild = models.ForeignKey(Guild, on_delete=models.PROTECT, related_name='banners')
    # Empty for coins of the treasury.
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, null=True, blank=True, related_name='banners')
    sats = models.BigIntegerField(default=0)
    # Satoshis times the seconds that they stand until the end of the round. Known from the start, because they can't be moved.
    weight = WholeField()
    back_at = models.BigIntegerField()
    is_back = models.BooleanField(default=False)
    pay_sats = models.BigIntegerField(default=0)

    class Meta:
        ordering = ('id',)
        indexes = [
            models.Index(fields=('land', 'is_back', 'back_at'), name='frontier_banners_due'),
            models.Index(fields=('settler', 'pay_sats'), name='frontier_banner_pay'),
        ]
        constraints = [
            models.UniqueConstraint(fields=('war', 'region', 'guild', 'settler'), name='frontier_one_banner'),
            models.UniqueConstraint(
                fields=('war', 'region', 'guild'), condition=models.Q(settler__isnull=True), name='frontier_one_treasury_banner',
            ),
        ]

    @property
    def owner(self):
        return f'banner:{self.pk}'


class Council(models.Model):
    """One week in which the town votes for a stall."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='councils')
    began = models.BigIntegerField()
    ends = models.BigIntegerField()
    is_over = models.BooleanField(default=False)
    # good -> satoshis as text, once it is over.
    paid = models.JSONField(default=dict)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('land',), condition=models.Q(is_over=False), name='frontier_one_council')]


class CouncilVote(models.Model):
    council = models.ForeignKey(Council, on_delete=models.PROTECT, related_name='votes')
    settler = models.ForeignKey(Settler, on_delete=models.CASCADE, related_name='council_votes')
    good = models.CharField(max_length=8, choices=[(good, good) for good in GOODS])

    class Meta:
        constraints = [models.UniqueConstraint(fields=('council', 'settler'), name='frontier_one_vote_per_settler')]


class GuildBadge(models.Model):
    """Which badge on Evrmore a guild uses. Of this site alone: it changes nothing in the town. See badges.py."""

    guild = models.OneToOneField(Guild, on_delete=models.CASCADE, related_name='badge')
    club = models.ForeignKey('Clubs.Club', on_delete=models.CASCADE, related_name='+')
