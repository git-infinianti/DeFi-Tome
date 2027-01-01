import json
import os
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from django.conf import settings

from Frontier import runes
from Frontier.clock import DAY, HOUR
from Frontier.models import Artisan, Craft, Repair, Resident, Rune
from Frontier.testing import SATS, TownCase, block_hash
from Frontier.turn import TownError, take_turn

NEEDS = {'berry': 200, 'timber': 80, 'crystal': 20}


class RuneCase(TownCase):
    def setUp(self):
        super().setUp()
        self.ann = self.player('ann', coin=5000, evr=100, berry=5000, timber=5000, crystal=5000)
        self.ben = self.player('ben', coin=5000, evr=100, berry=5000, timber=5000, crystal=5000)
        self.artisan = self.quib(self.ann)

    def mine(self, settler):
        return self.see(settler)['runes']['mine']

    def fund(self, evr='6', size='small', quib=None, settler=None):
        return self.do(settler or self.ann, 'rune_fund', resident=(quib or self.artisan).pk, size=size, evr=evr)['result']['craft']

    def bring_all(self, craft, settler=None, times=1):
        for good, amount in NEEDS.items():
            result = self.do(settler or self.ben, 'rune_deliver', craft=craft, good=good, amount=str(amount * times))['result']
        return result

    def craft(self, **how):
        """A rune from beginning to end."""
        craft = self.fund(**how)
        size = runes.SIZES[how.get('size', 'small')]
        self.bring_all(craft, times=size.times)
        self.wait(size.hours * HOUR)
        return Craft.objects.get(pk=craft).rune


