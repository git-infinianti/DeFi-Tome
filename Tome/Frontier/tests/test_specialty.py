"""Towns that are rich in one good and short of another (specialty.py)."""
from fractions import Fraction

from Frontier import open as opening, options, play, specialty, work
from Frontier.models import BERRY, COIN, CRYSTAL, GOODS, TIMBER, Land
from Frontier.testing import TownCase
from Frontier.turn import take_turn

from .network import NetworkCase
from .test_pages import PageCase

RICH_TIMBER = {'rich_good': TIMBER, 'poor_good': CRYSTAL, 'rich_percent': 30, 'poor_percent': 30}


class ChoosingTests(TownCase):
    def test_auto_is_chosen_once_and_for_all(self):
        land = self.open_land(rich_good='auto', poor_good='auto')
        rich, poor = land.options['rich_good'], land.options['poor_good']
        self.assertIn(rich, GOODS)
        self.assertIn(poor, GOODS)
        self.assertNotEqual(rich, poor)
        self.assertEqual((land.rules['rich_percent'], land.rules['poor_percent']), (25, 25))
        # The same town always gets the same, and other towns get all kinds.
        seed = specialty.seed_of(land.title, [ware.asset for ware in land.wares.values()])
        self.assertEqual(specialty.settle({'rich_good': 'auto', 'poor_good': 'auto'}, seed), {'rich_good': rich, 'poor_good': poor})
        found = [specialty.settle({'rich_good': 'auto', 'poor_good': 'auto'}, f'Town {number}') for number in range(60)]
        self.assertTrue(all(one['rich_good'] != one['poor_good'] for one in found))
        self.assertEqual({one['rich_good'] for one in found}, set(GOODS))
        self.assertEqual({one['poor_good'] for one in found}, set(GOODS))

    def test_auto_beside_a_chosen_good(self):
        for number in range(30):
            seed = f'Town {number}'
            self.assertNotEqual(specialty.settle({'rich_good': 'auto', 'poor_good': CRYSTAL}, seed)['rich_good'], CRYSTAL)
            self.assertNotEqual(specialty.settle({'rich_good': BERRY, 'poor_good': 'auto'}, seed)['poor_good'], BERRY)
            self.assertIn(specialty.settle({'rich_good': 'none', 'poor_good': 'auto'}, seed)['poor_good'], GOODS)
            self.assertEqual(specialty.settle({'rich_good': 'none', 'poor_good': 'auto'}, seed)['rich_good'], 'none')
        self.assertEqual(specialty.settle({'rich_good': TIMBER, 'poor_good': 'none'}, 'x'), {'rich_good': TIMBER, 'poor_good': 'none'})

    def test_the_same_good_twice_is_refused(self):
        with self.assertRaisesMessage(options.OptionError, 'Choose two different goods'):
            options.read({'rich_good': TIMBER, 'poor_good': TIMBER})
        with self.assertRaisesMessage(options.OptionError, 'choose one of these'):
            options.read({'rich_good': 'gold'})
        with self.assertRaises(options.OptionError):
            options.read({'poor_percent': 95})
        for rich, poor in (('none', 'none'), ('auto', 'auto'), (TIMBER, 'auto'), (BERRY, CRYSTAL)):
            options.read({'rich_good': rich, 'poor_good': poor})

    def test_a_town_from_before_has_none(self):
        rules = options.from_json({})
        self.assertEqual((rules['rich_good'], rules['rich_percent'], rules['poor_good'], rules['poor_percent']), ('none', 0, 'none', 0))
        self.assertEqual({good: specialty.factor(rules, good) for good in GOODS}, dict.fromkeys(GOODS, 1))
        self.assertIsNone(specialty.of(rules))
        self.assertEqual(specialty.words(rules, {}), '')


