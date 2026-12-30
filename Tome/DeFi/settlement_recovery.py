"""Finish or unwind atomic swaps whose settlement was interrupted."""

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from Tome.rpc_client import RPC, using_network_mode
from Wallet.rpc import (
    TRANSACTION_ABSENT,
    TRANSACTION_FOUND,
    BroadcastUncertain,
    TransactionRejected,
    is_already_accepted_rejection,
    lookup_transaction,
    submit_signed_transaction,
    test_mempool_accept_signed_transaction,
)

from .models import P2PSwapTransaction, SwapFundingLock, SwapOffer


logger = logging.getLogger(__name__)

RESULT_COMPLETED = 'completed'
RESULT_RELEASED = 'released'
RESULT_UNKNOWN = 'unknown'
RESULT_NEEDS_REBROADCAST = 'needs_rebroadcast'
RESULT_NEEDS_OPERATOR = 'needs_operator'
RESULT_UNCHANGED = 'unchanged'

_SPENT_INPUT_REASONS = ('missing-inputs', 'missing inputs', 'bad-txns-inputs-missingorspent')


def complete_swap_settlement(offer_id, txid):
    """Record a settled swap. Returns the offer, or None if it was already resolved."""
    with transaction.atomic():
        offer = SwapOffer.objects.select_for_update().select_related(
            'initiator',
            'counterparty',
        ).get(pk=offer_id)
        if offer.status != 'settling':
            return None

        offer.status = 'completed'
        offer.settlement_txid = txid
        offer.settlement_error = ''
        offer.settlement_signed_tx = ''
        offer.save(update_fields=[
            'status',
            'settlement_txid',
            'settlement_error',
            'settlement_signed_tx',
            'updated_at',
        ])
        SwapFundingLock.objects.filter(swap_offer=offer, status='locked').update(
            status='consumed',
            released_at=timezone.now(),
        )
        P2PSwapTransaction.objects.get_or_create(
            swap_offer=offer,
            defaults={
                'initiator': offer.initiator,
                'counterparty': offer.counterparty,
                'initiator_token': offer.offer_token,
                'initiator_amount': offer.offer_amount,
                'counterparty_token': offer.request_token,
                'counterparty_amount': offer.request_amount,
                'tx_hash': txid,
            },
        )
    return offer


def release_swap_settlement(offer_id, *, error, started_at=None):
    """Return an unsettled swap to the market. Returns None if it moved on.

    Pass started_at to act only on that settlement attempt, not a later one.
    """
    with transaction.atomic():
        offer = SwapOffer.objects.select_for_update().get(pk=offer_id)
        if offer.status != 'settling':
            return None
        if started_at is not None and offer.settlement_started_at != started_at:
            return None

        offer.status = 'pending'
        if offer.settlement_offer_was_public:
            offer.counterparty = None
        offer.settlement_offer_was_public = False
        offer.settlement_error = str(error)
        offer.settlement_temp_txid = ''
        offer.settlement_signed_tx = ''
        offer.settlement_started_at = None
        offer.save(update_fields=[
            'status',
            'counterparty',
            'settlement_offer_was_public',
            'settlement_error',
            'settlement_temp_txid',
            'settlement_signed_tx',
            'settlement_started_at',
            'updated_at',
        ])
        SwapFundingLock.objects.filter(swap_offer=offer, status='locked').update(
            status='released',
            released_at=timezone.now(),
        )
    return offer


def _record_event(offer, stage, *, payer, txid='', details=None, publish=False):
    from .message_channels import record_atomic_swap_stage_event

    try:
        record_atomic_swap_stage_event(
            offer,
            stage=stage,
            actor_username='settlement-recovery',
            payer=payer,
            txid=txid,
            details=details,
            # Publishing an event is itself a chain transaction.
            should_broadcast=None if publish else False,
        )
    except Exception:
        logger.exception('Unable to record %s for swap offer %s', stage, offer.pk)


def _complete(offer, txid, publish):
    completed = complete_swap_settlement(offer.pk, txid)
    if completed is None:
        return RESULT_UNCHANGED
    _record_event(
        completed,
        'settlement_broadcasted',
        payer=offer.counterparty,
        txid=txid,
        details={'status': 'completed', 'source': 'settlement_recovery'},
        # A buyer on another copy of DeFi Tome can't pay for a record here.
        publish=publish and offer.counterparty is not None,
    )
    return RESULT_COMPLETED


