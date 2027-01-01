"""The emergency switch that pauses everything the site sends to the network, without a restart.

An admin turns it on in Settings. Reading, browsing and signing in keep working; nothing new reaches the network
until it is turned off. Transactions sent before it can still confirm. See "Pausing all broadcasts" in the
operator runbook.
"""
import logging

from django.db import DatabaseError, transaction
from django.utils import timezone

from .models import SendingPause

logger = logging.getLogger(__name__)


def current():
    """The pause row, or None when there is none yet."""
    return SendingPause.objects.filter(pk=1).select_related('changed_by').first()


def blocked_reason():
    """Why sending is paused, or an empty string when it isn't.

    A database that can't be read doesn't pause the site by itself: the .env switch is there for that.
    """
    try:
        pause = SendingPause.objects.filter(pk=1, is_paused=True).values_list('reason', flat=True).first()
    except DatabaseError:
        logger.warning('The sending pause could not be read, so it does not count.', exc_info=True)
        return ''
    if pause is None:
        return ''
    return f'Sending to the network is paused by an admin of this site: {pause}' if pause else (
        'Sending to the network is paused by an admin of this site.'
    )


def set_paused(is_paused, user, reason=''):
    reason = ' '.join(str(reason or '').split())[:200]
    with transaction.atomic():
        pause, _created = SendingPause.objects.select_for_update().get_or_create(pk=1)
        pause.is_paused, pause.changed_by, pause.changed_at = is_paused, user, timezone.now()
        pause.reason = reason if is_paused else pause.reason
        pause.save()
    logger.warning('User %s %s sending to the network. %s', getattr(user, 'pk', None), 'paused' if is_paused else 'resumed', reason)
    return pause
