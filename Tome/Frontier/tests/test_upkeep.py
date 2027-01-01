from fractions import Fraction

from django.db import connection
from django.test.utils import CaptureQueriesContext

from Frontier import build, deeds, options, residents, testing, upkeep, watch, wharf, work
from Frontier.clock import DAY, HOUR
from Frontier.models import Event, Pantry, Resident, Wear
from Frontier.testing import SATS, TownCase
from Frontier.tests.test_work import WorkCase
from Frontier.turn import TownError, plain, read_sats, take_turn


class UpkeepCase(TownCase):
    def upkeep(self, settler=None):
        return self.see(settler)['upkeep']

    def trip(self, settler, quib, good='berry', hours=1):
        """Go, come back and collect."""
        self.do(settler, 'gather', resident=quib.pk, good=good, hours=hours)
        self.wait(hours * HOUR)
        self.do(settler, 'collect', resident=quib.pk)

    def haul(self, settler, quib, good='timber', hours=8):
        """What it would bring now, in satoshis."""
        return read_sats(self.see(settler)['work']['idle'][quib.pk]['trips'][good][hours]['haul'])

    def a_day(self, good):
        with take_turn(self.land) as turn:
            return work.a_day(turn, good)

    def rich(self, **buildings):
        """A player who built that, and has enough for everything."""
        ann = self.player(coin=50_000, berry=100_000, timber=100_000, crystal=50_000)
        for what, levels in buildings.items():
            for _level in range(levels):
                self.do(ann, 'build', what=what)
        ann.refresh_from_db()
        return ann


