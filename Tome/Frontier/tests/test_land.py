"""Land: plots that players own, with a self-assessed land tax (land.py)."""
from decimal import Decimal

from Frontier.clock import DAY, HOUR
from Frontier.models import Event, Plot, TaxPaid
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, read_sats

# With the usual options: a plot costs 100 at first, and land tax is 2% a week, charged a day at a time.
PRICE = 100 * SATS


def tax_of(value):
    """Land tax of one day on so many coins, in satoshis."""
    return value * SATS * 200 // 70_000


class LandCase(TownCase):
    CHOSEN = {'taxes': True, 'land': True}

    def seen(self, settler=None):
        return self.see(settler)['land']

    def plot(self, good='timber', number=1, land=None):
        return Plot.objects.get(land=land or self.land, good=good, number=number)

    def buy(self, settler, plot, value, **more):
        return self.do(settler, 'land_buy', plot=plot.pk, value=str(value), **more)['result']

    def paid(self, settler):
        return sum(TaxPaid.objects.filter(settler=settler).values_list('sats', flat=True))

    def haul(self, settler, quib, good='timber'):
        return read_sats(self.see(settler)['work']['idle'][quib.pk]['trips'][good][8]['haul'])


class BuyingTests(LandCase):
    def test_the_town_sells_its_plots_for_the_first_price(self):
        ann = self.player(coin=1000)
        seen = self.seen(ann)
        self.assertEqual([len(seen['regions'][good]['plots']) for good in ('berry', 'timber', 'crystal')], [12, 12, 12])
        self.assertEqual(seen['regions']['timber']['name'], 'wood')
        first = seen['regions']['timber']['plots'][0]
        self.assertEqual((first['owner'], first['price'], first['value'], first['locked'], first['sale']), (None, '100', None, 0, None))
        got = self.buy(ann, self.plot(), 150)
        self.assertEqual(got, {'plot': self.plot().pk, 'price': '100', 'tax': '0.42857142'})
        self.assertEqual(self.has(ann), 1000 * SATS - PRICE - tax_of(150))
        # What the town gets goes to the treasury. Only the land tax counts for the vote.
        self.assertEqual(self.has('treasury'), PRICE + tax_of(150))
        self.assertEqual(self.paid(ann), tax_of(150))
        mine = self.seen(ann)['regions']['timber']['plots'][0]
        self.assertEqual((mine['mine'], mine['owner'], mine['value'], mine['price'], mine['arrears'], mine['next_tax']),
                         (True, ann.pk, '150', '150', '0', DAY))
        self.assertEqual(self.seen(ann)['mine'], {'plots': [self.plot().pk], 'tax': '0.42857142', 'arrears': '0', 'goods': ['timber']})
        self.assertTrue(Event.objects.filter(kind='land_buy', settler=ann, data__seller=None, data__price='100').exists())

    def test_anybody_buys_at_the_value_that_the_owner_said(self):
        ann, bob = self.player(coin=1000), self.player(coin=1000)
        self.buy(ann, self.plot(), 300)
        self.wait(DAY + HOUR)
        ann_before, treasury = self.has(ann), self.has('treasury')
        self.buy(bob, self.plot(), 400, most='300')
        # Ann gets 300 less 5% of transfer tax, which counts as tax that she paid.
        self.assertEqual(self.has(ann) - ann_before, 285 * SATS)
        self.assertEqual(self.has('treasury') - treasury, 15 * SATS + tax_of(400))
        self.assertEqual(self.paid(ann), 2 * tax_of(300) + 15 * SATS)
        self.assertEqual(self.has(bob), 1000 * SATS - 300 * SATS - tax_of(400))
        self.assertEqual((self.plot().owner, self.plot().value), (bob, 400 * SATS))
        self.assertTrue(Event.objects.filter(kind='land_buy', settler=bob, data__seller=ann.pk, data__transfer_tax='15').exists())

    def test_a_plot_that_changed_hands_waits_a_day(self):
        ann, bob = self.player(coin=1000), self.player(coin=1000)
        self.buy(ann, self.plot(), 120)
        self.assertEqual(self.seen(bob)['regions']['timber']['plots'][0]['locked'], DAY)
        with self.assertRaisesMessage(TownError, 'bought again in 1 day'):
            self.buy(bob, self.plot(), 200)
        self.wait(DAY - 60)
        with self.assertRaisesMessage(TownError, 'bought again in 1 minute'):
            self.buy(bob, self.plot(), 200)
        self.wait(60)
        self.buy(bob, self.plot(), 200)
        self.assertEqual(self.plot().owner, bob)

    def test_nobody_owns_more_than_most_plots(self):
        ann = self.player(coin=1000)
        self.buy(ann, self.plot('berry'), 100)
        self.buy(ann, self.plot('berry', 2), 100)
        with self.assertRaisesMessage(TownError, 'more than 2 plots'):
            self.buy(ann, self.plot('crystal'), 100)

    def test_what_is_refused(self):
        ann, bob = self.player(coin=101), self.player(coin=5000)
        for value, problem in (('9', 'at least 10'), ('10001', 'at most 10000'), ('abc', 'must be a number'), ('0', 'more than zero')):
            with self.subTest(value):
                with self.assertRaisesMessage(TownError, problem):
                    self.buy(ann, self.plot(), value)
        with self.assertRaisesMessage(TownError, 'There is no such plot'):
            self.do(ann, 'land_buy', plot=999_999, value='100')
        with self.assertRaisesMessage(TownError, 'Choose a plot'):
            self.do(ann, 'land_buy', plot='1', value='100')
        with self.assertRaisesMessage(TownError, 'The price is 100 now'):
            self.buy(ann, self.plot(), 100, most='99')
        # 100 and the land tax of the first day.
        with self.assertRaisesMessage(TownError, 'costs 100, and 2 of land tax'):
            self.buy(ann, self.plot(), 700)
        self.buy(ann, self.plot(), 140)
        with self.assertRaisesMessage(TownError, 'yours already'):
            self.buy(ann, self.plot(), 140)
        with self.assertRaisesMessage(TownError, 'not yours'):
            self.do(bob, 'land_value', plot=self.plot().pk, value='500')
        with self.assertRaisesMessage(TownError, 'not yours'):
            self.do(bob, 'land_give_up', plot=self.plot().pk)
        with self.assertRaisesMessage(TownError, 'once a day. Again in 1 day'):
            self.do(ann, 'land_value', plot=self.plot().pk, value='500')


