import json
import random
from collections import Counter
from itertools import combinations
from unittest import TestCase

from Poker import engine
from Poker.engine import CALL, CHECK, FOLD, RAISE, IllegalAction, apply_action, deal_hand, legal_actions


def cards(text):
    return text.split()


def rigged(chips, hands, board, button=0, number=1):
    """A hand with chosen cards. hands and chips are in seat order."""
    state = deal_hand([(index + 1, stack) for index, stack in enumerate(chips)], button, number, 'server', 'client')
    for player, hand in zip(state['players'], hands):
        player['cards'] = cards(hand)
    flop, turn, river = cards(board)[:3], cards(board)[3:4], cards(board)[4:]
    state['deck'] = ['xx', *flop, 'xx', *turn, 'xx', *river]
    return state


def chips_of(state):
    return [player['chips'] for player in state['players']]


class HandRankingTests(TestCase):
    def name(self, text):
        return engine.describe_score(engine.best_hand(cards(text))[0])

    def test_names(self):
        for text, expected in (
            ('AS KS QS JS TS 2D 3C', 'a royal flush'),
            ('AS 2S 3S 4S 5S KD KC', 'a straight flush, five high'),
            ('6S 6D 6H 6C KD KC 2S', 'four sixes'),
            ('KS KD KH 2C 2D 9C 9S', 'a full house, kings and nines'),
            ('AS 9S 7S 4S 2S AD AC', 'a flush, ace high'),
            ('AD 2S 3C 4H 5S KD KC', 'a straight, five high'),
            ('9S TD JC QH KS 2D 2C', 'a straight, king high'),
            ('JS JD JC 4H 5S KD 2C', 'three jacks'),
            ('AS AD 9C 9H 5S 5D 2C', 'two pairs, aces and nines'),
            ('6S 6D 9C TH AS KD 2C', 'a pair of sixes'),
            ('AS JD 9C 7H 5S 3D 2C', 'ace high'),
            ('QS QD', 'a pair of queens'),
            ('7S 2D', 'seven high'),
        ):
            with self.subTest(cards=text):
                self.assertEqual(self.name(text), expected)

    def test_kickers_decide(self):
        ace_kicker = engine.best_hand(cards('KS KD 9C 7H 2S AD 3C'))[0]
        queen_kicker = engine.best_hand(cards('KS KD 9C 7H 2S QD 3C'))[0]
        self.assertGreater(ace_kicker, queen_kicker)

    def test_third_pair_only_counts_as_a_kicker(self):
        self.assertEqual(
            engine.best_hand(cards('AS AD 9C 9H 5S 5D 6C'))[0], (engine.TWO_PAIR, 14, 9, 6),
        )

    def test_ace_low_straight_is_the_lowest(self):
        self.assertLess(engine.best_hand(cards('AS 2D 3C 4H 5S'))[0], engine.best_hand(cards('2D 3C 4H 5S 6S'))[0])

    def test_category_counts_match_the_known_numbers(self):
        # Every five-card hand from half a deck, where the counts are easy to work out.
        counts = Counter(
            engine._score_five(hand)[0]
            for hand in combinations([rank + suit for suit in 'CD' for rank in engine.RANKS], 5)
        )
        # Two suits: 2 * C(13,5) flushes including 20 straight flushes, 10 * 32 straights.
        self.assertEqual(counts[engine.STRAIGHT_FLUSH], 20)
        self.assertEqual(counts[engine.FLUSH], 2 * 1287 - 20)
        self.assertEqual(counts[engine.STRAIGHT], 10 * 32 - 20)
        self.assertEqual(counts[engine.TWO_PAIR], 78 * 22)
        self.assertEqual(counts[engine.PAIR], 13 * 220 * 8)
        self.assertEqual(sum(counts.values()), 65780)


