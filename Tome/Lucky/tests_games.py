"""The games of the casino without coins or players: do they give back what they say, and do they keep to their rules?"""
import json
from collections import Counter
from fractions import Fraction
from itertools import combinations, product

from django.test import SimpleTestCase

from Lucky.games import BY_SLUG, GAMES, _rules, fingerprint
from Lucky.games.base import SLOTS, IllegalMove
from Lucky.games.cards import (
    DECK, RANKS, SUITS, banker_draws, best_move, blackjack_return, points, poker_hand, three_cards,
)
from Lucky.games.fair import Draw, commitment
from Lucky.games.slots import SCATTER, WILD

SECRET = '5a' * 32
# HMAC-SHA256 with the key 'secret' over 'word:7:0' and then 'word:7:1', in pieces of four bytes.
KNOWN = [
    1374972891, 3708751703, 1972713022, 4092405873, 4116323959,
    1772709745, 3261025277, 2272736433, 1708988444,
]
MACHINES = [game for game in GAMES if game.kind == SLOTS]


class Fixed:
    """A draw where the test says which cards come. The suits do not matter, so they go round."""

    def __init__(self, ranks):
        self._cards = [DECK.index(rank + SUITS[place % 4]) for place, rank in enumerate(ranks.split())]

    def below(self, count):
        return self._cards.pop(0)


def cards(text):
    return text.split()


def rounds(slug, count, choose, first='', word='test'):
    """Play whole rounds. choose says the next move from (result, number of the round)."""
    game = BY_SLUG[slug]
    for number in range(count):
        moves = [first]
        result = game.play(Draw(SECRET, word, number), moves)
        while not result.is_done:
            moves.append(choose(result, number))
            result = game.play(Draw(SECRET, word, number), moves)
        yield moves, result


def average(results):
    """What came back, in shares of the first bet, as the stated returns count it."""
    back = [float(result.paid - result.staked + 1) for _moves, result in results]
    return sum(back) / len(back)


def any_move(result, number):
    """Some allowed move, a different one each round."""
    move = result.can[number % len(result.can)]
    if move == 'turn':
        return next(field for field in range(number % 25, 50) if field % 25 not in result.view['turned']) % 25
    return [place for place in range(5) if number >> place & 1] if move == 'hold' else move


class DrawTests(SimpleTestCase):
    def test_known_answers(self):
        draw = Draw('secret', 'word', 7)
        self.assertEqual([draw.below(2 ** 32) for _number in range(9)], KNOWN)
        self.assertEqual(commitment('secret'), '2bb80d537b1da3e38bd30361aa855686bde0eacd7162fef6a25fe97bf527a25b')

    def test_every_number_is_equally_likely(self):
        draw = Draw(SECRET, 'even', 1)
        for count in (2, 13, 52):
            seen = Counter(draw.below(count) for _number in range(26_000))
            self.assertEqual(set(seen), set(range(count)))
            expected = 26_000 / count
            spread = sum((seen[number] - expected) ** 2 / expected for number in range(count))
            # Chi squared: on average count - 1, and more than five standard deviations above it never happens.
            self.assertLess(spread, count - 1 + 5 * (2 * (count - 1)) ** 0.5)

    def test_numbers_from_the_uneven_end_are_drawn_again(self):
        draw = Draw(SECRET, 'end', 1)
        numbers = iter([2 ** 32 - 1, 2 ** 32 - 2 ** 32 % 52, 2 ** 32 - 2 ** 32 % 52 - 1])
        draw._four = lambda: next(numbers)
        self.assertEqual(draw.below(52), 51)

    def test_shuffled_and_weighted(self):
        draw = Draw(SECRET, 'mix', 1)
        self.assertEqual(sorted(draw.shuffled(DECK)), sorted(DECK))
        orders = Counter(tuple(draw.shuffled('abc')) for _number in range(6000))
        self.assertEqual(len(orders), 6)
        self.assertTrue(all(850 < seen < 1150 for seen in orders.values()))
        found = Counter(draw.weighted([1, 0, 3]) for _number in range(4000))
        self.assertEqual(set(found), {0, 2})
        self.assertTrue(900 < found[0] < 1100)


