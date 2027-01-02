"""Opening, joining and playing Hold'em tables.

Every change starts by raising the table's version. That takes the database's write
lock before anything is read, so two requests can never act on the same position, and
a move names the turn it was made for, so a stale page or a double click is refused.
Payments are never sent while that lock is held.

New tables stand in a casino and are played for its chips (Lucky.holdem). Older ones can be free.
Tables with entries in EVR are not opened any more. Those that exist finish and pay.
"""

import hashlib
import json
import logging
import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Count, F, Max, Q
from django.utils import timezone

from Casino.limits import check_player, check_spend, release_spend
from Listings.dec_display import card_name
from Lucky import holdem
from Tome.rpc_client import get_current_network_mode
from Wallet.rpc import InsufficientSpendableBalance

from . import engine, payments
from .models import PokerHandRecord, PokerSeat, PokerTable


logger = logging.getLogger(__name__)

MAX_SEATS = 6
TURN_CHOICES = (20, 30, 60)
STARTING_CHIPS = 1000
MAX_OPEN_SEATS = 3
WAITING_LIMIT = timedelta(hours=24)

# After this many missed turns in a row the clock stops waiting for someone.
AWAY_AFTER = 2
AWAY_SECONDS = 1
PAUSE_AFTER_FOLD = 4
PAUSE_AFTER_SHOWDOWN = 9
PAYMENT_CHECK_SECONDS = 15
FACES = {'J': 'knight', 'Q': 'queen', 'K': 'king'}
# Bounds the work of one call. A game where everyone has left finishes well within it.
MAX_STEPS = 5000

OPEN_STATUSES = (PokerTable.STATUS_WAITING, PokerTable.STATUS_CONFIRMING, PokerTable.STATUS_PLAYING)


class PokerError(ValueError):
    """Something the player can't do. The message is shown to them."""


# ---------- Locking ----------

def _lock(table_id):
    """Take the write lock and return the table as it is now. Call inside a transaction."""
    if not PokerTable.objects.filter(pk=table_id).update(version=F('version') + 1):
        raise PokerError("That table doesn't exist.")
    return PokerTable.objects.select_related('escrow_address', 'house').get(pk=table_id)


def _seated(table):
    return list(table.seats.filter(left_at__isnull=True).select_related('player').order_by('position'))


def _seat_of(table, user):
    return table.seats.filter(player=user, left_at__isnull=True).first()


# ---------- Before the game ----------

def _new_commitment(state):
    seed = secrets.token_hex(32)
    state['next_seed'] = seed
    state['next_hash'] = hashlib.sha256(seed.encode('utf-8')).hexdigest()


def _refuse_too_many_games(user):
    if PokerSeat.objects.filter(
        player=user, left_at__isnull=True, table__status__in=OPEN_STATUSES, place__isnull=True,
    ).count() >= MAX_OPEN_SEATS:
        raise PokerError(f'You can be in {MAX_OPEN_SEATS} games at once. Finish or leave one first.')


def open_table(host, name, seat_count, turn_seconds=30, lucky_text='', *, house, buy_in):
    """Open a table in a casino and take its first seat. Each player buys in with so many chips."""
    holdem.require_open(house)
    return _new_table(
        host, name, seat_count, turn_seconds, lucky_text, house=house, buy_in_sats=holdem.read_buy_in(house, buy_in),
    )


def _new_table(host, name, seat_count, turn_seconds=30, lucky_text='', **stake):
    name = ' '.join(str(name or '').split())[:60] or f"{host.username}'s table"[:60]
    if seat_count not in range(2, MAX_SEATS + 1):
        raise PokerError(f'Choose 2 to {MAX_SEATS} seats.')
    if turn_seconds not in TURN_CHOICES:
        raise PokerError('Choose one of the listed turn times.')
    _refuse_too_many_games(host)

    state = {'hand': None, 'timeouts': {}, 'digest': '', 'button': None, 'turn': 0}
    # Published before anyone's lucky text is known, so the site cannot pick a deal to suit it.
    _new_commitment(state)
    table = PokerTable.objects.create(
        name=name, host=host, network_mode=get_current_network_mode(), seat_count=seat_count,
        starting_chips=STARTING_CHIPS, turn_seconds=turn_seconds, state=state, **stake,
    )
    try:
        join_table(host, table.pk, lucky_text)
    except Exception:
        with transaction.atomic():
            _cancel(_lock(table.pk))
        raise
    table.refresh_from_db()
    return table


