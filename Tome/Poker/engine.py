"""No-limit Texas Hold'em rules. No Django, no clock and no randomness of its own.

A hand is a plain dict that can be stored as JSON. ``deal_hand`` starts one,
``apply_action`` moves it on, and the same seeds and actions always give the same
result, which is what the fairness page relies on. All chips are whole numbers.
"""

import hashlib
from itertools import combinations


RULE_VERSION = 'holdem_nl_v1'

RANKS = '23456789TJQKA'
SUITS = 'CDHS'
STREETS = ('preflop', 'flop', 'turn', 'river')

HANDS_PER_LEVEL = 6
# Small and big blind. After the last row both double at every level, so a game always ends.
BLIND_LEVELS = (
    (10, 20), (15, 30), (25, 50), (50, 100), (75, 150), (100, 200), (150, 300), (200, 400), (300, 600),
)

FOLD, CHECK, CALL, RAISE = 'fold', 'check', 'call', 'raise'

(
    HIGH_CARD, PAIR, TWO_PAIR, THREE_OF_A_KIND, STRAIGHT, FLUSH, FULL_HOUSE, FOUR_OF_A_KIND, STRAIGHT_FLUSH,
) = range(9)

RANK_NAMES = {
    2: 'two', 3: 'three', 4: 'four', 5: 'five', 6: 'six', 7: 'seven', 8: 'eight', 9: 'nine',
    10: 'ten', 11: 'jack', 12: 'queen', 13: 'king', 14: 'ace',
}


class IllegalAction(ValueError):
    """The move is not allowed now. The message can be shown to the player."""


# ---------- Cards ----------

def shuffled_deck(server_seed, client_seed, hand_number):
    """Order the deck by the hash of each card with the seeds, as the dealer game does."""
    deck = [rank + suit for suit in SUITS for rank in RANKS]
    return sorted(
        deck,
        key=lambda card: hashlib.sha256(
            f'{server_seed}:{client_seed}:{hand_number}:{card}'.encode('utf-8')
        ).hexdigest(),
    )


def _rank(card):
    return RANKS.index(card[0]) + 2


def _score_five(cards):
    ranks = sorted((_rank(card) for card in cards), reverse=True)
    # Most frequent rank first, then the highest.
    groups = sorted(set(ranks), key=lambda rank: (ranks.count(rank), rank), reverse=True)
    counts = [ranks.count(rank) for rank in groups]
    flush = len({card[1] for card in cards}) == 1
    straight_high = 0
    if len(groups) == 5:
        if ranks[0] - ranks[4] == 4:
            straight_high = ranks[0]
        elif ranks == [14, 5, 4, 3, 2]:
            straight_high = 5

    if straight_high:
        return (STRAIGHT_FLUSH if flush else STRAIGHT, straight_high)
    if counts[0] == 4:
        category = FOUR_OF_A_KIND
    elif counts[:2] == [3, 2]:
        category = FULL_HOUSE
    elif flush:
        category = FLUSH
    elif counts[0] == 3:
        category = THREE_OF_A_KIND
    elif counts[:2] == [2, 2]:
        category = TWO_PAIR
    elif counts[0] == 2:
        category = PAIR
    else:
        category = HIGH_CARD
    return (category, *groups)


def best_hand(cards):
    """The best five of up to seven cards: a comparable score and the cards that make it."""
    if len(cards) < 5:
        return _score_partial(cards), list(cards)
    best = max(combinations(cards, 5), key=_score_five)
    return _score_five(best), list(best)


def _score_partial(cards):
    """Before the flop only a pair or a high card is possible."""
    ranks = sorted((_rank(card) for card in cards), reverse=True)
    if len(ranks) == 2 and ranks[0] == ranks[1]:
        return (PAIR, ranks[0])
    return (HIGH_CARD, *ranks)


def _plural(rank):
    return 'sixes' if rank == 6 else f'{RANK_NAMES[rank]}s'


def describe_score(score):
    """Name a hand the way a person would say it."""
    category, *ranks = score
    first = ranks[0]
    if category == STRAIGHT_FLUSH:
        return 'a royal flush' if first == 14 else f'a straight flush, {RANK_NAMES[first]} high'
    if category == FOUR_OF_A_KIND:
        return f'four {_plural(first)}'
    if category == FULL_HOUSE:
        return f'a full house, {_plural(first)} and {_plural(ranks[1])}'
    if category == FLUSH:
        return f'a flush, {RANK_NAMES[first]} high'
    if category == STRAIGHT:
        return f'a straight, {RANK_NAMES[first]} high'
    if category == THREE_OF_A_KIND:
        return f'three {_plural(first)}'
    if category == TWO_PAIR:
        return f'two pairs, {_plural(first)} and {_plural(ranks[1])}'
    if category == PAIR:
        return f'a pair of {_plural(first)}'
    return f'{RANK_NAMES[first]} high'


