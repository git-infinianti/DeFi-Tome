"""The same games with pretend chips, for anyone, without an account. Everything about them is kept in the session."""
from fractions import Fraction

from .games import BY_SLUG, GAMES
from .games.fair import commitment, new_secret
from .models import Book, Round
from .play import SATS, LuckyError, clean_word, _part, _play
from .proof import coins, plain

KEY = 'lucky_practice'
START = 1000 * SATS
MIN_BET, MAX_BET = SATS, 100 * SATS


class PretendTable:
    """Has what RealTable of api.py has. A session is written as a whole, so a double click can count twice: it is only pretend."""

    def __init__(self, session):
        self.session = session
        self.kept = session.get(KEY) or {'balance': START, **self._new_book()}

    @staticmethod
    def _new_book():
        return {'secret': new_secret(), 'word': '', 'rounds': 0, 'round': None}

    def _save(self):
        self.session[KEY] = self.kept

    def _book(self):
        kept = self.kept
        return Book(secret=kept['secret'], commitment=commitment(kept['secret']), word=kept['word'], rounds_count=kept['rounds'])

    def _open_round(self):
        kept = self.kept['round']
        return kept and Round(pk=kept['number'], book=self._book(), **kept)

    def state(self, played=None):
        self._save()
        if played is None:
            open_round = self._open_round()
            played = open_round and (open_round, _play(open_round))
        from .api import round_answer
        book = self._book()
        return {
            'balance': plain(coins(self.kept['balance'])), 'coin': 'pretend chips', 'step': '1', 'min_bet': plain(coins(MIN_BET)),
            'highest': {game.slug: plain(coins(MAX_BET)) for game in GAMES},
            'book': {'commitment': book.commitment, 'word': book.word, 'rounds': book.rounds_count},
            'round': played and round_answer(*played), 'is_paused': False, 'extras': {},
        }

    def start(self, slug, bet_sats, choice, word):
        if slug not in BY_SLUG:
            raise LuckyError('There is no such game.')
        if self.kept['round']:
            raise LuckyError('Finish your last round first.')
        if not MIN_BET <= bet_sats <= MAX_BET or bet_sats % SATS:
            raise LuckyError(f'Bet between {plain(coins(MIN_BET))} and {plain(coins(MAX_BET))} pretend chips.')
        if self.kept['balance'] < MIN_BET:
            # Practice never ends.
            self.kept['balance'] = START
        if bet_sats > self.kept['balance']:
            raise LuckyError('You don\'t have enough pretend chips for this bet.')
        self.kept['word'] = self.kept['word'] or clean_word(word) or 'practice'
        number = self.kept['rounds'] + 1
        round = Round(pk=number, book=self._book(), number=number, game=slug, bet_sats=bet_sats, staked_sats=0, moves=[choice])
        result = _play(round)
        self.kept['rounds'] = number
        return self._apply(round, result)

    def move(self, round_id, count, move):
        round = self._open_round()
        if not round or round.number != round_id or len(round.moves) != count:
            raise LuckyError('The round has moved on. Here it is as it stands now.')
        round.moves = [*round.moves, move]
        return self._apply(round, _play(round))

    def _apply(self, round, result):
        staked = _part(round.bet_sats, Fraction(result.staked))
        more = staked - round.staked_sats
        if more > self.kept['balance']:
            raise LuckyError('You don\'t have enough pretend chips to raise.')
        round.staked_sats, round.is_done = staked, result.is_done
        round.paid_sats = _part(round.bet_sats, Fraction(result.paid)) if result.is_done else 0
        self.kept['balance'] += round.paid_sats - more
        self.kept['round'] = None if result.is_done else {
            'number': round.number, 'game': round.game, 'bet_sats': round.bet_sats, 'staked_sats': staked, 'moves': round.moves,
        }
        return round, result

    def reveal(self):
        if self.kept['round']:
            raise LuckyError('Finish your round first.')
        book = self._book()
        self.kept.update(self._new_book())
        return book
