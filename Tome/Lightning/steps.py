"""Moving a trade along, one worker at a time.

The payment page, the background worker and a second copy of the site may all look at the
same trade. Whoever takes the lease does the work, and the others leave it alone.
"""
import secrets
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from .errors import LightningError

LEASE = timedelta(minutes=3)
# A step can lead straight to the next one, for example from paid to locked.
MAX_STEPS = 4
FREE = {'lease': '', 'busy_until': None}


def new_lease():
    return {'lease': secrets.token_hex(8), 'busy_until': timezone.now() + LEASE}


def advance(record, handlers):
    """Run the handler of the record's status until nothing changes. Returns False if someone else is on it.

    A handler may raise LightningError when something does not answer. Nothing is lost then,
    and the same step runs again later.
    """
    row = type(record).objects.filter(pk=record.pk)
    mine = new_lease()
    if not row.filter(Q(busy_until=None) | Q(busy_until__lt=timezone.now())).update(**mine):
        record.refresh_from_db()
        return False
    try:
        record.refresh_from_db()
        for _step in range(MAX_STEPS):
            before = record.status
            if before not in handlers:
                break
            handlers[before](record)
            if record.status == before:
                break
    finally:
        if row.filter(lease=mine['lease']).update(**FREE):
            record.lease, record.busy_until = '', None
    return True


def save(record, **changes):
    """Save only these fields, and only while the trade is still ours and where we left it.

    Someone else may have taken over after a very slow answer. Saving is refused then, and so
    whatever would have come after it, such as sending the item a second time.
    """
    if 'error' in changes:
        changes['error'] = changes['error'][:255]
    if not type(record).objects.filter(pk=record.pk, lease=record.lease, status=record.status).update(
        **changes, updated_at=timezone.now(),
    ):
        raise LightningError('This trade has moved on in the meantime.')
    for name, value in changes.items():
        setattr(record, name, value)