# ---------- Dealing ----------

def blinds_for_hand(hand_number):
    level = (hand_number - 1) // HANDS_PER_LEVEL
    if level < len(BLIND_LEVELS):
        return BLIND_LEVELS[level]
    small, big = BLIND_LEVELS[-1]
    # Beyond this the blinds exceed any stack, so there is no need to keep doubling.
    factor = 2 ** min(level - len(BLIND_LEVELS) + 1, 20)
    return small * factor, big * factor


def deal_hand(players, button, hand_number, server_seed, client_seed):
    """Start a hand.

    players: (id, chips) pairs in seat order, everyone with chips left.
    button: index in players of the dealer button.
    """
    if len(players) < 2:
        raise ValueError('A hand needs at least two players.')
    if any(chips <= 0 for _player_id, chips in players):
        raise ValueError('Everyone in a hand needs chips.')
    small, big = blinds_for_hand(hand_number)
    deck = shuffled_deck(server_seed, client_seed, hand_number)
    count = len(players)
    state = {
        'rules': RULE_VERSION,
        'number': hand_number,
        'button': button,
        'small_blind': small,
        'big_blind': big,
        'street': 'preflop',
        'board': [],
        'players': [
            {
                'id': player_id, 'start': chips, 'chips': chips, 'bet': 0, 'total': 0,
                'folded': False, 'acted': False, 'cards': [],
            }
            for player_id, chips in players
        ],
        'current_bet': big,
        'min_raise': big,
        'to_act': None,
        'actions': [],
        'complete': False,
        'showdown': False,
        'pots': [],
        'returned': None,
    }
    # One card at a time, starting left of the button.
    order = [(button + step) % count for step in range(1, count + 1)]
    for index, card in zip(order * 2, deck):
        state['players'][index]['cards'].append(card)
    state['deck'] = deck[count * 2:]

    # With two players the button posts the small blind and acts first before the flop.
    small_index = button if count == 2 else (button + 1) % count
    big_index = (small_index + 1) % count
    for index, amount, label in ((small_index, small, 'small_blind'), (big_index, big, 'big_blind')):
        paid = _put_in(state['players'][index], amount)
        _log(state, index, label, paid)
    _advance(state, big_index)
    return state


def _put_in(player, amount):
    paid = min(amount, player['chips'])
    player['chips'] -= paid
    player['bet'] += paid
    player['total'] += paid
    return paid


def _log(state, index, action, amount=0):
    state['actions'].append({
        'player': state['players'][index]['id'],
        'street': state['street'],
        'action': action,
        'amount': amount,
    })


# ---------- Betting ----------

def _others_can_bet(state, index):
    return any(
        other != index and not player['folded'] and player['chips'] > 0
        for other, player in enumerate(state['players'])
    )


def _bet_to_match(state, index):
    """What the player's bet must reach. An all-in below the big blind can lower it."""
    if _others_can_bet(state, index):
        return state['current_bet']
    return max(
        (player['bet'] for other, player in enumerate(state['players']) if other != index and not player['folded']),
        default=0,
    )


def _needs_to_act(state, index):
    player = state['players'][index]
    if player['folded'] or player['chips'] == 0:
        return False
    if player['bet'] < _bet_to_match(state, index):
        return True
    return not player['acted'] and _others_can_bet(state, index)


def legal_actions(state):
    """What the player whose turn it is may do. Raise amounts are totals for this round."""
    if state['complete'] or state['to_act'] is None:
        return None
    index = state['to_act']
    player = state['players'][index]
    to_call = max(0, min(_bet_to_match(state, index) - player['bet'], player['chips']))
    all_in = player['bet'] + player['chips']
    # Someone who has acted may raise again only after at least a full raise.
    betting_open = not player['acted'] or state['current_bet'] - player['bet'] >= state['min_raise']
    can_raise = (
        betting_open and _others_can_bet(state, index)
        and all_in > state['current_bet']
    )
    return {
        'player': player['id'],
        'can_check': to_call == 0,
        'to_call': to_call,
        'can_raise': can_raise,
        'min_raise_to': min(state['current_bet'] + state['min_raise'], all_in) if can_raise else 0,
        'max_raise_to': all_in if can_raise else 0,
    }


def apply_action(state, player_id, action, amount=None):
    """Make a move for the player whose turn it is, changing state in place."""
    legal = legal_actions(state)
    if legal is None:
        raise IllegalAction('This hand is over.')
    if legal['player'] != player_id:
        raise IllegalAction("It isn't your turn.")
    index = state['to_act']
    player = state['players'][index]

    if action == FOLD:
        player['folded'] = True
        _log(state, index, FOLD)
    elif action == CHECK:
        if not legal['can_check']:
            raise IllegalAction(f"You can't check. Call {legal['to_call']} or fold.")
        _log(state, index, CHECK)
    elif action == CALL:
        if legal['can_check']:
            raise IllegalAction('There is nothing to call. You can check.')
        _log(state, index, CALL, _put_in(player, legal['to_call']))
    elif action == RAISE:
        _raise_to(state, index, legal, amount)
    else:
        raise IllegalAction('Choose fold, check, call or raise.')
    player['acted'] = True
    _advance(state, index)


