from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from Frontier import deeds, work
from Frontier.clock import DAY, HOUR, MINUTE
from Frontier.draws import AHEAD, NONE
from Frontier.models import GOODS, Crowd, Event, Land, Resident, Sky, Weather
from Frontier.testing import BLOCK, SATS, TownCase, block_hash, made_up
from Frontier.turn import TownError, plain, read_sats, take_turn


class WorkCase(TownCase):
    """Calm weather, no storm unless a test begins one with self.storm(), and no guards."""

    kind = work.CALM

    def setUp(self):
        for target, value in (
            ('Frontier.work.condition', lambda *_args: self.kind), ('Frontier.work.storms', lambda *_args: self.storms),
            ('Frontier.watch.shield', lambda _land: self.shield),
        ):
            patcher = patch(target, made_up(value))
            patcher.start()
            self.addCleanup(patcher.stop)
        self.storms, self.shield = [], Fraction(0)
        super().setUp()

    def storm(self, begins_in):
        """Set the next storm. Its warning may begin at once."""
        self.storms = [*self.storms, self.time + begins_in]
        with take_turn(self.land):  # kept in the record as the town that it left
            Sky.objects.filter(land=self.land).update(next_storm=self.time + begins_in)

    def expect(self, good, hours, power=10_000, crowd=1_000_000, times=1, wild=None):
        wild = self.has('wild', good) if wild is None else wild
        full = wild * Fraction(self.land.rules[f'gather_{good}']) / 100 * Fraction(hours, 24) * Fraction(power, crowd) * Fraction(times)
        return int(full // work.STEP) * work.STEP


class GatherTests(WorkCase):
    def test_a_trip(self):
        ann = self.player()
        quib = self.quib(ann)  # a solquib is best at berries
        expected = self.expect('timber', 1)
        promised = self.see(ann)['work']['idle'][quib.pk]['trips']['timber'][1]['haul']
        after = self.do(ann, 'gather', resident=quib.pk, good='timber', hours=1)
        self.assertEqual((after['result']['sats'], self.has(f'trip:{quib.pk}', 'timber')), (promised, expected))
        self.assertEqual((after['me']['residents'][0]['doing'], after['work']['idle']), ({'good': 'timber', 'sats': promised}, {}))
        with self.assertRaisesMessage(TownError, 'not back yet'):
            self.do(ann, 'collect', resident=quib.pk)
        self.wait(HOUR)
        self.assertEqual(work.gathering_power(self.land), 0)
        self.assertTrue(self.see(ann)['work']['out'][quib.pk]['is_back'])
        self.assertEqual(self.do(ann, 'collect', resident=quib.pk)['result'], {'got': {'timber': promised}})
        self.assertEqual(self.has(ann, 'timber'), expected)
        with self.assertRaises(TownError):
            self.do(ann, 'collect', resident=quib.pk)

    def test_what_changes_a_haul(self):
        self.wait(20 * MINUTE)  # until the weather is drawn
        ann = self.player(berry=1000)
        quib = self.quib(ann)
        plain_one = self.expect('berry', 1, times='1.25')
        with take_turn(self.land, ann) as turn:
            self.assertEqual(work.Outlook(turn).hauls(quib, 'berry', 1)[0], plain_one)
            self.assertEqual(work.Outlook(turn).hauls(quib, 'berry', 8)[0], self.expect('berry', 8, times=Fraction(5, 4) * Fraction(9, 10)))
        ann.buildings = {'cart': 2}
        ann.save()
        for kind, percent in ((work.BLOOM, 150), (work.SHORTAGE, 40)):
            self.kind = kind
            with take_turn(self.land, ann) as turn:
                self.assertEqual(
                    work.Outlook(turn).hauls(quib, 'timber', 4)[1],
                    self.expect('timber', 4, times=Fraction(95, 100) * Fraction(116, 100) * Fraction(percent, 100) * Fraction(12, 10)),
                )

    def test_lunch(self):
        ann = self.player(berry=1000)
        quib = self.quib(ann)
        seen = self.see(ann)['work']['idle'][quib.pk]['trips']['crystal'][8]
        after = self.do(ann, 'gather', resident=quib.pk, good='crystal', hours=8, lunch=True)
        self.assertEqual(after['result']['sats'], seen['with_lunch'])
        self.assertEqual(self.has(ann, 'berry'), 1000 * SATS - read_sats(seen['lunch']))
        self.assertGreater(Decimal(seen['with_lunch']), Decimal(seen['haul']))

    def test_no_berries_for_lunch(self):
        ann = self.player()
        quib = self.quib(ann)
        with self.assertRaises(TownError):
            self.do(ann, 'gather', resident=quib.pk, good='crystal', hours=8, lunch=True)
        quib.refresh_from_db()
        self.assertEqual((quib.job, work.gathering_power(self.land)), ('', 0))

    def test_calling_home(self):
        ann = self.player(berry=1000)
        quib = self.quib(ann)
        wild = self.has('wild', 'berry')
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=8, lunch=True)
        lunch = 1000 * SATS - self.has(ann, 'berry')
        # At once: nothing at all, and the lunch is gone.
        after = self.do(ann, 'call_home', resident=quib.pk)
        self.assertEqual((after['result']['got'], self.has(ann, 'berry')), ({'berry': '0'}, 1000 * SATS - lunch))
        self.assertEqual(self.has('wild', 'berry'), wild + lunch)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=8)
        self.wait(2 * HOUR)
        full = self.has(f'trip:{quib.pk}', 'berry')
        self.assertEqual(self.see(ann)['work']['out'][quib.pk]['so_far'], plain(full // 4))
        self.do(ann, 'call_home', resident=quib.pk)
        self.assertEqual(self.has(ann, 'berry'), 1000 * SATS - lunch + full // 4)
        self.assertEqual((work.gathering_power(self.land), self.has(f'trip:{quib.pk}', 'berry')), (0, 0))

    def test_what_is_refused(self):
        ann, bob = self.player(), self.player()
        quib, other = self.quib(ann), self.quib(bob)
        good = {'resident': quib.pk, 'good': 'berry', 'hours': 1}
        for wrong in (
            {'resident': other.pk}, {'resident': str(quib.pk)}, {'resident': [quib.pk]}, {'resident': 10**30}, {'resident': None}, {'resident': True},
            {'good': 'coin'}, {'good': []}, {'good': {}}, {'good': None}, {'hours': 2}, {'hours': '1'}, {'hours': True}, {'hours': [1]}, {'hours': 1.5},
            {'hours': 10**40}, {'hours': -1},
        ):
            with self.assertRaises(TownError, msg=wrong):
                self.do(ann, 'gather', **{**good, **wrong})
        for name in ('collect', 'call_home', 'salvage', 'collect_all'):
            with self.assertRaises(TownError, msg=name):
                self.do(ann, name, resident=quib.pk)
        self.do(ann, 'gather', resident=float(quib.pk), good='berry', hours=1.0)
        with self.assertRaisesMessage(TownError, 'busy'):
            self.do(ann, 'gather', **good)
        with self.assertRaises(TownError):
            self.do(bob, 'call_home', resident=quib.pk)
        paused = {'status': Land.STATUS_PAUSED}
        with take_turn(self.land, deed=('status', paused)) as turn:
            deeds.set_status(turn, paused)
        with self.assertRaises(TownError):
            self.do(ann.__class__.objects.get(pk=ann.pk), 'call_home', resident=quib.pk)
        self.assertIn(quib.pk, self.see(ann)['work']['out'])

    def test_a_quib_for_sale_stays(self):
        ann = self.player()
        quib = self.quib(ann)
        Resident.objects.filter(pk=quib.pk).update(hold='for_sale')
        with self.assertRaises(TownError):
            self.do(ann, 'gather', resident=quib.pk, good='berry', hours=1)
        self.assertEqual(self.see(ann)['work']['idle'], {})

    def test_collecting_everything(self):
        ann = self.player()
        quibs = [self.quib(ann) for _n in range(3)]
        for quib, hours in zip(quibs, (1, 1, 4)):
            self.do(ann, 'gather', resident=quib.pk, good='berry', hours=hours)
        self.wait(HOUR)
        expected = sum(self.has(f'trip:{quib.pk}', 'berry') for quib in quibs[:2])
        self.assertEqual(self.do(ann, 'collect_all')['result'], {'got': {'berry': plain(expected)}})
        with self.assertRaises(TownError):
            self.do(ann, 'collect_all')

    def test_ending_a_trip_for_the_lodge(self):
        ann = self.player()
        half, whole, guard = self.quib(ann), self.quib(ann), self.quib(ann)
        self.do(ann, 'gather', resident=half.pk, good='timber', hours=4)
        self.do(ann, 'gather', resident=whole.pk, good='timber', hours=1)
        Resident.objects.filter(pk=guard.pk).update(job='guard')
        gets = self.has(f'trip:{half.pk}', 'timber') // 2 + self.has(f'trip:{whole.pk}', 'timber')
        self.time += 2 * HOUR
        with take_turn(self.land) as turn:
            for quib in (half, whole, guard):
                work.end_early(turn, quib)  # as they were before the trips
                work.end_early(turn, quib)
        self.assertEqual((self.has(ann, 'timber'), work.gathering_power(self.land)), (gets, 0))
        self.assertEqual([quib.job for quib in (half, whole, guard)], ['', '', 'guard'])
        self.assertEqual(Event.objects.filter(kind='call_home', settler=ann).count(), 2)


class CrowdTests(WorkCase):
    CHOSEN = {'crowd_quibs': 2, 'helpers_together': 1}

    def test_shares(self):
        ann = self.player()
        quibs = [self.quib(ann) for _n in range(4)]
        for quib in quibs:
            self.do(ann, 'gather', resident=quib.pk, good='timber', hours=1)
        hauls = [self.has(f'trip:{quib.pk}', 'timber') for quib in quibs]
        self.assertEqual(work.gathering_power(self.land, 'timber'), 40_000)
        self.assertAlmostEqual(hauls[3] / hauls[0], 1 / 2, places=2)

    def test_all_coming_home_at_once_wins_nothing(self):
        """After a day of the same crowd, the first one to go out again gets no more than its share."""
        ann = self.player()
        quibs = [self.quib(ann) for _n in range(8)]
        for _round in range(15):
            for quib in quibs:
                self.do(ann, 'gather', resident=quib.pk, good='timber', hours=8)
            self.wait(8 * HOUR)
            first, last = self.has(f'trip:{quibs[0].pk}', 'timber'), self.has(f'trip:{quibs[-1].pk}', 'timber')
            self.do(ann, 'collect_all')
        self.assertLess(abs(first / last - 1), 0.03)

    def test_helpers_together(self):
        """More free helpers bring no more than one average quib between them, once they work all the time."""
        everybody = [self.player(helper=True) for _n in range(12)]
        for _round in range(20):
            for one in everybody:
                self.do(one, 'gather', resident=one.residents.get().pk, good='timber', hours=8)
            hauls = sum(self.has(f'trip:{one.residents.get().pk}', 'timber') for one in everybody)
            self.wait(8 * HOUR)
            for one in everybody:
                self.do(one, 'collect_all')
        self.assertLess(hauls, self.expect('timber', 8, crowd=20_000, times='0.9') * 1.08)

    def test_counting_is_right_however_late(self):
        ann = self.player(helper=True)
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=1)
        self.do(ann, 'gather', resident=ann.residents.first().pk, good='berry', hours=4)
        self.wait(30 * DAY)
        self.assertEqual(set(Crowd.objects.values_list('power', flat=True)), {0})
        self.assertLess(Crowd.objects.get(what='berry').average, 40 * work.AVERAGE * 100)

    def test_a_quiet_tick_is_quick(self):
        self.wait(1)
        with self.assertNumQueries(2), patch('Frontier.turn.lock', lambda land: land):
            turn = type('Turn', (), {'land': self.land, 'now': self.time, 'draws': NONE})
            work.tick(turn)


class StormTests(WorkCase):
    def test_a_storm(self):
        ann, bob = self.player(), self.player()
        out, short, safe = self.quib(ann), self.quib(ann), self.quib(bob)
        bob.buildings = {'shutters': 5}
        bob.save()
        self.do(ann, 'gather', resident=out.pk, good='berry', hours=4)
        self.do(ann, 'gather', resident=short.pk, good='berry', hours=1)
        self.do(bob, 'gather', resident=safe.pk, good='berry', hours=4)
        before = [self.has(f'trip:{one.pk}', 'berry') for one in (out, short, safe)]
        self.shield = Fraction(1, 2)
        self.storm(2 * HOUR)
        self.assertIsNone(self.see(ann)['work']['storm'])
        self.wait(2 * HOUR - 10 * MINUTE)
        self.assertEqual(self.see(ann)['work']['storm'], {'is_on': False, 'starts_in': 600, 'left': 1800, 'damage': 15.0})
        self.assertEqual(self.see(bob)['work']['storm']['damage'], 3.8)
        self.wait(11 * MINUTE)
        self.wait(1)
        after = [self.has(f'trip:{one.pk}', 'berry') for one in (out, short, safe)]
        self.assertEqual(after[1], before[1])  # was back before it began
        self.assertEqual(after[0], before[0] - -(-before[0] * 15 // 100))
        self.assertEqual(after[2], before[2] - -(-before[2] * 375 // 10_000))
        self.assertEqual(self.see(ann)['work']['storm']['is_on'], True)
        out.refresh_from_db()
        self.assertEqual((out.job_data['sats'], out.job_data['lost']), (plain(after[0]), plain(before[0] - after[0])))
        self.assertEqual(Event.objects.filter(kind='storm', settler=ann).count(), 1)
        self.wait(20 * MINUTE)
        self.assertIsNone(self.see(ann)['work']['storm'])

    def test_seen_only_days_later(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=8)
        before = self.has(f'trip:{quib.pk}', 'berry')
        self.storm(HOUR)
        self.storms.append(self.time + 2 * HOUR)
        self.storms.append(self.time + 9 * HOUR)
        self.wait(5 * DAY)
        once = before - -(-before * 3 // 10)
        self.assertEqual(self.has(f'trip:{quib.pk}', 'berry'), once - -(-once * 3 // 10))

    def test_going_out_in_a_storm(self):
        ann = self.player()
        quib = self.quib(ann)
        expected = self.expect('timber', 1, times='0.7')
        self.storm(MINUTE)
        self.wait(2 * MINUTE)
        self.do(ann, 'gather', resident=quib.pk, good='timber', hours=1)
        self.wait(1)
        self.assertEqual(self.has(f'trip:{quib.pk}', 'timber'), expected)

    def test_salvage(self):
        ann = self.player(helper=True)
        quib = self.quib(ann)
        self.storm(MINUTE)
        self.wait(MINUTE)
        seen = self.see(ann)['work']['idle']
        self.assertIsNone(seen[ann.residents.first().pk]['salvage'])
        with self.assertRaises(TownError):
            self.do(ann, 'salvage', resident=ann.residents.first().pk)
        result = self.do(ann, 'salvage', resident=quib.pk)['result']
        self.assertEqual((result['sats'], result['lasts']), (seen[quib.pk]['salvage']['hauls'][result['good']], 1800))
        times = 3 * Fraction(5, 4) if result['good'] == 'berry' else 3
        # The haul is out of the wild already, so add it for what was there before.
        wild = self.has('wild', result['good']) + read_sats(result['sats'])
        self.assertEqual(read_sats(result['sats']), self.expect(result['good'], Fraction(1, 2), times=times, wild=wild))
        self.wait(30 * MINUTE)
        self.do(ann, 'collect', resident=quib.pk)
        with self.assertRaisesMessage(TownError, 'no storm'):
            self.do(ann, 'salvage', resident=quib.pk)


class DrawTests(TownCase):
    def test_storms_fit_into_their_day(self):
        for most in (0, 1, 2, 6):
            found = 0
            for day in range(300):
                begins = work.storms(f's{day}', day, most)
                found += len(begins)
                for one, following in zip(begins, begins[1:]):
                    self.assertGreaterEqual(following - one, work.STORM + work.WARNING)
                for one in begins:
                    self.assertTrue(day * DAY + work.WARNING <= one <= (day + 1) * DAY - work.STORM)
            self.assertAlmostEqual(found / 300, most * 0.75, delta=0.25)

    def test_weather_and_forecast(self):
        kinds = [(work.condition(f's{n}', 1, 'berry'), work.forecast(f's{n}', 1, 'berry')) for n in range(3000)]
        for kind, share in ((work.CALM, 0.6), (work.BLOOM, 0.2), (work.SHORTAGE, 0.2)):
            self.assertAlmostEqual(sum(real == kind for real, _said in kinds) / 3000, share, delta=0.03)
            said = [real for real, said in kinds if said == kind]
            self.assertGreater(said.count(kind) / len(said), 0.79)

    def test_the_secret_comes_after_the_day(self):
        begun = self.time
        first = self.see()['work']['fairness']
        self.assertEqual(first['block'], begun // BLOCK + AHEAD)
        self.assertIsNone(first['last'])
        self.wait(DAY)
        last = self.see()['work']['fairness']['last']
        self.assertEqual((last['block'], last['day']), (first['block'], first['day']))
        self.assertEqual(last['secret'], block_hash(first['block']))
        self.wait(10 * DAY)
        self.assertEqual(Weather.objects.count(), 5)
        self.assertEqual(Weather.objects.get(day=self.time // DAY).secret, '')
        self.wait(HOUR)
        hidden = Weather.objects.get(day=self.time // DAY)
        self.assertTrue(hidden.secret)
        self.assertNotIn(hidden.secret, str(self.see()))

    def test_storms_happen_by_themselves(self):
        ann = self.player()
        quib = self.quib(ann)
        for _n in range(24):
            self.do(ann, 'gather', resident=quib.pk, good=GOODS[_n % 3], hours=4)
            self.wait(4 * HOUR + 7)
            self.do(ann, 'collect_all')
        self.assertTrue(1 <= Event.objects.filter(kind='storm_began').count() <= 9)
        self.assertEqual(work.gathering_power(self.land), 0)
