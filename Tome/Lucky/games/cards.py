"""Card games against the casino. A card is a rank and a suit, such as 'QH'."""
from fractions import Fraction
from functools import lru_cache

from .base import CARDS, Game, IllegalMove, Result, percent, times

RANKS, SUITS = ('A', '2', '3', '4', '5', '6', '7', '8', '9', '10', 'J', 'Q', 'K'), ('C', 'H', 'S', 'D')
DECK = tuple(rank + suit for suit in SUITS for rank in RANKS)


def rank_of(card):
    return card[:-1]


def high(card):
    """2 to 14, with the ace on top."""
    place = RANKS.index(rank_of(card))
    return 14 if place == 0 else place + 1


def any_card(draw):
    """A card from a shoe with so many decks that every card is always equally likely."""
    return DECK[draw.below(52)]


# ---------- Blackjack ----------

def points(cards):
    """(total, whether an ace counts as 11)."""
    total = sum(min(RANKS.index(rank_of(card)) + 1, 10) for card in cards)
    soft = total <= 11 and any(rank_of(card) == 'A' for card in cards)
    return total + 10 * soft, soft


class Blackjack(Game):
    slug, name, kind = 'blackjack', 'Blackjack', CARDS
    tagline = 'Get closer to 21 than the dealer without going over.'
    returned, returned_note = '99.43', 'of the first bet, with the best choices'
    how = (
        'You and the dealer get two cards, and one of the dealer\'s stays hidden. Pictures count 10, an ace 1 or 11.',
        'Take cards until you are happy or over 21, which loses. The dealer takes cards up to 16 and stands on 17.',
        'Closer to 21 wins your bet again. An ace with a ten at the start is a blackjack and wins one and a half times your bet.',
        'With your first two cards you can double: twice the bet for exactly one more card. Two of the same rank can be split once '
        'into two hands with a bet each. Split aces get one card each.',
        'The shoe has so many decks that every card is always equally likely.',
    )
    # Two split hands, each doubled.
    exposure, most_staked = 4, 4

    def play(self, draw, moves):
        self.choice(moves)
        first, up, second, hole = (any_card(draw) for _card in range(4))
        dealer, hands = [up, hole], [{'cards': [first, second], 'bet': 1, 'is_done': False}]
        natural, dealer_natural = points([first, second])[0] == 21, points(dealer)[0] == 21
        if natural or dealer_natural:
            # The dealer looks at the hidden card first, so nobody doubles against a blackjack.
            if len(moves) > 1:
                raise IllegalMove('This round is over.')
            paid = Fraction(1 if dealer_natural else Fraction(5, 2)) if natural else Fraction(0)
            hands[0]['is_done'] = True
            return self._finish(hands, dealer, [paid], natural and not dealer_natural)
        is_split = False
        for move in moves[1:]:
            hand = next((hand for hand in hands if not hand['is_done']), None)
            if hand is None or move not in self._can(hands, hand, is_split):
                raise IllegalMove('That is not possible now.')
            if move == 'split':
                is_split = True
                is_aces = rank_of(first) == 'A'
                hands = [{'cards': [card, any_card(draw)], 'bet': 1, 'is_done': is_aces} for card in hand['cards']]
            elif move == 'stand':
                hand['is_done'] = True
            else:
                hand['cards'].append(any_card(draw))
                if move == 'double':
                    hand['bet'], hand['is_done'] = 2, True
            for one in hands:
                one['is_done'] = one['is_done'] or points(one['cards'])[0] >= 21
        hand = next((hand for hand in hands if not hand['is_done']), None)
        if hand:
            return Result(
                view=self._view(hands, [up], hands.index(hand), advice=best_move(hand['cards'], up, self._can(hands, hand, is_split))),
                staked=Fraction(sum(one['bet'] for one in hands)), is_done=False, can=self._can(hands, hand, is_split),
            )
        if any(points(one['cards'])[0] <= 21 for one in hands):
            while points(dealer)[0] < 17:
                dealer.append(any_card(draw))
        return self._finish(hands, dealer, [self._paid(one, dealer) for one in hands])

    @staticmethod
    def _can(hands, hand, is_split):
        can = ['hit', 'stand']
        if len(hand['cards']) == 2:
            can.append('double')
            if not is_split and rank_of(hand['cards'][0]) == rank_of(hand['cards'][1]):
                can.append('split')
        return can

    @staticmethod
    def _paid(hand, dealer):
        mine, theirs = points(hand['cards'])[0], points(dealer)[0]
        if mine > 21 or mine < theirs <= 21:
            return Fraction(0)
        return Fraction(hand['bet'] * (1 if mine == theirs else 2))

    def _finish(self, hands, dealer, paid, is_blackjack=False):
        trophy, cards = None, hands[0]['cards']
        if is_blackjack and set(cards) == {'AS', 'JS'}:
            trophy = 0, 'Blackjack with the ace and jack of spades'
        elif len(hands) == 1 and [rank_of(card) for card in cards] == ['7'] * 3 and paid[0]:
            trophy = 1, 'Three sevens for 21 at blackjack'
        view = self._view(hands, dealer, None)
        view['results'] = ['blackjack' if is_blackjack else 'win' if one > hand['bet'] else 'push' if one else 'lose' for hand, one in zip(hands, paid)]
        return Result(view=view, staked=Fraction(sum(hand['bet'] for hand in hands)), paid=sum(paid), trophy=trophy)

    @staticmethod
    def _view(hands, dealer, active, advice=''):
        def shown(cards):
            total, soft = points(cards)
            return {'cards': cards, 'total': total, 'soft': soft}
        return {
            'hands': [{**shown(hand['cards']), 'bet': hand['bet']} for hand in hands], 'active': active,
            'dealer': {**shown(dealer), 'hidden': active is not None}, 'advice': advice,
        }

    def odds(self):
        return [('What pays', ('Result', 'You get back, times the bet'), [
            ('Blackjack: ace and ten at the start', '2.5x'), ('Closer to 21, or the dealer goes over', '2x'),
            ('The same as the dealer', '1x'), ('Further away, or over 21', 'Nothing'),
        ])]


