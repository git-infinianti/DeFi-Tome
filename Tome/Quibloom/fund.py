"""The pace of a game: how much of its rewards the fund can pay, so that it never owes more than it holds.

When the fund cannot pay what all players could earn at most in the next days (fund_days in the options), every
reward shrinks by the same part, as much as it takes to last that long. It grows back as soon as coins return,
from purchases, deposits or new supply. What was earned already never changes.

look() is called on visits and by refresh_quibloom. The pace holds until the next look, and at most for as long
as the fund can last with it: then nothing more is earned until the network can be reached again.
"""
from datetime import datetime, timedelta, timezone as datetime_timezone
from fractions import Fraction

from django.db.models import F, Sum

from Practice.chain import balance, to_sats

from . import rewards, uptime
from .care import DAY, EGG, EVOLVED, HOUR
from .models import Garden, Keeper, Quib
from .network import on_its_network


@on_its_network
def look(garden):
    """Work out the pace from what is in the fund now. Returns it."""
    if not garden.rules['fund_days']:
        return rewards.FULL
    held = to_sats(balance(garden.pot.address, garden.coin))
    pace = pace_for(garden, held)
    now = uptime.now(garden.network_mode)
    Garden.objects.filter(pk=garden.pk).update(pace=pace, fund_seen_at=now)
    garden.pace, garden.fund_seen_at = pace, now
    return pace


def pace_for(garden, held):
    """In hundredths of a percent, for a fund that holds so many satoshis."""
    values = garden.rules
    free = held - owed(garden)
    if free <= 0:
        return 0
    most = most_in_a_day(garden)
    return min(rewards.FULL, int(Fraction(free * rewards.FULL, values['fund_days']) / most)) if most else rewards.FULL


def owed(garden):
    """What all players earned and did not collect yet, with their interest in the coin, in satoshis."""
    return Keeper.objects.filter(garden=garden).aggregate(sum=Sum(F('earned_sats') + F('care_sats') + F('interest_coin')))['sum'] or 0


def most_in_a_day(garden):
    """What everyone who plays now could earn together in the next day at full pace, in satoshis."""
    values, total = garden.rules, 0
    a_day, bonus = rewards.full_day(values), int(values['grown_bonus'] * rewards.SATS)
    playing = Quib.objects.filter(garden=garden, status__in=(Quib.STATUS_MAKING, Quib.STATUS_PLAYING))
    for quib in playing.select_related('keeper'):
        pet, most = quib.keeper.pet, a_day
        if pet['stage'] != EVOLVED and not pet.get('guest'):
            age = 0 if pet['stage'] == EGG else pet['age_seconds']
            most += int(bonus / max((values['grow_hours'] * HOUR - age) / DAY, 1))
        total += most * rewards.power_of(quib, values) // rewards.FULL
    return total


def pace_now(garden, now):
    """The pace at a moment, in seconds since 1970, from the last look."""
    days = garden.rules['fund_days']
    if not days or garden.fund_seen_at is None:
        return rewards.FULL
    seen_until = garden.fund_seen_at + timedelta(days=days)
    return garden.pace if datetime.fromtimestamp(now, datetime_timezone.utc) < seen_until else 0
