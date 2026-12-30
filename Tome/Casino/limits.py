"""Player-set spending limits, checked before every bet or entry payment.

How simultaneous bets are kept under one cap: check_spend takes the database's
write lock, counts what was spent, and leaves a short-lived reservation for the
new payment. A second bet therefore sees the first one even before it is recorded.
The caller gives the reservation back with release_spend, once the bet is in the
records or was refused.

What remains:
- A bet recorded more than RESERVATION_SECONDS after its check is not seen in between.
- If the app stops before release_spend, the amount counts until the reservation runs out.
- Call check_spend once per payment and outside any transaction. Inside one, the
  reservation is invisible to others until that transaction ends.
"""

from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from Listings.models import DecPokerHand
from Lucky.models import Transfer
from Poker.models import PokerSeat
from Practice.models import ChainAction
from Tome.rpc_client import get_current_network_mode

from .models import PlayerSettings, SpendReservation


CAP_WINDOW = timedelta(hours=24)
RAISE_WAIT = timedelta(hours=24)
RESERVATION_SECONDS = 60
MAX_CAP = Decimal('1000000000')

BREAKS = {
    'day': ('1 day', timedelta(days=1)),
    'week': ('1 week', timedelta(days=7)),
    'month': ('1 month', timedelta(days=30)),
}

SPENT_HAND_STATUSES = (
    DecPokerHand.SETTLEMENT_STATUS_ACCEPTED,
    DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE,
    DecPokerHand.SETTLEMENT_STATUS_SETTLING,
    DecPokerHand.SETTLEMENT_STATUS_SETTLED,
    DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED,
)
PAID_DOUBLE_STATUSES = (
    DecPokerHand.PAYMENT_SENDING,
    DecPokerHand.PAYMENT_SENT,
    DecPokerHand.PAYMENT_UNCERTAIN,
)


class SpendingLimitReached(ValueError):
    """The player's own limit or break forbids this payment. The message is shown to them."""


def format_time(moment):
    return f'{moment:%b} {moment.day}, {moment:%H:%M} UTC'


def format_evr(amount):
    return f'{amount:,.8f}'.rstrip('0').rstrip('.')


def _locked_settings(user):
    """Get the player's settings. Call inside a transaction, before reading anything else."""
    # Writing first makes SQLite hand out its single write lock, which select_for_update does not.
    if not PlayerSettings.objects.filter(user=user).update(updated_at=timezone.now()):
        PlayerSettings.objects.get_or_create(user=user)
    return PlayerSettings.objects.select_for_update().get(user=user)


def _apply_due_raise(player, now):
    if player.raise_at and player.raise_at <= now:
        player.daily_cap_evr = player.next_cap_evr
        player.next_cap_evr = player.raise_at = None


def _counted_payments(user, now):
    """What counts against the cap right now, as (time, amount), oldest first."""
    since = now - CAP_WINDOW
    # Test coins never use up a limit for real ones.
    network = get_current_network_mode()
    counted = [
        # The second bet of a double counts from the moment it is being paid.
        (created_at, opening * 2 if double_status in PAID_DOUBLE_STATUSES else wager)
        for created_at, wager, opening, double_status in DecPokerHand.objects.filter(
            player=user, game_instance__network_mode=network, created_at__gt=since, settlement_status__in=SPENT_HAND_STATUSES,
        ).values_list('created_at', 'wager_evr', 'opening_wager_evr', 'double_status')
    ]
    counted += PokerSeat.objects.filter(
        player=user, table__network_mode=network, joined_at__gt=since, table__entry_evr__gt=0, entry_status__in=PokerSeat.SPENT_STATUSES,
    ).values_list('joined_at', 'table__entry_evr')
    # What went into a casino, not each bet there: chips are bet again and again.
    counted += [
        (created_at, evr) for created_at, evr in Transfer.objects.filter(
            kind=Transfer.KIND_BUY, seat__user=user, house__network_mode=network, created_at__gt=since,
        ).exclude(action__status=ChainAction.STATUS_FAILED).values_list('created_at', 'evr')
    ]
    # The same, at a casino on another copy of this site.
    counted += [
        (created_at, Decimal(details['evr'])) for created_at, details in ChainAction.objects.filter(
            kind='casino_elsewhere', user=user, network_mode=network, created_at__gt=since,
        ).exclude(status=ChainAction.STATUS_FAILED).values_list('created_at', 'details')
    ]
    counted += SpendReservation.objects.filter(
        user=user, created_at__gt=now - timedelta(seconds=RESERVATION_SECONDS),
    ).values_list('created_at', 'amount_evr')
    return sorted(counted)


def check_break(user):
    """Raise SpendingLimitReached while the player takes a break from betting."""
    until = PlayerSettings.objects.filter(user=user).values_list('break_until', flat=True).first()
    if until and until > timezone.now():
        raise SpendingLimitReached(f'You are taking a break from betting until {format_time(until)}. Free games are still open.')


def is_adult(user):
    """Whether the player confirmed once that they are 18 or older."""
    return PlayerSettings.objects.filter(user=user, adult_since__isnull=False).exists()


