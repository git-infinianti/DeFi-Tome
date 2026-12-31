"""The time in a town, in whole seconds. It stands still while the site is off, on the other network, or the town is paused.

So nobody loses a quib or a harvest to an outage. Call Quibloom.uptime.ensure() before a transaction that depends on it, as
play.py does. Never compare it with real time: store and compare only what now() gave.
"""
from contextlib import contextmanager
from contextvars import ContextVar

from django.utils import timezone

from Quibloom import uptime
from Quibloom.models import Outage

MINUTE, HOUR, DAY, WEEK = 60, 3600, 86_400, 604_800


_standing = ContextVar('frontier_time', default=None)


@contextmanager
def standing(at):
    """During a turn everything happens at the same moment, also when it is done again later."""
    token = _standing.set(at)
    try:
        yield
    finally:
        _standing.reset(token)


def now(land):
    if _standing.get() is not None:
        return _standing.get()
    until = min(uptime.now(land.network_mode), land.paused_at or timezone.now())
    missed = 0.0
    for start, end in Outage.objects.filter(network_mode=land.network_mode, end__gt=land.created_at, start__lt=until).values_list('start', 'end'):
        missed += max(0.0, (min(end, until) - max(start, land.created_at)).total_seconds())
    return int(until.timestamp() - missed) - land.paused_seconds
