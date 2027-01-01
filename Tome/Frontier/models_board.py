"""Certificates of fixed savings, and what players offer each other. models.py imports them all."""
from django.db import models

from .models import Land, Settler

__all__ = ('BoardOffer', 'Certificate')


class Certificate(models.Model):
    """Savings for a fixed time. The coins and all the interest lie with the owner 'term:ID' from the first day on."""

    OPEN, PAID, EARLY = 'open', 'paid', 'early'
    STATUS_CHOICES = ((OPEN, 'Running'), (PAID, 'Paid out'), (EARLY, 'Given back early'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='certificates')
    # Whoever has it is paid. It can be given away and sold.
    holder = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='certificates')
    sats = models.BigIntegerField()
    interest = models.BigIntegerField()
    days = models.PositiveSmallIntegerField()
    # In the time of the town.
    began = models.BigIntegerField()
    ends = models.BigIntegerField()
    status = models.CharField(max_length=5, choices=STATUS_CHOICES, default=OPEN, db_index=True)

    class Meta:
        ordering = ('ends', 'id')

    def __str__(self):
        return f'Certificate({self.pk}, {self.status})'

    @property
    def owner(self):
        return f'term:{self.pk}'


class BoardOffer(models.Model):
    """Something that a player sells for coins, and a rune also for EVR. It stays with them until somebody buys it."""

    OPEN, SOLD, ENDED = 'open', 'sold', 'ended'
    STATUS_CHOICES = ((OPEN, 'Open'), (SOLD, 'Sold'), (ENDED, 'Taken down'))

    land = models.ForeignKey(Land, on_delete=models.PROTECT, related_name='offers')
    settler = models.ForeignKey(Settler, on_delete=models.PROTECT, related_name='offers')
    COIN, EVR = 'coin', 'evr'
    MONEY = ((COIN, 'Coins'), (EVR, 'EVR'))

    # A unit or share, or nothing for a certificate, a bond or a rune.
    unit = models.CharField(max_length=20, blank=True)
    sats = models.BigIntegerField(default=0)
    certificate = models.ForeignKey(Certificate, on_delete=models.PROTECT, null=True, blank=True, related_name='offers')
    bond = models.ForeignKey('Frontier.TownBond', on_delete=models.PROTECT, null=True, blank=True, related_name='offers')
    # sats is then what is left in it: an offer ends when it was used or repaired.
    rune = models.ForeignKey('Frontier.Rune', on_delete=models.PROTECT, null=True, blank=True, related_name='offers')
    price = models.BigIntegerField()
    money = models.CharField(max_length=4, choices=MONEY, default=COIN)
    began = models.BigIntegerField()
    status = models.CharField(max_length=5, choices=STATUS_CHOICES, default=OPEN, db_index=True)

    class Meta:
        ordering = ('-id',)

    def __str__(self):
        return f'BoardOffer({self.pk}, {self.status})'
