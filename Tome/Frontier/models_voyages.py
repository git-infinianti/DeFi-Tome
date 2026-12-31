"""The tables of expeditions. models.py imports them all."""
from django.db import models

__all__ = ('Voyage', 'VoyageCrew')


class Voyage(models.Model):
    """One ship: it gathers a crew, sails, and comes back or is lost. What was put into it belongs to voyage:ID in Account."""

    GATHERING, SAILING, BACK, LOST, OFF = 'gathering', 'sailing', 'back', 'lost', 'off'
    STATUS_CHOICES = (
        (GATHERING, 'Gathering a crew'), (SAILING, 'At sea'), (BACK, 'Came home'), (LOST, 'Lost its cargo'), (OFF, 'Called off'),
    )

    land = models.ForeignKey('Frontier.Land', on_delete=models.PROTECT, related_name='voyages')
    route = models.CharField(max_length=8)
    name = models.CharField(max_length=24)
    opened_by = models.ForeignKey('Frontier.Settler', on_delete=models.PROTECT, related_name='+')
    status = models.CharField(max_length=9, choices=STATUS_CHOICES, default=GATHERING)
    # The result follows from the secret and the word. The secret is the hash of a block that was not mined yet when the ship sailed
    # (draws.py), and is empty until then. Ships from before that have one of the site, whose SHA-256 was shown from the start.
    secret = models.CharField(max_length=64, blank=True)
    commitment = models.CharField(max_length=64, blank=True)
    draw_height = models.PositiveBigIntegerField(null=True, blank=True)
    # The crew list when it sailed, and its SHA-256. Nobody can join or leave after that.
    crew_list = models.TextField(blank=True)
    word = models.CharField(max_length=64, blank=True)
    opened_at = models.BigIntegerField()
    sailed_at = models.BigIntegerField(null=True, blank=True)
    # When something happens next: it stops waiting for a crew, or comes back. Town time. Afterwards, when it was over.
    due = models.BigIntegerField(db_index=True)
    # Fixed when it sails: the chance of failure in hundredths of a percent, and unit -> sats of the largest find, which is set aside.
    danger = models.PositiveIntegerField(default=0)
    aside = models.JSONField(default=dict)
    # Which of voyages.FINDS it made, and unit -> sats of it.
    find = models.PositiveSmallIntegerField(null=True, blank=True)
    treasure = models.JSONField(default=dict)

    class Meta:
        ordering = ('id',)

    def __str__(self):
        return f'Voyage({self.pk}, {self.route}, {self.status})'

    @property
    def owner(self):
        return f'voyage:{self.pk}'


class VoyageCrew(models.Model):
    """What one player put into a Voyage. While it gathers, which quibs are aboard is only in Resident.job_data."""

    voyage = models.ForeignKey(Voyage, on_delete=models.CASCADE, related_name='crew')
    settler = models.ForeignKey('Frontier.Settler', on_delete=models.PROTECT, related_name='voyages')
    coins = models.BigIntegerField(default=0)
    # Fixed when it sails.
    power = models.PositiveBigIntegerField(default=0)
    quibs = models.PositiveIntegerField(default=0)
    # unit -> sats of the treasure.
    got = models.JSONField(default=dict)

    class Meta:
        ordering = ('id',)
        constraints = [models.UniqueConstraint(fields=('voyage', 'settler'), name='frontier_one_place_per_ship')]

    def __str__(self):
        return f'VoyageCrew(voyage_id={self.voyage_id}, settler_id={self.settler_id})'
