"""Entry payments, refunds and prizes for paid poker tables, in EVR.

Two rules keep anyone from being paid twice. A payment's transaction id is saved
before it is sent, so an unknown outcome is looked up and never guessed. And a refund
or prize spends exactly the entry payments it returns, so the network itself refuses a
second one.
"""

import logging
from datetime import timedelta
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from Listings.dec_service import (
    _ensure_external_address,
    _ensure_system_user,
    _ensure_wallet,
    _next_external_index,
    _primary_address_and_wif,
    _wallet_for,
)
from Wallet.rpc import (
    RPC,
    TRANSACTION_ABSENT,
    TRANSACTION_FOUND,
    BroadcastUncertain,
    _estimate_signed_tx_size_bytes,
    _evr_output_value,
    _resolve_fee_satoshis,
    _satoshis_to_evr,
    _to_satoshis,
    create_raw_evr_transaction,
    create_raw_transaction,
    lookup_transaction,
    sign_raw_transaction,
    signed_transaction_id,
    submit_signed_transaction,
)

from Tome.rpc_client import using_network_mode

from .models import PokerSeat, PokerTable


logger = logging.getLogger(__name__)

CONFIRMATIONS = 1
# How long to keep looking for a payment whose outcome is unknown before asking a person.
GIVE_UP_AFTER = timedelta(hours=1)
# Long enough for the request that is sending the payment to finish.
STILL_SENDING = timedelta(minutes=5)
# How long a sent refund or prize is watched, in case the network loses it.
WATCH_TIME = timedelta(days=3)


class EntryNotSent(Exception):
    """The network certainly does not have this entry payment."""


def new_escrow_address(network):
    """A fresh address of the site's own wallet that holds one table's entries."""
    wallet = _ensure_wallet(_ensure_system_user())
    with using_network_mode(network):
        return _ensure_external_address(wallet, network, _next_external_index(wallet, network))


# ---------- Entries ----------

def prepare_entry(player, table):
    """Build and sign an entry payment without sending it."""
    with using_network_mode(table.network_mode):
        address, wif = _primary_address_and_wif(player, table.network_mode)
        payment = create_raw_evr_transaction(
            from_address=address,
            to_address=table.escrow_address.address,
            amount_evr=table.entry_evr,
        )
        signed = sign_raw_transaction(payment['raw_tx'], wif_keys=[wif])
        return {'address': address, 'signed': signed, 'txid': signed_transaction_id(signed)}


def send_entry(seat, signed):
    """Send a signed entry once. Raises EntryNotSent only when it definitely was not sent."""
    seats = PokerSeat.objects.filter(pk=seat.pk, entry_status=PokerSeat.ENTRY_SENDING)
    try:
        with using_network_mode(seat.table.network_mode):
            submit_signed_transaction(signed)
    except BroadcastUncertain:
        logger.warning('Entry payment %s for seat %s has an unknown outcome.', seat.entry_txid, seat.pk)
        seats.update(entry_status=PokerSeat.ENTRY_CHECK)
        return
    except Exception as exc:
        raise EntryNotSent(str(exc)) from exc
    seats.update(entry_status=PokerSeat.ENTRY_SENT)


def _received_output(txid, address, amount_evr):
    """The output that pays exactly amount_evr to address, once the payment is confirmed."""
    data = RPC.getrawtransaction(txid, True)
    if not isinstance(data, dict) or str(data.get('txid') or '').lower() != txid.lower():
        return None
    if int(data.get('confirmations') or 0) < CONFIRMATIONS:
        return None
    for output in data.get('vout') or []:
        script = output.get('scriptPubKey') or {}
        addresses = script.get('addresses') or [script.get('address')]
        if (
            script.get('type') == 'pubkeyhash'
            and addresses == [address]
            and Decimal(str(output.get('value'))) == amount_evr
        ):
            return int(output['n'])
    logger.error('Payment %s does not pay %s EVR to %s.', txid, amount_evr, address)
    return None


