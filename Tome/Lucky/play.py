"""Playing with chips. Nothing here asks the network anything.

Every change starts by writing to the casino's row. That takes the write lock of the database before anything is
read, so two rounds can never spend the same chips, and the bank never promises the same coins twice.
"""
from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from Casino.limits import SpendingLimitReached, check_break

from . import quib_link
from .games import BY_SLUG, GAMES
from .games.base import IllegalMove
from .games.fair import Draw, commitment, new_secret
from .models import Book, Entry, House, Round, Seat, Trophy

SATS = 100_000_000
WORD_LENGTH = 64
# A longer book would take long to check.
ROUNDS_IN_A_BOOK = 1000
# One proof holds all rounds since the last one, so there has to be an end.
MOST_UNPROVEN = 10_000
# A round that somebody left is finished for them, so that it doesn't tie up the bank for ever.
ABANDONED_AFTER = timedelta(hours=24)


class LuckyError(ValueError):
    """Something a player can't do. The message is shown to them."""


# ---------- Seats ----------

def lock(house):
    """Take the write lock and return the casino as it is now. Call inside a transaction, before reading anything."""
    House.objects.filter(pk=house.pk).update(updated_at=timezone.now())
    return House.objects.select_related('garden', 'pot', 'reserve').get(pk=house.pk)


def seat_of(house, user):
    return Seat.objects.get_or_create(house=house, user=user)[0]


def fresh(seat):
    """The seat as it is now. Call after lock()."""
    return Seat.objects.select_related('user').get(pk=seat.pk)


def save(row, *fields):
    row.save(update_fields=[*fields, 'updated_at'])


def add_entry(seat, kind, sats, **data):
    """Change the chips of a locked seat by something other than a round, and write down why."""
    if seat.balance_sats + sats < 0:
        raise LuckyError('You don\'t have enough chips at this casino for that.')
    entry = Entry.objects.create(seat=seat, kind=kind, amount_sats=sats, data=data)
    seat.balance_sats += sats
    save(seat, 'balance_sats')
    return entry


def close_empty(seat):
    """Start with a clean slate when a locked seat has run empty: there is nothing left that a proof would be for."""
    if seat.balance_sats or seat.rounds.filter(is_done=False).exists():
        return
    end_book(seat)
    seat.books.filter(transfer=None, is_closed=False).update(is_closed=True)
    seat.entries.filter(transfer=None, is_closed=False).update(is_closed=True)
    seat.carried_sats = 0
    save(seat, 'carried_sats')


# ---------- Books ----------

def open_book(seat):
    """The book that the next round goes in."""
    book = seat.books.filter(revealed_at=None).first()
    if book is None:
        secret = new_secret()
        book = Book.objects.create(seat=seat, secret=secret, commitment=commitment(secret))
    return book


def end_book(seat):
    """Show the secret of a locked seat's book, so that its rounds can be checked. The next round gets a new one."""
    if seat.rounds.filter(is_done=False).exists():
        raise LuckyError('Finish your round first.')
    seat.books.filter(revealed_at=None, rounds_count=0).delete()
    seat.books.filter(revealed_at=None).update(revealed_at=timezone.now())


def reveal(house, seat):
    with transaction.atomic():
        lock(house)
        seat = fresh(seat)
        end_book(seat)
        return open_book(seat)


def clean_word(word):
    return ' '.join(str(word or '').split())[:WORD_LENGTH]


# ---------- What the bank can take ----------

def at_risk(house):
    return Round.objects.filter(seat__house=house, is_done=False).aggregate(sum=Sum('at_risk_sats'))['sum'] or 0


def is_on(house, game):
    return bool(house.rules.get(f'game_{game.slug}'))


def games_of(house):
    return [game for game in GAMES if is_on(house, game)]