def _raise_to(state, index, legal, amount):
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise IllegalAction('Enter a whole number of chips.')
    if not legal['can_raise']:
        raise IllegalAction("You can't raise now.")
    if amount > legal['max_raise_to']:
        raise IllegalAction(f"You can bet up to {legal['max_raise_to']}.")
    if amount < legal['min_raise_to']:
        raise IllegalAction(f"The smallest bet is {legal['min_raise_to']}.")
    player = state['players'][index]
    step = amount - state['current_bet']
    _put_in(player, amount - player['bet'])
    state['current_bet'] = amount
    if step >= state['min_raise']:
        state['min_raise'] = step
        # A full raise gives everyone else a new decision. A smaller all-in does not.
        for other in state['players']:
            other['acted'] = False
    _log(state, index, RAISE, amount)


def _advance(state, last_index):
    """Find who acts next, dealing further cards or ending the hand when nobody needs to."""
    count = len(state['players'])
    while True:
        if sum(not player['folded'] for player in state['players']) == 1:
            _finish(state)
            return
        for step in range(1, count + 1):
            index = (last_index + step) % count
            if _needs_to_act(state, index):
                state['to_act'] = index
                return
        if state['street'] == 'river':
            state['showdown'] = True
            _finish(state)
            return
        _next_street(state)
        last_index = state['button']


def _next_street(state):
    state['street'] = STREETS[STREETS.index(state['street']) + 1]
    # One card is set aside before each street, as at a real table.
    state['deck'].pop(0)
    for _ in range(3 if state['street'] == 'flop' else 1):
        state['board'].append(state['deck'].pop(0))
    for player in state['players']:
        player['bet'] = 0
        player['acted'] = False
    state['current_bet'] = 0
    state['min_raise'] = state['big_blind']


# ---------- Paying out ----------

def _finish(state):
    state['to_act'] = None
    state['complete'] = True
    _return_uncalled_bet(state)
    players = state['players']
    scores = {
        index: best_hand(player['cards'] + state['board'])[0]
        for index, player in enumerate(players)
        if state['showdown'] and not player['folded']
    }
    for amount, contenders in _pots(players):
        if state['showdown']:
            top = max(scores[index] for index in contenders)
            winners = [index for index in contenders if scores[index] == top]
        else:
            winners = list(contenders)
        # Chips that cannot be split go to the winners nearest the button's left.
        winners.sort(key=lambda index: (index - state['button'] - 1) % len(players))
        share, extra = divmod(amount, len(winners))
        won = {}
        for position, index in enumerate(winners):
            won[index] = share + (1 if position < extra else 0)
            players[index]['chips'] += won[index]
        state['pots'].append({
            'amount': amount,
            'winners': [{'player': players[index]['id'], 'amount': won[index]} for index in winners],
        })
    for player in players:
        player['bet'] = 0


def _return_uncalled_bet(state):
    ordered = sorted(state['players'], key=lambda player: player['total'], reverse=True)
    extra = ordered[0]['total'] - ordered[1]['total']
    if extra > 0:
        ordered[0]['total'] -= extra
        ordered[0]['chips'] += extra
        state['returned'] = {'player': ordered[0]['id'], 'amount': extra}


def _pots(players):
    """The main pot and any side pots, as (amount, indexes that can win it)."""
    levels = sorted({player['total'] for player in players if not player['folded']})
    pots = []
    below = 0
    for level in levels:
        amount = sum(max(0, min(player['total'], level) - below) for player in players)
        contenders = tuple(
            index for index, player in enumerate(players) if not player['folded'] and player['total'] >= level
        )
        if amount:
            pots.append([amount, contenders])
        below = level
    # Chips from someone who folded after betting more than anyone still in.
    leftover = sum(max(0, player['total'] - below) for player in players)
    if leftover:
        pots[-1][0] += leftover
    return pots


def pot_size(state):
    return sum(player['total'] for player in state['players'])


def replay_hand(players, button, hand_number, server_seed, client_seed, actions):
    """Deal a finished hand again from its record."""
    state = deal_hand(players, button, hand_number, server_seed, client_seed)
    for entry in actions:
        if entry['action'] in ('small_blind', 'big_blind'):
            continue
        amount = entry['amount'] if entry['action'] == RAISE else None
        apply_action(state, entry['player'], entry['action'], amount)
    return state
