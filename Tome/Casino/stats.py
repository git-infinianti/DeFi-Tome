"""One player's own numbers on the active network. Show them only to that player."""

from collections import defaultdict
from decimal import Decimal

from Listings.models import DecPokerHand
from Poker.models import PokerSeat, PokerTable
from Tome.rpc_client import get_current_network_mode


HISTORY_LENGTH = 20


def _percent(part, whole):
    return round(part / whole * 100) if whole else None


def _streaks(results):
    """Current and best run of wins, from results in the order they happened."""
    current = best = 0
    for won in results:
        current = current + 1 if won else 0
        best = max(best, current)
    return current, best


def _hands(user):
    return DecPokerHand.objects.filter(player=user, game_instance__network_mode=get_current_network_mode())


def dealer_stats(user):
    hands = _hands(user)
    settled = hands.filter(settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLED)
    results, evr_bet, prizes = [], Decimal('0'), defaultdict(Decimal)
    # Added up here because SQLite adds decimals as rounded floats.
    for result, wager, asset, reward in settled.order_by('created_at', 'id').values_list(
        'result', 'wager_evr', 'reward_asset_name', 'reward_amount',
    ):
        results.append(result == DecPokerHand.RESULT_WIN)
        evr_bet += wager
        if reward > 0:
            prizes[asset] += reward
    current, best = _streaks(results)
    return {
        'played': len(results),
        'won': sum(results),
        'win_percent': _percent(sum(results), len(results)),
        'current_streak': current,
        'best_streak': best,
        'evr_bet': evr_bet,
        'prizes': sorted(prizes.items()),
        'unfinished': hands.filter(
            settlement_status=DecPokerHand.SETTLEMENT_STATUS_RECONCILIATION_REQUIRED,
        ).count(),
    }


def _finished_seats(user):
    return PokerSeat.objects.filter(
        player=user, table__status=PokerTable.STATUS_FINISHED, table__network_mode=get_current_network_mode(),
    ).select_related('table')


def _entry_and_prize(seat):
    entry = seat.table.entry_evr if seat.entry_status in PokerSeat.SPENT_STATUSES else Decimal('0')
    prize = seat.table.prize_evr if seat.table.winner_id == seat.player_id else Decimal('0')
    return entry, prize


def holdem_stats(user):
    played = won = 0
    entries = prizes = Decimal('0')
    for seat in _finished_seats(user):
        entry, prize = _entry_and_prize(seat)
        played += 1
        won += seat.table.winner_id == user.pk
        entries += entry
        prizes += prize
    return {
        'played': played,
        'won': won,
        'win_percent': _percent(won, played),
        'evr_entries': entries,
        'evr_prizes': prizes,
        'evr_net': prizes - entries,
    }


def recent_history(user):
    """The latest hands and finished games of both kinds, newest first."""
    history = [
        {
            'when': hand.created_at,
            'game': hand.game_instance.title,
            'kind': 'Dealer',
            'hand_id': hand.pk,
            'table_id': None,
            'result': 'Won' if hand.result == DecPokerHand.RESULT_WIN else 'Lost',
            'won': hand.result == DecPokerHand.RESULT_WIN,
            'paid': hand.wager_evr,
            'prize': hand.reward_amount,
            'prize_unit': hand.reward_asset_name,
        }
        for hand in _hands(user).filter(
            settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLED,
        ).select_related('game_instance').order_by('-created_at')[:HISTORY_LENGTH]
    ]
    for seat in _finished_seats(user).filter(table__finished_at__isnull=False).order_by('-table__finished_at')[:HISTORY_LENGTH]:
        entry, prize = _entry_and_prize(seat)
        won = seat.table.winner_id == user.pk
        history.append({
            'when': seat.table.finished_at,
            'game': seat.table.name,
            'kind': "Hold'em",
            'hand_id': None,
            'table_id': seat.table_id,
            'result': 'Won' if won else f'Place {seat.place}' if seat.place else 'Lost',
            'won': won,
            'paid': entry,
            'prize': prize,
            'prize_unit': 'EVR',
        })
    return sorted(history, key=lambda row: row['when'], reverse=True)[:HISTORY_LENGTH]
