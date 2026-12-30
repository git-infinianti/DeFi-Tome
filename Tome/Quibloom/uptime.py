"""Knows when the site was not running, so that no pet is neglected because of it.

While the site runs, it writes the time down once a minute. A gap in that is an outage, and
time stood still for every pet in it. Each network has its own time, which is only written down while the
site is on that network. So the days on the other network are an outage as well: nobody could visit. Only a web server counts as the site: a command that is
started now and then lets no time pass by itself, because players could not visit.
"""
import logging
import os
import sys
import threading
import time
from datetime import timedelta
from functools import partial

from django.conf import settings
from django.db import DatabaseError, close_old_connections, connection, transaction
from django.db.models import F
from django.utils import timezone

from Settings.networks import site_network

from . import game
from .models import Garden, Heartbeat, Outage

logger = logging.getLogger(__name__)

BEAT_SECONDS = 60
LONGEST_GAP = timedelta(minutes=5)

_lock = threading.Lock()
_thread_of = None  # the process that has a thread: a forked one has to start its own
_beaten_at = {}  # network -> when this process did


def is_serving():
    """Whether this process answers players."""
    servers = (getattr(settings, name, None) for name in ('WSGI_APPLICATION', 'ASGI_APPLICATION'))
    return _thread_of == os.getpid() or any(name and name.rsplit('.', 1)[0] in sys.modules for name in servers)


def now(network):
    """The time for the pets of a network. It only goes as far as players are known to have had the site on it."""
    if not is_serving() or network != site_network():
        beat = Heartbeat.objects.filter(network_mode=network).first()
        if beat:
            return min(timezone.now(), beat.beat_at)
    return timezone.now()


def ensure():
    """Notice an outage before a pet lives on. Call before the transaction in which it does."""
    if not is_serving():
        beat()
        return
    start()
    # Real time, so that a computer that slept is noticed at once.
    beaten_at = _beaten_at.get(site_network())
    if beaten_at is None or abs(time.time() - beaten_at) >= BEAT_SECONDS / 2:
        beat()


def start():
    """Beat once a minute from now on. Web servers call this when they start, and ensure() does where they do not."""
    global _thread_of
    with _lock:
        if _thread_of == os.getpid():
            return
        _thread_of = os.getpid()
    threading.Thread(target=_beat_on, name='quibloom-uptime', daemon=True).start()


def _beat_on():
    while True:
        try:
            close_old_connections()
            beat()
        except DatabaseError as exc:
            logger.warning('Quibloom: the database is not ready: %s', exc)
        except Exception:
            logger.exception('Quibloom could not write down that the site is running. Trying again in a minute.')
        finally:
            connection.close()
        time.sleep(BEAT_SECONDS)


def beat(now=None, serving=None):
    """Write down that the site runs on its network, and make up for the time in which it did not.

    serving: false for a command, which only makes up for lost time. Returns the Outage, or None.
    """
    network = site_network()
    serving = is_serving() if serving is None else serving
    with transaction.atomic():
        # Writing first takes the lock, so that two processes never see the same gap.
        if not Heartbeat.objects.filter(network_mode=network).update(beat_at=F('beat_at')):
            if serving:
                Heartbeat.objects.get_or_create(network_mode=network, defaults={'beat_at': now or timezone.now()})
                transaction.on_commit(partial(_remember, network))
            return None
        now = now or timezone.now()
        last = Heartbeat.objects.select_for_update().get(network_mode=network).beat_at
        outage = None
        if now - last > LONGEST_GAP:
            outage = Outage.objects.create(network_mode=network, start=last, end=now)
            for garden in Garden.objects.filter(network_mode=network, status=Garden.STATUS_OPEN):
                game.stand_still(garden, last.timestamp(), now.timestamp())
        if serving or outage:
            Heartbeat.objects.filter(network_mode=network).update(beat_at=now)
            # Not before it is certain: when this is undone, the next visit has to notice the outage again.
            transaction.on_commit(partial(_remember, network))
        return outage


def _remember(network):
    _beaten_at[network] = time.time()