def highest_bet(house, game, risk=None):
    """The highest bet now, in satoshis. 0 when the bank can't take even the smallest one."""
    free = house.bank_sats - (at_risk(house) if risk is None else risk)
    can_lose = int(max(free, 0) * house.rules['risk_percent'] / 100)
    step = 10 ** (8 - house.units)
    bet = min(int(house.rules['max_bet'] * SATS), can_lose // game.exposure) // step * step
    return bet if bet >= house.rules['min_bet'] * SATS else 0


# ---------- Rounds ----------

def result_of(round):
    """Play a round from the start, as far as it went."""
    return BY_SLUG[round.game].play(Draw(round.book.secret, round.book.word, round.number), round.moves)


def _require_open(house):
    if house.status == House.STATUS_PAUSED:
        raise LuckyError('This casino is paused. Your chips are safe, and you can still cash out.')
    if house.status != House.STATUS_OPEN:
        raise LuckyError('This casino is being set up. Try again in about a minute.')


def start(house, seat, slug, bet_sats, choice='', word=''):
    """Bet and begin a round. Returns the Round and its result so far."""
    game = BY_SLUG.get(slug)
    if game is None:
        raise LuckyError('There is no such game.')
    if seat.user:
        try:
            check_break(seat.user)
        except SpendingLimitReached as exc:
            raise LuckyError(str(exc)) from exc
    with transaction.atomic():
        house, seat = lock(house), fresh(seat)
        _require_open(house)
        if not is_on(house, game):
            raise LuckyError('This game is not open here.')
        if seat.rounds.filter(is_done=False).exists():
            raise LuckyError('Finish your last round first.')
        _check_bet(house, game, seat, bet_sats)
        book = _book_for(seat, word)
        round = Round(seat=seat, book=book, number=book.rounds_count + 1, game=slug, bet_sats=bet_sats, staked_sats=0, moves=[choice])
        result = _play(round)
        book.rounds_count += 1
        book.save(update_fields=['word', 'rounds_count'])
        _apply(house, seat, round, result)
        return round, result


def _check_bet(house, game, seat, bet_sats):
    least = int(house.rules['min_bet'] * SATS)
    if type(bet_sats) is not int or bet_sats < least or bet_sats % 10 ** (8 - house.units):
        raise LuckyError('That is not a bet you can make here.')
    most = highest_bet(house, game)
    if not most:
        raise LuckyError('The bank is too low for this game right now. Your chips are safe. Try another game, or come back later.')
    if bet_sats > most:
        raise LuckyError(f'The highest bet on {game.name} is {most / SATS:,.8f}'.rstrip('0').rstrip('.') + ' right now.')
    if bet_sats > seat.balance_sats:
        raise LuckyError('You don\'t have enough chips for this bet.')


def _book_for(seat, word):
    if Round.objects.filter(book__seat=seat, book__transfer=None, book__is_closed=False).count() >= MOST_UNPROVEN:
        raise LuckyError('You played a lot since you last cashed out. Cash out first, so that the proof of your rounds is saved.')
    book = open_book(seat)
    if book.rounds_count >= ROUNDS_IN_A_BOOK:
        end_book(seat)
        book = open_book(seat)
    if not book.word:
        book.word = clean_word(word)
        if not book.word:
            raise LuckyError('Add a word of your own first. It decides the results together with the secret of the site.')
    return book


def move(house, seat, round_id, count, move):
    """Make a move in an open round. count: how many moves the player saw, so that a double click counts once."""
    with transaction.atomic():
        house, seat = lock(house), fresh(seat)
        round = seat.rounds.select_related('book').filter(pk=round_id, is_done=False).first()
        if round is None or len(round.moves) != count:
            raise LuckyError('The round has moved on. Here it is as it stands now.')
        round.moves = [*round.moves, move]
        result = _play(round)
        _apply(house, seat, round, result)
        return round, result


def _play(round):
    try:
        return result_of(round)
    except IllegalMove as exc:
        raise LuckyError(str(exc)) from exc


def _apply(house, seat, round, result):
    """Move the chips for a round that went one step further."""
    staked = _part(round.bet_sats, result.staked)
    more = staked - round.staked_sats
    if more > seat.balance_sats:
        raise LuckyError('You don\'t have enough chips to raise.')
    paid = _part(round.bet_sats, result.paid) if result.is_done else 0
    game = BY_SLUG[round.game]
    round.staked_sats, round.paid_sats, round.is_done = staked, paid, result.is_done
    # What was staked is in the bank by now, and may have to go back too.
    round.at_risk_sats = 0 if result.is_done else round.bet_sats * game.exposure + staked
    seat.balance_sats += paid - more
    house.bank_sats += more - paid
    if result.is_done:
        seat.lost_sats += staked - paid
    round.save()
    save(seat, 'balance_sats', 'lost_sats')
    save(house, 'bank_sats')
    if result.is_done:
        if result.trophy:
            level, title = result.trophy
            Trophy.objects.create(house=house, seat=seat, round=round, level=level, title=title[:120])
        quib_link.after_round(house, seat, round)


def _part(bet_sats, multiple):
    return bet_sats * multiple.numerator // multiple.denominator


# What is done for somebody who doesn't come back: never a bet more, and the win that is there.
LEAVING = {'blackjack': 'stand', 'thorns': 'stop', 'high-low': 'stop', 'three-card': 'fold', 'video-poker': list(range(5))}
# Where a round can't be stopped before a first move, this one is made.
FIRST = {'thorns': 0, 'high-low': 'higher'}


def finish_abandoned(before=None):
    """Finish rounds that nobody touched for a day. Returns how many."""
    before = before or timezone.now() - ABANDONED_AFTER
    count = 0
    for one in Round.objects.filter(is_done=False, updated_at__lt=before).select_related('seat__house', 'book'):
        while not one.is_done:
            result = result_of(one)
            wanted = LEAVING[one.game]
            if wanted == 'stop' and 'stop' not in result.can:
                wanted = FIRST[one.game] if one.game == 'thorns' or 'higher' in result.can else 'lower'
            one, _result = move(one.seat.house, one.seat, one.pk, len(one.moves), wanted)
        count += 1
    return count
