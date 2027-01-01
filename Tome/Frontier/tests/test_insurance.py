"""Storm insurance for trips: a mutual pool that only premiums fill (insurance.py)."""
from fractions import Fraction

from Frontier import deeds, insurance, taxes, work
from Frontier.clock import DAY, HOUR, MINUTE
from Frontier.models import COIN, Cover, Event, Policy, Sky, Weather
from Frontier.testing import SATS, TownCase
from Frontier.tests.test_work import WorkCase
from Frontier.turn import TownError, plain, read_sats, take_turn

WAIT = 48 * HOUR


@deeds.deed('test_pool')
def _pool(turn, data):
    """Coins into the pool, as if many premiums had paid for them. Only tests do this: the chest never backs the pool."""
    turn.move('chest', data['to'], COIN, data['sats'])
    turn.note('test_pool')


class InsuranceCase(TownCase):
    CHOSEN = {'taxes': True, 'insurance': True}

    def fill(self, coins, to=insurance.POOL):
        data = {'to': to, 'sats': int(coins * SATS)}
        with take_turn(self.land, deed=('test_pool', data)) as turn:
            _pool(turn, data)

    def insure(self, settler, value, days=7, **more):
        return self.do(settler, 'insure', value=str(value), days=days, **more)['result']

    def insurance(self, settler=None):
        return self.see(settler)['insurance']

    def rate(self):
        with take_turn(self.land) as turn:
            return insurance.rate(turn)

    def cover(self, quib):
        return Cover.objects.filter(resident=quib).order_by('-id').first()

    def worth(self, good, sats, hours):
        """What a trip needs: its worth at the steady price, times its hours out of 8."""
        with take_turn(self.land) as turn:
            value = int(sats * insurance.steady_price(self.land, good, turn.now))
        return value, value * hours // 8


class StormCase(InsuranceCase, WorkCase):
    """Storms only where a test begins one. Weather is made up, so no record is compared."""

    def insured(self, settler, value=10_000, days=7):
        self.insure(settler, value, days)
        self.wait(WAIT)

    def out(self, settler, quib, good='timber', hours=8):
        sats = read_sats(self.do(settler, 'gather', resident=quib.pk, good=good, hours=hours)['result']['sats'])
        return sats


class BuyingTests(InsuranceCase):
    def test_a_policy_costs_the_least_rate_before_any_storm(self):
        ann = self.player(coin=1000)
        self.assertEqual(self.rate()[0], 12_500)  # 1% and the load of 25%
        got = self.insure(ann, 200, days=3)
        self.assertEqual((got['premium'], got['starts_in'], got['ends_in']), ('2.5', WAIT, WAIT + 3 * DAY))
        self.assertEqual((self.has(ann), self.has(insurance.POOL)), (1000 * SATS - 250_000_000, 250_000_000))
        shown = self.insurance(ann)
        self.assertEqual((shown['rate'], shown['millionths'], shown['pool'], shown['loss_ratio'], shown['why_not']), ('1.25', 12_500, '2.5', '0', ''))
        [policy] = shown['mine']['policies']
        self.assertEqual((policy['value'], policy['left'], policy['is_on'], policy['starts_in']), ('200', '200', False, WAIT))
        self.assertEqual(shown['mine']['left'], '0')
        event = Event.objects.get(kind='insure')
        self.assertEqual((event.data['premium'], event.data['rate']), ('2.5', 12_500))
        self.wait(WAIT)
        self.assertEqual(self.insurance(ann)['mine']['left'], '200')

    def test_what_buying_refuses(self):
        ann = self.player(coin=10)
        for data, problem in (
            ({'value': '0', 'days': 7}, 'more than zero'), ({'value': '10', 'days': 8}, 'from 1 to 7 days'), ({'value': '10', 'days': 0}, 'from 1 to 7'),
            ({'value': '10000', 'days': 7}, 'only 10'), ({'value': '10', 'days': 7, 'rate': 12_000}, 'rate just changed'),
        ):
            with self.subTest(problem), self.assertRaisesMessage(TownError, problem):
                self.do(ann, 'insure', **data)
        for _ in range(insurance.MOST_OPEN):
            self.insure(ann, 1)
        with self.assertRaisesMessage(TownError, 'at most 5 policies'):
            self.insure(ann, 1)

    def test_a_town_without_insurance_is_as_before(self):
        self.land = self.open_land(insurance=False)
        ann = self.player(coin=100, land=self.land)
        self.assertIsNone(self.insurance(ann))
        with self.assertRaisesMessage(TownError, 'no storm insurance'):
            self.insure(ann, 10)
        quib = self.quib(ann)
        self.assertNotIn('covered', self.do(ann, 'gather', resident=quib.pk, good='timber', hours=8)['result'])
        self.assertFalse(Cover.objects.filter(land=self.land).exists())
        self.assertFalse(Policy.objects.filter(land=self.land).exists())


