"""Tests for the shared site layout, public pages and display filters."""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from User.templatetags.site_tags import amount, unix_time
from Wallet.models import TrackedAsset, TrackedAssetHolding, UserWallet, WalletPreferences


class PublicPageTests(TestCase):
    def test_visitors_see_the_welcome_page_instead_of_a_login_form(self):
        response = self.client.get(reverse('home'))

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'site/landing.html')
        self.assertContains(response, reverse('register'))
        self.assertContains(response, reverse('learn'))

    def test_signed_in_people_see_their_dashboard(self):
        self.client.force_login(User.objects.create_user('reader', password='pass'))

        response = self.client.get(reverse('home'))

        self.assertTemplateNotUsed(response, 'site/landing.html')
        self.assertTemplateUsed(response, 'home/index.html')

    def test_guide_is_public(self):
        response = self.client.get(reverse('learn'))

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Testnet')


class SampleDataNoticeTests(TestCase):
    def test_made_up_block_is_labelled_and_shows_its_details(self):
        with patch('Explorer.views._rpc_call', side_effect=Exception('offline')):
            response = self.client.get(reverse('block_detail', args=[321]))

        self.assertContains(response, 'Sample data.')
        self.assertContains(response, '<h1>Block #321</h1>', html=True)

    def test_made_up_transaction_is_labelled(self):
        with patch('Explorer.views._rpc_call', side_effect=Exception('offline')):
            response = self.client.get(reverse('transaction_detail', args=['a' * 64]))

        self.assertContains(response, 'Sample data.')


class DisplayFilterTests(SimpleTestCase):
    def test_amount_trims_zeros_and_groups_thousands(self):
        self.assertEqual(amount(Decimal('30000.00000000')), '30,000')
        self.assertEqual(amount(Decimal('0.01500000')), '0.015')
        self.assertEqual(amount(Decimal('0E-8')), '0')

    def test_unix_time_handles_missing_values(self):
        self.assertEqual(unix_time(0).year, 1970)
        self.assertFalse(unix_time(None))


class PickingTests(TestCase):
    """Pages offer what the person owns instead of asking them to type its name."""

    def setUp(self):
        self.user = User.objects.create_user('picker', password='pass')
        self.wallet = UserWallet.objects.create(user=self.user, name='Main', entropy='00' * 16)
        for symbol in ('GALLERY', 'GALLERY!', 'GALLERY/PRINTS!', 'ALONGERNAME!'):
            asset = TrackedAsset.objects.create(symbol=symbol, network_mode='testnet')
            TrackedAssetHolding.objects.create(asset=asset, user=self.user, quantity=1)
        self.client.force_login(self.user)

    def test_offering_a_swap_without_an_item_points_to_the_create_page(self):
        with patch('Listings.views._get_user_asset_balances', return_value=({'GALLERY!': Decimal('1')}, None)):
            response = self.client.get(reverse('create_listing'))
        self.assertContains(response, f'{reverse("asset_creation_wizard")}?kind=unique')

    def test_default_coin_to_send_is_chosen_from_the_wallet(self):
        response = self.client.get(reverse('wallet_preferences'))
        self.assertContains(response, '<option value="EVR" selected>')
        self.assertContains(response, '<option value="GALLERY">')

    @patch('Media.views.list_controlled_addresses', return_value=['address'])
    def test_address_profile_offers_main_assets_with_a_short_enough_name(self, _mock_addresses):
        response = self.client.get(reverse('address_metadata_tag_create'))
        self.assertEqual(response.context['main_assets'], ['GALLERY'])


class BackgroundRefreshTests(TestCase):
    """The wallet looks up balances by itself and only reloads when they changed."""

    def setUp(self):
        self.user = User.objects.create_user('holder', password='pass')
        self.wallet = UserWallet.objects.create(user=self.user, name='Main', entropy='00' * 16)
        self.client.force_login(self.user)
        patcher = patch('Wallet.views._get_user_primary_address', return_value='address')
        patcher.start()
        self.addCleanup(patcher.stop)

    def refresh(self, assets):
        with (
            patch('Wallet.views.RPC.getaddressbalance', return_value={'balance': 500000000}),
            patch('Wallet.views.RPC.listassetbalancesbyaddress', **assets),
        ):
            return self.client.post(reverse('sync_balance'), headers={'accept': 'application/json'})

    def test_a_page_can_tell_whether_it_is_out_of_date(self):
        before = self.client.get(reverse('portfolio')).context['balance_stamp']
        stamp = self.refresh({'return_value': {'GALLERY': 3}}).json()['stamp']
        self.assertNotEqual(stamp, before)
        for page in ('portfolio', 'send_funds'):
            self.assertContains(self.client.get(reverse(page)), f'data-stamp="{stamp}"')

    def test_a_silent_node_is_reported_without_its_address(self):
        response = self.refresh({'side_effect': Exception("host='192.168.0.9'")})
        self.assertEqual(response.status_code, 503)
        self.assertNotContains(response, '192.168', status_code=503)

    def test_it_can_be_turned_off(self):
        self.assertContains(self.client.get(reverse('portfolio')), 'data-refresh-balances')
        WalletPreferences.objects.update(auto_sync_balance=False)
        self.assertNotContains(self.client.get(reverse('portfolio')), 'data-refresh-balances')