class EveryGameTests(SimpleTestCase):
    def test_same_moves_give_the_same_round(self):
        for game in GAMES:
            for first in [value for value, *_label in game.choices] or ['']:
                for number, (moves, result) in enumerate(rounds(game.slug, 60, any_move, first)):
                    with self.subTest(game=game.slug, moves=moves):
                        self.assertEqual(game.play(Draw(SECRET, 'test', number), moves), result)
                        self.assertLessEqual(result.paid - result.staked, game.exposure)
                        self.assertLessEqual(result.staked, game.most_staked)
                        self.assertGreaterEqual(result.paid, 0)
                        self.assertEqual(result.can, [])
                        json.dumps(result.view)
                        # Nothing goes on after the end.
                        for move in ('stop', 'hit', 'stand', 'raise', 0, [0], None):
                            with self.assertRaises(IllegalMove):
                                game.play(Draw(SECRET, 'test', number), [*moves, move])

    def test_unknown_choices_are_refused(self):
        for game in GAMES:
            for chosen in ('nonsense', None, 3, ['calm']):
                with self.subTest(game=game.slug, chosen=chosen), self.assertRaises(IllegalMove):
                    game.play(Draw(SECRET, 'test', 1), [chosen])

    def test_pages_have_what_they_need(self):
        self.assertEqual(len(BY_SLUG), len(GAMES))
        for game in GAMES:
            with self.subTest(game=game.slug):
                self.assertTrue(game.name and game.tagline and game.how and game.returned)
                self.assertGreater(game.exposure, 0)
                for _title, headings, rows in game.odds():
                    self.assertTrue(rows)
                    self.assertTrue(all(len(row) == len(headings) for row in rows))

    def test_fingerprint_covers_the_numbers(self):
        before = fingerprint()
        self.assertEqual(before, fingerprint())
        machine = BY_SLUG['starfall']
        machine.boosts = ((1, 1),)
        try:
            self.assertNotEqual(before, fingerprint())
        finally:
            del machine.boosts
        self.assertEqual(before, fingerprint())
        for slug, name in (('wheel', 'wheels'), ('light-drop', 'pays'), ('scratch', 'prizes'), ('thorns', 'edge'), ('video-poker', 'pays')):
            self.assertIn(name, _rules(BY_SLUG[slug]))


