"""Public rankings. Everything here can be read by anyone, so it holds only names and counts."""

from datetime import timedelta

from django.db.models import Count, F, FloatField, Max, Q
from django.db.models.functions import Cast
from django.utils import timezone

from Listings.models import DecPokerHand
from Lucky.models import Round
from Poker.models import PokerSeat, PokerTable
from Tome.rpc_client import get_current_network_mode


BOARD_LENGTH = 20
PERIODS = ('week', 'last_week', 'all')


def week_start(now=None):
    """Weeks run from Monday 00:00 UTC."""
    now = now or timezone.now()
    return (now - timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)


def period_bounds(period, now=None):
    """Start and end of a period; None means open."""
    start = week_start(now)
    return {
        'week': (start, None),
        'last_week': (start - timedelta(days=7), start),
        'all': (None, None),
    }[period]


def _in_period(field, period):
    start, end = period_bounds(period)
    condition = Q()
    if start:
        condition &= Q(**{f'{field}__gte': start})
    if end:
        condition &= Q(**{f'{field}__lt': end})
    return condition


def _public_players(rows, player='player'):
    return rows.filter(**{f'{player}__is_active': True}).exclude(**{f'{player}__casino_settings__hide_from_leaderboard': True})


def _ranked(rows, tie_fields):
    """Number the rows. Players who are equal on every ranking field share a place."""
    ranked, previous, place = [], None, 0
    for index, row in enumerate(rows, start=1):
        key = tuple(row[field] for field in tie_fields)
        if key != previous:
            place, previous = index, key
        ranked.append({**row, 'place': place})
    return ranked


def dealer_board(period, network=None, length=BOARD_LENGTH):
    """Most hands won in the dealer game, which has ended. Equal wins: fewer hands played comes first."""
    rows = _public_players(DecPokerHand.objects.filter(
        _in_period('created_at', period),
        settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLED,
        game_instance__network_mode=network or get_current_network_mode(),
    )).order_by().values('player_id', name=F('player__username')).annotate(
        won=Count('id', filter=Q(result=DecPokerHand.RESULT_WIN)),
        played=Count('id'),
    ).filter(won__gt=0).order_by('-won', 'played', 'name')[:length]
    return _ranked(rows, ('won', 'played'))


def holdem_board(period, network=None, length=BOARD_LENGTH):
    """Most Hold'em games won. Equal wins: more paid wins, then fewer games played, comes first."""
    is_win = Q(table__winner=F('player'))
    rows = _public_players(PokerSeat.objects.filter(
        _in_period('table__finished_at', period),
        table__status=PokerTable.STATUS_FINISHED,
        table__network_mode=network or get_current_network_mode(),
    )).order_by().values('player_id', name=F('player__username')).annotate(
        won=Count('id', filter=is_win),
        paid_won=Count('id', filter=is_win & (Q(table__entry_evr__gt=0) | Q(table__buy_in_sats__gt=0))),
        played=Count('id'),
    ).filter(won__gt=0).order_by('-won', '-paid_won', 'played', 'name')[:length]
    return _ranked(rows, ('won', 'paid_won', 'played'))


def casino_board(period, network=None, length=BOARD_LENGTH):
    """The biggest single win in casino games, as a multiple of its bet. Equal: fewer rounds played comes first.

    Every casino has a coin of its own, so amounts can't be compared, and the most rounds won would only say who bets
    most. Guests from other copies of the site have no name here. A win in another coin is measured at the rate of its machine.
    """
    multiple = Cast('paid_sats', FloatField()) / Cast('staked_sats', FloatField()) / Cast('rate', FloatField())
    rows = _public_players(Round.objects.filter(
        _in_period('created_at', period), is_done=True, staked_sats__gt=0, seat__user__isnull=False,
        seat__house__network_mode=network or get_current_network_mode(),
    ), 'seat__user').annotate(multiple=multiple).order_by().values(player_id=F('seat__user_id'), name=F('seat__user__username')).annotate(
        best=Max('multiple'), won=Count('id', filter=Q(multiple__gt=1.000001)), played=Count('id'),
    ).filter(won__gt=0).order_by('-best', 'played', 'name')[:length]
    # To two digits, because that is what people see: whoever looks equal shares a place.
    rounded = sorted(({**row, 'best': round(row['best'], 2)} for row in rows), key=lambda row: (-row['best'], row['played'], row['name']))
    return _ranked(rounded, ('best', 'played'))