class RuneTests(RuneCase):
    """Everything here follows from the record alone, so tearDown() does all of it again and compares."""

    def setUp(self):
        super().setUp()
        # Each good brings the same, for sums that are easy to read.
        patcher = patch('Frontier.runes._value_of', lambda land, good: {'berry': 2, 'timber': 5, 'crystal': 20}[good])
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_from_an_investment_to_a_rune(self):
        before = self.has('wild', 'berry')
        craft = self.fund()
        self.assertEqual(self.has(self.ann, 'evr'), 94 * SATS)
        self.assertEqual(self.has(f'craft:{craft}', 'evr'), 6 * SATS)
        wanted = self.see(self.ben)['runes']['wanted'][0]
        self.assertEqual(wanted['wants']['berry'], {'missing': '200', 'evr': '2'})
        # A part of it brings that part of the EVR.
        result = self.do(self.ben, 'rune_deliver', craft=craft, good='berry', amount='50')['result']
        self.assertEqual((result['evr'], result['started']), ('0.5', False))
        result = self.do(self.ben, 'rune_deliver', craft=craft, good='berry', amount='9999', least='1.5')['result']
        self.assertEqual((result['evr'], result['amount']), ('1.5', '150'))
        self.do(self.ben, 'rune_deliver', craft=craft, good='timber', amount='80')
        self.assertTrue(self.do(self.ann, 'rune_deliver', craft=craft, good='crystal', amount='20')['result']['started'])
        self.assertEqual((self.has(self.ann, 'evr'), self.has(self.ben, 'evr')), (96 * SATS, 104 * SATS))
        self.assertEqual(self.has(f'craft:{craft}', 'evr'), 0)
        self.assertEqual(self.has('wild', 'berry') - before, 200 * SATS)
        with self.assertRaisesMessage(TownError, 'has all it needs'):
            self.do(self.ann, 'rune_call_off', craft=craft)
        self.wait(2 * HOUR - 1)
        self.assertEqual(self.mine(self.ann)['runes'], [])
        self.wait(1)
        made = Craft.objects.get(pk=craft)
        self.assertEqual(made.secret, block_hash(made.draw_height))
        self.assertEqual(made.word, sha256(made.facts.encode()).hexdigest())
        level, kind, second = runes.outcome(made.secret, made.word, made.odds)
        self.assertEqual((made.rune.level, made.rune.kind, made.rune.second, made.rune.settler), (level, kind, second, self.ann))
        self.assertEqual(self.mine(self.ann)['last'][0]['rune']['id'], made.rune.pk)
        self.assertEqual(Artisan.objects.get().experience, 1)
        self.artisan.refresh_from_db()
        self.assertEqual(self.artisan.job, '')

    def test_funding_more_and_calling_it_off(self):
        craft = self.fund()
        self.do(self.ben, 'rune_deliver', craft=craft, good='berry', amount='200')
        self.do(self.ann, 'rune_add', craft=craft, evr='3')
        wants = self.see(self.ben)['runes']['wanted'][0]['wants']
        self.assertEqual({good: one['evr'] for good, one in wants.items()}, {'timber': '3.5', 'crystal': '3.5'})
        for who, what in ((self.ben, 'rune_add'), (self.ben, 'rune_call_off')):
            with self.assertRaisesMessage(TownError, 'not an artisan that you fund'):
                self.do(who, what, craft=craft, evr='1')
        berries = self.has(self.ann, 'berry')
        self.do(self.ann, 'rune_call_off', craft=craft)
        self.assertEqual((self.has(self.ann, 'evr'), self.has(self.ann, 'berry')), (98 * SATS, berries + 200 * SATS))
        with self.assertRaisesMessage(TownError, 'done already'):
            self.do(self.ben, 'rune_deliver', craft=craft, good='timber', amount='1')
        self.fund()  # it is free again

    def test_what_is_refused(self):
        helper = self.player('cat', helper=True, evr=10)
        for settler, quib, evr, size, problem in (
            (self.ann, self.artisan, '0.99', 'small', 'at least 1 EVR'), (self.ann, self.artisan, '3', 'grand', 'at least 4 EVR'),
            (self.ann, self.artisan, '101', 'small', '100'), (self.ann, self.artisan, '5', 'huge', 'how grand'), (self.ann, self.artisan, '5', ['small'], 'how grand'),
            (self.ben, self.artisan, '5', 'small', 'not in your town'), (helper, helper.residents.get(), '5', 'small', 'only gather'),
        ):
            with self.subTest(problem), self.assertRaisesMessage(TownError, problem):
                self.do(settler, 'rune_fund', resident=quib.pk, size=size, evr=evr)
        craft = self.fund()
        for data, problem in (
            ({'good': 'coin', 'amount': '1'}, 'enough of that'), ({'good': ['berry'], 'amount': '1'}, 'enough of that'),
            ({'good': 'berry', 'amount': '100', 'least': '1.1'}, 'Somebody was faster'), ({'good': 'berry', 'amount': '-1'}, ''),
        ):
            with self.subTest(problem), self.assertRaisesMessage(TownError, problem):
                self.do(self.ben, 'rune_deliver', craft=craft, **data)
        with self.assertRaisesMessage(TownError, 'busy: making a rune'):
            self.do(self.ann, 'gather', resident=self.artisan.pk, good='berry', hours=1)

    def test_a_break_from_betting(self):
        from Casino.limits import SpendingLimitReached
        with patch('Casino.limits.check_break', side_effect=SpendingLimitReached('You take a break.')):
            with self.assertRaisesMessage(TownError, 'You take a break.'):
                self.fund()
            self.assertEqual(self.mine(self.ann)['break'], 'You take a break.')

    def test_the_network_has_to_answer_when_it_starts(self):
        craft = self.fund()
        with patch.object(self, 'time', self.time):
            from Frontier import draws
            with patch('Frontier.draws.look', lambda land: draws.Draws(None, {})):
                self.do(self.ben, 'rune_deliver', craft=craft, good='berry', amount='200')
                self.do(self.ben, 'rune_deliver', craft=craft, good='timber', amount='80')
                with self.assertRaisesMessage(TownError, 'can\'t be reached'):
                    self.do(self.ben, 'rune_deliver', craft=craft, good='crystal', amount='20')
        self.assertEqual(self.has(self.ben, 'evr'), 104 * SATS)
        self.assertTrue(self.do(self.ben, 'rune_deliver', craft=craft, good='crystal', amount='20')['result']['started'])

    def test_on_and_off_a_quib(self):
        rune = self.craft()
        with self.assertRaisesMessage(TownError, 'not in your bag'):
            self.do(self.ben, 'rune_on', rune=rune.pk, resident=self.artisan.pk)
        self.do(self.ann, 'rune_on', rune=rune.pk, resident=self.artisan.pk)
        self.assertEqual(self.mine(self.ann)['runes'][0]['on'], self.artisan.pk)
        with self.assertRaisesMessage(TownError, 'Take it off first'):
            self.do(self.ann, 'give', what='rune', rune=rune.pk, player=self.ben.pk)
        self.do(self.ann, 'gather', resident=self.artisan.pk, good='berry', hours=1)
        with self.assertRaisesMessage(TownError, 'at work with it'):
            self.do(self.ann, 'rune_off', rune=rune.pk)
        self.wait(HOUR)
        self.do(self.ann, 'collect', resident=self.artisan.pk)
        self.do(self.ann, 'rune_off', rune=rune.pk)
        self.do(self.ann, 'give', what='rune', rune=rune.pk, player=self.ben.pk)
        rune.refresh_from_db()
        self.assertEqual(rune.settler, self.ben)

    def test_for_sale_for_coins_or_evr(self):
        first, second = self.craft(), self.craft()
        self.do(self.ann, 'board_offer', what='rune', rune=first.pk, price='40', money='evr')
        self.do(self.ann, 'board_offer', what='rune', rune=second.pk, price='300')
        with self.assertRaisesMessage(TownError, 'on the board already'):
            self.do(self.ann, 'board_offer', what='rune', rune=first.pk, price='1')
        with self.assertRaisesMessage(TownError, 'Only runes'):
            self.do(self.ann, 'board_offer', what='berry', amount='1', price='1', money='evr')
        offers = {one['rune']['id']: one for one in self.see(self.ben)['board']['offers']}
        self.assertEqual((offers[first.pk]['money'], offers[second.pk]['money']), ('evr', 'coin'))
        self.assertEqual(self.mine(self.ann)['runes'][0]['offer']['id'], offers[self.mine(self.ann)['runes'][0]['id']]['id'])
        evr, coins = self.has(self.ann, 'evr'), self.has(self.ann)
        self.do(self.ben, 'board_buy', offer=offers[first.pk]['id'])
        self.do(self.ben, 'board_buy', offer=offers[second.pk]['id'])
        self.assertEqual((self.has(self.ann, 'evr'), self.has(self.ann)), (evr + 40 * SATS, coins + 300 * SATS))
        self.assertEqual({one['id'] for one in self.mine(self.ben)['runes']}, {first.pk, second.pk})

    def test_an_offer_ends_when_the_rune_is_used(self):
        rune = self.craft()
        self.do(self.ann, 'board_offer', what='rune', rune=rune.pk, price='40')
        self.do(self.ann, 'rune_on', rune=rune.pk, resident=self.artisan.pk)
        self.assertEqual(self.see(self.ben)['board']['offers'], [])


