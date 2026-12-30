"""Small games with one idea each. All of them are worked out exactly."""
from fractions import Fraction
from math import comb

from .base import MINI, Game, IllegalMove, Result, percent, times


class Wheel(Game):
    slug, name, kind = 'wheel', 'Moon Wheel', MINI
    tagline = 'One spin, 24 places. Pick how wild the wheel is.'
    choices = (('calm', 'Calm'), ('brisk', 'Brisk'), ('wild', 'Wild'))
    how = (
        'Choose a wheel and spin. The place it stops at says how many times your bet you get.',
        'All 24 places are equally likely. The calm wheel pays small and often, the wild one big and rarely.',
    )
    exposure = 19
    returned = '96.67'
    # Multiples of the bet in tenths, clockwise.
    wheels = {
        'calm': (12, 0, 12, 15, 12, 0, 12, 15, 12, 12, 12, 0, 12, 15, 12, 0, 12, 15, 12, 12, 0, 12, 16, 0),
        'brisk': (0, 20, 0, 15, 0, 30, 0, 20, 0, 15, 0, 20, 0, 50, 0, 20, 0, 0, 15, 0, 0, 12, 15, 0),
        'wild': (0, 0, 0, 0, 0, 16, 0, 0, 0, 0, 0, 16, 0, 0, 0, 0, 0, 0, 0, 0, 0, 200, 0, 0),
    }

    def play(self, draw, moves):
        wheel = self.wheels[self.choice(moves)]
        if len(moves) > 1:
            raise IllegalMove('This round is over.')
        place = draw.below(len(wheel))
        return Result(view={'place': place, 'wheel': [tenths / 10 for tenths in wheel]}, paid=Fraction(wheel[place], 10))

    def returned_exactly(self):
        return {name: Fraction(sum(wheel), 10 * len(wheel)) for name, wheel in self.wheels.items()}

    def odds(self):
        rows = []
        for value, label in self.choices:
            wheel = self.wheels[value]
            for tenths in sorted(set(wheel), reverse=True):
                rows.append((label, times(Fraction(tenths, 10)), f'{wheel.count(tenths)} of {len(wheel)}'))
        return [('Places on each wheel', ('Wheel', 'Pays, times the bet', 'Places'), rows)]


class LightDrop(Game):
    slug, name, kind = 'light-drop', 'Light Drop', MINI
    tagline = 'A light falls through 12 rows of lanterns. The edges pay the most.'
    choices = (('low', 'Low risk'), ('middle', 'Middle'), ('high', 'High risk'))
    how = (
        'Choose a risk and let go. At each of the 12 lanterns the light goes left or right, both equally likely.',
        'Most lights end near the middle. The further out one lands, the more it pays.',
    )
    rows = 12
    exposure = 129
    returned = '96.7 to 96.9'
    # Multiples of the bet in tenths, from the edge to the middle. The other side is the same.
    pays = {
        'low': (80, 25, 14, 13, 11, 10, 5),
        'middle': (250, 100, 36, 20, 11, 6, 3),
        'high': (1300, 240, 80, 20, 7, 2, 2),
    }

    def slots(self, risk):
        side = self.pays[risk]
        return side + side[-2::-1]

    def play(self, draw, moves):
        slots = self.slots(self.choice(moves))
        if len(moves) > 1:
            raise IllegalMove('This round is over.')
        path = [draw.below(2) for _row in range(self.rows)]
        paid = Fraction(slots[sum(path)], 10)
        return Result(
            view={'path': path, 'slot': sum(path), 'slots': [tenths / 10 for tenths in slots]}, paid=paid,
            trophy=(2, f'{times(paid)} the bet in {self.name}') if paid >= 100 else None,
        )

    def returned_exactly(self):
        return {
            risk: Fraction(sum(comb(self.rows, slot) * tenths for slot, tenths in enumerate(self.slots(risk))), 10 * 2 ** self.rows)
            for risk in self.pays
        }

    def odds(self):
        middle = self.rows // 2
        return [('Where it lands', ('Steps from the middle', 'Chance', *(label for _value, label in self.choices)), [
            (middle - slot, percent(Fraction(comb(self.rows, slot) * (1 if slot == middle else 2), 2 ** self.rows)),
             *(times(Fraction(self.pays[value][slot], 10)) for value, _label in self.choices))
            for slot in range(middle + 1)
        ])]