def _check_entries(table):
    now = timezone.now()
    waiting = table.seats.filter(entry_status__in=(
        PokerSeat.ENTRY_SENDING, PokerSeat.ENTRY_CHECK, PokerSeat.ENTRY_SENT,
    ))
    for seat in waiting:
        row = PokerSeat.objects.filter(pk=seat.pk, entry_status=seat.entry_status)
        if seat.entry_status == PokerSeat.ENTRY_SENDING and seat.joined_at > now - STILL_SENDING:
            continue
        # A refund with an unknown outcome is marked for checking too. It is handled below.
        if seat.refund_txid:
            continue
        if seat.entry_status != PokerSeat.ENTRY_SENT:
            if lookup_transaction(seat.entry_txid) != TRANSACTION_FOUND:
                row.update(entry_status=PokerSeat.ENTRY_CHECK)
                continue
            row.update(entry_status=PokerSeat.ENTRY_SENT)
            row = PokerSeat.objects.filter(pk=seat.pk, entry_status=PokerSeat.ENTRY_SENT)
        try:
            output = _received_output(seat.entry_txid, table.escrow_address.address, table.entry_evr)
        except Exception as exc:
            logger.info('Entry %s is not visible yet (%s).', seat.entry_txid, type(exc).__name__)
            if seat.joined_at < now - GIVE_UP_AFTER and lookup_transaction(seat.entry_txid) == TRANSACTION_ABSENT:
                row.update(entry_status=PokerSeat.ENTRY_CHECK)
            continue
        if output is not None:
            row.update(entry_status=PokerSeat.ENTRY_CONFIRMED, entry_output=output)


# ---------- Paying out ----------

def _prepare_payout(seats, address, escrow):
    """Sign a payment of these seats' whole entries, less the network fee, to one address."""
    inputs = [{'txid': seat.entry_txid, 'vout': seat.entry_output} for seat in seats]
    total = _to_satoshis(seats[0].table.entry_evr) * len(seats)
    fee = _resolve_fee_satoshis(None, len(inputs), 1)
    while True:
        if total <= fee:
            raise ValueError('The entries are worth less than the network fee.')
        amount = _satoshis_to_evr(total - fee)
        raw = create_raw_transaction(inputs, {address: _evr_output_value(amount)})
        needed = _resolve_fee_satoshis(
            None, len(inputs), 1, tx_size_bytes=_estimate_signed_tx_size_bytes(raw, len(inputs)),
        )
        if needed <= fee:
            break
        fee = needed
    wif = str(escrow.wif or '').strip() or _wallet_for(escrow.wallet, escrow.network_mode).get_wif_for_address(escrow.address)
    signed = sign_raw_transaction(raw, wif_keys=[wif])
    return {'signed': signed, 'txid': signed_transaction_id(signed), 'amount': amount}


def _refund(seat, table):
    payout = _prepare_payout([seat], seat.entry_address, table.escrow_address)
    due = PokerSeat.objects.filter(pk=seat.pk, entry_status=PokerSeat.ENTRY_REFUND_DUE)
    if not due.update(
        entry_status=PokerSeat.ENTRY_REFUNDING, refund_txid=payout['txid'], refund_sent_at=timezone.now(),
    ):
        return
    sending = PokerSeat.objects.filter(
        pk=seat.pk, entry_status=PokerSeat.ENTRY_REFUNDING, refund_txid=payout['txid'],
    )
    try:
        submit_signed_transaction(payout['signed'])
    except BroadcastUncertain:
        logger.warning('Refund %s has an unknown outcome.', payout['txid'])
        return
    except Exception:
        # Definitely not sent, so it can be tried again.
        sending.update(entry_status=PokerSeat.ENTRY_REFUND_DUE, refund_txid='', refund_sent_at=None)
        raise
    sending.update(entry_status=PokerSeat.ENTRY_REFUNDED)


