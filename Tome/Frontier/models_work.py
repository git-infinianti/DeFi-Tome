"""The tables of weather and gathering. models.py imports them all."""
from django.db import models

from .models import Land, WholeField

__all__ = ('Weather', 'Sky', 'Crowd')


class Weather(models.Model):
    """What decides the weather and the storms of one day in a town: the hash of a block (draws.py), empty until that is mined."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='+')
    # Town time (clock.py) divided by a day.
    day = models.BigIntegerField()
    secret = models.CharField(max_length=64, blank=True)
    # Only of days from before the draws from blocks.
    commitment = models.CharField(max_length=64, blank=True)
    draw_height = models.PositiveBigIntegerField(null=True, blank=True)

    class Meta:
        ordering = ('day',)
        constraints = [models.UniqueConstraint(fields=('land', 'day'), name='frontier_one_weather_per_day')]


class Sky(models.Model):
    """How far work.tick() has come in a town, so that it takes two quick queries when nothing is due."""

    land = models.OneToOneField(Land, on_delete=models.PROTECT, related_name='+')
    # The last day whose Weather was made, not counting the one after it.
    day = models.BigIntegerField(default=0)
    # Everybody whose trip ended up to this moment no longer counts as gathering.
    seen = models.BigIntegerField(default=0)
    # When the last storm began, and the next one. Never show the next one before its warning.
    last_storm = models.BigIntegerField(null=True, blank=True)
    next_storm = models.BigIntegerField(null=True, blank=True)


class Crowd(models.Model):
    """The power of everybody who is out for one good, or of all free helpers together (what='helper')."""

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='+')
    what = models.CharField(max_length=8)
    power = models.BigIntegerField(default=0)
    # The same on average over about the last day, times 10**18, up to the moment `at`.
    average = WholeField()
    at = models.BigIntegerField(default=0)

    class Meta:
        constraints = [models.UniqueConstraint(fields=('land', 'what'), name='frontier_one_crowd_per_good')]
