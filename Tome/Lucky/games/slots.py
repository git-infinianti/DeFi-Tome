"""Slot machines: reels that stop anywhere with the same chance, and symbols that pay from left to right.

What a machine gives back is not measured but worked out from its reels, see returned_exactly(). Only the cap on
what one spin can pay is left out of that. It is reached so rarely that it does not change the number shown.
"""
from fractions import Fraction
from itertools import product

from .base import SLOTS, Game, IllegalMove, Result, percent, times

WILD, SCATTER = 'W', 'S'
ROWS = 3
# Row of each reel, for every way to draw a line across five reels. Machines use the first ones.
LINES_5 = (
    (1, 1, 1, 1, 1), (0, 0, 0, 0, 0), (2, 2, 2, 2, 2), (0, 1, 2, 1, 0), (2, 1, 0, 1, 2),
    (0, 0, 1, 2, 2), (2, 2, 1, 0, 0), (1, 0, 1, 2, 1), (1, 2, 1, 0, 1), (1, 0, 0, 0, 1),
    (1, 2, 2, 2, 1), (0, 1, 1, 1, 0), (2, 1, 1, 1, 2), (0, 1, 0, 1, 0), (2, 1, 2, 1, 2),
    (1, 1, 0, 1, 1), (1, 1, 2, 1, 1), (0, 0, 2, 0, 0), (2, 2, 0, 2, 2), (0, 2, 2, 2, 0),
)
LINES_3 = ((1, 1, 1), (0, 0, 0), (2, 2, 2), (0, 1, 2), (2, 1, 0))