class MachineTests(SimpleTestCase):
    def test_returns_are_what_they_say(self):
        for machine in MACHINES:
            with self.subTest(machine=machine.slug):
                exact = machine.returned_exactly() * 100
                self.assertEqual(f'{float(exact):.2f}', machine.returned)
                self.assertTrue(95 <= exact <= Fraction(193, 2))

    def test_reels_are_well_formed(self):
        for machine in MACHINES:
            with self.subTest(machine=machine.slug):
                self.assertEqual(set(''.join(machine.reels)), set(machine.symbols))
                self.assertEqual(set(machine.art), set(machine.symbols))
                for reel in machine.reels:
                    for stop in range(len(reel)):
                        self.assertLessEqual(machine._window(reel, stop).count(SCATTER), 1)
        self.assertFalse(any(WILD in BY_SLUG['tide-pool'].reels[reel] for reel in (0, 4)))

    def test_every_stop_of_the_small_machine(self):
        machine = BY_SLUG['lucky-lanterns']
        paid = [
            sum(win['pays'] for win in machine._line_wins([machine._window(reel, stop) for reel, stop in zip(machine.reels, stops)]))
            for stops in product(*(range(len(reel)) for reel in machine.reels))
        ]
        self.assertEqual(Fraction(sum(paid), len(paid)), machine.returned_exactly())
        # Nothing is cut off here: the best spin pays exactly the most.
        self.assertEqual(max(paid), machine.most_paid)

    def test_lines(self):
        machine = BY_SLUG['night-garden']
        self.assertEqual(machine.line_pays('RRWAA'), ('R', 3, 100))
        self.assertEqual(machine.line_pays('WWRRR'), ('R', 5, 2000))
        # Three wild ones are worth more than four aces with them.
        self.assertEqual(machine.line_pays('WWWAJ'), ('W', 3, 250))
        self.assertEqual(machine.line_pays('WWWWW'), ('W', 5, 10000))
        self.assertEqual(machine.line_pays('ARRRR')[2], 0)
        self.assertEqual(machine.line_pays('SSSAA')[2], 0)
        self.assertEqual(machine.line_pays('WSWWW')[2], 0)
        self.assertEqual(len(set(machine.lines)), 20)

    def test_ways(self):
        machine = BY_SLUG['tide-pool']
        grid = [list('TAT'), list('TWK'), list('QTO'), list('JGC'), list('TTT')]
        self.assertEqual([(win['symbol'], win['count'], win['ways']) for win in machine._way_wins(grid)], [('T', 3, 4)])
        self.assertEqual(machine._way_wins(grid)[0]['pays'], Fraction(75 * 4, machine.shares))

    def test_free_spins_and_cap(self):
        for slug in ('night-garden', 'tide-pool'):
            machine = BY_SLUG[slug]
            free = [result for _moves, result in rounds(slug, 1500, any_move) if result.view['free']]
            self.assertTrue(free)
            for result in free:
                self.assertGreaterEqual(result.view['scatters'], 3)
                self.assertEqual(len(result.view['free']), machine.free_spins)

        machine = BY_SLUG['starfall']

        class Best:
            stops = [reel.index(WILD) for reel in machine.reels]

            def below(self, count):
                return self.stops.pop(0)

            def weighted(self, weights):
                return len(weights) - 1

        result = machine.play(Best(), [''])
        self.assertEqual((result.paid, result.view['is_capped'], result.view['boost']), (1000, True, 10))
        self.assertEqual(result.trophy[0], 3)

    def test_spins_come_near_the_stated_return(self):
        # Rare wins weigh a lot, so this only finds big mistakes. Every stop of a machine is counted exactly above.
        for machine in MACHINES:
            with self.subTest(machine=machine.slug):
                results = list(rounds(machine.slug, 5000, any_move))
                self.assertAlmostEqual(average(results), float(machine.returned) / 100, delta=0.25)
                hits = sum(result.paid > 0 for _moves, result in results) / len(results)
                self.assertTrue(0.2 < hits < 0.36)