def _release(offer, error, publish):
    released = release_swap_settlement(
        offer.pk,
        error=error,
        started_at=offer.settlement_started_at,
    )
    if released is None:
        return RESULT_UNCHANGED
    # Releasing can clear the counterparty, but it was still their attempt.
    _record_event(
        released, 'settlement_build_failed', payer=offer.counterparty, details={'error': error},
        publish=publish and offer.counterparty is not None,
    )
    return RESULT_RELEASED


def _node_is_synced():
    """A node that is still catching up reports live inputs as missing."""
    try:
        info = RPC.getblockchaininfo()
        return (
            isinstance(info, dict)
            and info.get('initialblockdownload') is False
            and int(info['blocks']) >= int(info['headers'])
        )
    except Exception:
        return False


def _inputs_are_gone(exc):
    reason = exc.reason.lower()
    return any(marker in reason for marker in _SPENT_INPUT_REASONS)


def _recover_offer(offer, *, rebroadcast, rebroadcast_after, publish):
    if not offer.settlement_temp_txid and not offer.settlement_signed_tx:
        return _release(offer, 'Settlement stopped before the swap was signed.', publish)

    txid = offer.settlement_temp_txid
    presence = lookup_transaction(txid)
    if presence == TRANSACTION_FOUND:
        return _complete(offer, txid, publish)
    if not offer.settlement_signed_tx:
        # Offers from before signed transactions were kept have nothing to check.
        return RESULT_NEEDS_OPERATOR
    if presence != TRANSACTION_ABSENT:
        return RESULT_UNKNOWN

    started_at = offer.settlement_started_at
    may_send = rebroadcast and started_at is not None and started_at >= rebroadcast_after
    try:
        if may_send:
            return _complete(offer, submit_signed_transaction(offer.settlement_signed_tx), publish)
        test_mempool_accept_signed_transaction(offer.settlement_signed_tx)
    except BroadcastUncertain:
        return RESULT_UNKNOWN
    except TransactionRejected as exc:
        if is_already_accepted_rejection(exc):
            return _complete(offer, txid, publish)
        if not _inputs_are_gone(exc):
            return RESULT_NEEDS_OPERATOR
        if not _node_is_synced():
            return RESULT_UNKNOWN
        return _release(offer, f'Settlement can no longer confirm: {exc}', publish)
    except Exception as exc:
        logger.warning('Unable to check settlement for swap offer %s: %s', offer.pk, exc)
        return RESULT_UNKNOWN

    if started_at is None or started_at < rebroadcast_after:
        return RESULT_NEEDS_OPERATOR
    return RESULT_NEEDS_REBROADCAST


def recover_swap_settlements(
    *,
    network_mode=None,
    limit=200,
    min_age_minutes=10,
    rebroadcast=False,
    max_rebroadcast_age_hours=24,
):
    """Check interrupted settlements and return [(offer_id, result), ...]."""
    now = timezone.now()
    offers = SwapOffer.objects.filter(
        status='settling',
        updated_at__lte=now - timedelta(minutes=max(0, min_age_minutes)),
    ).order_by('updated_at', 'id')
    if network_mode:
        offers = offers.filter(network_mode=network_mode)

    results = []
    for offer in offers[:max(1, int(limit))]:
        with using_network_mode(offer.network_mode):
            try:
                result = _recover_offer(
                    offer,
                    rebroadcast=rebroadcast,
                    rebroadcast_after=now - timedelta(hours=max(0, max_rebroadcast_age_hours)),
                    publish=rebroadcast,
                )
            except Exception:
                logger.exception('Recovery failed for swap offer %s', offer.pk)
                result = RESULT_UNKNOWN
        results.append((offer.pk, result))
    return results


def release_offer_by_operator(offer_id):
    """Release one settling offer after an operator has checked it by hand."""
    offer = SwapOffer.objects.get(pk=offer_id)
    if offer.status != 'settling':
        raise ValueError(f'Swap offer {offer_id} is {offer.status}, not settling.')

    with using_network_mode(offer.network_mode):
        if offer.settlement_signed_tx:
            presence = lookup_transaction(offer.settlement_temp_txid)
            if presence == TRANSACTION_FOUND:
                raise ValueError(
                    f'Transaction {offer.settlement_temp_txid} is on the network. '
                    'Run the command without --release-offer to complete the swap.'
                )
            if presence != TRANSACTION_ABSENT:
                raise ValueError('The node cannot confirm that the transaction is absent, so nothing was changed.')
        return _release(offer, 'Released by an operator after manual review.', publish=False)