def _pay_prize(table):
    seats = list(table.seats.filter(left_at__isnull=True).select_related('table'))
    winner = next(seat for seat in seats if seat.player_id == table.winner_id)
    if any(seat.entry_status != PokerSeat.ENTRY_CONFIRMED or seat.entry_output is None for seat in seats):
        raise ValueError('An entry for this table is not confirmed.')
    payout = _prepare_payout(seats, winner.entry_address, table.escrow_address)
    due = PokerTable.objects.filter(pk=table.pk, prize_status=PokerTable.PRIZE_DUE)
    if not due.update(
        prize_status=PokerTable.PRIZE_SENDING, prize_txid=payout['txid'], prize_evr=payout['amount'],
        prize_sent_at=timezone.now(),
    ):
        return
    sending = PokerTable.objects.filter(
        pk=table.pk, prize_status=PokerTable.PRIZE_SENDING, prize_txid=payout['txid'],
    )
    try:
        submit_signed_transaction(payout['signed'])
    except BroadcastUncertain:
        logger.warning('Prize %s has an unknown outcome.', payout['txid'])
        return
    except Exception:
        sending.update(prize_status=PokerTable.PRIZE_DUE, prize_txid='', prize_sent_at=None)
        raise
    sending.update(prize_status=PokerTable.PRIZE_PAID, payment_error='')


def _check_sent_payouts(table):
    """Settle refunds and prizes that were being sent when something went wrong."""
    now = timezone.now()
    refunds = table.seats.exclude(refund_txid='').filter(
        entry_status__in=(PokerSeat.ENTRY_REFUNDING, PokerSeat.ENTRY_CHECK),
    )
    for seat in refunds:
        row = PokerSeat.objects.filter(pk=seat.pk, entry_status=seat.entry_status, refund_txid=seat.refund_txid)
        if lookup_transaction(seat.refund_txid) == TRANSACTION_FOUND:
            row.update(entry_status=PokerSeat.ENTRY_REFUNDED)
        elif seat.refund_sent_at < now - GIVE_UP_AFTER:
            row.update(entry_status=PokerSeat.ENTRY_CHECK)
    if table.prize_txid and table.prize_status in (PokerTable.PRIZE_SENDING, PokerTable.PRIZE_CHECK):
        row = PokerTable.objects.filter(pk=table.pk, prize_status=table.prize_status, prize_txid=table.prize_txid)
        if lookup_transaction(table.prize_txid) == TRANSACTION_FOUND:
            row.update(prize_status=PokerTable.PRIZE_PAID, payment_error='')
        elif table.prize_sent_at < now - GIVE_UP_AFTER:
            row.update(prize_status=PokerTable.PRIZE_CHECK)


def tables_with_open_payments():
    """Paid tables where a payment is still to be confirmed, returned or paid out."""
    return PokerTable.objects.filter(entry_evr__gt=0).filter(
        Q(prize_status__in=(PokerTable.PRIZE_DUE, PokerTable.PRIZE_SENDING, PokerTable.PRIZE_CHECK))
        | Q(seats__entry_status__in=(
            PokerSeat.ENTRY_SENDING, PokerSeat.ENTRY_SENT, PokerSeat.ENTRY_CHECK,
            PokerSeat.ENTRY_REFUND_DUE, PokerSeat.ENTRY_REFUNDING,
        ))
        | Q(status=PokerTable.STATUS_CONFIRMING)
    ).distinct()


def _recently_sent():
    now = timezone.now()
    return now - WATCH_TIME, now - GIVE_UP_AFTER


def tables_to_check():
    """Tables with open payments, and those whose refund or prize was sent a short while ago."""
    recently = _recently_sent()
    watched = PokerTable.objects.filter(entry_evr__gt=0).filter(
        Q(prize_status=PokerTable.PRIZE_PAID, prize_sent_at__range=recently)
        | Q(seats__entry_status=PokerSeat.ENTRY_REFUNDED, seats__refund_sent_at__range=recently)
    )
    return PokerTable.objects.filter(
        Q(pk__in=tables_with_open_payments().values('pk')) | Q(pk__in=watched.values('pk')),
    )


def _send_lost_payouts_again(table):
    """A refund or prize the network lost is due again. It spends the same entries, so it can't be paid twice."""
    recently = _recently_sent()
    for seat in table.seats.filter(entry_status=PokerSeat.ENTRY_REFUNDED, refund_sent_at__range=recently):
        if lookup_transaction(seat.refund_txid) == TRANSACTION_ABSENT:
            PokerSeat.objects.filter(
                pk=seat.pk, entry_status=PokerSeat.ENTRY_REFUNDED, refund_txid=seat.refund_txid,
            ).update(entry_status=PokerSeat.ENTRY_REFUND_DUE, refund_txid='', refund_sent_at=None)
    if table.prize_status == PokerTable.PRIZE_PAID and recently[0] <= table.prize_sent_at <= recently[1]:
        if lookup_transaction(table.prize_txid) == TRANSACTION_ABSENT:
            PokerTable.objects.filter(
                pk=table.pk, prize_status=PokerTable.PRIZE_PAID, prize_txid=table.prize_txid,
            ).update(prize_status=PokerTable.PRIZE_DUE, prize_txid='', prize_sent_at=None)
            table.prize_status = PokerTable.PRIZE_DUE