# The value of every choice in blackjack, worked out from the end. Ranks are 1 to 10, where 10 stands for four of them.
_CHANCES = {**{rank: Fraction(1, 13) for rank in range(1, 10)}, 10: Fraction(4, 13)}


def _add(total, soft, rank):
    """A hand of which an ace may count 11, with one more card."""
    total, soft = total + rank, soft
    if rank == 1 and total + 10 <= 21:
        return total + 10, True
    if total > 21 and soft:
        return total - 10, False
    return total, soft


@lru_cache(maxsize=None)
def _dealer(total, soft):
    """Chances of where the dealer ends: 17 to 21, or 22 for over."""
    if total >= 17:
        return {min(total, 22): 1.0}
    ends = {}
    for rank, chance in _CHANCES.items():
        for end, more in _dealer(*_add(total, soft, rank)).items():
            ends[end] = ends.get(end, 0) + float(chance) * more
    return ends


@lru_cache(maxsize=None)
def _dealer_from(up):
    """The same from the open card, when the hidden one does not make a blackjack."""
    ends, whole = {}, 0
    for rank, chance in _CHANCES.items():
        if {up, rank} == {1, 10}:
            continue
        whole += float(chance)
        for end, more in _dealer(*_add(*_add(0, False, up), rank)).items():
            ends[end] = ends.get(end, 0) + float(chance) * more
    return {end: chance / whole for end, chance in ends.items()}


@lru_cache(maxsize=None)
def _stand(total, up):
    if total > 21:
        return -1.0
    return sum(chance * (1 if end == 22 or end < total else -1 if end > total else 0) for end, chance in _dealer_from(up).items())