class Scratch(Game):
    slug, name, kind = 'scratch', 'Garden Scratch', MINI
    tagline = 'Scratch nine fields. Three of the same win.'
    how = (
        'Buy a card and scratch it. When three fields show the same picture, you win what stands under it.',
        'The prize is drawn when you buy the card. Scratching only shows it, so nothing you do changes it.',
    )
    exposure = 499
    returned = '94.50'
    # (symbol, name, multiple of the bet, how many of 20,000 cards).
    prizes = (
        ('crown', 'Crown', 500, 5), ('star', 'Star', 100, 20), ('lantern', 'Lantern', 25, 120), ('sun', 'Sun drop', 10, 400),
        ('moon', 'Moon drop', 4, 800), ('leaf', 'Leaf', 2, 1400), ('light', 'Light', 1, 1400),
    )
    cards = 20_000

    def play(self, draw, moves):
        self.choice(moves)
        if len(moves) > 1:
            raise IllegalMove('This round is over.')
        weights = [count for *_prize, count in self.prizes]
        found = draw.weighted([*weights, self.cards - sum(weights)])
        symbols = [symbol for symbol, *_rest in self.prizes]
        won = self.prizes[found] if found < len(self.prizes) else None
        # Everything else is there at most twice, so that a card can be read in only one way.
        others = [symbol for symbol in symbols if not won or symbol != won[0]] * 2
        fields = [won[0]] * 3 if won else []
        rest = draw.shuffled(others)
        fields += [next(rest) for _field in range(9 - len(fields))]
        return Result(
            view={'fields': list(draw.shuffled(fields)), 'won': won[0] if won else ''}, paid=Fraction(won[2] if won else 0),
            trophy=(3 if won[2] == 500 else 1, f'{won[1]} card, {won[2]}x the bet in {self.name}') if won and won[2] >= 100 else None,
        )

    def returned_exactly(self):
        return Fraction(sum(multiple * count for _symbol, _name, multiple, count in self.prizes), self.cards)

    def odds(self):
        return [('What is on the cards', ('Three of', 'Pays, times the bet', 'Chance'), [
            (name, times(multiple), percent(Fraction(count, self.cards))) for _symbol, name, multiple, count in self.prizes
        ])]


class Thorns(Game):
    slug, name, kind = 'thorns', 'Thorn Field', MINI
    tagline = 'Turn over leaves. Every light raises your win, a thorn ends it.'
    choices = (('3', '3 thorns'), ('6', '6 thorns'), ('12', '12 thorns'))
    how = (
        'Choose how many thorns hide under the 25 leaves. Turn over a leaf: a light raises your win, a thorn ends the round and your bet is gone.',
        'Stop whenever you like and take the win. The thorns are placed before your first leaf and do not move.',
        'However far you go, 97% of all bets comes back in the long run. Going on is neither better nor worse, only wilder.',
    )
    fields = 25
    edge = Fraction(97, 100)
    # Going on stops where a win would be higher than this.
    most_paid = 500
    exposure = most_paid - 1
    returned = '97.00'

    def pays(self, thorns, lights):
        """What stopping after so many lights gives: the fair price of having come so far, less 3%."""
        if not lights:
            return Fraction(0)
        return self.edge * Fraction(comb(self.fields, lights), comb(self.fields - thorns, lights))

    def play(self, draw, moves):
        thorns = int(self.choice(moves))
        hidden = set()
        for field in draw.shuffled(range(self.fields)):
            hidden.add(field)
            if len(hidden) == thorns:
                break
        turned, hit, stopped = [], None, False
        for move in moves[1:]:
            if hit is not None or stopped or not self._can_go_on(thorns, len(turned)):
                raise IllegalMove('This round is over.')
            if move == 'stop':
                if not turned:
                    raise IllegalMove('Turn over a leaf first.')
                stopped = True
            elif type(move) is not int or not 0 <= move < self.fields or move in turned:
                raise IllegalMove('Choose a leaf that is still closed.')
            elif move in hidden:
                hit = move
            else:
                turned.append(move)
        lights, goes_on = len(turned), self._can_go_on(thorns, len(turned))
        is_done = hit is not None or stopped or not goes_on
        paid = Fraction(0) if hit is not None or not is_done else self.pays(thorns, lights)
        return Result(
            view={
                'turned': turned, 'hit': hit, 'thorns': sorted(hidden) if is_done else [], 'count': thorns,
                'now': float(self.pays(thorns, lights)), 'next': float(self.pays(thorns, lights + 1)) if goes_on else None,
                'chance': float(Fraction(self.fields - thorns - lights, self.fields - lights)) if goes_on else None,
            },
            paid=paid, is_done=is_done, can=[] if is_done else ['turn', *(['stop'] if turned else [])],
            trophy=(2 if paid >= 250 else 1, f'{lights} lights among {thorns} thorns in {self.name}') if paid >= 100 else None,
        )

    def _can_go_on(self, thorns, lights):
        return lights < self.fields - thorns and self.pays(thorns, lights + 1) <= self.most_paid

    def odds(self):
        rows = []
        for value, label in self.choices:
            for lights in (1, 2, 3, 5, 8, 12):
                if self._can_go_on(int(value), lights - 1) and lights <= self.fields - int(value):
                    chance = Fraction(comb(self.fields - int(value), lights), comb(self.fields, lights))
                    rows.append((label, lights, times(round(self.pays(int(value), lights), 2)), percent(chance)))
        return [('What stopping pays', ('Field', 'Lights found', 'Pays, times the bet', 'Chance to get there'), rows)]