def confirm_adult(user):
    if not is_adult(user):
        PlayerSettings.objects.update_or_create(user=user, defaults={'adult_since': timezone.now()})


def check_adult(user):
    if not is_adult(user):
        raise SpendingLimitReached('Confirm first that you are 18 or older. Games with bets are only for adults.')


def check_player(user):
    """Raise SpendingLimitReached for someone who may not bet at all right now, whatever the amount."""
    check_adult(user)
    check_break(user)


def check_spend(user, amount_evr):
    """Raise SpendingLimitReached when paying amount_evr now would break the player's limits.

    Returns a reservation, or None. Hand it to release_spend once the payment is recorded or refused.
    """
    amount = Decimal(str(amount_evr))
    if amount <= 0:
        return None
    check_adult(user)
    with transaction.atomic():
        player = _locked_settings(user)
        now = timezone.now()
        _apply_due_raise(player, now)
        if player.break_until and player.break_until > now:
            raise SpendingLimitReached(
                f'You are taking a break from betting until {format_time(player.break_until)}. '
                'Free games are still open.'
            )
        cap = player.daily_cap_evr
        if cap is None:
            return None
        if amount > cap:
            raise SpendingLimitReached(
                f'This is more than your daily limit of {format_evr(cap)} EVR. Choose a smaller amount.'
            )
        counted = _counted_payments(user, now)
        spent = sum((paid for _moment, paid in counted), Decimal('0'))
        if spent + amount > cap:
            raise SpendingLimitReached(
                f'Your daily limit is {format_evr(cap)} EVR and you have '
                f'{format_evr(max(cap - spent, Decimal("0")))} EVR left. '
                f'You can spend {format_evr(amount)} EVR again on {format_time(_time_with_room(counted, spent, cap, amount))}.'
            )
        SpendReservation.objects.filter(user=user, created_at__lte=now - timedelta(seconds=RESERVATION_SECONDS)).delete()
        return SpendReservation.objects.create(user=user, amount_evr=amount, created_at=now)


def release_spend(reservation):
    if reservation is not None:
        SpendReservation.objects.filter(pk=reservation.pk).delete()


def _time_with_room(counted, spent, cap, amount):
    for moment, paid in counted:
        spent -= paid
        if spent + amount <= cap:
            break
    # Times are shown to the minute, so round up.
    return moment + CAP_WINDOW + timedelta(minutes=1)


def limits_for(user):
    """The player's limits as they apply now, for showing on a page."""
    player = PlayerSettings.objects.filter(user=user).first() or PlayerSettings(user=user)
    now = timezone.now()
    _apply_due_raise(player, now)
    cap = player.daily_cap_evr
    spent = sum((paid for _moment, paid in _counted_payments(user, now)), Decimal('0'))
    return {
        'cap': cap,
        'spent': spent,
        'left': None if cap is None else max(cap - spent, Decimal('0')),
        'next_cap': player.next_cap_evr,
        'raise_at': player.raise_at,
        'break_until': player.break_until if player.break_until and player.break_until > now else None,
        'hidden': player.hide_from_leaderboard,
    }


def parse_cap(raw_value):
    """Read a limit typed by a person. Empty means no limit."""
    text = str(raw_value or '').strip().replace(',', '')
    if not text:
        return None
    try:
        cap = Decimal(text)
    except InvalidOperation:
        raise ValueError('Enter your limit as a number, for example 25.') from None
    if not cap.is_finite() or not 0 < cap <= MAX_CAP:
        raise ValueError('Your limit must be more than 0 EVR. To stop betting, take a break instead.')
    if cap != cap.quantize(Decimal('0.00000001')):
        raise ValueError('Use at most 8 digits after the decimal point.')
    return cap


def set_daily_cap(user, cap):
    """Lower the limit now, or start the wait for a higher one. Returns when a higher one starts."""
    with transaction.atomic():
        player = _locked_settings(user)
        now = timezone.now()
        _apply_due_raise(player, now)
        current = player.daily_cap_evr
        is_looser = current is not None and (cap is None or cap > current)
        if not is_looser:
            player.daily_cap_evr = cap
            player.next_cap_evr = player.raise_at = None
        elif player.raise_at is None or player.next_cap_evr != cap:
            player.next_cap_evr = cap
            player.raise_at = now + RAISE_WAIT
        player.save()
        return player.raise_at


def take_break(user, length):
    """Stop all paid play for a while. A running break can only be made longer."""
    if length not in BREAKS:
        raise ValueError('Choose how long your break should be.')
    with transaction.atomic():
        player = _locked_settings(user)
        until = timezone.now() + BREAKS[length][1]
        if player.break_until and player.break_until >= until:
            raise ValueError(
                f'Your break already lasts until {format_time(player.break_until)} and cannot be made shorter.'
            )
        player.break_until = until
        player.save()
        return until


def set_hidden(user, hidden):
    with transaction.atomic():
        player = _locked_settings(user)
        player.hide_from_leaderboard = hidden
        player.save()