@lru_cache(maxsize=None)
def _hit(total, soft, up):
    value = 0
    for rank, chance in _CHANCES.items():
        new, new_soft = _add(total, soft, rank)
        value += float(chance) * (_stand(new, up) if new >= 21 else max(_stand(new, up), _hit(new, new_soft, up)))
    return value


@lru_cache(maxsize=None)
def _double(total, soft, up):
    return 2 * sum(float(chance) * _stand(_add(total, soft, rank)[0], up) for rank, chance in _CHANCES.items())


@lru_cache(maxsize=None)
def _split(rank, up):
    """Two hands that each start with this rank."""
    one = 0
    for more, chance in _CHANCES.items():
        total, soft = _add(*_add(0, False, rank), more)
        if rank == 1 or total == 21:
            value = _stand(total, up)
        else:
            value = max(_stand(total, up), _hit(total, soft, up), _double(total, soft, up))
        one += float(chance) * value
    return 2 * one


def _values(cards, up, can):
    total, soft = points(cards)
    up, rank = min(RANKS.index(rank_of(up)) + 1, 10), min(RANKS.index(rank_of(cards[0])) + 1, 10)
    values = {'stand': _stand(total, up), 'hit': _hit(total, soft, up)}
    if 'double' in can:
        values['double'] = _double(total, soft, up)
    if 'split' in can:
        values['split'] = _split(rank, up)
    return values


def best_move(cards, up, can):
    """What wins the most in the long run."""
    values = _values(cards, up, can)
    return max(values, key=values.get)


def blackjack_return():
    """What comes back of a bet in the long run with best_move(), worked out over every start."""
    result = 0.0
    for a in RANKS:
        for b in RANKS:
            for up in RANKS:
                cards, chance = [a + 'C', b + 'H'], 1 / 13 ** 3
                natural = points(cards)[0] == 21
                up_points = min(RANKS.index(up) + 1, 10)
                dealer_natural = float({1: Fraction(4, 13), 10: Fraction(1, 13)}.get(up_points, 0))
                can = ['hit', 'stand', 'double', *(['split'] if a == b else [])]
                rest = 1.5 if natural else max(_values(cards, up + 'S', can).values())
                result += chance * ((1 - dealer_natural) * rest - (0 if natural else dealer_natural))
    return 1 + result


# ---------- Video poker ----------

def poker_hand(cards):
    """The name of a five-card hand, as video poker pays it."""
    highs = sorted(high(card) for card in cards)
    counts = sorted((highs.count(one) for one in set(highs)), reverse=True)
    is_flush = len({card[-1] for card in cards}) == 1
    is_straight = counts[0] == 1 and (highs[4] - highs[0] == 4 or highs == [2, 3, 4, 5, 14])
    if is_flush and is_straight:
        return 'royal' if highs[0] == 10 else 'straight_flush'
    if counts[0] == 4:
        return 'four'
    if counts[:2] == [3, 2]:
        return 'full_house'
    if is_flush:
        return 'flush'
    if is_straight:
        return 'straight'
    if counts[0] == 3:
        return 'three'
    if counts[:2] == [2, 2]:
        return 'two_pair'
    if counts[0] == 2 and any(highs.count(one) == 2 and one >= 11 for one in highs):
        return 'jacks'
    return ''


