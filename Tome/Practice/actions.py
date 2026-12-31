"""Send practice transactions, and settle afterwards whether they went through."""
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import timedelta

from django.db import IntegrityError, transaction
from django.db.models import CharField, Value
from django.db.models.functions import Cast, Concat
from django.utils import timezone

from Tome.rpc_client import assert_broadcast_allowed, get_current_network_mode
from Wallet.rpc import (
    TRANSACTION_ABSENT,
    BroadcastUncertain,
    TransactionRejected,
    lookup_transaction,
    submit_signed_transaction,
)

from .chain import PracticeError, confirmations, explain
from .models import ChainAction

logger = logging.getLogger(__name__)

# Long enough for the request that is sending a transaction to finish.
STILL_SENDING = timedelta(minutes=2)
REFRESH_LIMIT = 10
# kind -> what to undo in the database when a transaction never happened.
_undo = {}


def undo_for(kind):
    """Register how to take back what perform() recorded for this kind of action."""
    def register(function):
        _undo[kind] = function
        return function
    return register


def perform(user, kind, summary, build, *, details=None, record=None):
    """Sign, save and send one transaction. Returns its ChainAction.

    build: an AtomicTransaction.
    record: called with the action to save what goes with it, before anything is sent.

    Raises PracticeError when nothing was sent. An action returned with STATUS_SENDING
    may or may not have reached the network. refresh_actions() finds out later.

    For someone from another copy of the site, a Prepared comes back, and nothing is saved or
    sent before they have signed (elsewhere.py).
    """
    try:
        assert_broadcast_allowed('sendrawtransaction', get_current_network_mode())
        built = build.build()
    except PracticeError:
        raise
    except Exception as exc:
        logger.info('Practice %s was not built: %s', kind, exc)
        raise PracticeError(explain(exc)) from exc
    if 'signed' not in built:
        return Prepared(built['raw'], built['keys'], lambda signed, txid: _send(
            user, kind, summary, {'signed': signed, 'txid': txid, 'fee': built['fee']}, details, record,
        ))
    return _send(user, kind, summary, built, details, record)


@dataclass(frozen=True)
class Prepared:
    """A transaction that still needs the signature of someone from another copy of the site."""

    raw: str
    keys: list = field(repr=False)
    send: Callable = field(repr=False)


def _send(user, kind, summary, built, details, record):
    """The part of perform() after signing."""
    try:
        with transaction.atomic():
            # Trying again after a refusal can sign the very same transaction. The refused
            # one never happened, so it gives up its id.
            ChainAction.objects.filter(txid=built['txid'], status=ChainAction.STATUS_FAILED).update(
                txid=Concat(Value('failed-'), Cast('pk', CharField())),
            )
            if ChainAction.objects.filter(txid=built['txid']).exists():
                raise PracticeError('This was already sent. Look at your history before trying again.')
            action = ChainAction.objects.create(
                user=user, kind=kind, summary=summary[:255], details=details or {},
                txid=built['txid'], signed_tx=built['signed'], fee_evr=built['fee'],
            )
            if record:
                record(action)
    except IntegrityError as exc:
        # Two identical submissions at the same moment, or a name that was just taken.
        logger.info('Practice %s was not saved: %s', kind, exc)
        raise PracticeError('Someone was just ahead of you. Look again and retry.') from exc

    try:
        submit_signed_transaction(built['signed'])
    except BroadcastUncertain:
        logger.warning('Practice %s %s has an unknown outcome.', kind, action.txid)
        return action
    except Exception as exc:
        logger.info('Practice %s %s was refused: %s', kind, action.txid, exc)
        fail_action(action, str(exc))
        raise PracticeError(explain(exc)) from exc

    ChainAction.objects.filter(pk=action.pk, status=ChainAction.STATUS_SENDING).update(status=ChainAction.STATUS_SENT)
    action.status = ChainAction.STATUS_SENT
    return action


def fail_action(action, reason):
    """Mark an action that certainly did not happen, and take back its records."""
    with transaction.atomic():
        changed = ChainAction.objects.filter(
            pk=action.pk, status__in=ChainAction.OPEN_STATUSES,
        ).update(status=ChainAction.STATUS_FAILED, error=reason[:2000], updated_at=timezone.now())
        if changed and action.kind in _undo:
            _undo[action.kind](action)


def refresh_actions(user=None, limit=REFRESH_LIMIT):
    """Ask the node about unfinished actions. Safe to run at any time.

    A transaction the node has lost is sent again. The same signed bytes can never
    happen twice, and a definite refusal proves that it will not happen at all.
    """
    # Without its bytes it still waits for signatures (Frontier/guards.py), and nothing was sent.
    waiting = ChainAction.objects.here().filter(status__in=ChainAction.OPEN_STATUSES).exclude(signed_tx='').order_by('id')
    if user is not None:
        waiting = waiting.filter(user=user)
    for action in waiting[:limit]:
        count = confirmations(action.txid)
        if count is not None:
            status = ChainAction.STATUS_CONFIRMED if count > 0 else ChainAction.STATUS_SENT
            ChainAction.objects.filter(pk=action.pk, status__in=ChainAction.OPEN_STATUSES).update(
                status=status, updated_at=timezone.now(),
            )
            continue
        if action.created_at > timezone.now() - STILL_SENDING:
            continue
        if lookup_transaction(action.txid) != TRANSACTION_ABSENT:
            # The node did not answer. Later ones would only wait as long again.
            break
        try:
            submit_signed_transaction(action.signed_tx)
        except TransactionRejected as exc:
            fail_action(action, str(exc))
        except Exception as exc:
            logger.info('Practice action %s could not be sent again: %s', action.txid, exc)
