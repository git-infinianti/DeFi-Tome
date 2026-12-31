import json
import random
from fractions import Fraction
from unittest.mock import patch

from Frontier import watch
from Frontier.models import BERRY, COIN, GOODS, Event, Report, Resident, ScoutRound, Settler
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn

HOUR, DAY, ROUND = 3600, 86_400, 4 * 3600
FAIR = {'berry': '0.02', 'timber': '0.05', 'crystal': '0.25'}


def times(factor):
    return {good: f'{float(price) * factor:.8f}' for good, price in FAIR.items()}


class WatchCase(TownCase):
    """The market says what self.average says, and nothing else touches the chest."""

    CHOSEN = {'helper_power': 0}
    is_real = False

    def setUp(self):
        self.average = {good: Fraction(price) for good, price in FAIR.items()}
        for name in ('average', 'spot'):
            patcher = patch(f'Frontier.market.{name}', lambda land, good, *_: self.average[good])
            patcher.start()
            self.addCleanup(patcher.stop)
        super().setUp()

    def turn(self, settler=None):
        return take_turn(self.land, settler)

    def fresh(self, resident):
        resident.refresh_from_db()
        return resident

    def scouts(self, *factors, **more):
        """One player with one quib for each, who reports so many times the market price."""
        found = []
        for factor in factors:
            settler = self.player(coin=5)
            quib = self.quib(settler, **more)
            self.do(settler, 'scout', resident=quib.pk, prices=times(factor))
            found.append((settler, quib))
        return found

    def safe(self, good='berry'):
        return watch.safe_price(self.land, good)