class VideoPoker(Game):
    slug, name, kind = 'video-poker', 'Video Poker', CARDS
    tagline = 'Five cards. Keep the good ones, swap the rest once.'
    returned, returned_note = '97.30', 'with the best choices'
    how = (
        'You get five cards from a fresh deck of 52. Choose which to keep. The others are swapped once.',
        'A pair of jacks or better gives your bet back. The better the hand, the more it pays.',
    )
    exposure = 799
    # Hand -> (name, multiple of the bet).
    pays = {
        'royal': ('Royal flush', 800), 'straight_flush': ('Straight flush', 50), 'four': ('Four of a kind', 25),
        'full_house': ('Full house', 8), 'flush': ('Flush', 5), 'straight': ('Straight', 4), 'three': ('Three of a kind', 3),
        'two_pair': ('Two pair', 2), 'jacks': ('Jacks or better', 1),
    }
    # One in so many with the best choices, counted over all 2,598,960 deals and every way to keep cards.
    chances = {
        'royal': 40170, 'straight_flush': 9288, 'four': 423, 'full_house': 86.9, 'flush': 91.7, 'straight': 89.0,
        'three': 13.4, 'two_pair': 7.7, 'jacks': 4.7,
    }

    def play(self, draw, moves):
        self.choice(moves)
        deck = draw.shuffled(DECK)
        cards = [next(deck) for _card in range(5)]
        if len(moves) == 1:
            return Result(view={'cards': cards, 'held': [], 'hand': poker_hand(cards), 'swapped': False}, is_done=False, can=['hold'])
        held = moves[1]
        if len(moves) > 2 or not isinstance(held, list) or any(
            type(place) is not int or not 0 <= place < 5 for place in held
        ) or held != sorted(set(held)):
            raise IllegalMove('Choose which cards to keep.')
        cards = [card if place in held else next(deck) for place, card in enumerate(cards)]
        hand = poker_hand(cards)
        level = {'royal': 3, 'straight_flush': 2, 'four': 0}.get(hand)
        return Result(
            view={'cards': cards, 'held': held, 'hand': hand, 'swapped': True}, paid=Fraction(self.pays[hand][1] if hand else 0),
            trophy=None if level is None else (level, f'{self.pays[hand][0]} at video poker'),
        )

    def odds(self):
        return [('What pays', ('Hand', 'You get back, times the bet', 'About one in'), [
            (name, times(multiple), f'{self.chances[hand]:,}') for hand, (name, multiple) in self.pays.items()
        ])]


# ---------- Baccarat ----------

def baccarat_points(cards):
    return sum(place + 1 if place < 9 else 0 for place in (RANKS.index(rank_of(card)) for card in cards)) % 10


def banker_draws(total, third):
    """Whether the bank takes a third card. third: the points of the player's third card, or None without one."""
    if third is None:
        return total <= 5
    return total <= 2 or total <= 6 and {3: third != 8, 4: 2 <= third <= 7, 5: 4 <= third <= 7, 6: third in (6, 7)}[total]


class Baccarat(Game):
    slug, name, kind = 'baccarat', 'Baccarat', CARDS
    tagline = 'Two hands are dealt. Bet on which gets closer to 9.'
    choices = (('player', 'Player'), ('bank', 'Bank'), ('tie', 'Tie'))
    returned = '98.94 on Bank, 98.76 on Player and 85.64 on Tie'
    how = (
        'Bet on Player, Bank or a tie. Both are only names: neither hand is yours.',
        'Each hand gets two or three cards by fixed rules from eight fresh decks. Tens and pictures count 0, an ace 1, and only the last '
        'digit of the sum matters. Closer to 9 wins.',
        'Player pays your bet again. Bank does too, less 5% of the win, because it wins a little more often. A tie pays eight times your bet, '
        'and gives bets on Player and Bank back.',
    )
    exposure = 8
    wins = {'player': 44.62, 'bank': 45.86, 'tie': 9.52}

    def play(self, draw, moves):
        bet = self.choice(moves)
        if len(moves) > 1:
            raise IllegalMove('This round is over.')
        shoe = draw.shuffled(range(8 * 52))
        cards = (DECK[place % 52] for place in shoe)
        dealt = [next(cards) for _card in range(4)]
        player, bank = [dealt[0], dealt[2]], [dealt[1], dealt[3]]
        if max(baccarat_points(player), baccarat_points(bank)) < 8:
            third = None
            if baccarat_points(player) <= 5:
                player.append(next(cards))
                third = baccarat_points(player[2:])
            if banker_draws(baccarat_points(bank), third):
                bank.append(next(cards))
        totals = baccarat_points(player), baccarat_points(bank)
        winner = 'tie' if totals[0] == totals[1] else 'player' if totals[0] > totals[1] else 'bank'
        paid = Fraction(0)
        if winner == bet:
            paid = {'player': Fraction(2), 'bank': Fraction(195, 100), 'tie': Fraction(9)}[bet]
        elif winner == 'tie':
            paid = Fraction(1)
        return Result(view={'player': player, 'bank': bank, 'totals': totals, 'winner': winner, 'bet': bet}, paid=paid)

    def odds(self):
        return [('What pays', ('Bet', 'You get back, times the bet', 'Wins', 'Comes back in the long run'), [
            ('Player', '2x', f'{self.wins["player"]}%', '98.76%'), ('Bank', '1.95x', f'{self.wins["bank"]}%', '98.94%'),
            ('Tie', '9x', f'{self.wins["tie"]}%', '85.64%'),
        ])]


