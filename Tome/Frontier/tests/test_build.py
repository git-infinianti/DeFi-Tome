from Frontier import build
from Frontier.models import COIN, Resident
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError


class BuildTests(TownCase):
    def test_building(self):
        ann = self.player(coin=20, timber=200, crystal=50)
        wild, chest = self.has('wild', 'timber'), self.has('chest')
        after = self.do(ann, 'build', what='cart', level=1)
        self.assertEqual(after['result'], {'what': 'cart', 'level': 1})
        ann.refresh_from_db()
        self.assertEqual((build.haul_percent(ann), build.room(ann), build.storm_percent(ann)), (8, 3, 0))
        self.assertEqual((self.has(ann), self.has(ann, 'timber'), self.has(ann, 'crystal')), (0, 0, 0))
        self.assertEqual((self.has('chest') - chest, self.has('wild', 'timber') - wild), (20 * SATS, 200 * SATS))
        cart = next(one for one in after['build']['buildings'] if one['what'] == 'cart')
        self.assertEqual((cart['price'], cart['missing']), ({'timber': '440', 'crystal': '110', 'coin': '44'},) * 2)
        self.assertEqual((cart['gives'], cart['next']), (8, 16))

    def test_refusals(self):
        ann = self.player(coin=1000, timber=199, crystal=5000)
        for data in ({}, {'what': []}, {'what': {'cart': 1}}, {'what': 'castle'}, {'what': 'cart'}, {'what': 'cart', 'level': 2}, {'what': 'cart', 'level': 'x'}):
            with self.assertRaises(TownError, msg=data):
                self.do(ann, 'build', **data)
        self.assertEqual(self.has(ann), 1000 * SATS)
        ann.refresh_from_db()
        self.assertEqual(ann.buildings, {})

    def test_a_second_tap_builds_nothing(self):
        ann = self.player(coin=9999, timber=9999, crystal=9999)
        self.do(ann, 'build', what='cabin', level=1)
        with self.assertRaises(TownError):
            self.do(ann, 'build', what='cabin', level=1)
        self.assertEqual(self.do(ann, 'build', what='cabin', level=2, key='k')['build']['room'], 5)
        self.assertEqual(self.do(ann, 'build', what='cabin', level=2, key='k')['build']['room'], 5)

    def test_five_levels(self):
        ann = self.player(coin=99_999, timber=99_999, crystal=99_999)
        for _level in range(5):
            seen = self.do(ann, 'build', what='shutters')
        ann.refresh_from_db()
        self.assertEqual(build.storm_percent(ann), 75)
        self.assertIsNone(seen['build']['buildings'][2]['price'])
        with self.assertRaisesMessage(TownError, 'as good as it gets'):
            self.do(ann, 'build', what='shutters')
        self.assertEqual(build.price(self.land, 4)[COIN], 46851200000)

    def test_room(self):
        ann = self.player(helper=True)
        for _n in range(3):
            self.assertTrue(build.has_room(ann))
            one = self.quib(ann)
        self.assertFalse(build.has_room(ann))
        one.status = Resident.LEAVING
        one.save()
        self.assertFalse(build.has_room(ann))
        one.status = Resident.GONE
        one.save()
        self.assertTrue(build.has_room(ann))

    def test_seen_by_a_guest(self):
        self.assertEqual(self.see()['build']['room'], 3)
