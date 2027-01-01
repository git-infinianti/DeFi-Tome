"""The night district: rent from the casino, quibs on a night shift, and the Night Market in the war for regions."""
from Frontier import guilds, night
from Frontier.models import COIN, Front, Resident, War
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn

HOUR, DAY = 3600, 86_400


class NightCase(TownCase):
    CHOSEN = {'helper_power': 0}

    def open_district(self, name='Night Garden'):
        night.set_open(self.land, True, name)

    def rent(self, coins, shipment=1):
        """What wharf.py does once the rent of the casino is in a block."""
        data = {'shipment': shipment, 'unit': COIN, 'sats': int(coins * SATS), 'txid': f'rent{shipment}'}
        with take_turn(self.land, deed=('night_rent', data)) as turn:
            night.take_rent(turn, data)

    def shown(self, settler=None):
        return self.see(settler)['night']


class RentTests(NightCase):
    def test_rent_is_shared_between_the_market_the_jar_and_the_chest(self):
        self.open_district()
        chest = self.has('chest')
        self.rent(1000)
        self.assertEqual((self.has('dues:night'), self.has(night.JAR), self.has('chest') - chest), (300 * SATS, 500 * SATS, 200 * SATS))
        shown = self.shown()
        self.assertEqual((shown['is_open'], shown['name'], shown['rent'], shown['jar']), (True, 'Night Garden', '1000', '500'))

    def test_the_parts_follow_the_options(self):
        self.land = self.open_land(night_dues=10, night_tips=0)
        self.open_district()
        chest = self.has('chest')
        self.rent(50)
        self.assertEqual((self.has('dues:night'), self.has(night.JAR), self.has('chest') - chest), (5 * SATS, 0, 45 * SATS))

    def test_parts_above_all_are_refused(self):
        with self.assertRaisesMessage(night.OptionError, 'more than all of it'):
            night.check_options({'night_dues': 60, 'night_tips': 50})

    def test_a_town_without_a_district_shows_none(self):
        self.assertEqual(self.shown(), {'is_open': False})


class ShiftTests(NightCase):
    def setUp(self):
        super().setUp()
        self.open_district()
        self.rent(2400)  # 1200 in the jar

    def test_a_shift_pays_its_share_of_the_jar(self):
        ann = self.player()
        quib = self.quib(ann)
        jar = self.has(night.JAR)
        self.do(ann, 'night_shift', resident=quib.pk, hours=4)
        self.assertEqual(Resident.objects.get(pk=quib.pk).job, Resident.SHIFT)
        self.wait(4 * HOUR)
        self.assertEqual(Resident.objects.get(pk=quib.pk).job, Resident.IDLE)
        # A day pays out the jar, and an average quib is one of 100 while there are fewer.
        self.assertAlmostEqual(self.has(ann) / (jar * 4 / 24 / 100), 1, 1)
        # Only the dust of rounding up stays behind.
        self.assertLess(self.has(night.SET_ASIDE), 10)

    def test_only_the_time_on_shift_counts(self):
        ann, bob = self.player(), self.player()
        a, b = self.quib(ann), self.quib(bob, power=20_000)
        self.do(ann, 'night_shift', resident=a.pk, hours=8)
        self.wait(2 * HOUR + 600)
        self.do(bob, 'night_shift', resident=b.pk, hours=4)
        self.wait(8 * HOUR)
        # Half as long with twice the power. While fewer than 100 average quibs work, nobody takes from anybody else.
        self.assertAlmostEqual(self.has(bob) / self.has(ann), 2 * 4 / 8, 2)

    def test_tips_can_be_collected_on_the_way_and_the_shift_ends_early(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'night_shift', resident=quib.pk, hours=8)
        self.wait(2 * HOUR)
        shown = self.shown(ann)
        got = self.do(ann, 'night_collect')['result']['tips']
        self.assertEqual(got, shown['to_collect'])
        self.assertEqual(self.has(ann), int(float(got) * SATS + .5))
        with self.assertRaisesMessage(TownError, 'no tips'):
            self.do(ann, 'night_collect')
        self.wait(HOUR)
        more = self.do(ann, 'night_end', resident=quib.pk)['result']['tips']
        self.assertGreater(float(more), 0)
        self.assertEqual(Resident.objects.get(pk=quib.pk).job, Resident.IDLE)
        with self.assertRaisesMessage(TownError, 'not on a night shift'):
            self.do(ann, 'night_end', resident=quib.pk)

    def test_what_a_shift_needs(self):
        self.land = self.open_land(helper_power=25)
        self.open_district()
        ann = self.player(helper=True)
        quib = self.quib(ann)
        helper = Resident.objects.get(settler=ann, quib=None)
        with self.assertRaisesMessage(TownError, '4 or 8 hours'):
            self.do(ann, 'night_shift', resident=quib.pk, hours=5)
        with self.assertRaisesMessage(TownError, 'town helper'):
            self.do(ann, 'night_shift', resident=helper.pk, hours=4)
        self.do(ann, 'night_shift', resident=quib.pk, hours=4)
        with self.assertRaisesMessage(TownError, 'busy'):
            self.do(ann, 'night_shift', resident=quib.pk, hours=4)

    def test_nobody_works_where_there_is_no_district(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'night_shift', resident=quib.pk, hours=8)
        self.wait(HOUR)
        night.set_open(self.land, False)
        # The quib came home with what it earned.
        self.assertEqual(Resident.objects.get(pk=quib.pk).job, Resident.IDLE)
        self.assertGreater(self.has(ann), 0)
        with self.assertRaisesMessage(TownError, 'no night district'):
            self.do(ann, 'night_shift', resident=quib.pk, hours=4)
        self.assertFalse(self.shown()['is_open'])

    def test_rent_that_comes_later_is_not_for_hours_that_are_over(self):
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'night_shift', resident=quib.pk, hours=4)
        self.wait(4 * HOUR)
        before = self.has(ann)
        self.rent(100_000, shipment=2)
        self.assertEqual(self.has(ann), before)