# ---------- Higher or lower ----------

class HighLow(Game):
    slug, name, kind = 'high-low', 'Higher or Lower', CARDS
    tagline = 'Guess the next card. Keep going, or take the win.'
    returned = '97.00'
    how = (
        'You see a card. Guess whether the next one is higher or lower. The same rank counts for both. An ace is the lowest, a king the highest.',
        'Every right guess raises your win, the more the harder it was. One wrong guess and the bet is gone. Take the win whenever you like.',
        'Every card is always equally likely. However far you go, 97% of all bets comes back in the long run.',
    )
    edge = Fraction(97, 100)
    most_paid = 500
    exposure = most_paid - 1

    @staticmethod
    def chance(card, guess):
        place = RANKS.index(rank_of(card))
        return Fraction(13 - place if guess == 'higher' else place + 1, 13)

    def play(self, draw, moves):
        self.choice(moves)
        cards, fair, stopped, is_wrong = [any_card(draw)], Fraction(1), False, False
        for move in moves[1:]:
            if stopped or is_wrong or move not in self._can(cards, fair):
                raise IllegalMove('That is not possible now.')
            if move == 'stop':
                stopped = True
                continue
            before, chance = RANKS.index(rank_of(cards[-1])), self.chance(cards[-1], move)
            cards.append(any_card(draw))
            now = RANKS.index(rank_of(cards[-1]))
            is_wrong = now < before if move == 'higher' else now > before
            fair /= chance
        can = [] if stopped or is_wrong else self._can(cards, fair)
        # Where nothing but stopping is left, the round ends by itself.
        is_done = not can or can == ['stop']
        paid = self.edge * fair if is_done and not is_wrong else Fraction(0)
        streak = len(cards) - 1
        return Result(
            view={
                'cards': cards, 'is_wrong': is_wrong, 'now': float(self.edge * fair) if streak else 0,
                'guesses': {} if is_done else {
                    guess: {'chance': float(self.chance(cards[-1], guess)), 'pays': float(self.edge * fair / self.chance(cards[-1], guess))}
                    for guess in can if guess != 'stop'
                },
            },
            paid=paid, is_done=is_done, can=[] if is_done else can,
            trophy=(2 if paid >= 250 else 1, f'{streak} right guesses in {self.name}') if paid >= 100 else None,
        )

    def _can(self, cards, fair):
        # A guess that can't be wrong would only cost time.
        guesses = [
            guess for guess in ('higher', 'lower')
            if self.chance(cards[-1], guess) < 1 and self.edge * fair / self.chance(cards[-1], guess) <= self.most_paid
        ]
        return [*guesses, *(['stop'] if len(cards) > 1 else [])]

    def odds(self):
        return [('A first guess', ('Card', 'Higher or the same', 'Pays', 'Lower or the same', 'Pays'), [
            (rank, *(text for guess in ('higher', 'lower') for text in (
                percent(self.chance(rank + 'S', guess)),
                '–' if self.chance(rank + 'S', guess) == 1 else times(round(self.edge / self.chance(rank + 'S', guess), 2)),
            ))) for rank in RANKS
        ])]