class MiniTests(SimpleTestCase):
    def test_returns_are_what_they_say(self):
        wheel, drop, scratch = (BY_SLUG[slug] for slug in ('wheel', 'light-drop', 'scratch'))
        self.assertEqual({f'{float(back) * 100:.2f}' for back in wheel.returned_exactly().values()}, {wheel.returned})
        back = [f'{float(back) * 100:.1f}' for back in drop.returned_exactly().values()]
        self.assertEqual(f'{min(back)} to {max(back)}', drop.returned)
        self.assertEqual(f'{float(scratch.returned_exactly()) * 100:.2f}', scratch.returned)
        self.assertEqual(max(tenths for places in wheel.wheels.values() for tenths in places) / 10 - 1, wheel.exposure)
        self.assertEqual(max(tenths for side in drop.pays.values() for tenths in side) / 10 - 1, drop.exposure)
        self.assertEqual(max(multiple for _symbol, _name, multiple, _count in scratch.prizes) - 1, scratch.exposure)

    def test_rounds_come_near_the_stated_return(self):
        for value, back in BY_SLUG['wheel'].returned_exactly().items():
            self.assertAlmostEqual(average(list(rounds('wheel', 5000, any_move, value))), float(back), delta=0.25)
        for value, back in BY_SLUG['light-drop'].returned_exactly().items():
            self.assertAlmostEqual(average(list(rounds('light-drop', 5000, any_move, value))), float(back), delta=0.25)

    def test_scratch_cards_show_one_prize_at_most(self):
        for _moves, result in rounds('scratch', 1000, any_move):
            seen = Counter(result.view['fields'])
            self.assertEqual(sum(seen.values()), 9)
            self.assertEqual([symbol for symbol, count in seen.items() if count >= 3], [result.view['won']] if result.paid else [])
            self.assertLessEqual(max(seen.values()), 3)

    def test_thorns_give_back_the_same_wherever_one_stops(self):
        game = BY_SLUG['thorns']
        for thorns in (3, 6, 12):
            lights, before = 0, game.edge
            while game._can_go_on(thorns, lights):
                chance = Fraction(game.fields - thorns - lights, game.fields - lights)
                lights += 1
                # One more leaf is a fair bet, so no plan is better than another.
                self.assertEqual(chance * game.pays(thorns, lights), before)
                before = game.pays(thorns, lights)
                self.assertLessEqual(before - 1, game.exposure)
            self.assertGreater(lights, 3)

    def test_thorns_moves(self):
        game = BY_SLUG['thorns']

        def play(*moves):
            return game.play(Draw(SECRET, 'thorns', 1), ['3', *moves])
        thorns = play().view['thorns']
        self.assertEqual(thorns, [], 'The thorns must stay hidden while the round is open.')
        free = [field for field in range(25) if play(field).view['hit'] is None]
        self.assertEqual(len(free), 22)
        thorn = next(field for field in range(25) if field not in free)
        for moves in (('stop',), (-1,), (25,), (True,), ('3',), (1.0,), (free[0], free[0]), (thorn, free[0]), (free[0], 'stop', free[1])):
            with self.subTest(moves=moves), self.assertRaises(IllegalMove):
                play(*moves)
        self.assertEqual((play(thorn).paid, play(thorn).is_done), (0, True))
        self.assertEqual(play(free[0]).paid, 0)
        self.assertEqual(play(free[0], 'stop').paid, game.pays(3, 1))
        self.assertEqual(play(free[0], 'stop').view['thorns'], [field for field in range(25) if field not in free])


