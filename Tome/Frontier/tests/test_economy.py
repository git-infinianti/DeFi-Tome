"""The economy dashboard: a public page and JSON with the figures of a town, which only read (economy.py)."""
from decimal import Decimal

from django.core.cache import cache
from django.test import override_settings
from django.urls import reverse

from Frontier import economy, market, taxes
from Frontier.clock import DAY
from Frontier.models import Budget, Deed, Event, Line, Plot, TaxPaid
from Frontier.testing import SATS, TownCase
from Frontier.turn import plain

WEEK = 7 * DAY
ALL_PARTS = {'taxes': True, 'land': True, 'insurance': True}


class EconomyCase(TownCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def page(self, status=200):
        response = self.client.get(reverse('frontier_economy', args=[self.land.pk]))
        self.assertEqual(response.status_code, status)
        return response

    def data(self):
        response = self.client.get(reverse('frontier_economy_api', args=[self.land.pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Access-Control-Allow-Origin'], '*')
        found = response.json()
        self.assertTrue(found['ok'])
        return found

    def trade(self, settler, good, side, amount):
        return self.do(settler, 'trade', good=good, side=side, amount=str(amount), least='0.00000001')['result']

    def writes_nothing(self, look):
        """Looking leaves the town as it was: no deed, no event, no line, and no write behind the back of the game."""
        counts = [model.objects.filter(land=self.land).count() for model in (Deed, Event, Line)]
        look()
        self.assertEqual([model.objects.filter(land=self.land).count() for model in (Deed, Event, Line)], counts)
        self.assertEqual(self.touched.sql, '')


class OldTownTests(EconomyCase):
    """A town as they were before taxes, land and insurance."""

    def test_the_page_is_for_anybody_and_shows_only_what_the_town_has(self):
        ann = self.player(coin=1000, berry=1000)
        self.trade(ann, 'berry', 'sell', 100)
        page = self.page()
        for text in ('Economy of', 'Prices of the goods', 'The chest is its central bank', 'Savings and loans', 'Activity', 'Check these numbers',
                     reverse('frontier_record', args=[self.land.pk]), reverse('frontier_economy_api', args=[self.land.pk])):
            self.assertContains(page, text)
        for part in ('id="taxes"', 'id="land"', 'id="insurance"', 'The treasury is its government'):
            self.assertNotContains(page, part)
        self.assertContains(page, 'class="econ-line"', count=3)  # the last day of each good: the town is not two days old
        text = page.content.decode()
        body = text[text.index('container town'):].lower()
        for word in ('liquid', 'collateral', 'staking', 'apy', 'yield', 'oracle', '\u2014'):
            self.assertNotIn(word, body, word)

    def test_looking_writes_nothing(self):
        ann = self.player(coin=1000)
        self.trade(ann, 'timber', 'buy', 50)
        self.wait(2 * DAY)
        self.writes_nothing(lambda: (self.page(), self.data()))
        cache.clear()
        self.writes_nothing(lambda: economy.work_out(self.land))

    def test_the_figures_as_json(self):
        ann, bob = self.player(coin=1000, berry=1000), self.player(coin=500)
        self.trade(ann, 'berry', 'sell', 200)
        self.trade(bob, 'berry', 'buy', 10)
        found = self.data()
        self.assertEqual(set(found), {
            'ok', 'version', 'town', 'proof', 'day_length', 'prices', 'specialty', 'money', 'taxes', 'land', 'insurance', 'activity'})
        self.assertEqual((found['taxes'], found['land'], found['insurance'], found['specialty']), (None, None, None, None))
        self.assertEqual(found['town']['number'], self.land.pk)
        self.assertEqual(found['town']['wares']['coin']['asset'], self.land.wares['coin'].asset)
        proof = found['proof']
        last = Deed.objects.filter(land=self.land).order_by('-number').first()
        self.assertEqual((proof['deed'], proof['public_deed'], proof['digest'], proof['held_back']), (last.number, last.number, last.digest, 0))
        self.assertEqual(proof['rules_hash'], self.land.rules_hash)
        self.assertEqual(set(found['prices']), {'berry', 'timber', 'crystal'})
        berry = found['prices']['berry']
        self.assertEqual(berry['now'], plain(int(market.spot(self.land, 'berry') * SATS)))
        [today] = berry['days']
        self.assertEqual((today['number'], today['price'], today['trades']), (1, berry['now'], 2))
        money = found['money']
        self.assertEqual(money['chest'], plain(self.has('chest')))
        self.assertEqual(money['players'], plain(self.has(ann) + self.has(bob)))
        self.assertEqual((money['treasury'], money['insurance'], money['funds']), (None, None, {}))
        self.assertEqual(Decimal(money['supply']), sum(Decimal(one['coins']) for one in money['places']))
        self.assertEqual(money['days'][-1]['chest'], money['chest'])
        activity = found['activity']
        self.assertEqual((activity['players'], activity['active_day'], activity['trades_day']), (2, 2, 2))
        # Nobody by name, and no purse of a single player.
        text = str(found)
        for name in (ann.user.username, bob.user.username, ann.owner, bob.owner):
            self.assertNotIn(name, text)

    def test_history_goes_back_day_by_day(self):
        ann = self.player(coin=10_000, crystal=1000)
        self.trade(ann, 'crystal', 'sell', 100)
        first = market.spot(self.land, 'crystal')
        self.wait(35 * DAY)
        # Nobody traded for 35 days: the last day is the price that stood all the time, though the stall wrote no point.
        quiet = self.data()['prices']['crystal']
        self.assertEqual(quiet['last_day'], [plain(int(first * SATS))] * market.POINTS)
        self.assertEqual((quiet['change_day'], quiet['change_week'], quiet['change_month']), ('0.00', '0.00', '0.00'))
        self.trade(ann, 'crystal', 'buy', 100)
        found = self.data()
        days = found['prices']['crystal']['days']
        self.assertEqual(len(days), 36)
        self.assertEqual([one['number'] for one in days[:2]], [1, 2])
        # A day without trades keeps the price of the day before.
        self.assertEqual(days[10]['price'], plain(int(first * SATS)))
        self.assertEqual(days[-1]['price'], found['prices']['crystal']['now'])
        self.assertIsNotNone(found['prices']['crystal']['change_month'])
        self.assertEqual(len(found['prices']['crystal']['last_day']), market.POINTS)
        self.assertEqual(found['money']['days'][-1]['chest'], found['money']['chest'])
        page = self.page()
        self.assertContains(page, 'Price of one Crystal in coins, day by day')
        self.assertContains(page, 'Day 36')

    def test_something_new_is_shown_at_once(self):
        ann = self.player(coin=1000)
        before = self.data()['activity']['trades_day']
        self.trade(ann, 'berry', 'buy', 10)
        self.assertEqual(self.data()['activity']['trades_day'], before + 1)

    @override_settings(API_PUBLIC_REQUESTS_PER_MINUTE=2)
    def test_the_json_has_a_limit(self):
        url = reverse('frontier_economy_api', args=[self.land.pk])
        self.assertEqual([self.client.get(url).status_code for _ in range(3)], [200, 200, 429])

    def test_the_game_and_the_other_pages_link_to_it(self):
        url = reverse('frontier_economy', args=[self.land.pk])
        self.assertContains(self.client.get(reverse('frontier_frame', args=[self.land.pk])), url)
        self.assertContains(self.client.get(reverse('frontier_how', args=[self.land.pk])), url)
        self.assertContains(self.client.get(reverse('frontier', args=[self.land.pk])), url)

    def test_what_the_town_is_rich_in(self):
        self.land = self.open_land(rich_good='timber', poor_good='crystal')
        found = self.data()['specialty']
        self.assertEqual((found['rich'], found['rich_name'], found['rich_percent'], found['poor'], found['poor_percent']), ('timber', 'Timber', '25', 'crystal', '25'))
        self.assertContains(self.page(), 'Rich in Timber, short of Crystal.')

    def test_a_town_that_is_not_open_has_none(self):
        self.assertEqual(self.client.get(reverse('frontier_economy', args=[999_999])).status_code, 404)
        self.assertEqual(self.client.get(reverse('frontier_economy_api', args=[999_999])).status_code, 404)


class FullTownTests(EconomyCase):
    """A town with taxes and a budget, land and storm insurance."""

    CHOSEN = ALL_PARTS

    def test_all_parts_after_a_round(self):
        ann, bob, cay = (self.player(coin=5000, berry=5000) for _ in range(3))
        for settler in (ann, bob, cay):
            self.trade(settler, 'berry', 'buy', 400)
            self.trade(settler, 'berry', 'sell', 300)
        self.do(ann, 'budget_vote', sales_tax='1', income_tax='10', split={'roads': 50, 'reserve': 50})
        self.do(bob, 'budget_vote', sales_tax='1', income_tax='5', split={'roads': 50, 'reserve': 50})
        self.do(cay, 'budget_vote', sales_tax='0.5', income_tax='5', split={'relief': 50, 'reserve': 50})
        first_taxes = sum(TaxPaid.objects.filter(budget__land=self.land, budget__number=1).values_list('sats', flat=True))
        plot = Plot.objects.filter(land=self.land, good='timber').first()
        self.do(ann, 'land_buy', plot=plot.pk, value='150')
        self.do(bob, 'insure', value='200', days=7)
        self.wait(WEEK)
        self.trade(cay, 'berry', 'buy', 100)
        found = self.data()

        tax = found['taxes']
        self.assertEqual([one['number'] for one in tax['rounds']], [1, 2])
        done, now = tax['rounds']
        self.assertTrue(done['is_over'])
        self.assertFalse(now['is_over'])
        self.assertEqual((done['voters'], done['sales_tax'], done['income_tax']), (3, '0.5', '5'))
        self.assertGreaterEqual(Decimal(done['taxes']), Decimal(plain(first_taxes)))
        self.assertEqual(set(done['spent']), set(taxes.LINES))
        # Shared out as the votes decided at its end, which is the split that the next round starts with.
        second = Budget.objects.get(land=self.land, number=2)
        self.assertEqual(done['split'], {line: taxes._percent(second.split[line]) for line in taxes.LINES})
        self.assertNotEqual(second.split, taxes.FIRST_SPLIT)
        self.assertAlmostEqual(Decimal(done['split']['roads']) + Decimal(done['split']['relief']), 50, delta=Decimal('0.02'))
        self.assertEqual(sum(Decimal(value) for value in done['spent'].values()), Decimal(done['treasury_in']))
        self.assertEqual((tax['sales_tax'], tax['income_tax']), ('1', '5'))
        self.assertEqual((now['sales_tax'], now['voters']), ('1', 0))
        self.assertEqual(tax['round']['number'], 2)
        self.assertEqual(set(tax['works']), {'roads', 'seawall'})
        self.assertEqual(done['works'], {work: one['level'] for work, one in tax['works'].items()})

        land = found['land']
        self.assertEqual((land['owned'], land['owners'], land['plots'], land['median'], land['low'], land['high']), (1, 1, 36, '150', '150', '150'))
        self.assertEqual(land['regions']['timber']['owned'], 1)
        self.assertGreater(Decimal(land['tax_week']), 0)
        self.assertEqual(land['to'], 'treasury')

        cover = found['insurance']
        self.assertEqual((cover['policies'], cover['in_force'], cover['premiums'], cover['paid']), (1, 1, '2.5', '0'))
        self.assertEqual(cover['pool'], '2.5')
        self.assertEqual(found['money']['insurance'], '2.5')

        money = found['money']
        self.assertEqual(money['treasury'], plain(self.has(taxes.TREASURY)))
        self.assertEqual(set(money['funds']), set(taxes.LINES) - {'reserve'})
        self.assertEqual(Decimal(money['days'][-1]['treasury']), Decimal(money['treasury']) + sum(Decimal(one) for one in money['funds'].values()))
        self.assertEqual(money['days'][-1]['insurance'], '2.5')

        page = self.page()
        for text in ('id="taxes"', 'id="land"', 'id="insurance"', 'The treasury is its government', 'How round 1 was shared out',
                     'Taxes paid in each round of the budget', 'Storm loss rate', 'Plots owned', '1 of 36'):
            self.assertContains(page, text)

    def test_a_new_town_shows_its_parts_before_anything_happened(self):
        found = self.data()
        self.assertEqual(found['taxes']['rounds'][0]['taxes'], '0')
        self.assertEqual((found['land']['owned'], found['land']['median']), (0, None))
        self.assertEqual((found['insurance']['policies'], found['insurance']['paid_of_premiums']), (0, None))
        self.assertContains(self.page(), 'id="insurance"')

    def test_only_what_players_did_themselves_is_activity(self):
        ann, bob = self.player(coin=1000), self.player(coin=1000)
        self.do(ann, 'land_buy', plot=Plot.objects.filter(land=self.land).first().pk, value='150')
        self.wait(3 * DAY)
        # Land tax named ann every day since, but time charged it.
        self.assertTrue(Event.objects.filter(land=self.land, kind='land_tax', settler=ann, at__gt=self.time - DAY).exists())
        activity = self.data()['activity']
        self.assertEqual((activity['players'], activity['active_day'], activity['active_week']), (2, 0, 2))
        self.trade(bob, 'berry', 'buy', 10)
        cache.clear()
        self.assertEqual(self.data()['activity']['active_day'], 1)

    def test_looking_writes_nothing(self):
        ann = self.player(coin=1000)
        self.do(ann, 'insure', value='100', days=2)
        self.wait(WEEK + DAY)
        self.writes_nothing(lambda: (self.page(), self.data()))
