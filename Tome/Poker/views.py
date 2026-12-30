import logging

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from Casino.age import adults_only
from Lucky import holdem
from Lucky.models import House
from Lucky.proof import coins
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required

from . import engine, services
from .models import PokerHandRecord, PokerTable


logger = logging.getLogger(__name__)

# Best first, with an example of each.
HAND_RANKINGS = (
    ('Straight flush', 'Five in a row of one suit', '9H 8H 7H 6H 5H'),
    ('Four of a kind', 'Four cards of the same rank', 'QC QD QH QS 7D'),
    ('Full house', 'Three of a kind and a pair', 'KC KD KS 4H 4C'),
    ('Flush', 'Five cards of one suit', 'AS JS 8S 6S 2S'),
    ('Straight', 'Five in a row', 'TD 9C 8H 7S 6D'),
    ('Three of a kind', 'Three cards of the same rank', '7C 7D 7S KH 2C'),
    ('Two pairs', 'Two cards of one rank and two of another', 'JD JS 5C 5H AC'),
    ('Pair', 'Two cards of the same rank', 'AD AC 9H 6S 3D'),
    ('High card', 'None of these, so the highest card counts', 'AH QD 9S 6C 3H'),
)


def _whole(raw):
    try:
        return int(str(raw or '').strip())
    except ValueError:
        return None


def _this_table(request):
    return get_object_or_404(PokerTable, pk=request.resolver_match.kwargs['table_id'])


@login_required
def new_table(request):
    """Open a free table."""
    if request.method == 'POST':
        try:
            # An old page can still ask for an entry in EVR.
            if str(request.POST.get('entry_evr') or '0').strip() != '0':
                raise services.PokerError("Tables with an entry in EVR aren't opened any more. This one would be free.")
            table = services.open_table(
                request.user,
                request.POST.get('name'),
                _whole(request.POST.get('seat_count')),
                _whole(request.POST.get('turn_seconds')),
                request.POST.get('lucky_text'),
            )
            return redirect('poker_table', table_id=table.pk)
        except ValueError as exc:
            messages.error(request, str(exc))
        except Exception:
            logger.exception('A poker table could not be opened.')
            messages.error(request, 'The table could not be opened. Look at your games in the arcade before you try again.')
    return render(request, 'poker/new.html', {
        'turn_choices': services.TURN_CHOICES,
        'seat_choices': range(2, services.MAX_SEATS + 1),
        'chosen': {
            'name': request.POST.get('name', ''),
            'seat_count': _whole(request.POST.get('seat_count')) or services.MAX_SEATS,
            'turn_seconds': _whole(request.POST.get('turn_seconds')) or 30,
            'lucky_text': request.POST.get('lucky_text', ''),
        },
    })


@login_required
@require_POST
@adults_only
def new_house_table(request, house_id):
    """Open a table in a casino, with a buy-in in its chips. The form is on the floor of the casino."""
    house = get_object_or_404(House.objects.here().exclude(status=House.STATUS_FAILED), pk=house_id)
    try:
        table = services.open_table(
            request.user, request.POST.get('name'), _whole(request.POST.get('seat_count')),
            _whole(request.POST.get('turn_seconds')) or 30, house=house, buy_in=request.POST.get('buy_in'),
        )
    except ValueError as exc:
        messages.error(request, str(exc))
        return redirect(f'{reverse("lucky_pages", args=[house.pk])}#holdem')
    return redirect('poker_table', table_id=table.pk)


@login_required
@never_cache
@require_GET
def table(request, table_id):
    get_object_or_404(PokerTable, pk=table_id)
    services.refresh(table_id)
    table = PokerTable.objects.select_related('host', 'winner', 'escrow_address', 'house').get(pk=table_id)
    view = services.table_view(table, request.user)
    seats = list(table.seats.filter(left_at__isnull=True).select_related('player'))
    quibs = holdem.quibs_at(table, [seat.player for seat in seats])
    for seat in seats:
        seat.quib = quibs.get(seat.player_id)
    standings = sorted(seats, key=lambda seat: seat.place or 0) if table.status == PokerTable.STATUS_FINISHED else []
    records = table.hand_records.order_by('number') if table.finished_at else []
    if table.house_id:
        coin, stake = table.house.coin_name, holdem.buy_in_of(table)
    else:
        coin, stake = 'test EVR' if table.network_mode == 'testnet' else 'EVR', table.entry_evr
    return render(request, 'poker/table.html', {
        'table': table,
        'is_here': table.network_mode == get_current_network_mode(),
        'coin': coin,
        'unit': services.unit_of(table),
        'stake': stake,
        'pot': stake * len(seats),
        'quibs': quibs,
        'full_pot': stake * table.seat_count,
        'shares': [(seat, coins(seat.paid_sats)) for seat in seats if seat.paid_sats],
        'view': view,
        'seats': seats,
        'my_seat': next((seat for seat in seats if seat.player_id == request.user.pk), None),
        'my_left_seats': table.seats.filter(player=request.user, left_at__isnull=False),
        'free_seats': table.seat_count - len(seats),
        'standings': standings,
        'records': records,
        'rankings': _rankings(),
        'share_url': request.build_absolute_uri(request.path),
    })


