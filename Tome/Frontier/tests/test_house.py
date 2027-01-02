"""The Counting House: the pools, lending, savings and prices of the old practice area, now in Quib Frontier."""
from uuid import uuid4

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from DeFi.moved import new_path
from Frontier.house.models import LendingMarket, TokenPool
from Frontier.models import BERRY, COIN, CRYSTAL, TIMBER
from Chain.models import ChainAction
from Quibloom.test_coin import APPLES

from .network import NetworkCase
from .test_open import MIXED

HOUSE = '/arcade/frontier/counting-house/'


class OldLinks(SimpleTestCase):
    def test_every_page_of_the_practice_area_has_a_new_place(self):
        moved = {
            'testnet/': '',
            'testnet': '',
            'testnet/setup/': 'setup/',
            'testnet/transactions/': 'history/',
            'testnet/pools/open/': 'pools/open/',
            'testnet/swap/': 'swap/',
            'testnet/liquidity/': 'liquidity/',
            'testnet/claim-fees/': 'claim-fees/',
            'oracle/price-feeds/': 'prices/',
            'oracle/submit-price/': 'prices/report/',
            'oracle/manage/': 'prices/sources/',
            'oracle/price-history/PRACTICE/SPARK/': 'prices/history/PRACTICE/SPARK/',
            'lending/': 'lending/',
            'lending/open/': 'lending/open/',
            'lending/liquidate/7/': 'lending/liquidate/7/',
            'lending/manage/': 'lending/manage/',
            'rates/': 'savings/',
            'rates/open/': 'savings/open/',
            'rates/fund/': 'savings/fund/',
            'rates/fixed-bond/purchase/': 'savings/fixed/',
            'rates/variable-savings/open/': 'savings/changing/',
            'rates/bond/redeem/3/': 'savings/redeem/3/',
            'rates/savings/withdraw/4/': 'savings/withdraw/4/',
        }
        for old, new in moved.items():
            self.assertEqual(new_path(old), HOUSE + new, old)
        self.assertIsNone(new_path('testnet/nothing-here/'))

    def test_each_new_place_is_a_page(self):
        from django.urls import resolve
        for old in ('testnet/swap/', 'oracle/price-history/EVR/', 'lending/liquidate/7/', 'rates/bond/redeem/3/', 'rates/fund/'):
            self.assertEqual(resolve(new_path(old)).route.split('/')[0], 'arcade', old)


class OldAddresses(TestCase):
    def test_a_saved_link_leads_to_the_same_page_with_what_it_asked(self):
        response = self.client.get('/defi/testnet/swap/?pool=3')
        self.assertEqual(response.status_code, 308)
        self.assertEqual(response['Location'], HOUSE + 'swap/?pool=3')
        self.assertEqual(self.client.get('/defi/rates/').headers['Location'], HOUSE + 'savings/')

    def test_a_form_sent_to_an_old_address_arrives_whole(self):
        response = self.client.post('/defi/lending/deposit/', {'coin': 'EVR'})
        self.assertEqual(response.status_code, 308)
        self.assertEqual(response['Location'], HOUSE + 'lending/deposit/')

    def test_the_swaps_of_people_stay_where_they_were(self):
        self.assertEqual(reverse('my_swap_offers'), '/defi/p2p/my-offers/')
        self.assertEqual(self.client.get('/defi/testnet/gone/').status_code, 404)

    def test_the_pages_have_their_new_addresses(self):
        for name, path in (('counting_house', ''), ('swap', 'swap/'), ('lending_home', 'lending/'), ('rates_marketplace', 'savings/'),
                           ('price_feeds', 'prices/'), ('transactions', 'history/'), ('house_setup', 'setup/')):
            self.assertEqual(reverse(name), HOUSE + path)

    def test_the_counting_house_is_part_of_quib_frontier(self):
        page = self.client.get(reverse('counting_house'))
        self.assertEqual(page.status_code, 200)
        self.assertContains(page, '<h1>Counting House</h1>', html=True)
        self.assertContains(page, 'Quib Frontier')
        self.assertContains(page, reverse('exchange'))
        self.assertNotContains(page, 'ractice area')


class TownAndHouse(NetworkCase):
    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)

    def confirmed(self, kind):
        return ChainAction.objects.create(
            user=self.staff, kind=kind, summary=kind, txid=uuid4().hex * 2, status=ChainAction.STATUS_CONFIRMED,
        )

    def test_the_lobby_leads_to_the_counting_house(self):
        self.client.force_login(self.anna)
        self.assertContains(self.client.get(reverse('dec_poker_lobby')), reverse('counting_house'))

    def test_wharf_links_directly_to_other_town_currencies(self):
        other = self.open_town(title='Second Town', wares={
            COIN: {'name': 'OTHER'}, BERRY: {'name': 'OTHERB'},
            TIMBER: {'name': 'OTHERT'}, CRYSTAL: {'name': 'OTHERC'},
        })
        self.client.force_login(self.anna)
        page = self.client.get(reverse('frontier_wharf', args=[self.land.pk]))
        self.assertContains(page, 'Swap town currencies')
        self.assertContains(page, f'name="give" value="{self.land.wares[COIN].asset}"')
        self.assertContains(page, f'<option value="{other.wares[COIN].asset}">Second Town ({other.wares[COIN].asset})</option>', html=True)
        self.assertContains(page, f'action="{reverse("swap")}"')
        self.assertContains(page, 'Trade town goods')
        self.assertContains(page, f'name="give" value="{self.land.wares[BERRY].asset}"')
        for route in page.context['good_routes']:
            self.assertTrue(all(target.unit == route['from'].unit and target.land_id == other.pk for target in route['targets']))
        self.assertEqual(len(page.context['good_routes']), 3)

    def test_town_management_links_its_own_company_or_explicit_founding(self):
        from Exchange.models import Company
        self.client.force_login(self.staff)
        coin = self.land.wares[COIN].asset
        page = self.client.get(reverse('frontier_manage_land', args=[self.land.pk]))
        self.assertContains(page, f'{reverse("exchange_found")}?coin={coin}')
        company = Company.objects.create(coin=coin, title='Town Works', founder=self.staff, manager=self.staff,
                                         vault=self.land.pot, town=self.land)
        page = self.client.get(reverse('frontier_manage_land', args=[self.land.pk]))
        self.assertContains(page, reverse('exchange_company', args=[company.pk]))
        self.assertNotContains(page, 'Found the town company')

    def test_the_wharf_shows_what_the_counting_house_has_for_the_coin_of_the_town(self):
        self.give_wallet(self.anna, self.land, COIN, 1)
        self.client.force_login(self.anna)
        page = self.client.get(reverse('frontier_wharf', args=[self.land.pk]))
        self.assertNotContains(page, 'At the Counting House')
        TokenPool.objects.create(
            coin_a='EVR', coin_b=APPLES, share_asset='PRACTICE/POOL_1', vault=self.land.pot, opened_by=self.staff,
            open_action=self.confirmed('pool'),
        )
        LendingMarket.objects.create(
            coin=APPLES, receipt_asset='PRACTICE/LEND_1', vault=self.land.pot, opened_by=self.staff, open_action=self.confirmed('market'),
        )
        page = self.client.get(reverse('frontier_wharf', args=[self.land.pk])).content.decode()
        section = page[page.index('id="counting-house"'):].partition('</section>')[0]
        self.assertIn('At the Counting House', section)
        self.assertIn(APPLES, section)
        self.assertIn(reverse('swap'), section)
        self.assertIn(reverse('lending_home'), section)
        self.assertNotIn(reverse('rates_marketplace'), section)