class BlackjackTests(SimpleTestCase):
    def play(self, ranks, *moves):
        """Ranks in the order they are dealt: you, dealer, you, dealer hidden, then the rest."""
        return BY_SLUG['blackjack'].play(Fixed(ranks), ['', *moves])

    def test_points(self):
        for text, expected in (
            ('AS KS', (21, True)), ('AS AH', (12, True)), ('AS AH 9C', (21, True)), ('AS 5H 10C', (16, False)), ('KS QH 2C', (22, False)),
        ):
            self.assertEqual(points(cards(text)), expected)

    def test_blackjacks(self):
        result = self.play('A 5 K 9')
        self.assertEqual((result.paid, result.staked, result.view['results']), (Fraction(5, 2), 1, ['blackjack']))
        both = self.play('A K J A')
        self.assertEqual((both.paid, both.view['results']), (1, ['push']))
        # The dealer has one: over at once, and only the first bet is lost.
        lost = self.play('10 A 9 K')
        self.assertEqual((lost.is_done, lost.paid, lost.staked, lost.view['results']), (True, 0, 1, ['lose']))
        with self.assertRaises(IllegalMove):
            self.play('10 A 9 K', 'double')

    def test_double(self):
        won = self.play('6 6 5 10 K 9', 'double')
        self.assertEqual((won.paid, won.staked, won.is_done), (4, 2, True))
        self.assertEqual(self.play('6 6 5 10 8 3', 'double').paid, 2)
        self.assertEqual(self.play('6 6 5 10 2 K', 'double').paid, 4)
        self.assertEqual(self.play('10 6 5 10 K', 'double').paid, 0)
        with self.assertRaises(IllegalMove):
            self.play('2 6 3 10 2 K', 'hit', 'double')

    def test_split(self):
        # Each ace gets one card, and 21 with it is no blackjack.
        aces = self.play('A 6 A 10 K 9 10', 'split')
        self.assertEqual((aces.is_done, aces.staked, aces.paid), (True, 2, 4))
        self.assertEqual([hand['total'] for hand in aces.view['hands']], [21, 20])
        with self.assertRaises(IllegalMove):
            self.play('A 6 A 10 K 9 10', 'split', 'hit')
        # Both hands doubled is the most there is.
        most = self.play('8 6 8 10 3 2 10 10 K', 'split', 'double', 'double')
        self.assertEqual((most.staked, most.paid, most.paid - most.staked), (4, 8, BY_SLUG['blackjack'].exposure))
        self.assertNotIn('split', self.play('8 6 8 10 8 8', 'split').can)
        # A king and a queen are not the same rank.
        self.assertNotIn('split', self.play('K 6 Q 10').can)
        with self.assertRaises(IllegalMove):
            self.play('K 6 Q 10 2 3', 'split')

    def test_dealer(self):
        # An ace and a six stand, and the hidden card stays hidden while the round is open.
        self.assertEqual(self.play('10 A 8 6', 'stand').paid, 2)
        opened = self.play('10 A 8 6')
        self.assertEqual((len(opened.view['dealer']['cards']), opened.view['dealer']['hidden']), (1, True))
        # With all hands over 21 the dealer takes nothing.
        self.assertEqual(len(self.play('10 6 6 6 K', 'hit').view['dealer']['cards']), 2)

    def test_best_moves(self):
        for mine, up, expected in (
            ('8S 8H', '10C', 'split'), ('AS AH', '10C', 'split'), ('10S 10H', '6C', 'stand'), ('6S 5H', '6C', 'double'),
            ('10S 6H', '10C', 'hit'), ('10S 2H', '4C', 'stand'), ('10S 2H', '2C', 'hit'), ('AS 7H', '9C', 'hit'), ('5S 5H', '6C', 'double'),
        ):
            with self.subTest(mine=mine, up=up):
                first, second = cards(mine)
                can = ['hit', 'stand', 'double', *(['split'] if first[:-1] == second[:-1] else [])]
                self.assertEqual(best_move([first, second], up, can), expected)

    def test_return(self):
        self.assertEqual(f'{blackjack_return() * 100:.2f}', BY_SLUG['blackjack'].returned)
        results = list(rounds('blackjack', 8000, lambda result, number: result.view['advice']))
        self.assertAlmostEqual(average(results), blackjack_return(), delta=0.05)