class MarketTests(NightCase):
    def test_the_night_market_joins_the_war_in_the_next_round(self):
        ann = self.player(coin=500)
        self.do(ann, 'guild_found', name='Moon Owls', crest=1)
        self.assertNotIn('night', [one['key'] for one in self.see(ann)['guilds']['regions']])
        with self.assertRaisesMessage(TownError, 'no night district'):
            self.do(ann, 'banner', region='night', coins='10')
        self.open_district()
        # The round that runs began before the district: it has no front there.
        war = War.objects.get(land=self.land, is_over=False)
        if not war.fronts.filter(region='night').exists():
            with self.assertRaisesMessage(TownError, 'next round'):
                self.do(ann, 'banner', region='night', coins='10')
        self.wait(self.land.rules['war_days'] * DAY)
        self.do(ann, 'banner', region='night', coins='10')
        self.assertIn('night', [one['key'] for one in self.see(ann)['guilds']['regions']])

    def test_the_holder_of_the_market_gets_its_part_of_the_rent(self):
        ann = self.player(coin=500)
        self.do(ann, 'guild_found', name='Moon Owls', crest=1)
        self.open_district()
        self.wait(self.land.rules['war_days'] * DAY)
        self.do(ann, 'banner', region='night', coins='10')
        self.wait(self.land.rules['war_days'] * DAY)
        self.assertEqual(Front.objects.get(war__land=self.land, war__is_over=False, region='night').holder.name, 'Moon Owls')
        self.rent(1000)
        self.wait(self.land.rules['war_days'] * DAY)
        # 70 percent of the dues for the banners that won it, and the rest for the treasury.
        self.assertEqual(self.do(ann, 'guild_collect')['result']['coins'], '210')
        self.assertEqual(guilds.REGIONS['night'], 'Night Market')


class SampleTests(NightCase):
    def test_the_sample_of_the_game_has_what_the_site_says(self):
        import json
        import os
        from django.conf import settings
        path = settings.BASE_DIR.parent / 'games/frontier/tests/samples/night.json'
        self.open_district()
        self.rent(2400)
        ann = self.player()
        quib = self.quib(ann)
        self.do(ann, 'night_shift', resident=quib.pk, hours=8)
        self.wait(2 * HOUR)
        shown = self.shown(ann)
        if os.environ.get('WRITE_SAMPLES'):
            path.write_text(json.dumps(shown, indent='\t') + '\n')
        sample = json.loads(path.read_text())
        self.assertEqual(set(sample), set(shown))
        self.assertEqual(set(sample['mine'][0]), set(shown['mine'][0]))