def _check_can_join(table, user):
    if table.status != PokerTable.STATUS_WAITING:
        raise PokerError('This game has already started or closed.')
    if table.network_mode != get_current_network_mode():
        raise PokerError('This table is on the other network, so nobody can join it now.')
    seats = _seated(table)
    if any(seat.player_id == user.pk for seat in seats):
        raise PokerError('You already have a seat at this table.')
    if len(seats) >= table.seat_count:
        raise PokerError('This table is full.')
    _refuse_too_many_games(user)
    taken = {seat.position for seat in seats}
    return next(position for position in range(table.seat_count) if position not in taken)


def join_table(user, table_id, lucky_text=''):
    """Take a free seat. A paid entry is signed first, recorded with the seat, then sent once."""
    lucky_text = ' '.join(str(lucky_text or '').split())[:64] or user.username[:64]
    table = PokerTable.objects.select_related('escrow_address', 'house').filter(pk=table_id).first()
    if table is None:
        raise PokerError("That table doesn't exist.")
    _check_can_join(table, user)
    if table.house_id:
        check_player(user)
    # Outside any transaction, so that others see the reserved amount.
    reservation = check_spend(user, table.entry_evr)
    try:
        seat, entry = _take_seat(user, table, lucky_text)
    finally:
        # From here on the recorded seat is what counts against the player's limit.
        release_spend(reservation)
    if entry:
        try:
            payments.send_entry(seat, entry['signed'])
        except payments.EntryNotSent as exc:
            with transaction.atomic():
                table = _lock(table_id)
                PokerSeat.objects.filter(pk=seat.pk, entry_status=PokerSeat.ENTRY_SENDING).delete()
                if table.status == PokerTable.STATUS_CONFIRMING:
                    _begin_if_paid(table)
            raise PokerError(f'Your entry was not paid, so you have no seat. {exc}') from exc
    with transaction.atomic():
        table = _lock(table_id)
        if table.status == PokerTable.STATUS_WAITING and len(_seated(table)) == table.seat_count:
            _start(table)
    seat.refresh_from_db()
    return seat


def _take_seat(user, table, lucky_text):
    """Record the seat, with its signed but unsent entry payment."""
    entry = None
    if table.entry_evr:
        try:
            entry = payments.prepare_entry(user, table)
        except InsufficientSpendableBalance as exc:
            raise PokerError(
                f'You need {table.entry_evr.normalize():f} EVR plus a small network fee. {exc}'
            ) from exc

    with transaction.atomic():
        table = _lock(table.pk)
        position = _check_can_join(table, user)
        if table.house_id:
            holdem.buy_in(table, user)
        seat = PokerSeat.objects.create(
            table=table, player=user, position=position, chips=table.starting_chips, lucky_text=lucky_text,
            entry_status=(
                PokerSeat.ENTRY_SENDING if entry else PokerSeat.ENTRY_CHIPS if table.house_id else PokerSeat.ENTRY_FREE
            ),
            entry_txid=entry['txid'] if entry else '',
            entry_address=entry['address'] if entry else '',
        )
    return seat, entry


def leave_table(user, table_id):
    """Give up a seat before the game starts. Chips are back at once, and a paid entry is sent back, less the network fee."""
    with transaction.atomic():
        table = _lock(table_id)
        seat = _seat_of(table, user)
        if seat is None:
            raise PokerError("You don't have a seat at this table.")
        if table.status != PokerTable.STATUS_WAITING:
            raise PokerError("The game has started, so your seat can't be given up.")
        if seat.entry_status == PokerSeat.ENTRY_SENDING:
            raise PokerError('Your entry is still being paid. Try again in a moment.')
        if table.house_id:
            holdem.give_back(table, user)
        if seat.entry_status in (PokerSeat.ENTRY_FREE, PokerSeat.ENTRY_CHIPS):
            seat.delete()
        else:
            seat.left_at = timezone.now()
            seat.save(update_fields=['left_at'])
        others = _seated(table)
        if not others:
            _cancel(table)
        elif table.host_id == user.pk:
            table.host = others[0].player
            table.save(update_fields=['host'])