def _rankings():
    return [(name, meaning, _cards(example.split())) for name, meaning, example in HAND_RANKINGS]


def _cards(cards):
    return [services.card_view(card) for card in cards]


@login_required
@never_cache
@require_GET
def state(request, table_id):
    get_object_or_404(PokerTable, pk=table_id)
    services.refresh(table_id)
    return _table_json(request, table_id, _whole(request.GET.get('version')))


def _table_json(request, table_id, known_version=None, error=''):
    table = PokerTable.objects.select_related('host', 'winner').get(pk=table_id)
    view = services.table_view(table, request.user)
    if known_version == table.version and not error:
        view = {'unchanged': True, 'version': table.version, 'seconds_left': view['seconds_left']}
    return JsonResponse({'table': view, 'error': error})


def _change(request, table_id, change, success=''):
    """Run a change that was asked for with an ordinary form, then show the table."""
    get_object_or_404(PokerTable, pk=table_id)
    try:
        change()
        if success:
            messages.success(request, success)
    except ValueError as exc:
        messages.error(request, str(exc))
    except Exception:
        logger.exception('A change to poker table %s failed.', table_id)
        messages.error(request, 'That did not work. Please try again in a moment.')
    return redirect('poker_table', table_id=table_id)


@login_required
def join(request, table_id):
    """Take a seat. Whoever puts something in is asked about their age first."""
    return (_join if _this_table(request).is_free else adults_only(_join))(request, table_id)


@password_required(
    'pay the entry', recent_ok=True,
    when=lambda request: _this_table(request).entry_evr,
    summarize=lambda request: f'Entry: {_this_table(request).entry_evr.normalize():f} EVR',
)
def _join(request, table_id):
    if request.method != 'POST':
        return redirect('poker_table', table_id=table_id)
    return _change(
        request, table_id, lambda: services.join_table(request.user, table_id, request.POST.get('lucky_text')),
    )


@login_required
@require_POST
def leave(request, table_id):
    return _change(
        request, table_id, lambda: services.leave_table(request.user, table_id), 'You left the table.',
    )


@login_required
@require_POST
def close(request, table_id):
    return _change(
        request, table_id, lambda: services.cancel_table(request.user, table_id), 'The table is closed.',
    )


@login_required
@require_POST
def start(request, table_id):
    return _change(request, table_id, lambda: services.start_table(request.user, table_id))


@login_required
@require_POST
def act(request, table_id):
    get_object_or_404(PokerTable, pk=table_id)
    error = ''
    try:
        services.act(
            request.user, table_id, _whole(request.POST.get('turn')),
            request.POST.get('action'), _whole(request.POST.get('amount')),
        )
    except services.PokerError as exc:
        error = str(exc)
    return _table_json(request, table_id, error=error)


@login_required
@require_POST
def back(request, table_id):
    get_object_or_404(PokerTable, pk=table_id)
    error = ''
    try:
        services.come_back(request.user, table_id)
    except services.PokerError as exc:
        error = str(exc)
    return _table_json(request, table_id, error=error)


@login_required
@require_GET
def hand(request, table_id, number):
    """The record of one hand. Hidden until the game is over, because it shows folded cards."""
    record = get_object_or_404(PokerHandRecord.objects.select_related('table__house'), table_id=table_id, number=number)
    if record.table.finished_at is None:
        raise Http404
    previous = PokerHandRecord.objects.filter(table_id=table_id, number=number - 1).first()
    names = dict(record.table.seats.filter(left_at__isnull=True).values_list('player_id', 'player__username'))
    board = record.detail['board']
    players = []
    for player in record.detail['players']:
        cards = player['cards']
        score = engine.best_hand(cards + board)[0]
        players.append({
            'name': names.get(player['id'], 'Someone'),
            'cards': _cards(cards),
            'folded': player['folded'],
            'hand': engine.describe_score(score),
            'start': player['start'],
            'end': player['end'],
            'change': player['end'] - player['start'],
        })
    streets = []
    for street in engine.STREETS:
        actions = [entry for entry in record.detail['actions'] if entry['street'] == street]
        if actions:
            streets.append((
                {'preflop': 'Before the flop'}.get(street, street.capitalize()),
                services.action_lines(actions, names),
            ))
    return render(request, 'poker/hand.html', {
        'record': record,
        'table': record.table,
        'unit': services.unit_of(record.table),
        'players': players,
        'board': _cards(board),
        'streets': streets,
        'checks': services.verify_record(record, previous),
        'previous': previous,
        'next': PokerHandRecord.objects.filter(table_id=table_id, number=number + 1).first(),
    })
