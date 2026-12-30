import logging
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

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


def _entry(raw):
    """One of the listed entries, or -1 for anything else a form could send."""
    try:
        entry = Decimal(str(raw or '0').strip())
    except InvalidOperation:
        return Decimal('-1')
    return entry if entry.is_finite() and entry in services.ENTRY_CHOICES else Decimal('-1')


def _whole(raw):
    try:
        return int(str(raw or '').strip())
    except ValueError:
        return None


def _entry_summary(request):
    return f"Entry: {_entry(request.POST.get('entry_evr')):f} EVR"


def _this_table(request):
    return get_object_or_404(PokerTable, pk=request.resolver_match.kwargs['table_id'])


@login_required
@password_required(
    'pay the entry', recent_ok=True,
    when=lambda request: _entry(request.POST.get('entry_evr')) != 0, summarize=_entry_summary,
)
def new_table(request):
    if request.method == 'POST':
        try:
            table = services.open_table(
                request.user,
                request.POST.get('name'),
                _whole(request.POST.get('seat_count')),
                _entry(request.POST.get('entry_evr')),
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
        'entry_choices': services.ENTRY_CHOICES,
        'turn_choices': services.TURN_CHOICES,
        'seat_choices': range(2, services.MAX_SEATS + 1),
        'chosen': {
            'name': request.POST.get('name', ''),
            'seat_count': _whole(request.POST.get('seat_count')) or services.MAX_SEATS,
            'entry_evr': _entry(request.POST.get('entry_evr')),
            'turn_seconds': _whole(request.POST.get('turn_seconds')) or 30,
            'lucky_text': request.POST.get('lucky_text', ''),
        },
    })


@login_required
@never_cache
@require_GET
def table(request, table_id):
    get_object_or_404(PokerTable, pk=table_id)
    services.refresh(table_id)
    table = PokerTable.objects.select_related('host', 'winner', 'escrow_address').get(pk=table_id)
    view = services.table_view(table, request.user)
    seats = list(table.seats.filter(left_at__isnull=True).select_related('player'))
    standings = sorted(seats, key=lambda seat: seat.place or 0) if table.status == PokerTable.STATUS_FINISHED else []
    records = table.hand_records.order_by('number') if standings else []
    return render(request, 'poker/table.html', {
        'table': table,
        'is_here': table.network_mode == get_current_network_mode(),
        'coin': 'test EVR' if table.network_mode == 'testnet' else 'EVR',
        'view': view,
        'seats': seats,
        'my_seat': next((seat for seat in seats if seat.player_id == request.user.pk), None),
        'my_left_seats': table.seats.filter(player=request.user, left_at__isnull=False),
        'free_seats': table.seat_count - len(seats),
        'prize_total': table.entry_evr * len(seats),
        'standings': standings,
        'records': records,
        'rankings': _rankings(),
        'share_url': request.build_absolute_uri(request.path),
    })


def _rankings():
    return [(name, meaning, _tag_cards(example.split())) for name, meaning, example in HAND_RANKINGS]


def _tag_cards(cards):
    """Cards as the playing_card template tag takes them."""
    return [{'rank': '10' if card[0] == 'T' else card[0], 'suit': card[1]} for card in cards]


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
@password_required(
    'pay the entry', recent_ok=True,
    when=lambda request: not _this_table(request).is_free,
    summarize=lambda request: f'Entry: {_this_table(request).entry_evr.normalize():f} EVR',
)
def join(request, table_id):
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
    record = get_object_or_404(PokerHandRecord.objects.select_related('table'), table_id=table_id, number=number)
    if record.table.status != PokerTable.STATUS_FINISHED:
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
            'cards': _tag_cards(cards),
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
        'players': players,
        'board': _tag_cards(board),
        'streets': streets,
        'checks': services.verify_record(record, previous),
        'previous': previous,
        'next': PokerHandRecord.objects.filter(table_id=table_id, number=number + 1).first(),
    })