class DrawTests(TownCase):
    def test_the_chances(self):
        for size in runes.SIZES.values():
            self.assertEqual(sum(size.odds), runes.FULL)
            for bonus in (0, 5, 41):
                shifted = runes.shifted(size.odds, bonus)
                self.assertEqual(sum(shifted), runes.FULL)
                self.assertGreaterEqual(shifted[runes.TOP], size.odds[runes.TOP])
                self.assertLessEqual(shifted[0], size.odds[0])

    def test_they_come_true(self):
        odds, count, kinds = runes.SIZES['good'].odds, [0] * 5, {}
        for number in range(20_000):
            level, kind, second = runes.outcome('secret', str(number), odds)
            count[level] += 1
            kinds[kind] = kinds.get(kind, 0) + 1
            self.assertEqual(bool(second), level == runes.TOP)
            self.assertNotEqual(kind, second)
        for level, chance in enumerate(odds):
            self.assertAlmostEqual(count[level] / 20_000, chance / runes.FULL, delta=0.015)
        for kind in runes.KINDS:
            self.assertAlmostEqual(kinds[kind] / 20_000, 1 / len(runes.KINDS), delta=0.015)

    def test_repairs(self):
        found = [runes.mended('secret', str(number), 60, 5) for number in range(10_000)]
        self.assertAlmostEqual(found.count(Repair.BETTER) / 10_000, 0.05, delta=0.01)
        self.assertAlmostEqual(found.count(Repair.POOR) / 10_000, 0.40, delta=0.02)