class PokerTests(SimpleTestCase):
    def test_hands_of_five(self):
        for text, expected in (
            ('10H JH QH KH AH', 'royal'), ('9H JH QH KH 10H', 'straight_flush'), ('AH 2H 3H 4H 5H', 'straight_flush'),
            ('AH AS AD AC 5H', 'four'), ('AH AS AD 5C 5H', 'full_house'), ('AH 2H 3H 4H 6H', 'flush'), ('AH 2S 3H 4H 5H', 'straight'),
            ('10H JS QH KH AH', 'straight'), ('QH KS AH 2H 3H', ''), ('7H 7S 7D AC 5H', 'three'), ('7H 7S 5D AC 5H', 'two_pair'),
            ('JH JS 5D AC 7H', 'jacks'), ('AH AS 5D JC 7H', 'jacks'), ('10H 10S 5D AC JH', ''), ('2H 4S 5D AC JH', ''),
        ):
            with self.subTest(cards=text):
                self.assertEqual(poker_hand(cards(text)), expected)

    def test_video_poker(self):
        game = BY_SLUG['video-poker']
        # The chances and the pays have to add up to what is said to come back.
        self.assertEqual(set(game.chances), set(game.pays))
        self.assertAlmostEqual(sum(game.pays[hand][1] / one_in for hand, one_in in game.chances.items()) * 100, 97.30, delta=0.2)
        self.assertEqual(max(multiple for _name, multiple in game.pays.values()) - 1, game.exposure)
        dealt = game.play(Draw(SECRET, 'poker', 1), ['']).view['cards']
        swapped = game.play(Draw(SECRET, 'poker', 1), ['', [1, 3]]).view['cards']
        self.assertEqual([swapped[1], swapped[3]], [dealt[1], dealt[3]])
        self.assertEqual(len({*dealt, *swapped}), 8)
        self.assertEqual(game.play(Draw(SECRET, 'poker', 1), ['', [0, 1, 2, 3, 4]]).view['cards'], dealt)
        for held in ([5], [-1], [1, 1], [3, 1], [True], ['1'], [1, '2'], [[1]], '1', None, 'hold'):
            with self.subTest(held=held), self.assertRaises(IllegalMove):
                game.play(Draw(SECRET, 'poker', 1), ['', held])

    def test_hands_of_three(self):
        order = [
            '2C 3H 5S', 'QC 6H 3S', 'QC 6H 4S', 'AC KH JS', '2C 2H 3S', '2C 2H AS', '3C 3H 2S', 'AC AH KS', '2C 3C 5C', 'AC KC JC',
            'AC 2H 3S', '2C 3H 4S', 'QC KH AS', '2C 2H 2S', 'AC AH AS', 'AC 2C 3C', 'QC KC AC',
        ]
        found = [three_cards(cards(text)) for text in order]
        self.assertEqual(found, sorted(found))
        self.assertEqual(len({(place, *highs) for place, highs in found}), len(order))
        self.assertEqual(three_cards(cards('QC 6H 4S')), three_cards(cards('4D QH 6C')))
        # The bonus counts of the odds page.
        counts = Counter(three_cards(hand)[0] for hand in combinations(DECK, 3))
        self.assertEqual([counts[place] for place in range(6)], [16440, 3744, 1096, 720, 52, 48])

    def test_three_card_return(self):
        # Counted outside the tests over all 22,100 x 18,424 deals: how many bets are lost in total.
        self.assertEqual(f'{(1 - 13_733_780 / 407_170_400) * 100:.2f}', BY_SLUG['three-card'].returned)
        results = list(rounds('three-card', 10_000, lambda result, number: result.view['advice']))
        self.assertAlmostEqual(average(results), 0.9663, delta=0.07)
        for move in ('stand', None, 'hit'):
            with self.assertRaises(IllegalMove):
                BY_SLUG['three-card'].play(Draw(SECRET, 'test', 1), ['', move])