# ---------- Three card poker ----------

THREE_HANDS = ('High card', 'Pair', 'Flush', 'Straight', 'Three of a kind', 'Straight flush')


def three_cards(cards):
    """Something to compare hands of three cards by: (place in THREE_HANDS, ranks)."""
    highs = sorted((high(card) for card in cards), reverse=True)
    is_flush = len({card[-1] for card in cards}) == 1
    if highs == [14, 3, 2]:
        highs = [3, 2, 1]
    is_straight = highs[0] - highs[1] == highs[1] - highs[2] == 1
    if highs[0] == highs[2]:
        return 4, highs
    if is_flush and is_straight:
        return 5, highs
    if is_straight:
        return 3, highs
    if is_flush:
        return 2, highs
    if highs[0] == highs[1] or highs[1] == highs[2]:
        return 1, [highs[1], highs[2] if highs[0] == highs[1] else highs[0]]
    return 0, highs


class ThreeCard(Game):
    slug, name, kind = 'three-card', 'Three Card Poker', CARDS
    tagline = 'Three cards against three. Look at yours, then raise or fold.'
    returned, returned_note = '96.63', 'of the first bet, with the best choices'
    how = (
        'You and the dealer get three cards. Look at yours, then fold and lose your bet, or raise with a second bet of the same size.',
        'The dealer only plays with a queen or better. Without one, your first bet wins and the raise comes back. '
        'Otherwise the better hand wins both bets, and the same hand gives them back.',
        'With a straight or better you get a bonus on the first bet, even when the dealer is better.',
        'Straights beat flushes here, because with three cards they are rarer. Raise with queen, six, four or better.',
    )
    bonus = {3: 1, 4: 4, 5: 5}
    exposure, most_staked = 7, 2

    def play(self, draw, moves):
        self.choice(moves)
        deck = draw.shuffled(DECK)
        cards = [next(deck) for _card in range(6)]
        mine, theirs = cards[:3], cards[3:]
        hand = three_cards(mine)
        view = {'cards': mine, 'hand': THREE_HANDS[hand[0]], 'dealer': [], 'advice': 'raise' if hand >= (0, [12, 6, 4]) else 'fold'}
        if len(moves) == 1:
            return Result(view=view, is_done=False, can=['raise', 'fold'])
        if len(moves) > 2 or moves[1] not in ('raise', 'fold'):
            raise IllegalMove('Raise or fold.')
        other = three_cards(theirs)
        view.update(dealer=theirs, dealer_hand=THREE_HANDS[other[0]], dealer_plays=other >= (0, [12]))
        if moves[1] == 'fold':
            return Result(view={**view, 'result': 'fold'})
        if not view['dealer_plays']:
            result, paid = 'dealer_out', 3
        elif hand == other:
            result, paid = 'push', 2
        else:
            result, paid = ('win', 4) if hand > other else ('lose', 0)
        extra = self.bonus.get(hand[0], 0)
        trophy = None
        if hand[0] == 5:
            trophy = (2, 'Ace, king and queen of one suit at three card poker') if hand[1][0] == 14 else (0, 'Straight flush at three card poker')
        return Result(view={**view, 'result': result, 'bonus': extra}, staked=Fraction(2), paid=Fraction(paid + extra), trophy=trophy)

    def odds(self):
        counts = [0] * len(THREE_HANDS)
        for place, count in enumerate((16440, 3744, 1096, 720, 52, 48)):
            counts[place] = count
        return [('Hands', ('Hand', 'Chance', 'Bonus, times the first bet'), [
            (name, percent(Fraction(counts[place], 22100)), times(self.bonus[place]) if place in self.bonus else '–')
            for place, name in reversed(list(enumerate(THREE_HANDS)))
        ])]