def cancel_table(user, table_id):
    with transaction.atomic():
        table = _lock(table_id)
        if table.host_id != user.pk:
            raise PokerError('Only the host can close this table.')
        if table.status != PokerTable.STATUS_WAITING:
            raise PokerError("A game that has started can't be closed.")
        if table.seats.filter(entry_status=PokerSeat.ENTRY_SENDING).exists():
            raise PokerError('Someone is paying their entry right now. Try again in a moment.')
        _cancel(table)


def _cancel(table):
    """Close a table whose game never started."""
    if table.house_id:
        for seat in _seated(table):
            holdem.give_back(table, seat.player)
    table.status = PokerTable.STATUS_CANCELLED
    table.finished_at = timezone.now()
    table.turn_deadline = None
    table.save(update_fields=['status', 'finished_at', 'turn_deadline'])


def start_table(user, table_id):
    with transaction.atomic():
        table = _lock(table_id)
        if table.host_id != user.pk:
            raise PokerError('Only the host can start the game.')
        if table.status != PokerTable.STATUS_WAITING:
            raise PokerError('This game has already started or closed.')
        if len(_seated(table)) < 2:
            raise PokerError('Wait for at least one more player.')
        if table.house_id:
            holdem.require_open(table.house)
        if table.seats.filter(entry_status=PokerSeat.ENTRY_SENDING).exists():
            raise PokerError('Someone is paying their entry right now. Try again in a moment.')
        _start(table)


def _start(table):
    if not table.entry_evr:
        _begin_play(table)
        return
    table.status = PokerTable.STATUS_CONFIRMING
    table.save(update_fields=['status'])
    _begin_if_paid(table)


def _begin_if_paid(table):
    seats = _seated(table)
    if len(seats) < 2:
        # An entry fell through, so the table opens up again.
        table.status = PokerTable.STATUS_WAITING
        table.save(update_fields=['status'])
    elif all(seat.entry_status == PokerSeat.ENTRY_CONFIRMED for seat in seats):
        _begin_play(table)


def _begin_play(table):
    table.status = PokerTable.STATUS_PLAYING
    table.started_at = timezone.now()
    # A fair first button, decided by the seed everyone could see the fingerprint of.
    count = len(_seated(table))
    first = int(hashlib.sha256(f"{table.state['next_seed']}:button".encode()).hexdigest(), 16) % count
    table.state['button'] = _seated(table)[first].position
    _deal(table, move_button=False)
    _save_play(table)


# ---------- Playing ----------

def _save_play(table):
    table.save(update_fields=[
        'status', 'state', 'hand_number', 'turn_deadline', 'started_at', 'finished_at',
        'winner', 'prize_evr', 'prize_status',
    ])


def _deal(table, move_button=True):
    state = table.state
    alive = [seat for seat in _seated(table) if seat.chips > 0]
    if move_button:
        state['button'] = next(
            (seat.position for seat in alive if seat.position > state['button']), alive[0].position,
        )
    table.hand_number += 1
    seed, seed_hash = state['next_seed'], state['next_hash']
    # The last hand's moves are mixed in, and nobody could know those when the seed was chosen.
    lucky = '|'.join(seat.lucky_text for seat in _seated(table))
    client_seed = f"{lucky}|{state['digest']}"
    _new_commitment(state)
    state['seed'], state['hash'], state['client_seed'] = seed, seed_hash, client_seed
    button_index = next(index for index, seat in enumerate(alive) if seat.position == state['button'])
    state['hand'] = engine.deal_hand(
        [(seat.player_id, seat.chips) for seat in alive], button_index, table.hand_number, seed, client_seed,
    )
    _after_move(table)


def _is_away(state, player_id):
    return state['timeouts'].get(str(player_id), 0) >= AWAY_AFTER


def _after_move(table):
    """Set the clock for whoever is next, or close the hand."""
    state = table.state
    state['turn'] += 1
    now = timezone.now()
    legal = engine.legal_actions(state['hand'])
    if legal is None:
        _close_hand(table)
    elif _is_away(state, legal['player']):
        table.turn_deadline = now + timedelta(seconds=AWAY_SECONDS)
    else:
        table.turn_deadline = now + timedelta(seconds=table.turn_seconds)