class EffectTests(RuneCase):
    """With runes that nobody made. Each is put in place in a turn of the test, which the record keeps as the town that it left."""

    def rune(self, kind, level=0, settler=None, left=None, on=None, second='', maker=None, full=None):
        lasts = runes.LEVELS[level].lasts
        full = lasts if full is None else full
        with take_turn(self.land):
            return Rune.objects.create(
                land=self.land, settler=settler or self.ann, kind=kind, second=second, level=level, left=full if left is None else left, full=full,
                maker=(maker or self.artisan).quib, made_at=self.time, on=on)

    def test_each_good_brings_what_it_is_worth(self):
        with take_turn(self.land) as turn:
            pays = runes._split(turn, 1000, {'berry': 200 * SATS, 'timber': 80 * SATS, 'crystal': 0})
            spot = {good: runes.market.spot(self.land, good) for good in pays}
        self.assertEqual(sum(pays.values()), 1000)
        self.assertAlmostEqual(pays['berry'] / pays['timber'], float(200 * spot['berry'] / (80 * spot['timber'])), delta=0.02)

    def haul(self, quib, hours=4, good='timber'):
        return int(float(self.see(quib.settler)['work']['idle'][quib.pk]['trips'][good][hours]['haul']) * SATS)

    def test_harvest(self):
        plain = self.haul(self.artisan)
        rune = self.rune('harvest', 3, on=self.artisan)
        self.assertAlmostEqual(self.haul(self.artisan) / plain, 1.22, places=3)
        sent = self.do(self.ann, 'gather', resident=self.artisan.pk, good='timber', hours=4)
        self.assertAlmostEqual(float(sent['result']['sats']) * SATS / plain, 1.22, places=3)
        self.wait(4 * HOUR)
        self.do(self.ann, 'collect', resident=self.artisan.pk)
        rune.refresh_from_db()
        self.assertEqual(rune.full - rune.left, 4 * HOUR)

    def test_haste(self):
        plain = self.haul(self.artisan)
        rune = self.rune('haste', 1, on=self.artisan)
        self.assertEqual(self.haul(self.artisan), plain)
        lasts = self.do(self.ann, 'gather', resident=self.artisan.pk, good='timber', hours=4)['result']['lasts']
        self.assertEqual(lasts, 4 * HOUR * 100 // 110)
        # Half of it wears half of it.
        self.wait(lasts // 2)
        self.do(self.ann, 'call_home', resident=self.artisan.pk)
        rune.refresh_from_db()
        self.assertAlmostEqual(rune.full - rune.left, 2 * HOUR, delta=2)

    def test_shelter(self):
        rune = self.rune('shelter', 2)
        with take_turn(self.land, self.ann) as turn:
            self.assertEqual(runes.storm_part(turn, self.artisan), 1)
        self.do(self.ann, 'rune_on', rune=rune.pk, resident=self.artisan.pk)
        other = self.quib(self.ann)
        for quib in (self.artisan, other):
            self.do(self.ann, 'gather', resident=quib.pk, good='timber', hours=1)
        from Frontier import work
        with take_turn(self.land) as turn:
            work._strike(turn, turn.now + 1)
        lost = [float(Resident.objects.get(pk=quib.pk).job_data['lost']) for quib in (self.artisan, other)]
        self.assertGreater(lost[1], 0)
        self.assertAlmostEqual(lost[0] / lost[1], 0.55, places=2)
        rune.refresh_from_db()
        self.assertEqual(rune.full - rune.left, runes.STORM_WEAR)

    def test_guard(self):
        other = self.quib(self.ben)
        rune = self.rune('guard', 4, on=self.artisan)
        with take_turn(self.land) as turn:
            turn.move('wild', 'chest', 'coin', 0)
        self.do(self.ann, 'guard', resident=self.artisan.pk)
        self.do(self.ben, 'guard', resident=other.pk)
        self.wait(24 * HOUR)
        guards = [self.see(one)['watch']['guards'] for one in (self.ann, self.ben)]
        if float(guards[1]['due']):
            self.assertAlmostEqual(float(guards[0]['due']) / float(guards[1]['due']), 1.3, places=3)
            due = guards[0]['due']
            before = self.has(self.ann)
            self.assertEqual(self.do(self.ann, 'collect_wages')['result']['wages'], due)
            self.assertAlmostEqual((self.has(self.ann) - before) / SATS, float(due), places=6)
        rune.refresh_from_db()
        self.assertEqual(rune.full - rune.left, 24 * HOUR)

    def test_a_rune_that_wears_out_meanwhile(self):
        rune = self.rune('guard', 4, on=self.artisan, left=6 * HOUR)
        with take_turn(self.land, self.ann) as turn:
            self.assertEqual(runes.covered(turn, self.artisan, 'guard', 24 * HOUR), runes.Fraction(1, 4))
            runes.wear(turn, self.artisan, 'guard', 24 * HOUR)
        rune.refresh_from_db()
        self.assertEqual((rune.left, rune.on, rune.status), (0, None, Rune.HERE))
        with self.assertRaisesMessage(TownError, 'worn out'):
            self.do(self.ann, 'rune_on', rune=rune.pk, resident=self.artisan.pk)

    def test_voyage(self):
        rune = self.rune('voyage', 4, on=self.artisan)
        voyage = self.do(self.ann, 'voyage_open', route='near', name='Test ship', residents=[self.artisan.pk], coins='50')['result']['voyage']
        from Frontier.models import Voyage
        self.assertEqual(Voyage.objects.get(pk=voyage).crew.get().power, 13_000)
        rune.refresh_from_db()
        self.assertEqual(rune.full - rune.left, 6 * HOUR)

    def test_craft(self):
        rune = self.rune('craft', 3, on=self.artisan)
        with take_turn(self.land, self.ann) as turn:
            self.assertEqual(runes.bonus_of(turn, self.artisan, Artisan(land=self.land, quib=self.artisan.quib, experience=80)), 3 * 4 + 2 + 22)
        craft = self.fund()
        self.bring_all(craft)
        self.assertEqual(Craft.objects.get(pk=craft).odds, runes.shifted(runes.SIZES['small'].odds, 24))
        rune.refresh_from_db()
        self.assertEqual(rune.full - rune.left, 2 * HOUR)

    def test_places(self):
        rare = self.quib(self.ann, rarity=2)
        self.do(self.ann, 'rune_on', rune=self.rune('harvest').pk, resident=self.artisan.pk)
        with self.assertRaisesMessage(TownError, 'room for 1 rune.'):
            self.do(self.ann, 'rune_on', rune=self.rune('guard').pk, resident=self.artisan.pk)
        self.do(self.ann, 'rune_on', rune=self.rune('harvest').pk, resident=rare.pk)
        with self.assertRaisesMessage(TownError, 'for the same job'):
            self.do(self.ann, 'rune_on', rune=self.rune('guard', 4, second='harvest').pk, resident=rare.pk)
        self.do(self.ann, 'rune_on', rune=self.rune('guard').pk, resident=rare.pk)

    def test_joining(self):
        first, second, other = self.rune('harvest', 1), self.rune('guard', 1, left=150 * HOUR), self.rune('guard', 2)
        with self.assertRaisesMessage(TownError, 'same rarity'):
            self.do(self.ann, 'rune_join', rune=first.pk, other=other.pk)
        with self.assertRaisesMessage(TownError, 'same rarity'):
            self.do(self.ann, 'rune_join', rune=first.pk, other=first.pk)
        berries = self.has(self.ann, 'berry')
        made = self.do(self.ann, 'rune_join', rune=first.pk, other=second.pk)['result']['rune']
        self.assertEqual((made['kind'], made['level'], made['left'], made['full'], made['is_new']), ('harvest', 2, 300, 400, False))
        self.assertEqual(berries - self.has(self.ann, 'berry'), 100 * SATS)
        self.assertEqual({one.status for one in Rune.objects.filter(pk__in=(first.pk, second.pk))}, {Rune.JOINED})
        with self.assertRaisesMessage(TownError, 'not in your bag'):
            self.do(self.ann, 'rune_join', rune=first.pk, other=second.pk)
        best = self.do(self.ann, 'rune_join', rune=self.rune('haste', 3).pk, other=self.rune('guard', 3).pk)['result']['rune']
        self.assertEqual((best['kind'], best['second'], best['level']), ('haste', 'guard', 4))
        with self.assertRaisesMessage(TownError, 'nothing above'):
            self.do(self.ann, 'rune_join', rune=best['id'], other=self.rune('guard', 4).pk)

    # ---------- Repairs ----------

    def repaired(self, rune, artisan, result, **data):
        """A repair that comes out as result. Made up until the end of the test, so that the record gets the same when it is done again."""
        if not hasattr(self, 'mends'):
            self.make_up('Frontier.runes.mended', lambda *_args, **_kwargs: self.mends)
        self.mends = result
        lasts = self.do(self.ann, 'rune_repair', rune=rune.pk, resident=artisan.pk, **data)['result']['lasts']
        self.wait(lasts)
        rune.refresh_from_db()
        return rune

    def test_the_chances_go_by_skill_and_rarity(self):
        other = self.quib(self.ben)
        found = {}
        for experience in (0, 30, 200):
            for level in (0, 2, 4):
                found[experience, level] = runes.chance_of(self.rune('guard', level), other, Artisan(experience=experience))
        self.assertEqual(found, {
            (0, 0): (75, 0), (0, 2): (45, 0), (0, 4): (15, 0), (30, 0): (95, 0), (30, 2): (75, 0), (30, 4): (45, 0),
            (200, 0): (95, 0), (200, 2): (95, 0), (200, 4): (75, 0),
        })
        self.assertEqual(runes.chance_of(self.rune('guard', 4), self.artisan, Artisan(experience=200)), (100, 7))

    def test_the_maker_repairs_best(self):
        lasts = runes.LEVELS[2].lasts
        rune = self.repaired(self.rune('harvest', 2, left=0), self.artisan, Repair.GOOD)
        self.assertEqual((rune.full, rune.left, rune.status, rune.repairs), (lasts * 95 // 100, lasts * 95 // 100, Rune.HERE, 1))
        # By accident.
        rune = self.repaired(self.rune('harvest', 2, left=0), self.artisan, Repair.BETTER)
        self.assertEqual((rune.level, rune.full, rune.left), (3, runes.LEVELS[3].lasts, runes.LEVELS[3].lasts))
        rune = self.repaired(self.rune('harvest', 3, left=0), self.artisan, Repair.BETTER)
        self.assertEqual(rune.level, 4)
        self.assertTrue(rune.second and rune.second != rune.kind)
        rune = self.repaired(self.rune('harvest', 4, left=0, second='guard'), self.artisan, Repair.BETTER)
        self.assertEqual((rune.level, rune.full), (4, runes.LEVELS[4].lasts * 125 // 100))

    def test_somebody_elses_artisan(self):
        other, lasts = self.quib(self.ben), runes.LEVELS[0].lasts
        rune = self.rune('harvest', 0, left=lasts // 2)
        with self.assertRaisesMessage(TownError, 'does not work for others'):
            self.do(self.ann, 'rune_repair', rune=rune.pk, resident=other.pk, most='5')
        self.do(self.ben, 'rune_price', resident=other.pk, price='7')
        look = self.do(self.ann, 'rune_look', rune=rune.pk)['result']
        self.assertEqual([(one['resident'], one['price'], one['good'], one['better'], one['is_maker']) for one in look['artisans']],
                         [(self.artisan.pk, '0', 100, 3, True), (other.pk, '7', 75, 0, False)])
        self.assertEqual(look['goods'], {'berry': '50', 'timber': '20', 'crystal': '5'})
        with self.assertRaisesMessage(TownError, 'asks for 7'):
            self.do(self.ann, 'rune_repair', rune=rune.pk, resident=other.pk, most='6')
        ann, ben, berries = self.has(self.ann), self.has(self.ben), self.has(self.ann, 'berry')
        rune = self.repaired(rune, other, Repair.GOOD, most='7')
        self.assertEqual((ann - self.has(self.ann), self.has(self.ben) - ben, berries - self.has(self.ann, 'berry')), (7 * SATS, 7 * SATS, 50 * SATS))
        self.assertEqual((rune.full, rune.left), (lasts * 90 // 100,) * 2)
        self.assertEqual(Artisan.objects.get(quib=other.quib).experience, 1)
        rune.left = 0
        rune.save()
        rune = self.repaired(rune, other, Repair.POOR, most='7')
        self.assertEqual((rune.full, rune.left), (lasts * 60 // 100, lasts * 30 // 100))
        self.assertEqual(self.mine(self.ann)['last_repairs'][0]['result'], 'poor')
        self.do(self.ben, 'rune_price', resident=other.pk, price='')
        self.assertEqual(len(self.do(self.ann, 'rune_look', rune=rune.pk)['result']['artisans']), 1)

    def test_what_cannot_be_repaired(self):
        lasts = runes.LEVELS[0].lasts
        with self.assertRaisesMessage(TownError, 'too good'):
            self.do(self.ann, 'rune_repair', rune=self.rune('guard', left=lasts * 80 // 100).pk, resident=self.artisan.pk)
        with self.assertRaisesMessage(TownError, 'so often'):
            self.do(self.ann, 'rune_repair', rune=self.rune('guard', left=0, full=lasts * 29 // 100).pk, resident=self.artisan.pk)
        # The last hour of one that nobody can repair any more.
        last = self.rune('guard', left=HOUR, full=lasts * 29 // 100, on=self.artisan)
        with take_turn(self.land, self.ann) as turn:
            runes.wear(turn, self.artisan, 'guard', 2 * HOUR)
        last.refresh_from_db()
        self.assertEqual(last.status, Rune.BROKEN)
        self.assertNotIn(last.pk, [one['id'] for one in self.mine(self.ann)['runes']])

    def test_while_it_is_repaired(self):
        rune = self.rune('guard', left=0)
        self.do(self.ann, 'rune_repair', rune=rune.pk, resident=self.artisan.pk)
        with self.assertRaisesMessage(TownError, 'not in your bag'):
            self.do(self.ann, 'give', what='rune', rune=rune.pk, player=self.ben.pk)
        with self.assertRaisesMessage(TownError, 'busy: repairing a rune'):
            self.fund()

    # ---------- When its quib goes ----------

    def in_trouble(self):
        """A loan on the artisan that is too old."""
        self.do(self.ben, 'save', amount='1000')
        self.do(self.ann, 'borrow', resident=self.artisan.pk, amount='40')

    def test_a_quib_that_is_sold(self):
        self.in_trouble()
        rune = self.rune('harvest', on=self.artisan)
        craft = self.fund()
        self.wait(31 * 24 * HOUR)
        # The artisan that still collected goods stops, and the investor has everything back.
        self.assertEqual(Craft.objects.get(pk=craft).status, Craft.OFF)
        self.assertEqual(self.has(self.ann, 'evr'), 100 * SATS)
        with self.assertRaisesMessage(TownError, 'pay it back first'):
            self.do(self.ann, 'board_offer', what='rune', rune=self.rune('guard').pk, price='5', money='evr')
        loan = self.see(self.ben)['lodge']['for_sale'][0] if 'for_sale' in self.see(self.ben)['lodge'] else None
        from Frontier.models import Loan
        self.do(self.ben, 'buy_quib', loan=loan['id'] if loan else Loan.objects.get().pk, most='1000')
        rune.refresh_from_db()
        self.assertEqual((rune.on, rune.settler), (None, self.ann))

    def test_a_quib_that_is_sold_at_work(self):
        self.in_trouble()
        self.wait(30 * 24 * HOUR - HOUR)
        craft = self.fund()
        self.bring_all(craft)
        self.wait(HOUR)
        from Frontier.models import Loan
        self.do(self.ben, 'buy_quib', loan=Loan.objects.get().pk, most='1000')
        self.wait(HOUR)
        made = Craft.objects.get(pk=craft)
        self.assertEqual((made.status, made.rune.settler), (Craft.DONE, self.ann))
        self.artisan.refresh_from_db()
        self.assertEqual((self.artisan.settler, self.artisan.job), (self.ben, ''))

    def test_a_rented_quib_keeps_its_runes(self):
        rune = self.rune('harvest', on=self.artisan)
        Resident.objects.filter(pk=self.artisan.pk).update(hold='rented')
        with self.assertRaisesMessage(TownError, 'rented'):
            self.do(self.ann, 'rune_off', rune=rune.pk)


class SampleTests(RuneCase):
    def test_the_sample_of_the_game_has_what_the_site_says(self):
        path = settings.BASE_DIR.parent / 'games/frontier/tests/samples/runes.json'
        others = [self.quib(self.ann) for _ in range(4)]
        self.do(self.ben, 'rune_fund', resident=self.quib(self.ben, form='murkquib').pk, size='good', evr='20')
        for _ in range(3):
            made = self.craft()
        Rune.objects.filter(pk=made.pk).update(left=made.left // 2)
        self.do(self.ann, 'rune_repair', rune=made.pk, resident=self.artisan.pk, most='0')
        self.wait(DAY)
        mine = self.mine(self.ann)['runes']
        self.do(self.ann, 'rune_on', rune=mine[0]['id'], resident=others[0].pk)
        self.do(self.ann, 'board_offer', what='rune', rune=mine[1]['id'], price='15', money='evr')
        self.fund(quib=others[1])
        self.bring_all(self.fund(quib=others[2]))
        shown = self.see(self.ann)['runes']
        if os.environ.get('WRITE_RUNES'):
            look = self.do(self.ann, 'rune_look', rune=made.pk)['result']
            path.write_text(json.dumps(shown, indent=1) + '\n')
            Path('/tmp/look.json').write_text(json.dumps(look, indent=1))
        sample = json.loads(path.read_text())
        self.assertEqual(shape(sample), shape(shown))


def shape(part):
    """The names that are in it, all the way down. Of a list, those of its first entry."""
    if isinstance(part, dict):
        return {name: shape(one) for name, one in part.items() if name not in ('wants', 'needs', 'offer')}
    return [shape(part[0])] if isinstance(part, list) and part and isinstance(part[0], dict) else None


class TradeTests(RuneCase):
    """A rune of Trade: lower fees at the stalls while the quib rests."""

    def setUp(self):
        super().setUp()
        with take_turn(self.land) as turn:
            self.rune = Rune.objects.create(
                land=self.land, settler=self.ann, kind=runes.TRADE, second='', level=2, left=400 * HOUR, full=400 * HOUR, maker=self.artisan.quib, made_at=turn.now)
            turn.note('test')

    def trade(self, settler=None, **how):
        return self.do(settler or self.ann, 'trade', **{'good': 'berry', 'side': 'buy', 'amount': '100', 'least': '0.01', **how})['result']

    def test_it_lowers_the_fee_and_wears_by_what_is_traded(self):
        self.assertEqual(self.trade()['fee'], '1')
        self.do(self.ann, 'rune_on', rune=self.rune.pk, resident=self.artisan.pk)
        market = self.see(self.ann)['market']
        self.assertEqual((market['fee_parts'], market['full_fee_parts']), (55, 100))
        coins = self.has('stall:berry')
        self.assertEqual(self.do(self.ann, 'quote', good='berry', side='buy', amount='100')['result']['fee'], '0.55')
        self.assertEqual(self.trade()['fee'], '0.55')
        self.rune.refresh_from_db()
        self.assertEqual(400 * HOUR - self.rune.left, -(-100 * SATS * HOUR * 1000 // coins))
        self.assertEqual(self.trade(self.ben)['fee'], '1')

    def test_only_while_the_quib_rests(self):
        self.do(self.ann, 'rune_on', rune=self.rune.pk, resident=self.artisan.pk)
        self.do(self.ann, 'gather', resident=self.artisan.pk, good='berry', hours=4)
        self.assertEqual(self.trade()['fee'], '1')

    def test_the_last_trade_uses_it_up(self):
        Rune.objects.update(left=5)
        self.do(self.ann, 'rune_on', rune=self.rune.pk, resident=self.artisan.pk)
        self.assertEqual(self.trade(side='sell')['fee'][:2], '0.')
        self.rune.refresh_from_db()
        self.assertEqual((self.rune.left, self.rune.on_id), (0, None))
        self.assertEqual(self.see(self.ann)['market']['fee_parts'], 100)


class OldRecordTests(RuneCase):
    def test_a_rune_from_before_trade_came_is_drawn_from_the_six(self):
        with patch.dict(runes.ADDS, clear=True):
            self.craft()
        made = Craft.objects.get()
        self.assertEqual(made.facts.splitlines()[-1], 'kinds harvest haste shelter guard voyage craft')
        self.assertEqual(runes.outcome(made.secret, made.word, made.odds, runes.FIRST_KINDS)[1], made.rune.kind)

    def test_nobody_chooses_the_list(self):
        craft = self.fund()
        for good, amount in NEEDS.items():
            self.do(self.ben, 'rune_deliver', craft=craft, good=good, amount=str(amount), kinds=1)
        self.assertTrue(Craft.objects.get().facts.endswith(' craft trade'))