class DealingTests(TestCase):
    def test_same_seeds_deal_the_same_cards(self):
        first = deal_hand([(1, 1000), (2, 1000)], 0, 3, 'a', 'b')
        self.assertEqual(first, deal_hand([(1, 1000), (2, 1000)], 0, 3, 'a', 'b'))
        self.assertNotEqual(first['deck'], deal_hand([(1, 1000), (2, 1000)], 0, 4, 'a', 'b')['deck'])

    def test_every_card_is_used_once(self):
        deck = engine.shuffled_deck('a', 'b', 1)
        self.assertEqual(len(set(deck)), 52)

    def test_two_players_button_posts_small_blind_and_acts_first(self):
        state = deal_hand([(1, 1000), (2, 1000)], 1, 1, 'a', 'b')
        self.assertEqual([player['bet'] for player in state['players']], [20, 10])
        self.assertEqual(legal_actions(state)['player'], 2)
        apply_action(state, 2, CALL)
        apply_action(state, 1, CHECK)
        # After the flop the other player goes first.
        self.assertEqual((state['street'], legal_actions(state)['player']), ('flop', 1))

    def test_three_players_blinds_are_left_of_the_button(self):
        state = deal_hand([(1, 1000), (2, 1000), (3, 1000)], 0, 1, 'a', 'b')
        self.assertEqual([player['bet'] for player in state['players']], [0, 10, 20])
        self.assertEqual(legal_actions(state)['player'], 1)

    def test_blinds_rise_without_end(self):
        self.assertEqual(engine.blinds_for_hand(1), (10, 20))
        self.assertEqual(engine.blinds_for_hand(engine.HANDS_PER_LEVEL + 1), (15, 30))
        self.assertGreater(engine.blinds_for_hand(200)[1], 6000)


class BettingTests(TestCase):
    def test_big_blind_may_raise_when_everyone_calls(self):
        state = deal_hand([(1, 1000), (2, 1000), (3, 1000)], 0, 1, 'a', 'b')
        apply_action(state, 1, CALL)
        apply_action(state, 2, CALL)
        legal = legal_actions(state)
        self.assertEqual((legal['player'], legal['can_check'], legal['can_raise']), (3, True, True))

    def test_smallest_raise_matches_the_last_one(self):
        state = deal_hand([(1, 1000), (2, 1000), (3, 1000)], 0, 1, 'a', 'b')
        self.assertEqual(legal_actions(state)['min_raise_to'], 40)
        apply_action(state, 1, RAISE, 100)
        self.assertEqual(legal_actions(state)['min_raise_to'], 180)
        with self.assertRaisesRegex(IllegalAction, 'smallest bet is 180'):
            apply_action(state, 2, RAISE, 179)

    def test_illegal_moves_change_nothing(self):
        state = deal_hand([(1, 1000), (2, 1000)], 0, 1, 'a', 'b')
        before = json.dumps(state)
        for player, action, amount in (
            (2, CALL, None), (1, CHECK, None), (1, RAISE, 1001), (1, RAISE, -5), (1, RAISE, None),
            (1, RAISE, True), (1, RAISE, 50.5), (1, 'cheat', None),
        ):
            with self.subTest(action=action, amount=amount), self.assertRaises(IllegalAction):
                apply_action(state, player, action, amount)
            self.assertEqual(json.dumps(state), before)

    def test_short_all_in_does_not_reopen_betting(self):
        state = deal_hand([(1, 1000), (2, 130), (3, 1000)], 0, 1, 'a', 'b')
        apply_action(state, 1, RAISE, 100)
        apply_action(state, 2, RAISE, 130)
        # Player 3 has not acted yet, so a raise of at least 80 more is still open.
        self.assertEqual(legal_actions(state)['min_raise_to'], 210)
        apply_action(state, 3, CALL)
        legal = legal_actions(state)
        self.assertEqual((legal['player'], legal['to_call'], legal['can_raise']), (1, 30, False))
        with self.assertRaises(IllegalAction):
            apply_action(state, 1, RAISE, 500)

    def test_full_raise_reopens_betting(self):
        state = deal_hand([(1, 1000), (2, 1000), (3, 1000)], 0, 1, 'a', 'b')
        apply_action(state, 1, RAISE, 100)
        apply_action(state, 2, RAISE, 200)
        apply_action(state, 3, CALL)
        self.assertTrue(legal_actions(state)['can_raise'])

    def test_no_raise_when_nobody_can_answer(self):
        state = deal_hand([(1, 1000), (2, 300)], 0, 1, 'a', 'b')
        apply_action(state, 1, CALL)
        apply_action(state, 2, RAISE, 300)
        legal = legal_actions(state)
        self.assertEqual((legal['to_call'], legal['can_raise']), (280, False))

    def test_nobody_is_asked_when_a_short_blind_is_already_covered(self):
        state = deal_hand([(1, 1000), (2, 5)], 0, 1, 'a', 'b')
        self.assertTrue(state['complete'])
        self.assertEqual(len(state['board']), 5)
        self.assertEqual(sum(chips_of(state)), 1005)
        self.assertEqual(state['returned'], {'player': 1, 'amount': 5})