def actions_digest(actions):
    text = json.dumps(actions, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def _close_hand(table):
    state, hand = table.state, table.state['hand']
    seats = {seat.player_id: seat for seat in _seated(table)}
    for player in hand['players']:
        seat = seats[player['id']]
        seat.chips = player['chips']
        seat.save(update_fields=['chips'])
    PokerHandRecord.objects.create(
        table=table, number=hand['number'], rule_version=hand['rules'],
        server_seed_hash=state['hash'], server_seed=state['seed'], client_seed=state['client_seed'],
        detail={
            'button': hand['button'],
            'blinds': [hand['small_blind'], hand['big_blind']],
            'players': [
                {
                    'id': player['id'], 'start': player['start'], 'end': player['chips'],
                    'cards': player['cards'], 'folded': player['folded'],
                }
                for player in hand['players']
            ],
            'board': hand['board'],
            'actions': hand['actions'],
            'pots': hand['pots'],
            'returned': hand['returned'],
            'showdown': hand['showdown'],
        },
    )
    state['digest'] = actions_digest(hand['actions'])

    alive = [seat for seat in seats.values() if seat.chips > 0]
    # Of those out in the same hand, whoever started it with more chips places higher.
    out = sorted((player for player in hand['players'] if not player['chips']), key=lambda player: -player['start'])
    for player in out:
        seat = seats[player['id']]
        seat.place = len(alive) + 1 + sum(other['start'] > player['start'] for other in out)
        seat.save(update_fields=['place'])

    if len(alive) > 1:
        pause = PAUSE_AFTER_SHOWDOWN if hand['showdown'] else PAUSE_AFTER_FOLD
        table.turn_deadline = timezone.now() + timedelta(seconds=pause)
        return
    winner = alive[0]
    winner.place = 1
    winner.save(update_fields=['place'])
    table.winner = winner.player
    table.status = PokerTable.STATUS_FINISHED
    table.finished_at = timezone.now()
    table.turn_deadline = None
    if table.house_id:
        holdem.pay_winner(table, list(seats.values()))
    elif table.entry_evr:
        table.prize_evr = table.entry_evr * len(seats)
        table.prize_status = PokerTable.PRIZE_DUE


def act(user, table_id, turn, action, amount=None):
    """Make a move. turn is the number the page showed when the player decided."""
    with transaction.atomic():
        table = _lock(table_id)
        if table.status != PokerTable.STATUS_PLAYING:
            raise PokerError('This game is not being played now.')
        if turn != table.state['turn']:
            raise PokerError('The table has moved on. Look again before you play.')
        if table.turn_deadline <= timezone.now():
            raise PokerError('Your time ran out.')
        try:
            engine.apply_action(table.state['hand'], user.pk, action, amount)
        except engine.IllegalAction as exc:
            raise PokerError(str(exc)) from exc
        table.state['timeouts'].pop(str(user.pk), None)
        _after_move(table)
        _save_play(table)
    return table


def come_back(user, table_id):
    """Someone who was marked as away is playing again."""
    with transaction.atomic():
        table = _lock(table_id)
        if table.status != PokerTable.STATUS_PLAYING or _seat_of(table, user) is None:
            raise PokerError('You are not in a running game here.')
        if table.state['timeouts'].pop(str(user.pk), None) is None:
            return table
        legal = engine.legal_actions(table.state['hand'])
        if legal and legal['player'] == user.pk:
            table.turn_deadline = timezone.now() + timedelta(seconds=table.turn_seconds)
        _save_play(table)
    return table


def tick(table_id, finish_abandoned=False):
    """Move a table on when a turn or a pause has run out.

    A missed turn is a check when that costs nothing and a fold otherwise. With
    finish_abandoned, a game in which everyone is away is played out at once. A game
    for chips is never decided that way: its pot is shared out instead.
    """
    table = PokerTable.objects.filter(pk=table_id, status=PokerTable.STATUS_PLAYING).first()
    if table is None:
        return False
    abandoned = finish_abandoned and _everyone_away(table)
    if table.turn_deadline > timezone.now() and not abandoned:
        return False
    with transaction.atomic():
        table = _lock(table_id)
        moved = False
        for _step in range(MAX_STEPS):
            if table.status != PokerTable.STATUS_PLAYING:
                break
            if table.house_id and _everyone_away(table):
                _share_out(table)
                moved = True
                break
            if table.turn_deadline > timezone.now() and not (finish_abandoned and _everyone_away(table)):
                break
            _time_out(table)
            moved = True
        if moved:
            _save_play(table)
    return moved


def _everyone_away(table):
    return all(_is_away(table.state, seat.player_id) for seat in _seated(table) if seat.chips > 0)


def _share_out(table):
    """End a game for chips that everyone left. The hand they left doesn't count."""
    seats = _seated(table)
    holdem.share_out(table, seats)
    table.status = PokerTable.STATUS_CANCELLED
    table.finished_at = timezone.now()
    table.turn_deadline = None


def _time_out(table):
    hand = table.state['hand']
    if hand['complete']:
        _deal(table)
        return
    legal = engine.legal_actions(hand)
    key = str(legal['player'])
    table.state['timeouts'][key] = table.state['timeouts'].get(key, 0) + 1
    engine.apply_action(hand, legal['player'], engine.CHECK if legal['can_check'] else engine.FOLD)
    _after_move(table)


# ---------- Payments and housekeeping ----------

def move_payments_on(table_id):
    """Check and send this table's payments, then deal if every entry has arrived."""
    before = _payment_snapshot(table_id)
    problem = payments.move_payments_on(table_id)
    after = _payment_snapshot(table_id)
    if after != before or after[0] == PokerTable.STATUS_CONFIRMING:
        with transaction.atomic():
            table = _lock(table_id)
            if table.status == PokerTable.STATUS_CONFIRMING:
                _begin_if_paid(table)
    return problem


def _payment_snapshot(table_id):
    status, prize = PokerTable.objects.values_list('status', 'prize_status').get(pk=table_id)
    return status, prize, list(PokerSeat.objects.filter(table_id=table_id).values_list('pk', 'entry_status'))


def refresh(table_id):
    """What every look at a table does first: run the clock and, now and then, the payments."""
    tick(table_id)
    now = timezone.now()
    due = payments.tables_to_check().filter(pk=table_id).filter(
        Q(checked_at__isnull=True) | Q(checked_at__lt=now - timedelta(seconds=PAYMENT_CHECK_SECONDS)),
    )
    # Only one of the people watching does the check.
    if due.exists() and PokerTable.objects.filter(pk=table_id).filter(
        Q(checked_at__isnull=True) | Q(checked_at__lt=now - timedelta(seconds=PAYMENT_CHECK_SECONDS)),
    ).update(checked_at=now):
        try:
            move_payments_on(table_id)
        except Exception:
            # The page must still load. The scheduled job tries again.
            logger.exception('Payments for poker table %s could not be checked.', table_id)


def cancel_stale_tables(now=None):
    """Close tables that have waited over a day, so entries go back."""
    cutoff = (now or timezone.now()) - WAITING_LIMIT
    waiting = (PokerTable.STATUS_WAITING, PokerTable.STATUS_CONFIRMING)
    stale = PokerTable.objects.annotate(last_joined=Max('seats__joined_at')).filter(
        Q(status=PokerTable.STATUS_WAITING, created_at__lt=cutoff)
        # A table that filled up late still gets a full day for its entries to confirm.
        | Q(status=PokerTable.STATUS_CONFIRMING, last_joined__lt=cutoff)
    )
    cancelled = 0
    for table_id in stale.values_list('pk', flat=True):
        with transaction.atomic():
            table = _lock(table_id)
            if table.status in waiting:
                _cancel(table)
                cancelled += 1
    return cancelled


# ---------- What people may see ----------

def card_view(card):
    """A card as the pages draw it, from the engine's two letters. face: the dressed quib on a picture card."""
    rank, suit = '10' if card[0] == 'T' else card[0], card[1]
    return {
        'name': card_name({'rank': rank, 'suit': suit}), 'rank': rank, 'suit': suit.lower(), 'face': FACES.get(rank, ''),
    }


def unit_of(table):
    """What the game is counted in. In a casino, chips are something else."""
    return 'points' if table.house_id else 'chips'


def table_view(table, viewer):
    """The table as viewer may see it.

    Built field by field from what is public. Other people's cards appear only at a
    showdown, and the deck and the seeds never do.
    """
    state = table.state
    hand = state.get('hand')
    now = timezone.now()
    seats = _seated(table)
    me = next((seat for seat in seats if seat.player_id == viewer.pk), None)
    players = {player['id']: player for player in hand['players']} if hand else {}
    names = {seat.player_id: seat.player.username for seat in seats}
    legal = engine.legal_actions(hand) if hand and table.status == PokerTable.STATUS_PLAYING else None
    won = _winnings(hand)
    view = {
        'id': table.pk,
        'version': table.version,
        'unit': unit_of(table),
        'status': table.status,
        'turn': state.get('turn', 0),
        'hand_number': table.hand_number,
        'seconds_left': max(0, round((table.turn_deadline - now).total_seconds())) if table.turn_deadline else None,
        'turn_seconds': table.turn_seconds,
        'you': me.player_id if me else None,
        'is_host': bool(me) and table.host_id == viewer.pk,
        'host': table.host.username,
        'seat_count': table.seat_count,
        'fingerprint': state.get('hash') if hand and not hand['complete'] else state.get('next_hash'),
        'seats': [],
        'board': [card_view(card) for card in hand['board']] if hand else [],
        'pot': engine.pot_size(hand) if hand else 0,
        'blinds': [hand['small_blind'], hand['big_blind']] if hand else list(engine.blinds_for_hand(1)),
        'hand_over': bool(hand and hand['complete']),
        'results': _results(hand, names, unit_of(table)),
        'log': _log_lines(hand, names),
        'choices': None,
        'your_hand': '',
        'winner': table.winner.username if table.winner_id else '',
        'prize_evr': format(table.prize_evr.normalize(), 'f') if table.prize_status != PokerTable.PRIZE_NONE else '',
        'prize_status': table.prize_status,
    }
    for seat in seats:
        player = players.get(seat.player_id)
        is_me = seat.player_id == viewer.pk
        shown = bool(player) and (is_me or (hand['showdown'] and not player['folded']))
        view['seats'].append({
            'position': seat.position,
            'player': seat.player_id,
            'name': seat.player.username,
            'is_you': is_me,
            'chips': player['chips'] if player else seat.chips,
            'bet': player['bet'] if player else 0,
            'in_hand': bool(player),
            'folded': bool(player) and player['folded'],
            'all_in': bool(player) and not hand['complete'] and not player['folded'] and player['chips'] == 0,
            'cards': [card_view(card) for card in player['cards']] if shown else None,
            'hand': (
                engine.describe_score(engine.best_hand(player['cards'] + hand['board'])[0])
                if shown and hand['showdown'] and not player['folded'] else ''
            ),
            'won': won.get(seat.player_id, 0),
            'is_button': bool(player) and state['button'] == seat.position,
            'is_turn': bool(legal) and legal['player'] == seat.player_id,
            'away': _is_away(state, seat.player_id) if hand else False,
            'place': seat.place,
            'entry': seat.entry_status,
        })
    if me and me.player_id in players:
        mine = players[me.player_id]
        if not mine['folded']:
            view['your_hand'] = engine.describe_score(engine.best_hand(mine['cards'] + hand['board'])[0])
        if legal and legal['player'] == me.player_id:
            view['choices'] = {**legal, 'pot': view['pot'], 'bet': mine['bet'], 'is_first_bet': hand['current_bet'] == 0}
    return view


def _winnings(hand):
    won = {}
    if hand and hand['complete']:
        for pot in hand['pots']:
            for winner in pot['winners']:
                won[winner['player']] = won.get(winner['player'], 0) + winner['amount']
    return won


def _join_names(names):
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} and {names[-1]}"