class WaitingTests(StormCase):
    def test_nobody_buys_in_a_warning_and_cover_waits(self):
        ann = self.player(coin=1000)
        quib = self.quib(ann)
        self.storm(20 * MINUTE)
        self.wait(MINUTE)
        self.assertIn('storm', self.insurance(ann)['why_not'])
        with self.assertRaisesMessage(TownError, 'while a storm or its warning is on'):
            self.insure(ann, 100)
        self.wait(25 * MINUTE)
        with self.assertRaisesMessage(TownError, 'while a storm'):
            self.insure(ann, 100)
        self.wait(HOUR)
        self.insure(ann, 100)
        # A trip that leaves before cover starts has none.
        self.out(ann, quib)
        self.assertEqual(self.cover(quib).covered, 0)
        self.wait(WAIT)
        self.do(ann, 'collect', resident=quib.pk)
        sats = self.out(ann, quib)
        value, needs = self.worth('timber', sats, 8)
        self.assertEqual((self.cover(quib).value, self.cover(quib).needs, self.cover(quib).covered), (value, needs, needs))


class CoverTests(StormCase):
    def test_every_trip_uses_cover_by_its_worth_and_hours(self):
        ann = self.player(coin=1000)
        a, b = self.quib(ann), self.quib(ann)
        self.insured(ann, 10_000)
        long, short = self.out(ann, a, hours=8), self.out(ann, b, hours=1)
        _value, long_needs = self.worth('timber', long, 8)
        _value, short_needs = self.worth('timber', short, 1)
        self.assertEqual((self.cover(a).covered, self.cover(b).covered), (long_needs, short_needs))
        self.assertEqual(Policy.objects.get().used, long_needs + short_needs)
        shown = self.insurance(ann)['mine']
        self.assertEqual((shown['trips'][a.pk]['part'], shown['trips'][b.pk]['part']), (100, 100))
        self.assertEqual(read_sats(shown['left']), 10_000 * SATS - long_needs - short_needs)

    def test_a_trip_with_too_little_cover_is_covered_in_part(self):
        ann = self.player(coin=1000)
        quib = self.quib(ann)
        self.insured(ann, '0.001')
        got = self.do(ann, 'gather', resident=quib.pk, good='timber', hours=8)['result']
        cover = self.cover(quib)
        self.assertEqual(cover.covered, 100_000)
        self.assertEqual(got['covered'], 100_000 * 100 // cover.needs)
        self.assertEqual(Policy.objects.get().used, 100_000)

    def test_the_policy_that_ends_first_gives_first(self):
        ann = self.player(coin=1000)
        quib = self.quib(ann)
        self.insure(ann, '0.002', days=7)
        self.insure(ann, 100, days=2)
        self.wait(WAIT)
        self.out(ann, quib)
        long, short = Policy.objects.order_by('id')
        self.assertEqual(short.used, self.cover(quib).covered - long.used)
        self.assertEqual(long.used, 0)


class ClaimTests(StormCase):
    def test_a_storm_pays_the_covered_part(self):
        ann, bob = self.player(coin=1000), self.player(coin=1000)
        a, b = self.quib(ann), self.quib(bob)
        self.fill(1000)
        self.insure(ann, 10_000)
        self.insure(bob, '0.001')
        self.wait(WAIT)
        self.out(ann, a)
        self.out(bob, b)
        coins = {one: self.has(one) for one in (ann, bob)}
        pool = self.has(insurance.POOL)
        self.storm(HOUR)
        self.wait(HOUR)
        paid = 0
        for settler, quib in ((ann, a), (bob, b)):
            cover = self.cover(quib)
            lost = cover.value * read_sats(work.Resident.objects.get(pk=quib.pk).job_data['lost']) // cover.sats
            self.assertEqual(cover.lost, lost)
            self.assertEqual(cover.claimed, lost * 75 * cover.covered // (100 * cover.needs))
            self.assertEqual((cover.paid, self.has(settler) - coins[settler]), (cover.claimed, cover.claimed))
            paid += cover.paid
        self.assertEqual(self.cover(a).claimed, self.cover(a).lost * 3 // 4)
        self.assertLess(self.cover(b).claimed, self.cover(b).lost // 10)
        self.assertEqual(self.has(insurance.POOL), pool - paid)
        [event] = Event.objects.filter(kind='insurance_paid')
        self.assertEqual((event.data['part'], event.data['paid'][str(ann.pk)]), ('100', plain(self.cover(a).paid)))
        self.assertEqual(Policy.objects.get(settler=ann).paid, self.cover(a).paid)
        claims = self.insurance(ann)['mine']['claims']
        self.assertEqual((len(claims), claims[0]['paid'], claims[0]['good']), (1, plain(self.cover(a).paid), 'timber'))
        # Without a claim that a storm could pay, nobody would come out ahead: a claim is less than what the storm took.
        self.assertLess(self.cover(a).paid, self.cover(a).lost)

    def test_when_the_pool_is_short_everybody_gets_the_same_part(self):
        ann, bob = self.player(coin=1000), self.player(coin=1000)
        a, b = self.quib(ann), self.quib(bob, power=30_000)
        self.insure(ann, 50)
        self.insure(bob, 50)
        self.wait(WAIT)
        self.out(ann, a)
        self.out(bob, b)
        self.assertEqual((self.cover(a).covered, self.cover(b).covered), (self.cover(a).needs, self.cover(b).needs))
        pool = self.has(insurance.POOL)
        self.storm(HOUR)
        self.wait(HOUR)
        claims = {quib: self.cover(quib).claimed for quib in (a, b)}
        self.assertGreater(sum(claims.values()), pool)
        part = Fraction(pool, sum(claims.values()))
        for quib in (a, b):
            self.assertEqual(self.cover(quib).paid, int(claims[quib] * part))
        self.assertLessEqual(self.has(insurance.POOL), 1)
        [event] = Event.objects.filter(kind='insurance_paid')
        self.assertEqual(event.data['part'], str(part.numerator * 100 // part.denominator))
        self.assertLess(int(event.data['part']), 100)

    def test_relief_only_pays_what_insurance_did_not(self):
        ann, bob = self.player(coin=1000), self.player(coin=1000)
        a, b = self.quib(ann), self.quib(bob)
        self.fill(1000)
        self.fill(1000, taxes.fund('relief'))
        self.insure(ann, 10_000)
        self.wait(WAIT)
        self.out(ann, a)
        self.out(bob, b)
        self.storm(HOUR)
        self.wait(HOUR)
        [relief] = Event.objects.filter(kind='storm_relief')
        given = {int(key): read_sats(value) for key, value in relief.data['paid'].items()}
        # Bob had no cover and gets half of what he lost. Ann gets half of what her policy left to her, at the price of the stall.
        self.assertEqual(relief.data['part'], '100')
        with take_turn(self.land) as turn:
            value = {settler: taxes._value(self.land, {'timber': read_sats(work.Resident.objects.get(pk=quib.pk).job_data['lost'])})
                     for settler, quib in ((ann, a), (bob, b))}
        self.assertEqual(given[bob.pk], value[bob] // 2)
        self.assertEqual(given[ann.pk], (value[ann] - self.cover(a).paid) // 2)
        self.assertLess(given[ann.pk] + self.cover(a).paid, value[ann])


class RateTests(StormCase):
    def test_the_rate_follows_what_storms_took(self):
        ann = self.player(coin=10_000)
        quib = self.quib(ann)
        self.out(ann, quib)
        self.storm(HOUR)
        self.wait(8 * HOUR)
        cover = self.cover(quib)
        # Not yet back when the storm hit: only trips that came back count, and this one just did.
        millionths, ratio, loaded = self.rate()
        self.assertEqual(ratio, Fraction(cover.lost, cover.needs))
        expected = ratio * Fraction(75, 100) * Fraction(125, 100)
        self.assertEqual(millionths, -(-expected.numerator * 1_000_000 // expected.denominator))
        self.assertTrue(loaded)
        self.assertGreater(millionths, 12_500)
        shown = self.insurance(ann)
        self.assertEqual(shown['loss_ratio'], plain(int(ratio * 10_000) * 1_000_000))
        self.do(ann, 'collect', resident=quib.pk)
        # A calm trip that comes back lowers it.
        self.out(ann, quib)
        self.wait(8 * HOUR)
        self.assertLess(self.rate()[1], ratio)
        # After 28 days it is forgotten, and a day later its rows are gone.
        self.wait(30 * DAY)
        self.assertEqual(self.rate()[:2], (12_500, 0))
        self.assertFalse(Cover.objects.filter(land=self.land).exists())

    def test_a_large_reserve_drops_the_load(self):
        ann = self.player(coin=10_000)
        quib = self.quib(ann)
        self.insured(ann, 10)
        self.out(ann, quib)
        self.storm(HOUR)
        self.wait(8 * HOUR)
        claimed = self.cover(quib).claimed
        # The claim was larger than the pool, which is empty now.
        self.assertEqual((self.has(insurance.POOL), self.cover(quib).paid), (0, 12_500_000))
        self.assertTrue(self.rate()[2])
        self.fill(Fraction(claimed * 3, SATS) + 1)
        millionths, ratio, loaded = self.rate()
        self.assertFalse(loaded)
        base = max(Fraction(1, 100), ratio * Fraction(75, 100))
        self.assertEqual(millionths, -(-base.numerator * 1_000_000 // base.denominator))


class RentedTests(StormCase):
    CHOSEN = {**StormCase.CHOSEN, 'food_percent': 0}

    def test_the_renter_insures_a_rented_quib(self):
        ann, ben = self.player(coin=1000), self.player(coin=1000)
        quib = self.quib(ann)
        self.insure(ann, 1000)
        offer = self.do(ann, 'rent_offer', resident=quib.pk, price='1', share=40, days=3)['result']['offer']
        self.do(ben, 'rent_take', offer=offer, days=3)
        self.wait(MINUTE)  # in the same second would count as rented after buying
        self.insure(ben, 1000)
        self.wait(WAIT)
        sats = self.out(ben, quib)
        cover = self.cover(quib)
        self.assertEqual((cover.settler, cover.covered), (ben, cover.needs))
        self.assertEqual((Policy.objects.get(settler=ann).used, Policy.objects.get(settler=ben).used), (0, cover.needs))
        # Only the 60% that Ben keeps is his to insure.
        value, _needs = self.worth('timber', sats, 8)
        self.assertEqual(cover.value, value * 60 // 100)

    def test_a_quib_that_changed_hands_after_the_policy_is_not_covered(self):
        ann, ben = self.player(coin=1000), self.player(coin=1000)
        quib = self.quib(ann)
        self.insure(ann, 1000)
        self.insure(ben, 1000)
        self.wait(WAIT)
        # Rented to Ben after both bought: neither policy covers it. Ben would need a new one, and its wait.
        offer = self.do(ann, 'rent_offer', resident=quib.pk, price='1', share=0, days=3)['result']['offer']
        self.do(ben, 'rent_take', offer=offer, days=1)
        self.out(ben, quib)
        self.assertEqual(self.cover(quib).covered, 0)
        self.wait(8 * HOUR)
        self.do(ben, 'collect', resident=quib.pk)
        [lease] = self.see(ben)['rentals']['rented']
        self.do(ben, 'rent_return', lease=lease['id'])
        # Back with Ann, whose policy was bought before it went: still not covered.
        self.out(ann, quib)
        self.assertEqual(self.cover(quib).covered, 0)
        # A quib that arrives after a policy is bought is not on it either.
        other = self.quib(ann)
        self.out(ann, other)
        self.assertEqual(self.cover(other).covered, 0)
        self.assertEqual(Policy.objects.get(settler=ann).quibs, [quib.pk])


class RealStormTests(InsuranceCase):
    """With the weather of the blocks, so that the record is done again and compared."""

    def test_a_real_storm_and_its_claim_replay(self):
        ann, bob = self.player(coin=10_000), self.player(coin=10_000)
        quib = self.quib(ann)
        self.insure(bob, 100_000, days=7)  # fills the pool with 1250
        self.insure(ann, 1000, days=7)
        self.wait(WAIT)
        # The next storm that is known, and a trip that is out when it comes.
        for _ in range(8):
            sky = Sky.objects.get(land=self.land)
            if sky.next_storm is not None and sky.next_storm - self.time > HOUR:
                break
            self.wait(12 * HOUR)
        self.wait(sky.next_storm - self.time - HOUR)
        self.do(ann, 'gather', resident=quib.pk, good='timber', hours=8)
        self.wait(2 * HOUR)
        cover = self.cover(quib)
        self.assertGreater(cover.lost, 0)
        self.assertEqual((cover.claimed, cover.paid), (cover.lost * 3 // 4, cover.lost * 3 // 4))
        self.assertTrue(Event.objects.filter(kind='insurance_paid').exists())
        self.assertTrue(Weather.objects.filter(land=self.land).exclude(secret='').exists())