class FindingTests(TownCase):
    def setUp(self):
        super().setUp()
        self.rich = self.open_land(**RICH_TIMBER, storms_per_day=0)

    def a_day(self, land, good):
        with take_turn(land) as turn:
            return work.a_day(turn, good)

    def test_the_wild_gives_more_and_less(self):
        for good, part in ((BERRY, 1), (TIMBER, Fraction(13, 10)), (CRYSTAL, Fraction(7, 10))):
            self.assertEqual(self.a_day(self.rich, good), self.a_day(self.land, good) * part, good)

    def test_what_a_trip_brings(self):
        hauls = []
        for land in (self.land, self.rich):
            player = self.player(land=land)
            self.quib(player)
            trips = play.look(land, player.user)['work']['idle']
            hauls.append({good: float(next(iter(trips.values()))['trips'][good][8]['haul']) for good in GOODS})
        plain, rich = hauls
        self.assertEqual(rich[BERRY], plain[BERRY])
        self.assertAlmostEqual(rich[TIMBER] / plain[TIMBER], 1.3, delta=0.001)
        self.assertAlmostEqual(rich[CRYSTAL] / plain[CRYSTAL], 0.7, delta=0.001)

    def test_a_whole_trip_and_the_record(self):
        player = self.player(land=self.rich)
        quib = self.quib(player)
        sent = play.act(self.rich, player.user, 'gather', {'resident': quib.pk, 'good': TIMBER, 'hours': 4})['result']
        self.time += 5 * 3600
        got = play.act(self.rich, player.user, 'collect', {'resident': quib.pk})['result']['got']
        self.assertEqual(got, {TIMBER: sent['sats']})
        # tearDown does all of it again from the record.

    def test_food_follows_what_is_found(self):
        poor = self.open_land(rich_good='none', poor_good=BERRY, poor_percent=50)
        self.assertEqual(self.a_day(poor, BERRY), self.a_day(self.land, BERRY) / 2)

    def test_the_screen_shows_it(self):
        self.assertEqual(play.look(self.rich)['work']['specialty'], {'rich': TIMBER, 'rich_percent': 30, 'poor': CRYSTAL, 'poor_percent': 30})
        self.assertIsNone(play.look(self.land)['work']['specialty'])
        one = self.open_land(rich_good=BERRY, rich_percent=0, poor_good=TIMBER)
        self.assertEqual(play.look(one)['work']['specialty'], {'rich': None, 'rich_percent': 0, 'poor': TIMBER, 'poor_percent': 25})
        names = {good: good.capitalize() for good in GOODS}
        self.assertEqual(specialty.words(self.rich.rules, names), 'Rich in Timber, short of Crystal')
        self.assertEqual(specialty.words(one.rules, names), 'Short of Timber')

    def test_old_towns_find_what_they_always_found(self):
        old = self.open_land()
        self.is_real = False  # the rules were changed behind its back
        for key in ('rich_good', 'rich_percent', 'poor_good', 'poor_percent'):
            del old.options[key]
        old.save()
        old = Land.objects.get(pk=old.pk)
        for good in GOODS:
            self.assertEqual(self.a_day(old, good), self.a_day(self.land, good))
        self.assertIsNone(play.look(old)['work']['specialty'])


class OpeningTests(NetworkCase):
    def test_the_rules_hold_the_goods_themselves(self):
        land = self.open_town()
        rich, poor = land.options['rich_good'], land.options['poor_good']
        self.assertTrue({rich, poor} <= set(GOODS) and rich != poor)
        coins = {ware.unit: ware.asset for ware in land.wares.values()}
        self.assertEqual(land.rules_hash, opening.rules_hash(land.options, coins))
        self.assertEqual(self.metadata[0]['practice']['options']['rich_good'], rich)
        # Checking the same town again comes out the same.
        again = opening.settled(options.to_json(options.read({})), land.title, list(land.wares.values()))
        self.assertEqual((again['rich_good'], again['poor_good']), (rich, poor))

    def test_chosen_goods_stay(self):
        land = self.open_town(rich_good=CRYSTAL, rich_percent=10, poor_good='none')
        self.assertEqual((land.rules['rich_good'], land.rules['rich_percent'], land.rules['poor_good']), (CRYSTAL, 10, 'none'))


class PageTests(PageCase):
    def form(self, **changes):
        from Frontier.forms import TownForm
        form = TownForm(user=self.staff, held=self.coins_of(self.staff))
        return {**{name: form[name].value() if form[name].value() is not None else '' for name in form.fields}, 'title': 'Harbour Town', **changes}

    def send(self, step, **changes):
        return self.post('frontier_create', step=step, **self.form(**changes))

    def test_the_form(self):
        self.client.force_login(self.staff)
        page = self.get('frontier_create')
        self.assertContains(page, 'Chosen when the town opens')
        self.assertContains(self.send('check', rich_good=TIMBER, poor_good=TIMBER), 'Choose two different goods')
        page = self.send('check', rich_good=TIMBER, poor_good=CRYSTAL)
        self.assertContains(page, 'The good that this town is rich in')
        self.assertNotContains(page, 'Chosen when the town opens')
        self.send('confirm', rich_good=TIMBER, poor_good=CRYSTAL)
        land = Land.objects.get()
        self.assertEqual((land.options['rich_good'], land.options['poor_good']), (TIMBER, CRYSTAL))

    def test_what_the_check_shows_is_what_opens(self):
        self.client.force_login(self.staff)
        self.assertNotContains(self.send('check'), 'Chosen when the town opens')
        self.send('confirm')
        land = Land.objects.get()
        self.assertIn(land.options['rich_good'], GOODS)

    def test_the_pages_of_a_town(self):
        land = self.open_town(**RICH_TIMBER)
        names = {unit: ware.name for unit, ware in land.wares.items()}
        page = self.get('frontier_how', land.pk)
        self.assertContains(page, f'{names[TIMBER]} is plentiful here: the wild gives 30% more of it a day.')
        self.assertContains(page, f'{names[CRYSTAL]} is scarce here: the wild gives 30% less of it a day.')
        self.client.force_login(self.anna)
        self.assertContains(self.get('dec_poker_lobby'), f'Rich in {names[TIMBER]}, short of {names[CRYSTAL]}.')
        plain = self.open_town('Plain Town', {unit: {'name': f'{unit}2'.upper()} for unit in (COIN, *GOODS)}, rich_good='none', poor_good='none')
        self.assertNotContains(self.get('frontier_how', plain.pk), 'is plentiful here')