def _results(hand, names, unit='chips'):
    """One sentence for each pot of a finished hand."""
    if not hand or not hand['complete']:
        return []
    players = {player['id']: player for player in hand['players']}
    lines = []
    for index, pot in enumerate(hand['pots']):
        winners = [winner['player'] for winner in pot['winners']]
        who = _join_names([names.get(winner, 'Someone') for winner in winners])
        what = f"{pot['amount']:,} {unit}" if index == 0 else f"a side pot of {pot['amount']:,}"
        verb = 'wins' if len(winners) == 1 else 'split'
        if hand['showdown']:
            score = engine.best_hand(players[winners[0]]['cards'] + hand['board'])[0]
            lines.append(f'{who} {verb} {what} with {engine.describe_score(score)}.')
        else:
            lines.append(f'{who} {verb} {what}. Everyone else folded.')
    return lines


ACTION_WORDS = {
    'small_blind': 'puts in the small blind, {}',
    'big_blind': 'puts in the big blind, {}',
    engine.FOLD: 'folds',
    engine.CHECK: 'checks',
    engine.CALL: 'calls {}',
    engine.RAISE: 'raises to {}',
}


def _log_lines(hand, names, limit=8):
    if not hand:
        return []
    return action_lines(hand['actions'], names)[-limit:]


