"""What every game of the casino is made of.

A game only knows chance and multiples of the bet. It never sees coins, players or the database. The same draw
and the same moves always give the same result, so a round is stored as its moves and played again from the start
whenever somebody looks at it.
"""
from dataclasses import dataclass, field
from fractions import Fraction

SLOTS, MINI, CARDS = 'slots', 'mini', 'cards'


class IllegalMove(ValueError):
    """The rules do not allow this. The message is shown to the player."""


@dataclass
class Result:
    """A round as far as it was played. staked and paid are multiples of the bet."""

    view: dict
    paid: Fraction = Fraction(0)
    staked: Fraction = Fraction(1)
    is_done: bool = True
    # What the player can do next.
    can: list = field(default_factory=list)
    # A rare result: (level from 0 to 3, what happened).
    trophy: tuple = None


class Game:
    slug = name = kind = tagline = ''
    # The most that the casino can lose on one round, as a multiple of the bet, with every raise.
    exposure = 0
    # The most that the player can stake in one round, as a multiple of the bet.
    most_staked = 1
    # What comes back of all bets in the long run, in percent, with the best choices.
    returned = ''
    # Said behind that number where there is something to choose.
    returned_note = ''
    # What is chosen before the round: (value, label). The first is the default.
    choices = ()
    how = ()

    def play(self, draw, moves):
        """Play the moves from the start. moves[0] is what was chosen before the round, or ''."""
        raise NotImplementedError

    def choice(self, moves):
        chosen = moves[0] if moves else ''
        if chosen not in ([value for value, *_rest in self.choices] or ['']):
            raise IllegalMove('Choose one of the options first.')
        return chosen

    def odds(self):
        """Tables for the page about the odds: [(title, (headings), [row, ...])]."""
        return []


def times(multiple):
    """A multiple of the bet for people: 2.5x."""
    return f'{float(multiple):,.4f}'.rstrip('0').rstrip('.') + 'x'


def percent(chance):
    """A chance for people, and as one in so many when it is small."""
    chance = Fraction(chance)
    if not chance:
        return 'Never'
    return f'{float(chance) * 100:.2f}%' if chance > Fraction(1, 200) else f'1 in {round(1 / chance):,}'