class SlotMachine(Game):
    kind = SLOTS
    # One text per reel. Every letter is a symbol, and the reel is a circle.
    reels = ()
    # Letter -> (name, what 3, 4 and 5 of them pay as a multiple of the bet on one line).
    symbols = {}
    # None: any place on neighbouring reels counts, and pays are multiples of the whole bet / 25.
    lines = ()
    # Scatters seen -> multiple of the whole bet.
    scatter_pays = {}
    # Free spins from three scatters on, and what their wins are multiplied by.
    free_spins, free_times = 0, 1
    # (multiplier, weight) drawn for each spin.
    boosts = ((1, 1),)
    # The most that one round pays, as a multiple of the bet.
    most_paid = 1000

    @property
    def exposure(self):
        return self.most_paid - 1

    @property
    def shares(self):
        """How many parts the bet is split in."""
        return len(self.lines) if self.lines else 25

    # ---------- Playing ----------

    def play(self, draw, moves):
        self.choice(moves)
        if len(moves) > 1:
            raise IllegalMove('This round is over.')
        first = self._spin(draw, 1)
        spins = [first]
        if self.free_spins and first['scatters'] >= 3:
            spins += [self._spin(draw, self.free_times) for _spin in range(self.free_spins)]
        total = sum(spin.pop('paid') for spin in spins)
        paid = min(total, Fraction(self.most_paid))
        return Result(
            view={**first, 'free': spins[1:], 'is_capped': total > paid}, paid=paid, trophy=self._trophy(paid),
        )

    def _trophy(self, paid):
        for level, least in ((3, 500), (2, 250), (1, 100), (0, 50)):
            if paid >= least:
                return level, f'{times(paid)} the bet on {self.name}'

    def _spin(self, draw, multiplier):
        stops = [draw.below(len(reel)) for reel in self.reels]
        boost = self.boosts[draw.weighted([weight for _times, weight in self.boosts])][0] if len(self.boosts) > 1 else 1
        grid = [self._window(reel, stop) for reel, stop in zip(self.reels, stops)]
        wins = self._line_wins(grid) if self.lines else self._way_wins(grid)
        scatters = sum(column.count(SCATTER) for column in grid)
        paid = sum((win['pays'] for win in wins), Fraction(0)) + self.scatter_pays.get(scatters, 0)
        for win in wins:
            win['pays'] = float(win['pays'] * boost * multiplier)
        return {
            'stops': stops, 'grid': grid, 'wins': wins, 'scatters': scatters, 'boost': boost,
            'paid': Fraction(paid) * boost * multiplier,
        }

    @staticmethod
    def _window(reel, stop):
        return [reel[(stop + row) % len(reel)] for row in range(ROWS)]

    def _line_wins(self, grid):
        wins = []
        for number, line in enumerate(self.lines):
            symbol, count, pays = self.line_pays([grid[reel][row] for reel, row in enumerate(line)])
            if pays:
                wins.append({
                    'line': number + 1, 'symbol': symbol, 'count': count, 'pays': Fraction(pays, self.shares),
                    'cells': [[reel, line[reel]] for reel in range(count)],
                })
        return wins

    def line_pays(self, row):
        """The best that a row pays from the left: (symbol, how many, multiple of the bet on the line)."""
        best = '', 0, 0
        for symbol, (_name, pays) in self.symbols.items():
            count = 0
            for one in row:
                if one != symbol and (one != WILD or symbol == SCATTER):
                    break
                count += 1
            if count in pays and pays[count] > best[2]:
                best = symbol, count, pays[count]
        return best

    def _way_wins(self, grid):
        wins = []
        for symbol, (_name, pays) in self.symbols.items():
            if symbol in (WILD, SCATTER):
                continue
            hits = [[row for row in range(ROWS) if column[row] in (symbol, WILD)] for column in grid]
            count = next((reel for reel, rows in enumerate(hits) if not rows), len(hits))
            if count in pays:
                ways = 1
                for rows in hits[:count]:
                    ways *= len(rows)
                wins.append({
                    'line': 0, 'symbol': symbol, 'count': count, 'ways': ways, 'pays': Fraction(pays[count] * ways, self.shares),
                    'cells': [[reel, row] for reel in range(count) for row in hits[reel]],
                })
        return wins

    # ---------- The odds ----------

    def returned_exactly(self):
        """What comes back of the bets in the long run, as a fraction, without the cap."""
        spin = (self._lines_return() if self.lines else self._ways_return()) + sum(
            chance * self.scatter_pays.get(count, 0) for count, chance in enumerate(self.scatter_chances())
        )
        spin *= Fraction(sum(times * weight for times, weight in self.boosts), sum(weight for _times, weight in self.boosts))
        return spin * (1 + self.free_chance() * self.free_spins * self.free_times)

    def _lines_return(self):
        # Every line sees the same symbols with the same chances, so one stands for all.
        chances = [{one: Fraction(reel.count(one), len(reel)) for one in set(reel)} for reel in self.reels]
        total = Fraction(0)
        for row in product(*chances):
            pays = self.line_pays(row)[2]
            if pays:
                chance = Fraction(pays)
                for reel, one in enumerate(row):
                    chance *= chances[reel][one]
                total += chance
        return total

    def _ways_return(self):
        total = Fraction(0)
        for symbol, (_name, pays) in self.symbols.items():
            if symbol in (WILD, SCATTER):
                continue
            # For each reel: how many are seen on average, and how often none is.
            seen = [Fraction(ROWS * sum(one in (symbol, WILD) for one in reel), len(reel)) for reel in self.reels]
            none = [Fraction(sum(not {symbol, WILD} & set(self._window(reel, stop)) for stop in range(len(reel))), len(reel)) for reel in self.reels]
            for count, multiple in pays.items():
                part = Fraction(multiple, self.shares) * (none[count] if count < len(self.reels) else 1)
                for reel in range(count):
                    part *= seen[reel]
                total += part
        return total

    def scatter_chances(self):
        """The chance of 0, 1, 2 ... scatters in one spin."""
        chances = [Fraction(1)]
        for reel in self.reels:
            seen = [self._window(reel, stop).count(SCATTER) for stop in range(len(reel))]
            here = [Fraction(seen.count(count), len(reel)) for count in range(ROWS + 1)]
            mixed = [Fraction(0)] * (len(chances) + ROWS)
            for before, chance in enumerate(chances):
                for count, more in enumerate(here):
                    mixed[before + count] += chance * more
            chances = mixed
        return chances

    def free_chance(self):
        return sum(self.scatter_chances()[3:]) if self.free_spins else Fraction(0)

    def odds(self):
        counts = sorted({count for _name, pays in self.symbols.values() for count in pays}, reverse=True)
        unit = 'the bet on one line' if self.lines else 'a 25th of the bet, for each way'
        tables = [(
            f'What pays, times {unit}', ('Symbol', *(f'{count} in a row' for count in counts)),
            [(name, *(times(pays[count]) if count in pays else '–' for count in counts)) for name, pays in self.symbols.values() if pays],
        ), (
            'The reels', ('Symbol', *(f'Reel {number + 1}' for number in range(len(self.reels)))),
            [(name, *(f'{reel.count(letter)} of {len(reel)}' for reel in self.reels)) for letter, (name, _pays) in self.symbols.items()],
        )]
        if self.scatter_pays:
            tables.append((
                f'{self.symbols[SCATTER][0]}, anywhere', ('Seen', 'Pays, times the bet', 'Chance'),
                [(count, times(pays), percent(self.scatter_chances()[count])) for count, pays in self.scatter_pays.items()],
            ))
        if len(self.boosts) > 1:
            total = sum(weight for _times, weight in self.boosts)
            tables.append(('The multiplier of a spin', ('Wins count', 'Chance'),
                           [(f'{boost} times', percent(Fraction(weight, total))) for boost, weight in self.boosts]))
        return tables