class TaxTests(LandCase):
    def test_land_tax_is_charged_each_day_and_counts_for_the_vote(self):
        ann = self.player(coin=1000)
        self.buy(ann, self.plot(), 700)
        self.assertEqual(tax_of(700), 2 * SATS)
        self.wait(3 * DAY)
        self.assertEqual(self.has(ann), 1000 * SATS - PRICE - 4 * tax_of(700))
        self.assertEqual(self.paid(ann), 4 * tax_of(700))
        self.assertEqual(Event.objects.filter(kind='land_tax', settler=ann).count(), 3)
        self.assertEqual(self.seen(ann)['regions']['timber']['plots'][0]['next_tax'], DAY)

    def test_a_day_is_charged_on_its_highest_value(self):
        ann = self.player(coin=10_000)
        self.buy(ann, self.plot(), 100)
        self.wait(DAY + HOUR)
        spent = self.has(ann)
        self.do(ann, 'land_value', plot=self.plot().pk, value='5000')
        self.wait(DAY)
        self.assertEqual(spent - self.has(ann), tax_of(5000))
        self.do(ann, 'land_value', plot=self.plot().pk, value='100')
        self.assertEqual(self.plot().value, 100 * SATS)
        self.wait(DAY)
        # It was worth 5000 for the first hour of that day, so the whole day is charged on 5000.
        self.assertEqual(spent - self.has(ann), 2 * tax_of(5000))
        self.wait(DAY)
        self.assertEqual(spent - self.has(ann), 2 * tax_of(5000) + tax_of(100))

    def test_arrears_are_paid_first_from_what_the_owner_earns(self):
        ann = self.player(coin=Decimal(102), berry=10_000)
        self.buy(ann, self.plot(), 700)
        self.assertEqual(self.has(ann), 0)
        self.wait(DAY)
        plot = self.plot()
        self.assertEqual((plot.arrears, plot.owing_since), (tax_of(700), plot.paid_until - DAY))
        self.assertEqual(self.seen(ann)['regions']['timber']['plots'][0]['lost_in'], 3 * DAY)
        self.do(ann, 'trade', good='berry', side='sell', amount='10000', least='0.00000001')
        plot.refresh_from_db()
        self.assertEqual((plot.arrears, plot.owing_since), (0, None))
        self.assertTrue(Event.objects.filter(kind='land_arrears', settler=ann, data__owes='0').exists())
        # The first day when she bought it, the second out of what she earned, and the sales tax of the trade.
        self.assertGreater(self.paid(ann), 2 * tax_of(700))
        self.assertEqual(self.has('treasury') - self.paid(ann), PRICE)

    def test_the_town_takes_back_a_plot_whose_tax_is_not_paid_and_sells_it(self):
        ann, bob = self.player(coin=Decimal(102)), self.player(coin=1000)
        self.buy(ann, self.plot(), 700)
        self.wait(3 * DAY)
        self.assertEqual(self.plot().owner, ann)
        self.wait(DAY)
        plot = self.plot()
        owed = 4 * tax_of(700)
        self.assertEqual((plot.owner, plot.former, plot.debt, plot.sale_from, plot.sale_floor), (None, ann, owed, 700 * SATS, PRICE))
        self.assertTrue(Event.objects.filter(kind='land_taken', settler=ann).exists())
        seen = self.seen(bob)['regions']['timber']['plots'][0]
        self.assertEqual((seen['price'], seen['sale']), ('700', {'left': 7 * DAY, 'floor': '100', 'from': '700'}))
        # The price falls evenly to the first price in 7 days.
        self.wait(3.5 * DAY)
        self.assertEqual(self.seen(bob)['regions']['timber']['plots'][0]['price'], '400')
        treasury = self.has('treasury')
        self.buy(bob, self.plot(), 400)
        # What Ann owed goes to the treasury first. She gets the rest, less the transfer tax.
        transfer = -(-(400 * SATS - owed) * 5 // 100)
        self.assertEqual(self.has(ann), 400 * SATS - owed - transfer)
        self.assertEqual(self.has('treasury') - treasury, owed + transfer + tax_of(400))
        plot.refresh_from_db()
        self.assertEqual((plot.owner, plot.former, plot.debt, plot.sale_began), (bob, None, 0, None))

    def test_a_value_that_was_never_paid_for_keeps_nobody_out(self):
        ann = self.player(coin=Decimal(100) + Decimal(2 * tax_of(100)) / SATS)
        self.buy(ann, self.plot(), 100)
        self.wait(DAY + HOUR)
        self.assertEqual(self.has(ann), 0)
        self.do(ann, 'land_value', plot=self.plot().pk, value='5000')
        self.wait(4 * DAY)
        plot = self.plot()
        self.assertEqual((plot.former, plot.debt, plot.sale_from), (ann, 4 * tax_of(5000), PRICE))
        self.assertEqual(self.seen()['regions']['timber']['plots'][0]['price'], '100')

    def test_a_sale_that_nobody_wants_stays_at_the_first_price(self):
        ann = self.player(coin=Decimal(102))
        self.buy(ann, self.plot(), 700)
        self.wait(4 * DAY)
        self.wait(10 * DAY)
        self.assertEqual(self.seen()['regions']['timber']['plots'][0]['price'], '100')
        self.assertEqual(self.has(ann), 0)

    def test_giving_a_plot_back(self):
        ann, bob = self.player(coin=Decimal(102)), self.player(coin=1000)
        self.buy(ann, self.plot(), 700)
        self.wait(DAY)
        with self.assertRaisesMessage(TownError, 'You owe 2 of land tax'):
            self.do(ann, 'land_give_up', plot=self.plot().pk)
        self.give(ann, coin=3)
        self.do(ann, 'land_give_up', plot=self.plot().pk)
        self.assertEqual((self.plot().owner, self.plot().arrears, self.has(ann)), (None, 0, SATS))
        self.wait(DAY)
        treasury = self.has('treasury')
        self.buy(bob, self.plot(), 100)
        self.assertEqual(self.has('treasury') - treasury, PRICE + tax_of(100))

    def test_without_taxes_it_all_goes_to_the_chest(self):
        self.land = self.open_land(taxes=False, land=True)
        ann, bob = self.player(coin=1000, land=self.land), self.player(coin=1000, land=self.land)
        chest = self.has('chest')
        self.buy(ann, self.plot(land=self.land), 300)
        self.wait(DAY + HOUR)
        self.buy(bob, self.plot(land=self.land), 300)
        self.assertEqual(self.has('chest') - chest, PRICE + 2 * tax_of(300) + 15 * SATS + tax_of(300))
        self.assertEqual((self.has('treasury'), TaxPaid.objects.count()), (0, 0))
        self.assertEqual(self.seen(ann)['to'], 'chest')


class HaulTests(LandCase):
    def test_the_quibs_of_an_owner_bring_more_of_its_good(self):
        ann = self.player(coin=1000, helper=True)
        quib = self.quib(ann)
        helper = ann.residents.get(quib=None)
        before = {good: self.haul(ann, quib, good) for good in ('berry', 'timber')}
        helper_before = self.haul(ann, helper)
        self.buy(ann, self.plot(), 100)
        self.assertAlmostEqual(self.haul(ann, quib) / before['timber'], 1.1, 3)
        self.assertEqual(self.haul(ann, quib, 'berry'), before['berry'])
        # Not the town helper.
        self.assertEqual(self.haul(ann, helper), helper_before)
        # A second plot in the same region adds nothing.
        self.buy(ann, self.plot(number=2), 100)
        self.assertAlmostEqual(self.haul(ann, quib) / before['timber'], 1.1, 3)
        sent = self.do(ann, 'gather', resident=quib.pk, good='timber', hours=8)['result']
        self.assertAlmostEqual(read_sats(sent['sats']) / before['timber'], 1.1, 3)

    def test_not_for_a_rented_quib(self):
        ann, bob = self.player(coin=1000), self.player(coin=1000)
        quib = self.quib(ann)
        offer = self.do(ann, 'rent_offer', resident=quib.pk, price='1', share=0, days=2)['result']['offer']
        self.do(bob, 'rent_take', offer=offer, days=2)
        before = self.haul(bob, quib)
        self.buy(bob, self.plot(), 100)
        self.assertEqual(self.haul(bob, quib), before)
        # Nor for its owner while it works for somebody else.
        self.buy(ann, self.plot(number=2), 100)
        self.assertEqual(self.haul(bob, quib), before)

    def test_a_town_without_land_is_as_before(self):
        other = self.open_land(land=False)
        ann, bob = self.player(), self.player(land=other)
        a, b = self.quib(ann), self.quib(bob)
        self.assertEqual(self.see(ann)['work']['idle'][a.pk]['trips'], play_look(other, bob)['work']['idle'][b.pk]['trips'])
        self.assertIsNone(play_look(other, bob)['land'])
        self.assertFalse(Plot.objects.filter(land=other).exists())
        with self.assertRaisesMessage(TownError, 'no land'):
            self.do(bob, 'land_buy', plot=self.plot().pk, value='100')


class SampleTests(LandCase):
    def test_the_sample_of_the_game_has_what_the_site_says(self):
        import json
        from django.conf import settings
        sample = json.loads((settings.BASE_DIR.parent / 'games/frontier/tests/samples/land.json').read_text())
        ann, bob = self.player(coin=Decimal(102)), self.player(coin=1000)
        self.buy(ann, self.plot(), 700)
        self.buy(bob, self.plot(number=2), 200)
        self.wait(4 * DAY)
        shown = self.seen(bob)
        self.assertEqual(set(sample), set(shown))
        self.assertEqual(set(sample['mine']), set(shown['mine']))
        rows = {(row['sale'] is not None, row['mine']): row for row in shown['regions']['timber']['plots']}
        for row in sample['regions']['timber']['plots']:
            self.assertEqual(set(row), set(rows[row['sale'] is not None, row['mine']]), row['number'])
            if row['sale']:
                self.assertEqual(set(row['sale']), set(rows[True, False]['sale']))


def play_look(town, settler):
    from Frontier import play
    return play.look(town, settler.user)