def action_lines(actions, names):
    lines = []
    streets_with_bets = set()
    for entry in actions:
        words = ACTION_WORDS[entry['action']]
        # The first bet of a round raises nothing. Before the flop the blinds are bets already.
        if entry['action'] == engine.RAISE and entry['street'] not in streets_with_bets | {'preflop'}:
            words = 'bets {}'
        if entry['action'] == engine.RAISE:
            streets_with_bets.add(entry['street'])
        lines.append(f"{names.get(entry['player'], 'Someone')} {words.format(format(entry['amount'], ','))}")
    return lines


def verify_record(record, previous=None):
    """Deal a recorded hand again and compare every part of it."""
    detail = record.detail
    lucky = '|'.join(record.table.seats.filter(left_at__isnull=True).order_by('position').values_list('lucky_text', flat=True))
    digest = actions_digest(previous.detail['actions']) if previous else ''
    checks = {
        'seed': hashlib.sha256(record.server_seed.encode('utf-8')).hexdigest() == record.server_seed_hash,
        'lucky_text': record.client_seed == f'{lucky}|{digest}',
        'cards': False,
        'board': False,
        'chips': False,
    }
    try:
        replayed = engine.replay_hand(
            [(player['id'], player['start']) for player in detail['players']],
            detail['button'], record.number, record.server_seed, record.client_seed, detail['actions'],
        )
    except (ValueError, KeyError, IndexError):
        replayed = None
    if replayed and replayed['complete'] and record.rule_version == engine.RULE_VERSION:
        checks['cards'] = [player['cards'] for player in replayed['players']] == [
            player['cards'] for player in detail['players']
        ]
        checks['board'] = replayed['board'] == detail['board']
        checks['chips'] = replayed['pots'] == detail['pots'] and [
            player['chips'] for player in replayed['players']
        ] == [player['end'] for player in detail['players']]
    checks['is_valid'] = all(checks.values())
    return checks