def move_payments_on(table_id):
    """Check, refund and pay whatever this table is waiting for. Safe to run at any time.

    Returns a description of what went wrong, or an empty string.
    """
    table = PokerTable.objects.select_related('escrow_address__wallet').get(pk=table_id)
    if table.is_free:
        return ''
    errors = []
    with using_network_mode(table.network_mode):
        _check_entries(table)
        _check_sent_payouts(table)
        _send_lost_payouts_again(table)
        owed_back = Q(left_at__isnull=False)
        if table.status == PokerTable.STATUS_CANCELLED:
            owed_back = Q()
        table.seats.filter(owed_back, entry_status=PokerSeat.ENTRY_CONFIRMED).update(
            entry_status=PokerSeat.ENTRY_REFUND_DUE,
        )
        for seat in table.seats.filter(entry_status=PokerSeat.ENTRY_REFUND_DUE).select_related('table'):
            try:
                _refund(seat, table)
            except Exception as exc:
                logger.warning('Refund for seat %s was not sent: %s', seat.pk, exc)
                errors.append(f'Refund for seat {seat.pk}: {exc}')
        if table.status == PokerTable.STATUS_FINISHED and table.prize_status == PokerTable.PRIZE_DUE:
            try:
                _pay_prize(table)
            except Exception as exc:
                logger.warning('Prize for table %s was not sent: %s', table.pk, exc)
                errors.append(f'Prize: {exc}')
    if errors:
        PokerTable.objects.filter(pk=table.pk).update(payment_error='\n'.join(errors)[:2000])
    return '; '.join(errors)


# ---------- For the person who runs the site ----------

def retry_checked_payouts(table_id):
    """Try refunds and prizes marked for checking again, if the network does not have them.

    The new payment spends the same entries, so it cannot pay twice even if the old one appears later.
    """
    table = PokerTable.objects.get(pk=table_id)
    retried = 0
    with using_network_mode(table.network_mode):
        for seat in table.seats.exclude(refund_txid='').filter(entry_status=PokerSeat.ENTRY_CHECK):
            if lookup_transaction(seat.refund_txid) == TRANSACTION_ABSENT:
                retried += PokerSeat.objects.filter(
                    pk=seat.pk, entry_status=PokerSeat.ENTRY_CHECK, refund_txid=seat.refund_txid,
                ).update(entry_status=PokerSeat.ENTRY_REFUND_DUE, refund_txid='', refund_sent_at=None)
        if table.prize_status == PokerTable.PRIZE_CHECK and lookup_transaction(table.prize_txid) == TRANSACTION_ABSENT:
            retried += PokerTable.objects.filter(
                pk=table.pk, prize_status=PokerTable.PRIZE_CHECK, prize_txid=table.prize_txid,
            ).update(prize_status=PokerTable.PRIZE_DUE, prize_txid='', prize_sent_at=None)
    return retried


def release_missing_entry(seat_id):
    """Give up on an entry payment that the network does not have."""
    seat = PokerSeat.objects.get(pk=seat_id)
    if seat.entry_status != PokerSeat.ENTRY_CHECK or seat.refund_txid:
        raise ValueError('This entry is not waiting to be checked.')
    with using_network_mode(seat.table.network_mode):
        if lookup_transaction(seat.entry_txid) != TRANSACTION_ABSENT:
            raise ValueError('The network may still have this payment, so it cannot be released.')
    updated = PokerSeat.objects.filter(pk=seat.pk, entry_status=PokerSeat.ENTRY_CHECK, refund_txid='').update(
        entry_status=PokerSeat.ENTRY_FAILED, left_at=seat.left_at or timezone.now(),
    )
    if not updated:
        raise ValueError('This entry has just changed. Look again.')