class FoodTests(UpkeepCase):
    def test_the_first_day_is_free(self):
        ann = self.player()
        quib = self.quib(ann)
        self.wait(3 * DAY)
        seen = self.upkeep(ann)
        self.assertEqual((seen['quibs'][quib.pk]['left'], seen['quibs'][quib.pk]['is_hungry'], seen['food']['hungry']), (DAY, False, 0))
        self.assertEqual((seen['food']['ahead'][1], Pantry.objects.count()), ('0', 0))
        begun = self.time
        self.trip(ann, quib)
        self.assertEqual(Pantry.objects.get().fed_until, begun + DAY)
        self.wait(23 * HOUR - 1)
        self.assertEqual(self.upkeep(ann)['quibs'][quib.pk]['left'], 1)
        self.wait(1)
        seen = self.upkeep(ann)
        self.assertEqual((seen['quibs'][quib.pk]['left'], seen['quibs'][quib.pk]['is_hungry'], seen['food']['hungry']), (0, True, 1))
        # Another trip is no new first day.
        self.trip(ann, quib)
        self.assertEqual(Pantry.objects.get().fed_until, begun + DAY)

    def test_hunger_halves_a_haul(self):
        ann = self.player(berry=10_000)
        hungry, fresh = self.quib(ann), self.quib(ann)
        self.trip(ann, hungry)
        self.wait(DAY)
        full = self.haul(ann, fresh)
        self.assertAlmostEqual(self.haul(ann, hungry), full // 2, delta=work.STEP)
        promised = self.haul(ann, hungry)
        sent = self.do(ann, 'gather', resident=hungry.pk, good='timber', hours=8)['result']['sats']
        self.assertEqual(sent, plain(promised))
        self.do(ann, 'call_home', resident=hungry.pk)
        # The answer to feeding already shows it.
        idle = self.do(ann, 'feed', residents=[hungry.pk], days=1)['work']['idle']
        self.assertEqual(idle[hungry.pk]['trips'], idle[fresh.pk]['trips'])

    def test_what_a_hungry_quib_does_not_do(self):
        ann = self.player(berry=10_000)
        quib = self.quib(ann)
        self.trip(ann, quib)
        self.wait(DAY)
        with self.assertRaisesMessage(TownError, 'This quib is hungry. Feed it first.'):
            self.do(ann, 'guard', resident=quib.pk)
        for job in (Resident.GUARD, Resident.SCOUT, Resident.VOYAGE):
            with self.assertRaisesMessage(TownError, 'hungry'), take_turn(self.land, ann) as turn:
                residents.give_job(turn, quib, job)
        self.do(ann, 'feed', residents='all', days=1)
        self.do(ann, 'guard', resident=quib.pk)

    def test_time_on_guard_changes_nothing_there(self):
        """A guard whose food ran out earns and protects as much as one that has enough."""
        ann = self.player(berry=10_000)
        hungry, fed = self.quib(ann), self.quib(ann)
        self.do(ann, 'feed', residents=[fed.pk], days=7)
        for one in (hungry, fed):
            self.do(ann, 'guard', resident=one.pk)
        shield = watch.shield(self.land)
        self.wait(3 * DAY)
        seen = self.see(ann)
        self.assertEqual([seen['upkeep']['quibs'][one.pk]['is_hungry'] for one in (hungry, fed)], [False, False])
        self.assertEqual((seen['upkeep']['food']['hungry'], seen['upkeep']['food']['ahead'][7]), (0, '0'))  # both eat there
        first, second = seen['watch']['guards']['mine']
        self.assertEqual((first['due'], first['a_day']), (second['due'], second['a_day']))
        self.assertNotEqual(first['due'], '0')
        self.assertEqual(watch.shield(self.land), shield)
        self.do(ann, 'stand_down', resident=hungry.pk)
        hungry.refresh_from_db()
        self.assertEqual(hungry.job, Resident.STANDING_DOWN)
        self.wait(DAY)  # it had a day of food when it went there, and that waited
        self.assertEqual(self.see(ann)['upkeep']['food']['hungry'], 0)
        self.assertEqual(self.see(ann)['upkeep']['quibs'][fed.pk]['left'], 7 * DAY)
        self.wait(DAY)
        self.assertEqual(self.see(ann)['upkeep']['food']['hungry'], 1)

    def test_only_the_first_time_in_town_is_on_the_house(self):
        ann = self.player(berry=10_000)
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=1)
        self.wait(2 * DAY)
        self.do(ann, 'collect', resident=quib.pk)
        data = {'resident': quib.pk, 'was': 'here', 'is': 'leaving'}
        with take_turn(self.land, ann, deed=('quib_moves', data)) as turn:
            wharf._quib_moves(turn, data)
        data = {**data, 'was': 'leaving', 'is': 'gone'}
        with take_turn(self.land, ann, deed=('quib_moves', data)) as turn:
            wharf._quib_moves(turn, data)
        data = {'quib': deeds.quib_facts(quib.quib), 'power': quib.power, 'talent': quib.talent}
        with take_turn(self.land, ann, deed=('test_quib', data)) as turn:
            again = testing._quib(turn, data)
        self.assertTrue(self.see(ann)['upkeep']['quibs'][again.pk]['is_hungry'])

    def test_paying_only_for_what_is_missing(self):
        ann = self.player(berry=10_000)
        quib = self.quib(ann)
        wild = self.has('wild', 'berry')
        meal = work._up(self.a_day('berry') * 12 / 100, work.STEP)
        self.assertEqual(self.upkeep(ann)['quibs'][quib.pk]['a_day'], plain(meal))
        result = self.do(ann, 'feed', residents=[quib.pk], days=3)['result']
        self.assertEqual(result, {'fed': 1, 'cost': plain(2 * meal)})  # the first day was on the house
        self.assertEqual((self.has(ann, 'berry'), self.has('wild', 'berry')), (10_000 * SATS - 2 * meal, wild + 2 * meal))
        with self.assertRaisesMessage(TownError, 'enough'):
            self.do(ann, 'feed', residents=[quib.pk], days=1)
        self.wait(6 * HOUR)
        seen = self.upkeep(ann)
        self.assertEqual(seen['quibs'][quib.pk]['ahead'][3], seen['food']['ahead'][3])
        result = self.do(ann, 'feed', residents=[quib.pk], days=3)['result']
        self.assertEqual(result['cost'], seen['food']['ahead'][3])
        self.assertAlmostEqual(read_sats(result['cost']), meal // 4, delta=meal // 1000)
        # Nobody pays for the days that it went without.
        self.wait(20 * DAY)
        meal = self.upkeep(ann)['quibs'][quib.pk]['a_day']
        self.assertEqual(self.do(ann, 'feed', residents=[quib.pk], days=1)['result']['cost'], meal)
        self.assertEqual(Pantry.objects.get().fed_until, self.time + DAY)

    def test_a_stronger_quib_eats_more(self):
        ann = self.player()
        weak, strong = self.quib(ann), self.quib(ann, power=35_000)
        seen = self.upkeep(ann)['quibs']
        self.assertAlmostEqual(read_sats(seen[strong.pk]['a_day']), read_sats(seen[weak.pk]['a_day']) * 7 // 2, delta=4 * work.STEP)

    def test_feeding_everybody(self):
        ann, bob = self.player(berry=10_000, helper=True), self.player()
        mine, away, other = self.quib(ann), self.quib(ann), self.quib(bob)
        self.do(ann, 'gather', resident=away.pk, good='berry', hours=8)
        seen = self.upkeep(ann)
        self.assertEqual(set(seen['quibs']), {mine.pk, away.pk})
        result = self.do(ann, 'feed', residents='all', days=7)['result']
        self.assertEqual(result, {'fed': 2, 'cost': seen['food']['ahead'][7]})
        self.assertEqual(set(Pantry.objects.values_list('resident_id', 'fed_until')), {(one.pk, self.time + 7 * DAY) for one in (mine, away)})
        self.assertFalse(Pantry.objects.filter(resident=other).exists())

    def test_the_helper_never_eats(self):
        ann = self.player(helper=True)
        helper = ann.residents.get()
        self.trip(ann, helper)
        self.wait(10 * DAY)
        seen = self.upkeep(ann)
        self.assertEqual((seen['quibs'], seen['food']['hungry'], Pantry.objects.count()), ({}, 0, 0))
        with take_turn(self.land, ann) as turn:
            self.assertEqual(upkeep.strength(turn, helper), 1)
        with self.assertRaisesMessage(TownError, 'helper'):
            self.do(ann, 'feed', residents=[helper.pk], days=1)
        with self.assertRaises(TownError):
            self.do(ann, 'feed', residents='all', days=7)

    def test_too_few_berries(self):
        ann = self.player(berry=1)
        quib = self.quib(ann)
        with self.assertRaisesMessage(TownError, 'You have only 1'):
            self.do(ann, 'feed', residents=[quib.pk], days=7)
        self.assertEqual((self.has(ann, 'berry'), Pantry.objects.count()), (SATS, 0))

    def test_hostile_input(self):
        ann, bob = self.player(berry=10_000), self.player()
        quib, other = self.quib(ann), self.quib(bob)
        good = {'residents': [quib.pk], 'days': 3}
        for wrong in (
            *({'days': days} for days in (None, 0, -1, 2, 8, '3', True, 1.5, 10**40, float('inf'), float('nan'), [3], {}, 1e300)),
            *({'residents': ids} for ids in (
                None, [], '', 'ALL', quib.pk, {}, {'a': 1}, [[quib.pk]], [None], [True], [str(quib.pk)], [{}], [quib.pk + .5], [10**40], [0], [-1],
                [other.pk], [quib.pk, other.pk], [quib.pk] * 100_000, True, [float('inf')],
            )),
        ):
            with self.assertRaises(TownError, msg=str(wrong)[:80]):
                self.do(ann, 'feed', **{**good, **wrong})
        for data in ({}, {'days': 3}, {'residents': 'all'}):
            with self.assertRaises(TownError, msg=data):
                self.do(ann, 'feed', **data)
        self.assertEqual((self.has(ann, 'berry'), Pantry.objects.count()), (10_000 * SATS, 0))
        # A browser may make 3 into 3.0, and the same one twice eats once.
        two_days = self.upkeep(ann)['food']['ahead'][3]
        result = self.do(ann, 'feed', residents=[float(quib.pk), quib.pk, quib.pk], days=3.0)['result']
        self.assertEqual(result, {'fed': 1, 'cost': two_days})


class WearTests(UpkeepCase):
    CHOSEN = {'wear_hours': 16}

    def test_cart_and_tools(self):
        ann, bob = self.rich(cart=5, tools=5), self.player()
        quib, other = self.quib(ann), self.quib(bob)
        with take_turn(self.land, ann) as turn:
            self.assertEqual(work.Outlook(turn).cart, {'berry': Fraction(7, 5), 'timber': Fraction(17, 10), 'crystal': Fraction(17, 10)})
        self.assertEqual(Wear.objects.count(), 0)
        self.trip(ann, quib, 'berry', 8)  # no work for tools
        self.trip(ann, quib, 'crystal', 4)
        seen = self.upkeep(ann)['wear']['buildings']
        self.assertEqual({what: one['condition'] for what, one in seen.items()}, {'cart': 25.0, 'tools': 75.0})
        self.assertEqual((build.haul_percent(ann), build.haul_percent(ann, 'timber')), (10, Fraction(65, 2)))
        for _trip in range(3):
            self.trip(ann, quib, 'timber', 8)
        self.assertEqual(set(Wear.objects.values_list('seconds', flat=True)), {16 * HOUR})
        self.do(ann, 'feed', residents='all', days=1)
        self.assertEqual(self.haul(ann, quib), self.haul(bob, other))  # no better than without them
        self.do(ann, 'repair', what='all')
        self.assertAlmostEqual(self.haul(ann, quib) / self.haul(bob, other), 1.7, places=4)

    def test_a_trip_of_the_helper_wears_too(self):
        ann = self.player(coin=20, timber=200, crystal=50, helper=True)
        self.do(ann, 'build', what='cart')
        self.do(ann, 'gather', resident=ann.residents.get().pk, good='berry', hours=4)
        self.assertEqual(self.upkeep(ann)['wear']['buildings']['cart']['condition'], 75.0)

    def test_a_worn_cabin(self):
        ann = self.rich(cabin=1)
        quib = self.quib(ann)
        meal = self.upkeep(ann)['quibs'][quib.pk]['a_day']
        self.trip(ann, quib, hours=8)
        self.trip(ann, quib, hours=8)
        seen = self.upkeep(ann)
        self.assertEqual(seen['wear']['buildings']['cabin']['condition'], 0)
        self.assertEqual(build.room(ann), 4)
        self.assertAlmostEqual(read_sats(seen['quibs'][quib.pk]['a_day']) / read_sats(meal), 1.5, places=3)
        after = self.do(ann, 'repair', what='cabin')['upkeep']
        self.assertAlmostEqual(read_sats(after['quibs'][quib.pk]['a_day']) / read_sats(meal), 1, places=3)

    def test_the_price_of_a_repair(self):
        ann = self.rich(cart=2, cabin=1, tools=3)
        quib = self.quib(ann)
        self.trip(ann, quib, 'timber', 8)
        wild = {good: self.has('wild', good) for good in ('timber', 'crystal')}
        has = {good: self.has(ann, good) for good in wild}
        expected = {
            what: {good: work._up(self.a_day(good) / 24 * 8 * Fraction(gives) / 100 * Fraction(25, 100) / 2, work.STEP) for good in wild}
            for what, gives in (('cart', 16), ('cabin', 6), ('tools', 18))
        }
        seen = self.upkeep(ann)['wear']
        for what, price in expected.items():
            self.assertEqual(seen['buildings'][what]['price'], {good: plain(sats) for good, sats in price.items()})
        total = {good: sum(price[good] for price in expected.values()) for good in wild}
        self.assertEqual(seen['all'], {'price': {good: plain(sats) for good, sats in total.items()}, 'missing': {}})
        after = self.do(ann, 'repair', what='all')
        self.assertEqual(after['result'], {'price': seen['all']['price']})
        for good, sats in total.items():
            self.assertEqual((self.has(ann, good), self.has('wild', good)), (has[good] - sats, wild[good] + sats))
        self.assertEqual({one['condition'] for one in after['upkeep']['wear']['buildings'].values()}, {100.0})
        self.assertEqual(after['upkeep']['wear']['all']['price'], {'timber': '0', 'crystal': '0'})

    def test_small_repairs_cost_as_much_as_one(self):
        ann, bob = self.rich(cart=3), self.rich(cart=3)
        mine, other = self.quib(ann), self.quib(bob)
        small = {'timber': 0, 'crystal': 0}
        for _trip in range(8):
            self.trip(ann, mine)
            self.trip(bob, other)
            for good, amount in self.do(ann, 'repair', what='cart')['result']['price'].items():
                small[good] += read_sats(amount)
        for good, amount in self.do(bob, 'repair', what='cart')['result']['price'].items():
            self.assertAlmostEqual(small[good] / read_sats(amount), 1, places=2)

    def test_too_little_for_a_repair(self):
        ann = self.player(coin=20, timber=200, crystal=50)
        self.do(ann, 'build', what='cart')
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=8)
        cart = self.upkeep(ann)['wear']['buildings']['cart']
        self.assertEqual((cart['missing'], set(cart['missing'])), (cart['price'], {'timber', 'crystal'}))
        with self.assertRaisesMessage(TownError, 'You have only 0'):
            self.do(ann, 'repair', what='cart')
        self.assertEqual(self.upkeep(ann)['wear']['buildings']['cart']['condition'], 50.0)

    def test_another_level_makes_it_new(self):
        ann = self.rich(cart=1, cabin=1)
        self.trip(ann, self.quib(ann), hours=8)
        after = self.do(ann, 'build', what='cart', level=2)
        conditions = {what: one['condition'] for what, one in after['upkeep']['wear']['buildings'].items()}
        self.assertEqual(conditions, {'cart': 100.0, 'cabin': 50.0})
        cart = next(one for one in after['build']['buildings'] if one['what'] == 'cart')
        self.assertEqual((cart['gives'], cart['next']), (16, 24))

    def test_refusals(self):
        ann = self.rich(cart=1)
        for what in (None, '', 'castle', [], ['cart'], {}, {'cart': 1}, 1, True, 'tools', 'cabin', 'cart', 'all'):
            with self.assertRaises(TownError, msg=what):
                self.do(ann, 'repair', what=what)
        with self.assertRaises(TownError):
            self.do(ann, 'repair')
        self.assertEqual(Event.objects.filter(kind='repair').count(), 0)

    def test_tools_as_a_building(self):
        ann = self.rich(tools=4)
        tools = self.do(ann, 'build', what='tools', level=5)['build']['buildings'][3]
        self.assertEqual((tools['what'], tools['name'], tools['level'], tools['gives'], tools['next']), ('tools', 'Tools', 5, 30, None))
        with self.assertRaisesMessage(TownError, 'as good as it gets'):
            self.do(ann, 'build', what='tools')

    def test_seen_by_a_guest(self):
        nothing = {'timber': '0', 'crystal': '0'}
        self.assertEqual(self.upkeep(), {
            'food': {'percent': 12, 'hungry_percent': 50, 'hungry': 0, 'ahead': {1: '0', 3: '0', 7: '0'}}, 'quibs': {},
            'wear': {'buildings': {}, 'all': {'price': nothing, 'missing': {}}},
        })

    def test_few_queries(self):
        """As many for eight quibs as for two."""
        ann = self.rich(cabin=5, cart=1, tools=1)
        counts = []
        for more in (2, 6):
            for _n in range(more):
                self.trip(ann, self.quib(ann))
            with take_turn(self.land, ann) as turn:
                with CaptureQueriesContext(connection) as found:
                    upkeep.state(turn)
                    work.Outlook(turn).hauls(self.land.residents.first(), 'berry', 1)
                counts.append(len(found))
        self.assertEqual(counts[0], counts[1])


class ShutterTests(WorkCase):
    CHOSEN = {'wear_hours': 16}

    def test_storms_wear_shutters(self):
        ann = self.player(coin=9999, timber=9999, crystal=9999)
        for _level in range(2):
            self.do(ann, 'build', what='shutters')
        quib = self.quib(ann)
        self.do(ann, 'gather', resident=quib.pk, good='berry', hours=4)
        self.assertEqual(Wear.objects.count(), 0)
        ann.refresh_from_db()
        before = self.has(f'trip:{quib.pk}', 'berry')
        self.storm(HOUR)
        self.wait(HOUR)
        self.assertEqual(before - self.has(f'trip:{quib.pk}', 'berry'), -(-before * 21 // 100))  # 30 percent of damage, less 30 percent of that
        self.assertEqual(Wear.objects.get().seconds, 4 * HOUR)
        self.assertEqual(build.storm_percent(ann), Fraction(45, 2))
        expected = work._up(self.a_day('timber') / 24 * 4 * Fraction(30 * 30, 100) / 100 * Fraction(25, 100) / 2, work.STEP)
        self.assertEqual(self.see(ann)['upkeep']['wear']['buildings']['shutters']['price']['timber'], plain(expected))
        self.do(ann, 'repair', what='shutters')
        self.assertEqual(build.storm_percent(ann), 30)

    a_day = UpkeepCase.a_day


class OffTests(UpkeepCase):
    CHOSEN = {'food_percent': 0, 'tool_percent': 0, 'wear_hours': 0}

    def test_as_before(self):
        ann = self.rich(cart=1, cabin=1, shutters=1)
        quib, fresh = self.quib(ann), self.quib(ann)
        for _trip in range(5):
            self.trip(ann, quib, 'timber', 8)
        self.assertEqual(self.haul(ann, quib), self.haul(ann, fresh))
        self.assertEqual(build.haul_percent(ann, 'timber'), 8)
        self.do(ann, 'guard', resident=quib.pk)
        self.assertEqual((Pantry.objects.count(), Wear.objects.count()), (0, 0))
        seen = self.see(ann)
        self.assertEqual(seen['upkeep'], {'food': None, 'quibs': {}, 'wear': None})
        self.assertEqual([one['what'] for one in seen['build']['buildings']], ['cabin', 'cart', 'shutters'])
        for name, data in (('build', {'what': 'tools'}), ('repair', {'what': 'all'}), ('feed', {'residents': 'all', 'days': 1})):
            with self.assertRaises(TownError, msg=name):
                self.do(ann, name, **data)

    def test_towns_from_before(self):
        rules = options.from_json({})
        self.assertEqual([rules[key] for key in ('food_percent', 'tool_percent', 'wear_hours')], [0, 0, 0])


class WearWithoutFoodTests(UpkeepCase):
    CHOSEN = {'food_percent': 0, 'wear_hours': 16}

    def test_the_cabin_stays_new(self):
        ann = self.rich(cabin=1, cart=1)
        self.trip(ann, self.quib(ann), hours=8)
        self.assertEqual(list(Wear.objects.values_list('what', flat=True)), ['cart'])
        self.assertEqual(self.upkeep(ann)['wear']['buildings']['cabin']['condition'], 100.0)