def lobby_context(user):
    """The user's own games outside a casino. Nobody can open these any more, but they can still be finished."""
    seats = PokerSeat.objects.filter(player=user, left_at__isnull=True)
    return {'my_poker_tables': list(PokerTable.objects.filter(
        network_mode=get_current_network_mode(), house=None, status__in=OPEN_STATUSES, pk__in=seats.values('table'),
    ).annotate(taken=Count('seats', filter=Q(seats__left_at__isnull=True)))[:MAX_OPEN_SEATS])}


def wallet_receipts(user):
    """Destinations of unsettled legacy refunds and prizes, including both networks.

    A refund or prize pays the saved entry address, not the current wallet address.
    A missing address remains in the result so callers cannot assume it is recoverable.
    """
    seats = PokerSeat.objects.filter(player=user, table__entry_evr__gt=0)
    refunds = seats.filter(
        Q(entry_status__in=(PokerSeat.ENTRY_REFUND_DUE, PokerSeat.ENTRY_REFUNDING))
        | Q(entry_status__in=PokerSeat.SPENT_STATUSES, left_at__isnull=False)
        | Q(entry_status__in=PokerSeat.SPENT_STATUSES, table__status=PokerTable.STATUS_CANCELLED)
    )
    addresses = set(refunds.values_list('table__network_mode', 'entry_address'))
    prizes = PokerTable.objects.filter(
        entry_evr__gt=0, winner=user, prize_status__in=(
            PokerTable.PRIZE_DUE, PokerTable.PRIZE_SENDING, PokerTable.PRIZE_CHECK,
        ),
    )
    for table in prizes:
        address = table.seats.filter(player=user, left_at__isnull=True).values_list('entry_address', flat=True).first()
        addresses.add((table.network_mode, address))
    return addresses


def wallet_commitments(user, retained_addresses=()):
    """Why the user's wallet cannot be replaced yet, in plain words."""
    paid = PokerTable.objects.filter(entry_evr__gt=0)
    seats = PokerSeat.objects.filter(player=user, table__entry_evr__gt=0)
    commitments = []
    if seats.filter(left_at__isnull=True, table__status__in=OPEN_STATUSES).exists():
        commitments.append('Finish or leave your paid poker games.')
    if wallet_receipts(user) - set(retained_addresses):
        commitments.append('Wait for your poker refund or prize to arrive.')
    if paid.filter(escrow_address__wallet__user=user).exists():
        commitments.append('This wallet holds poker entries, so it cannot be replaced here.')
    return commitments
