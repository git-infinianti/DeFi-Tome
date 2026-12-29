"""Replays rounds that were played with the browser game's own SparkRound, see games/quibloom/tests/record_rounds.gd."""
import json
from pathlib import Path

from django.test import SimpleTestCase

from .round import FULL_ROUND, MAX_TICKS, RoundError, SparkRound, replay

ROUNDS = json.loads(Path(__file__).with_name('fixtures_rounds.json').read_text())
SEED = '0123456789abcdef' * 4


def play(seed=SEED, width=328, height=500, net=False, every=6, until=MAX_TICKS):
    """A round in which the oldest light is caught every few ticks. Returns it, finished."""
    game = SparkRound(seed, width, height, net)
    while not game.finished:
        game.tick()
        if game.clock % every == 0 and game.sparks:
            game.tap(game.sparks[0].x // 1000, game.sparks[0].y // 1000)
        if game.clock >= until:
            game.stop()
    return game


class RecordedRoundsTests(SimpleTestCase):
    def test_every_light_moves_as_in_the_browser(self):
        for number, recorded in enumerate(ROUNDS):
            game = SparkRound(recorded['seed'], recorded['width'], recorded['height'], recorded['net'])
            taps, total = list(recorded['taps']), 0
            while not game.finished:
                game.tick()
                while taps and taps[0][0] == game.clock:
                    game.tap(*taps.pop(0)[1:])
                if game.clock == recorded['end']:
                    game.stop()
                for light in game.sparks + game.statics:
                    total = (total * 31 + light.x * 7 + light.y + light.life) & 0xFFFFFFFF
            self.assertEqual(
                (total, game.clock, game.score, game.best_streak, game.overtime, game.taps),
                (*(recorded[key] for key in ('sum', 'end', 'score', 'best_streak', 'overtime', 'taps')),),
                f'round {number}',
            )

    def test_playing_again_gives_the_same_score(self):
        for recorded in ROUNDS:
            game = replay(*(recorded[key] for key in ('seed', 'width', 'height', 'net', 'taps', 'end')))
            self.assertEqual(game.score, recorded['score'])


class ReplayTests(SimpleTestCase):
    def setUp(self):
        self.game = play(until=1500)
        self.assertTrue(self.game.overtime)

    def replay(self, taps=None, end=None):
        return replay(SEED, 328, 500, False, self.game.taps if taps is None else taps, end or self.game.clock)

    def test_a_round_ends_when_it_says(self):
        self.assertEqual(self.replay().score, self.game.score)
        self.assertEqual(self.replay([], FULL_ROUND).score, 0)
        for taps, end in (([], FULL_ROUND - 1), ([], FULL_ROUND + 1), (None, FULL_ROUND)):
            with self.assertRaises(RoundError):
                self.replay(taps, end)

    def test_taps_must_be_in_order(self):
        with self.assertRaises(RoundError):
            self.replay(self.game.taps[::-1])

    def test_a_round_has_a_longest_time(self):
        game = SparkRound(SEED, 328, 500, False)
        game.clock, game.overtime, game.streak = MAX_TICKS - 1, True, 10
        game.tick()
        self.assertTrue(game.finished)
