"""What the games in the browser ask of the site, as JSON.

Real chips and pretend ones answer in the same shape, so the pages need not know the difference:

GET  state/                                      -> how things stand
POST start/  {game, bet, choice, word}           -> a new round
POST move/   {round, count, move}                -> one move in it. count: how many moves the page has seen, with the choice as the first
POST reveal/ {}                                  -> show the secret of the rounds so far and begin with a new one

{
  ok, problem,                                   problem is a sentence for the player when ok is false
  balance, coin, step, min_bet,                  amounts are texts such as '12.5'. step: the smallest part of a coin
  highest: {slug: amount},                       '0' where the bank is too low for a game
  book: {commitment, word, rounds},              word is '' until the first round with this commitment
  revealed: {commitment, secret, word, rounds},  only in the answer to reveal/
  round: {id, game, bet, count, staked, paid, is_done, can, view, trophy: null or {level, title}},
                                                 the round just played, or the open one. null when there is none
  is_paused, extras: {}                          extras: what quib_link.extras() adds
}
"""
import json
from functools import wraps

from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect

from Practice.chain import to_sats

from . import play, practice, quib_link
from .models import House
from .proof import coins, plain

MAX_BODY = 5_000


def _problem(status, message):
    return JsonResponse({'ok': False, 'problem': message}, status=status)


def json_object(request):
    """The body as a dict, or None when it is anything else."""
    try:
        if len(request.body) > MAX_BODY:
            return None
        body = json.loads(request.body)
    except (ValueError, RecursionError, RequestDataTooBig):
        return None
    return body if isinstance(body, dict) else None


def read_bet(value):
    """A typed bet in satoshis. 0 for anything that is not one, which every game refuses."""
    try:
        return to_sats(str(value)[:30])
    except (ArithmeticError, ValueError):
        return 0


def round_answer(round, result):
    return {
        'id': round.pk, 'game': round.game, 'bet': plain(coins(round.bet_sats)), 'count': len(round.moves),
        'staked': plain(coins(round.staked_sats)), 'paid': plain(coins(round.paid_sats)), 'is_done': round.is_done,
        'can': result.can, 'view': result.view,
        'trophy': {'level': result.trophy[0], 'title': result.trophy[1]} if result.is_done and result.trophy else None,
    }


class RealTable:
    """The seat of a player in a casino."""

    def __init__(self, house, seat):
        self.house, self.seat = house, seat

    def state(self, played=None):
        house, seat = House.objects.get(pk=self.house.pk), play.fresh(self.seat)
        if played is None:
            open_round = seat.rounds.filter(is_done=False).select_related('book').first()
            played = open_round and (open_round, play.result_of(open_round))
        book, risk = play.open_book(seat), play.at_risk(house)
        return {
            'balance': plain(coins(seat.balance_sats)), 'coin': house.coin_name, 'step': plain(coins(10 ** (8 - house.units))),
            'min_bet': plain(house.rules['min_bet']),
            'highest': {game.slug: plain(coins(play.highest_bet(house, game, risk))) for game in play.games_of(house)},
            'book': {'commitment': book.commitment, 'word': book.word, 'rounds': book.rounds_count},
            'round': played and round_answer(*played), 'is_paused': house.status != House.STATUS_OPEN,
            'extras': quib_link.extras(house, seat),
        }

    def start(self, slug, bet_sats, choice, word):
        return play.start(self.house, self.seat, slug, bet_sats, choice, word)

    def move(self, round_id, count, move):
        return play.move(self.house, self.seat, round_id, count, move)

    def reveal(self):
        book = play.open_book(self.seat)
        if not book.rounds_count:
            # Such a book is thrown away, so there would be nothing to show.
            raise play.LuckyError('Play a round first. There is nothing to check yet.')
        play.reveal(self.house, self.seat)
        book.refresh_from_db()
        return book


def answer(table, data, what):
    """Do one thing at a table and tell how things stand. Shared with players who come from another site."""
    problem, played, extra = '', None, {}
    try:
        if what == 'start':
            played = table.start(str(data.get('game')), read_bet(data.get('bet')), str(data.get('choice') or ''), str(data.get('word') or ''))
        elif what == 'move':
            round_id, count = data.get('round'), data.get('count')
            if type(round_id) is not int or type(count) is not int:
                raise play.LuckyError('The game sent something the site cannot read. Please reload the page.')
            played = table.move(round_id, count, data.get('move'))
        elif what == 'reveal':
            book = table.reveal()
            extra['revealed'] = {'commitment': book.commitment, 'secret': book.secret, 'word': book.word, 'rounds': book.rounds_count}
    except play.LuckyError as exc:
        problem = str(exc)
    return {'ok': not problem, 'problem': problem, **table.state(played), **extra}


def _table_view(what, open_table):
    @wraps(open_table)
    def view(request, **where):
        method = 'GET' if what == 'state' else 'POST'
        if request.method != method:
            response = _problem(405, 'This address cannot be used like that.')
            response['Allow'] = method
            return response
        table = open_table(request, **where)
        if isinstance(table, JsonResponse):
            return table
        data = {} if method == 'GET' else json_object(request)
        if data is None:
            return _problem(400, 'The game sent something the site cannot read. Please reload the page.')
        return JsonResponse(answer(table, data, what))
    return never_cache(csrf_protect(view))


def _real(request, house_id):
    if not request.user.is_authenticated:
        return _problem(401, 'Please sign in to play for chips.')
    house = get_object_or_404(House.objects.here().exclude(status=House.STATUS_FAILED), pk=house_id)
    return RealTable(house, play.seat_of(house, request.user))


def _pretend(request):
    return practice.PretendTable(request.session)


state, start, move, reveal = (_table_view(what, _real) for what in ('state', 'start', 'move', 'reveal'))
practice_state, practice_start, practice_move, practice_reveal = (
    _table_view(what, _pretend) for what in ('state', 'start', 'move', 'reveal')
)