class GuardTests(WatchCase):
    def test_wages_are_a_share_of_the_chest(self):
        ann = self.player()
        quib = self.quib(ann)
        chest = self.has('chest')
        state = self.do(ann, 'guard', resident=quib.pk)['watch']['guards']
        # An average quib is one of 100, as long as there are fewer.
        self.assertEqual(state['mine'][0]['a_day'], f'{chest * 3 // 1000 // 100 / SATS:.8f}'.rstrip('0').rstrip('.'))
        self.wait(DAY)
        got = self.do(ann, 'collect_wages')['result']['wages']
        self.assertEqual(self.has(ann), int(float(got) * SATS + .5))
        self.assertAlmostEqual(self.has(ann) / (chest * .003 / 100), 1, 2)
        with self.assertRaisesMessage(TownError, 'no wages'):
            self.do(ann, 'collect_wages')

    def test_only_the_time_on_guard_counts(self):
        ann, bob = self.player(), self.player()
        a, b = self.quib(ann), self.quib(bob, power=20_000)
        self.do(ann, 'guard', resident=a.pk)
        self.wait(10 * HOUR + 1234)
        self.do(bob, 'guard', resident=b.pk)
        self.assertEqual(self.see(bob)['watch']['guards']['due'], '0')
        self.wait(5 * HOUR)
        self.do(bob, 'stand_down', resident=b.pk)
        self.wait(5 * HOUR)
        self.do(ann, 'stand_down', resident=a.pk)
        self.assertAlmostEqual(self.has(bob) / self.has(ann), 2 * 5 * HOUR / (20 * HOUR + 1234), 3)
        earned = self.has(bob)
        self.wait(23 * HOUR)
        self.assertEqual((self.fresh(b).job, self.has(bob)), ('', earned))
        self.assertEqual(self.fresh(a).job, Resident.STANDING_DOWN)
        self.wait(HOUR)
        self.assertEqual(self.fresh(a).job, '')
        self.assertLess(self.has('wages'), 100)

    def test_it_does_not_matter_when_somebody_looks(self):
        """A month without a visitor pays the same as one with a visitor every few minutes."""
        ann = self.player()
        quib = self.quib(ann, power=50_000)
        self.do(ann, 'guard', resident=quib.pk)
        start, chest = self.time, self.has('chest')
        with self.turn() as turn:
            index = watch._earned(turn, watch._watch(turn), start + 5 * DAY)[0]
        while self.time < start + 5 * DAY:
            self.wait(min(random.Random(self.time).randrange(1, 9 * HOUR), start + 5 * DAY - self.time))
        with self.turn() as turn:
            self.assertEqual(watch._earned(turn, watch._watch(turn), self.time)[0], index)
        self.wait(400 * DAY)
        self.assertGreater(self.has('chest'), 0)
        self.assertEqual(self.has('chest') + self.has('wages'), chest)

    def test_many_guards_share_one_budget(self):
        ann, bob = self.player(), self.player()
        for settler, power in ((ann, 100_000), (bob, 20_000)):
            for _ in range(10):
                self.do(settler, 'guard', resident=self.quib(settler, power=power).pk)
        chest = self.has('chest')
        self.wait(DAY)
        self.do(ann, 'collect_wages')
        self.do(bob, 'collect_wages')
        together = self.has(ann) + self.has(bob)
        self.assertLessEqual(together, chest * 3 // 1000)
        self.assertGreater(together, chest * 299 // 100_000)
        self.assertAlmostEqual(self.has(ann) / self.has(bob), 5, 3)

    def test_an_empty_or_shrinking_chest(self):
        ann, bob = self.player(), self.player()
        self.do(ann, 'guard', resident=self.quib(ann, power=2_000_000).pk)
        self.wait(600)
        with self.turn(bob) as turn:
            turn.move('chest', bob.owner, COIN, turn.balance('chest'))
            turn.note('spent')
        self.wait(10 * DAY)
        self.assertEqual((self.has('chest'), self.has('wages')), (0, 0))
        with self.assertRaises(TownError):
            self.do(ann, 'collect_wages')
        with self.turn(bob) as turn:
            turn.move(bob.owner, 'chest', COIN, 7)
            turn.note('spent')
        self.wait(1000 * DAY)
        self.assertEqual(self.has('chest') + self.has('wages'), 7)

    def test_the_shield(self):
        ann = self.player()
        self.assertEqual(watch.shield(self.land), 0)
        quibs = [self.quib(ann) for _ in range(4)]
        self.do(ann, 'guard', resident=quibs[0].pk)
        self.assertEqual(watch.shield(self.land), Fraction(60, 100))
        for quib in quibs[1:]:
            self.do(ann, 'gather', resident=quib.pk, good=BERRY, hours=4)
        self.assertEqual(watch.shield(self.land), Fraction(1, 4))
        with self.turn() as turn:
            self.assertEqual(watch.state(turn)['guards']['shield'], 25)
            self.assertEqual((watch.guard_power(turn, ann), watch.guard_power(turn, self.player())), (10_000, 0))
        self.do(ann, 'stand_down', resident=quibs[0].pk)
        self.assertEqual(watch.shield(self.land), 0)

    def test_who_can_guard(self):
        ann, bob = self.player(coin=5), self.player()
        helper = Resident.objects.create(land=self.land, settler=ann, status='here', power=2500)
        quib = self.quib(ann)
        for name in ('guard', 'scout'):
            with self.assertRaisesMessage(TownError, 'helper can only gather'):
                self.do(ann, name, resident=helper.pk, prices=FAIR)
            with self.assertRaisesMessage(TownError, 'not in your town'):
                self.do(bob, name, resident=quib.pk, prices=FAIR)
            for wrong in (None, 'x', str(quib.pk), [quib.pk], {}, True, -1, 10 ** 40, 1.5, float('inf'), 1e300):
                with self.assertRaises(TownError):
                    self.do(ann, name, resident=wrong, prices=FAIR)
        Resident.objects.filter(pk=quib.pk).update(hold='for_sale')
        for name in ('guard', 'scout'):
            with self.assertRaisesMessage(TownError, 'for sale until'):
                self.do(ann, name, resident=quib.pk, prices=FAIR)
        self.assertEqual(self.see(ann)['watch']['guards']['could'], [])
        Resident.objects.filter(pk=quib.pk).update(hold='pledged')
        self.do(ann, 'guard', resident=quib.pk)
        with self.assertRaisesMessage(TownError, 'busy'):
            self.do(ann, 'guard', resident=quib.pk)
        # The way back stays open, once.
        Resident.objects.filter(pk=quib.pk).update(hold='for_sale')
        self.wait(HOUR)
        with self.assertRaises(TownError):
            self.do(bob, 'stand_down', resident=quib.pk)
        self.do(ann, 'stand_down', resident=quib.pk)
        with self.assertRaisesMessage(TownError, 'not on guard'):
            self.do(ann, 'stand_down', resident=quib.pk)
        self.assertGreater(self.has(ann), 5 * SATS)

    def test_the_lodge_ends_a_guard(self):
        ann = self.player()
        quib, idle = self.quib(ann), self.quib(ann)
        self.do(ann, 'guard', resident=quib.pk)
        self.wait(HOUR)
        with self.turn() as turn:
            got = watch.end_guard(turn, self.fresh(quib))
            self.assertEqual((watch.end_guard(turn, quib), watch.end_guard(turn, idle)), (0, 0))
        self.assertGreater(got, 0)
        self.assertEqual((self.has(ann), quib.job), (got, Resident.STANDING_DOWN))
        self.assertEqual(Event.objects.get(kind='stand_down').settler, ann)

    def test_random_play(self):
        """Whatever players do: everybody gets their part of each second, and never more than was set aside."""
        for seed in range(3):
            dice = random.Random(seed)
            players = [self.player() for _ in range(3)]
            quibs = [(one, self.quib(one, power=dice.randrange(5_000, 400_000))) for one in players for _ in range(2)]
            chest, before = self.has('chest'), self.has('wages')
            for _ in range(25):
                self.wait(dice.choice((0, 1, 59, HOUR, 7 * HOUR, 3 * DAY)))
                settler, quib = dice.choice(quibs)
                try:
                    self.do(settler, *dice.choice((('guard',), ('stand_down',), ('collect_wages',))), resident=quib.pk)
                except TownError:
                    pass
                due = 0
                for one in players:
                    due += int(Fraction(self.see(one)['watch']['guards']['due']) * SATS)
                with self.turn() as turn:
                    aside = watch._earned(turn, watch._watch(turn), turn.now)[1]
                self.assertLessEqual(due, self.has('wages') + aside)
                self.assertLess(self.has('wages') + aside - due, 20_000)
            for settler, quib in quibs:
                if self.fresh(quib).job == 'guard':
                    self.do(settler, 'stand_down', resident=quib.pk)
            self.assertEqual(self.has('chest') + self.has('wages') + sum(map(self.has, players)), chest + before)


class ScoutTests(WatchCase):
    def test_a_round(self):
        chest = self.has('chest')
        (ann, a), (bob, _b), (cid, _c), (dan, _d) = self.scouts(1.1, 1, .98, .5)
        self.assertEqual([self.has(one) for one in (ann, bob, cid, dan)], [0] * 4)
        self.wait(ROUND)
        found = ScoutRound.objects.get()
        # The middle is 0.99: 1.1 is neither close nor far, and 0.5 is far.
        self.assertEqual((found.status, found.settlers, found.middle['berry']), ('counted', 4, 1_980_000))
        self.assertEqual([one.result for one in Report.objects.all()], ['fair', 'close', 'close', 'wrong'])
        self.assertEqual((self.has(ann), self.has(dan), self.has(bob)), (5 * SATS, 5 * SATS // 2, self.has(cid)))
        share = self.has(bob) - 5 * SATS - 5 * SATS // 4
        self.assertLessEqual(share, chest // 1000 // 100)
        self.assertGreater(share, 0)
        self.assertEqual(self.fresh(a).job, '')
        self.assertEqual(self.safe(), Fraction(1_980_000, SATS))
        last = self.see(dan)['watch']['scouts']['last'][0]
        self.assertEqual((last['counted'], last['mine'][0]['result'], last['mine'][0]['back']), (True, 'wrong', '2.5'))
        self.assertEqual(self.see()['watch']['scouts']['last'][0]['mine'], [])

    def test_the_price_that_counts(self):
        self.assertEqual(self.safe(), Fraction('0.02'))
        self.scouts(1.1, 1.1, 1.1)
        self.wait(ROUND)
        self.assertEqual(self.safe(), Fraction('0.02'))
        self.scouts(.7, .7, .7)
        self.wait(ROUND)
        # At most a fifth away, and nobody is paid or punished for such a round.
        self.assertEqual(self.safe(), Fraction('0.016'))
        self.assertEqual(set(Report.objects.order_by('-id').values_list('result', flat=True)[:3]), {'void'})
        ends = ScoutRound.objects.last().ends_at
        self.wait(ends + 12 * HOUR - 1 - self.time)
        self.assertEqual(self.safe(), Fraction('0.016'))
        self.wait(1)
        self.assertEqual(self.safe(), Fraction('0.02'))
        self.average['berry'] = None
        self.assertIsNone(self.safe())
        self.see()

    def test_too_few_players(self):
        """Ten quibs of one player and one of another are two players."""
        ann, bob = self.player(coin=50), self.player(coin=5)
        for _ in range(10):
            self.do(ann, 'scout', resident=self.quib(ann).pk, prices=times(.8))
        self.do(bob, 'scout', resident=self.quib(bob).pk, prices=FAIR)
        self.wait(ROUND)
        self.assertEqual((self.has(ann), self.has(bob), ScoutRound.objects.get().status), (50 * SATS, 5 * SATS, 'void'))
        self.assertEqual(self.safe(), Fraction('0.02'))

    def test_many_quibs_have_one_say(self):
        ann = self.player(coin=50)
        for _ in range(10):
            self.do(ann, 'scout', resident=self.quib(ann, power=50_000).pk, prices=times(.82))
        others = self.scouts(1, 1)
        self.wait(ROUND)
        self.assertEqual(ScoutRound.objects.get().middle['berry'], 2_000_000)
        self.assertEqual(self.has(ann), 25 * SATS)
        for settler, _quib in others:
            self.assertGreater(self.has(settler), 17 * SATS)

    def test_a_few_players_cannot_take_the_bonds_of_honest_ones(self):
        honest = self.scouts(1, 1)
        self.scouts(3, 3, 3)
        self.wait(ROUND)
        self.assertEqual([self.has(settler) for settler, _quib in honest], [5 * SATS] * 2)

    def test_a_player_has_a_limit(self):
        """However many strong quibs, a quarter of what a round pays."""
        self.time += -self.time % ROUND
        chest, ann = self.has('chest'), self.player(coin=100)
        for _ in range(20):
            self.do(ann, 'scout', resident=self.quib(ann, power=100_000).pk, prices=FAIR)
        self.scouts(1, 1)
        self.wait(ROUND)
        won = self.has(ann) - 100 * SATS
        self.assertTrue(chest // 4000 - 20 <= won <= chest // 4000, won)

    def test_leaving_late_earns_less(self):
        self.time += -self.time % ROUND
        early = self.scouts(1, 1)
        self.wait(ROUND - 60)
        late = self.scouts(1)
        self.assertEqual(self.fresh(late[0][1]).job_ends, self.time + 60)
        self.wait(60)
        won = [self.has(settler) - 5 * SATS for settler, _quib in (*early, *late)]
        self.assertAlmostEqual(won[0] / won[2], ROUND / 60, 2)

    def test_everybody_wrong_and_no_market(self):
        """Two quibs of each player far apart: their middles agree, and no report is close to them."""
        chest = self.has('chest')
        players = [self.player(coin=10) for _ in range(3)]
        for one in players:
            for factor in (.8, 1.2):
                self.do(one, 'scout', resident=self.quib(one).pk, prices=times(factor))
        self.wait(ROUND)
        self.assertEqual([self.has(one) for one in players], [5 * SATS] * 3)
        self.assertEqual(self.has('chest'), chest + 15 * SATS)
        self.scouts(1, 1, .5)
        self.average = dict.fromkeys(GOODS)
        self.wait(ROUND)
        self.assertEqual(ScoutRound.objects.last().status, 'void')
        self.assertEqual(self.has('chest'), chest + 15 * SATS)
        with self.assertRaisesMessage(TownError, 'no price'):
            self.scouts(1)

    def test_one_good_without_a_market(self):
        self.scouts(1, 1, .5)
        self.average['berry'] = None
        self.wait(ROUND)
        self.assertEqual([one.result for one in Report.objects.all()], ['close', 'close', 'wrong'])

    def test_what_a_report_can_be(self):
        ann = self.player(coin=5)
        quib = self.quib(ann)
        wrong = (None, [], 'x', {}, {'berry': '0.02'}, {**FAIR, 'berry': 0.02}, {**FAIR, 'berry': True}, {**FAIR, 'berry': '0'},
                 {**FAIR, 'berry': '-1'}, {**FAIR, 'berry': 'nan'}, {**FAIR, 'berry': '0.100001'}, {**FAIR, 'berry': '0.0039'},
                 {**FAIR, 'crystal': 10 ** 30}, {**FAIR, 'timber': ['0.05']}, {**FAIR, 'timber': '0.050000001'})
        for prices in wrong:
            with self.assertRaises(TownError):
                self.do(ann, 'scout', resident=quib.pk, prices=prices)
        self.assertEqual((self.fresh(quib).job, self.has(ann), Report.objects.count()), ('', 5 * SATS, 0))
        self.do(ann, 'scout', resident=quib.pk, prices={**FAIR, 'berry': '0.1', 'crystal': 1})
        poor = self.player(coin=4)
        with self.assertRaisesMessage(TownError, 'You have only 4 Spark'):
            self.do(poor, 'scout', resident=self.quib(poor).pk, prices=FAIR)
        self.assertEqual(Report.objects.count(), 1)

    def test_one_report_per_round(self):
        ann = self.player(coin=20)
        quib = self.quib(ann)
        self.do(ann, 'scout', resident=quib.pk, prices=FAIR)
        with self.assertRaisesMessage(TownError, 'busy'):
            self.do(ann, 'scout', resident=quib.pk, prices=FAIR)
        # The lodge called it home meanwhile.
        Resident.objects.filter(pk=quib.pk).update(job='', job_ends=None)
        with self.assertRaisesMessage(TownError, 'already reported'):
            self.do(ann, 'scout', resident=quib.pk, prices=FAIR)
        self.do(ann, 'guard', resident=quib.pk)
        self.wait(ROUND)
        self.assertEqual(self.fresh(quib).job, 'guard')
        self.assertGreaterEqual(self.has(ann), 20 * SATS)

    def test_a_sold_quib(self):
        """The coins go back to whoever put them there."""
        (ann, quib), = self.scouts(1)
        bob = self.player()
        Resident.objects.filter(pk=quib.pk).update(settler=bob)
        self.wait(ROUND)
        self.assertEqual((self.has(ann), self.has(bob)), (5 * SATS, 0))

    def test_reports_stay_secret(self):
        ann, eve = self.player(coin=5), self.player(coin=5)
        prices = {'berry': '0.02131313', 'timber': '0.05131313', 'crystal': '0.25131313'}
        secrets = [text for price in prices.values() for text in (price, str(int(Fraction(price) * SATS)))]
        self.do(ann, 'scout', resident=self.quib(ann).pk, prices=prices)
        self.do(eve, 'scout', resident=self.quib(eve).pk, prices=FAIR)
        written = json.dumps([list(Event.objects.values_list('data', flat=True)), list(Resident.objects.values_list('job_data', flat=True)),
                              list(Settler.objects.values_list('last_result', flat=True))])
        for shown in (self.see(), self.see(eve), written):
            for secret in secrets:
                self.assertNotIn(secret, json.dumps(shown))
        running = self.see(ann)['watch']['scouts']['round']
        self.assertEqual((running['mine'][0]['prices'], running['reports'], running['settlers']), (prices, 2, 2))

    def test_the_form_can_be_sent_as_it_is(self):
        for price in ('0.02', '0.0000000123', '12345.678912345', '0.33333333333'):
            self.average = dict.fromkeys(GOODS, Fraction(price))
            ann = self.player(coin=5)
            quib = self.quib(ann)
            state = self.see(ann)['watch']['scouts']
            for key in ('guess', 'least', 'most'):
                with self.assertRaisesMessage(ZeroDivisionError, 'undo'), take_turn(self.land, ann) as turn:
                    watch.scout(turn, {'resident': quib.pk, 'prices': {good: one[key] for good, one in state['prices'].items()}})
                    raise ZeroDivisionError('undo')

    def test_random_rounds(self):
        """However a round goes, each bond ends up somewhere and the chest pays no more than its budget and what others lost."""
        for seed in range(8):
            dice = random.Random(seed)
            players = [self.player(coin=20) for _ in range(dice.randrange(1, 6))]
            for one in players:
                for _ in range(dice.randrange(1, 4)):
                    quib, factor = self.quib(one, power=dice.randrange(5_000, 50_000)), dice.choice((1, 1, 1.03, .95, .9, .84, 1.3, .3, 4))
                    self.do(one, 'scout', resident=quib.pk, prices={**times(factor), 'timber': dice.choice(('0.05', '0.06'))})
                self.wait(dice.randrange(0, 600))
            chest, coins = self.has('chest'), sum(map(self.has, players))
            found = ScoutRound.objects.order_by('-id').first()
            reports = Report.objects.filter(round=found)
            bonds = sum(self.has(one.owner) for one in reports)
            self.wait(dice.choice((ROUND, 9 * DAY)))
            self.assertEqual(sum(self.has(one.owner) for one in reports), 0)
            self.assertFalse(Report.objects.filter(result='open').exists())
            self.assertEqual(self.has('chest') + sum(map(self.has, players)), chest + coins + bonds)
            self.assertGreaterEqual(self.has('chest'), chest - chest // 1000)
            for one in reports.all():
                self.assertIn(one.back_sats, (one.bond_sats, one.bond_sats // 2))
                self.assertTrue(one.result == 'close' or not one.earned_sats)
            self.assertFalse(Resident.objects.filter(job='scout').exists())
