"""One player's own numbers on the active network. Show them only to that player."""

from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from django.db.models import Count, F, FloatField, Q, Sum
from django.db.models.functions import Cast
from django.urls import reverse

from Listings.models import DecPokerHand
from Lucky.games import BY_SLUG
from Lucky.models import Round
from Lucky.proof import coins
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
    """Seats at games that are over: won by somebody, or left by everybody so that the pot was shared."""
    return PokerSeat.objects.filter(
        Q(table__status=PokerTable.STATUS_FINISHED)
        | Q(table__status=PokerTable.STATUS_CANCELLED, table__started_at__isnull=False, table__buy_in_sats__gt=0),
        player=user, left_at=None, table__network_mode=get_current_network_mode(),
    ).select_related('table__house')


def _entry_and_prize(seat):
    """What a seat cost and what it brought, in EVR or in the chips of the table's casino."""
    if seat.table.buy_in_sats:
        return coins(seat.table.buy_in_sats), coins(seat.paid_sats)
    entry = seat.table.entry_evr if seat.entry_status in PokerSeat.SPENT_STATUSES else Decimal('0')
    prize = seat.table.prize_evr if seat.table.winner_id == seat.player_id else Decimal('0')
    return entry, prize


def holdem_stats(user):
    """Games of all kinds together, and what was paid and won for each coin on its own."""
    played = won = 0
    entries = prizes = Decimal('0')
    chips = defaultdict(lambda: [Decimal('0'), Decimal('0')])
    for seat in _finished_seats(user):
        entry, prize = _entry_and_prize(seat)
        played += 1
        won += seat.table.winner_id == user.pk
        if seat.table.buy_in_sats:
            chips[seat.table.house.coin_name][0] += entry
            chips[seat.table.house.coin_name][1] += prize
        else:
            entries += entry
            prizes += prize
    return {
        'played': played,
        'won': won,
        'win_percent': _percent(won, played),
        'evr_entries': entries,
        'evr_prizes': prizes,
        'evr_net': prizes - entries,
        'chips': [
            {'coin': coin, 'entries': paid, 'prizes': back, 'net': back - paid} for coin, (paid, back) in sorted(chips.items())
        ],
    }


def _rounds(user):
    return Round.objects.filter(seat__user=user, seat__house__network_mode=get_current_network_mode(), is_done=True)


def casino_stats(user):
    """Casino games for each coin that was bet. Different coins are never added up."""
    rounds = _rounds(user).annotate(
        worth=Cast('staked_sats', FloatField()) * Cast('rate', FloatField()),
    )
    in_chips = Q(machine=None) | Q(machine__coin=F('seat__house__coin'))
    rows = rounds.order_by().values(coin=F('seat__house__coin_name')).annotate(
        played=Count('id'), won=Count('id', filter=Q(paid_sats__gt=F('worth') + 1)), staked=Sum('staked_sats'),
        paid=Sum('paid_sats', filter=in_chips), jackpots=Sum('jackpot_sats'),
    ).order_by('coin')
    others = defaultdict(list)
    for coin, name, sats in rounds.exclude(in_chips).filter(paid_sats__gt=0).order_by().values_list(
        'seat__house__coin_name', 'machine__coin_name',
    ).annotate(sum=Sum('paid_sats')).order_by('machine__coin_name'):
        others[coin].append((name, coins(sats)))
    return [{
        'coin': row['coin'], 'played': row['played'], 'won': row['won'], 'lost': row['played'] - row['won'],
        'win_percent': _percent(row['won'], row['played']),
        'bet': coins(row['staked']), 'back': coins(row['paid'] or 0), 'net': coins((row['paid'] or 0) - row['staked']),
        'others': others[row['coin']], 'jackpots': coins(row['jackpots'] or 0),
    } for row in rows]


def _round_row(one):
    paid = one.paid_sats / Fraction(one.rate)
    result = 'Won' if paid > one.staked_sats else 'Even' if paid == one.staked_sats else 'Lost'
    return {
        'when': one.created_at,
        'game': one.machine.title if one.machine else BY_SLUG[one.game].name,
        'kind': one.seat.house.title,
        'url': reverse('lucky_round', args=[one.pk]),
        'result': result,
        'won': result == 'Won',
        'paid': coins(one.staked_sats),
        'paid_unit': one.seat.house.coin_name,
        'prize': coins(one.paid_sats),
        'prize_unit': one.paid_coin_name,
        'jackpot': coins(one.jackpot_sats or 0),
    }


def _game_result(seat, won):
    if won:
        return 'Won'
    if seat.table.status == PokerTable.STATUS_CANCELLED:
        return 'Shared'
    return f'Place {seat.place}' if seat.place else 'Lost'


def recent_history(user):
    """The latest rounds, hands and finished games of all kinds, newest first."""
    history = [_round_row(one) for one in _rounds(user).select_related('seat__house', 'machine').order_by('-created_at')[:HISTORY_LENGTH]]
    history += [
        {
            'when': hand.created_at,
            'game': hand.game_instance.title,
            'kind': 'Dealer',
            'url': reverse('dec_poker_hand_verify', args=[hand.pk]),
            'result': 'Won' if hand.result == DecPokerHand.RESULT_WIN else 'Lost',
            'won': hand.result == DecPokerHand.RESULT_WIN,
            'paid': hand.wager_evr,
            'paid_unit': 'EVR',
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
        unit = seat.table.house.coin_name if seat.table.buy_in_sats else 'EVR'
        history.append({
            'when': seat.table.finished_at,
            'game': seat.table.name,
            'kind': "Hold'em",
            'url': reverse('poker_table', args=[seat.table_id]),
            'result': _game_result(seat, won),
            'won': won,
            'paid': entry,
            'paid_unit': unit,
            'prize': prize,
            'prize_unit': unit,
        })
    return sorted(history, key=lambda row: row['when'], reverse=True)[:HISTORY_LENGTH]