class BaccaratTests(SimpleTestCase):
    # For each total of the bank, the third cards of the player with which it draws.
    TABLE = {0: '0123456789', 1: '0123456789', 2: '0123456789', 3: '012345679', 4: '234567', 5: '4567', 6: '67', 7: ''}

    def test_third_card(self):
        for total, thirds in self.TABLE.items():
            for third in range(10):
                self.assertEqual(banker_draws(total, third), str(third) in thirds, (total, third))
            self.assertEqual(banker_draws(total, None), total <= 5)

    def test_returns_are_what_they_say(self):
        # Every row of six cards from eight decks, by their points. The order inside the first two cards does not matter.
        left, wins, whole = [128] + [32] * 9, Counter(), 416 * 415 * 414 * 413 * 412 * 411

        def pairs():
            for one in range(10):
                for two in range(one, 10):
                    ways = left[one] * (left[two] - (one == two)) * (1 if one == two else 2)
                    left[one] -= 1
                    left[two] -= 1
                    yield (one + two) % 10, ways
                    left[one] += 1
                    left[two] += 1

        def thirds():
            for card in range(10):
                ways = left[card]
                left[card] -= 1
                yield card, ways
                left[card] += 1

        def end(player, bank, ways):
            wins['tie' if player == bank else 'player' if player > bank else 'bank'] += ways

        for player, ways in pairs():
            for bank, more in pairs():
                here = ways * more
                if max(player, bank) >= 8 or player > 5 and bank > 5:
                    end(player, bank, here * 412 * 411)
                elif player > 5:
                    for card, count in thirds():
                        end(player, (bank + card) % 10, here * count * 411)
                else:
                    for third, count in thirds():
                        now = (player + third) % 10
                        if str(third) not in self.TABLE[bank]:
                            end(now, bank, here * count * 411)
                            continue
                        for card, last in thirds():
                            end(now, (bank + card) % 10, here * count * last)
        self.assertEqual(sum(wins.values()), whole)
        player, bank, tie = (Fraction(wins[name], whole) * 100 for name in ('player', 'bank', 'tie'))
        game = BY_SLUG['baccarat']
        self.assertEqual({name: round(float(Fraction(wins[name], whole) * 100), 2) for name in wins}, game.wins)
        back = 2 * player + tie, bank * Fraction(195, 100) + tie, 9 * tie
        self.assertEqual([f'{float(one):.2f}%' for one in back], [row[3] for row in game.odds()[0][2]])
        self.assertEqual('{1:.2f} on Bank, {0:.2f} on Player and {2:.2f} on Tie'.format(*map(float, back)), game.returned)

    def test_rounds(self):
        seen = Counter()
        for _moves, result in rounds('baccarat', 1500, any_move, 'bank'):
            view = result.view
            seen[view['winner']] += 1
            self.assertEqual(result.paid, {'bank': Fraction(195, 100), 'tie': 1, 'player': 0}[view['winner']])
            self.assertTrue(len(view['player']) == 2 or len(view['bank']) == 2 or max(view['totals']) <= 9)
        for winner, stated in BY_SLUG['baccarat'].wins.items():
            self.assertAlmostEqual(seen[winner] / 15, stated, delta=6)


class HighLowTests(SimpleTestCase):
    def test_every_guess_is_a_fair_bet(self):
        # Less 3% at the start and nothing after that, so no plan is better than another.
        game = BY_SLUG['high-low']
        for rank in RANKS:
            for guess in ('higher', 'lower'):
                place = RANKS.index(rank)
                right = sum(now >= place if guess == 'higher' else now <= place for now in range(13))
                self.assertEqual(game.chance(rank + 'S', guess), Fraction(right, 13))

    def test_rounds(self):
        game = BY_SLUG['high-low']

        def play(ranks, *moves):
            return game.play(Fixed(ranks), ['', *moves])
        self.assertEqual(play('7 7', 'higher', 'stop').paid, game.edge * Fraction(13, 7))
        self.assertEqual(play('7 9 10', 'higher', 'lower').paid, 0)
        self.assertEqual(play('7 6', 'higher').is_done, True)
        self.assertEqual(play('A').can, ['lower'])
        self.assertEqual(play('K').can, ['higher'])
        for ranks, moves in (('7', ('stop',)), ('A 5', ('higher',)), ('7 6 5', ('higher', 'lower')), ('7 9', ('higher', 'stop', 'higher'))):
            with self.subTest(ranks=ranks), self.assertRaises(IllegalMove):
                play(ranks, *moves)
        # Two aces in a row pay 13 times each. The third would go over the most, so the round ends by itself.
        most = play('A A A', 'lower', 'lower')
        self.assertEqual((most.is_done, most.paid), (True, game.edge * 169))

    def test_return(self):
        def choose(result, number):
            return 'stop' if 'stop' in result.can else result.can[number % len(result.can)]
        self.assertAlmostEqual(average(list(rounds('high-low', 8000, choose))), 0.97, delta=0.06)