class PayoutTests(TestCase):
    def test_fold_wins_without_showing(self):
        state = deal_hand([(1, 1000), (2, 1000)], 0, 1, 'a', 'b')
        apply_action(state, 1, FOLD)
        self.assertTrue(state['complete'])
        self.assertFalse(state['showdown'])
        self.assertEqual(chips_of(state), [990, 1010])

    def test_side_pots(self):
        # 1 has the best hand but only 100 chips; 2 beats 3 for the rest.
        state = rigged([100, 300, 1000], ['AS AD', 'KS KD', 'QS QD'], '2C 3D 7H 9C JS')
        apply_action(state, 1, RAISE, 100)
        apply_action(state, 2, RAISE, 300)
        apply_action(state, 3, CALL)
        self.assertTrue(state['complete'])
        self.assertEqual([pot['amount'] for pot in state['pots']], [300, 400])
        self.assertEqual(chips_of(state), [300, 400, 700])

    def test_uncalled_chips_come_back(self):
        state = rigged([1000, 300], ['QS QD', 'AS AD'], '2C 3D 7H 9C JS')
        apply_action(state, 1, RAISE, 1000)
        apply_action(state, 2, CALL)
        self.assertEqual(state['returned'], {'player': 1, 'amount': 700})
        self.assertEqual(chips_of(state), [700, 600])

    def test_split_pot_gives_the_odd_chip_left_of_the_button(self):
        state = rigged([1000, 1000, 1000], ['2C 3C', 'AS KD', 'AD KS'], 'TC JD QH 4S 5C', number=7)
        apply_action(state, 1, CALL)      # 30
        apply_action(state, 2, CALL)
        apply_action(state, 3, CHECK)
        apply_action(state, 2, RAISE, 31)
        apply_action(state, 3, RAISE, 62)
        apply_action(state, 1, CALL)
        apply_action(state, 2, CALL)
        for _street in range(2):
            for player in (2, 3, 1):
                apply_action(state, player, CHECK)
        pot = 3 * 92
        self.assertEqual(state['pots'][0]['amount'], pot)
        self.assertEqual(chips_of(state), [908, 908 + pot // 2, 908 + pot // 2])

    def test_odd_chip(self):
        players = [
            {'id': 1, 'total': 5, 'folded': True, 'chips': 0, 'bet': 0, 'cards': cards('2C 3C')},
            {'id': 2, 'total': 10, 'folded': False, 'chips': 0, 'bet': 0, 'cards': cards('AS KD')},
            {'id': 3, 'total': 10, 'folded': False, 'chips': 0, 'bet': 0, 'cards': cards('AD KS')},
        ]
        state = {
            'players': players, 'button': 1, 'showdown': True, 'board': cards('TC JD QH 4S 5C'), 'pots': [],
        }
        engine._finish(state)
        self.assertEqual([player['chips'] for player in players], [0, 12, 13])

    def test_board_plays_for_everyone(self):
        state = rigged([500, 500], ['2C 3C', '2D 3D'], 'TS JS QS KS AS')
        apply_action(state, 1, RAISE, 500)
        apply_action(state, 2, CALL)
        self.assertEqual(chips_of(state), [500, 500])


class RandomPlayTests(TestCase):
    def test_chips_are_never_made_or_lost_and_games_end(self):
        rng = random.Random(7)
        for game in range(120):
            count = rng.randint(2, 6)
            stacks = {player: rng.choice((1000, 1000, 337, 25)) for player in range(1, count + 1)}
            total = sum(stacks.values())
            button = 0
            for number in range(1, 400):
                alive = [(player, chips) for player, chips in stacks.items() if chips]
                if len(alive) == 1:
                    break
                button %= len(alive)
                state = deal_hand(alive, button, number, f'server{game}', 'client')
                moves = 0
                while not state['complete']:
                    legal = legal_actions(state)
                    options = [FOLD, CHECK if legal['can_check'] else CALL]
                    if legal['can_raise']:
                        self.assertLessEqual(legal['min_raise_to'], legal['max_raise_to'])
                        options.append(RAISE)
                    action = rng.choice(options)
                    amount = rng.randint(legal['min_raise_to'], legal['max_raise_to']) if action == RAISE else None
                    apply_action(state, legal['player'], action, amount)
                    self.assertTrue(all(player['chips'] >= 0 for player in state['players']))
                    # Storing a hand between moves must not change it.
                    state = json.loads(json.dumps(state))
                    moves += 1
                    self.assertLess(moves, 500)
                replayed = engine.replay_hand(alive, button, number, f'server{game}', 'client', state['actions'])
                self.assertEqual(replayed, state)
                for player in state['players']:
                    stacks[player['id']] = player['chips']
                self.assertEqual(sum(stacks.values()), total)
                self.assertEqual(
                    sum(pot['amount'] for pot in state['pots']), sum(player['total'] for player in state['players']),
                )
                button += 1
            else:
                self.fail('The game did not end.')
