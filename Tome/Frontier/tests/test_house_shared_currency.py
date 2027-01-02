"""The confirmed site issuer is offered for trading, not required for trades."""
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from Chain.chain import ChainError
from Chain.models import ChainAction, MainAsset
from Chain.page import coin_choices
from Frontier.house import pools, prices
from Frontier.house.models import LendingMarket, PriceSource, TokenPool
from User.testing import confirm_password_recently
from Wallet.models import TrackedAsset, TrackedAssetHolding, UserWallet, WalletAddress


class SharedTradingCurrencyTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('staff', is_staff=True)
        self.reader = User.objects.create_user('reader')
        wallet = UserWallet.objects.create(user=self.staff, name='treasury', entropy='00' * 16)
        self.treasury = WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='testTreasury', wif='key', account=0, index=0,
        )
        self.action = ChainAction.objects.create(
            user=self.staff, kind='setup', txid='01' * 32, status=ChainAction.STATUS_CONFIRMED,
        )
        self.issuer = MainAsset.objects.create(root_name='LOCALCOIN', treasury=self.treasury, action=self.action)
        # No node or wallet holdings are needed simply to display the suggestion.
        for target, result in (
            ('Chain.page.refresh_actions', None),
            ('Chain.page.held_coins', []),
            ('Chain.page.suggested_coins', []),
        ):
            patcher = patch(target, return_value=result)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client.force_login(self.staff)

    def test_root_is_the_optional_default_with_no_tracked_holdings(self):
        self.assertFalse(TrackedAsset.objects.filter(symbol='LOCALCOIN').exists())
        with patch('Frontier.house.pools.open_pool') as opening:
            home = self.client.get(reverse('counting_house'))
            self.assertContains(home, 'Counting House trading currency:')
            self.assertContains(home, 'Open a pool with LOCALCOIN')
            self.assertContains(home, reverse('explorer_asset_detail', args=['LOCALCOIN']))
            form = self.client.get(reverse('open_pool'))
            self.assertContains(form, 'name="first" id="first" list="coins" data-picks maxlength="31" value="LOCALCOIN"')
            self.assertContains(form, '<option value="LOCALCOIN">Counting House trading currency</option>', count=1)
            self.assertContains(form, '<option value="EVR"></option>')
            self.assertContains(form, 'choose any two supported coins instead')
            opening.assert_not_called()
        self.assertFalse(TokenPool.objects.exists())

    def test_custom_pool_choices_survive_get_and_refused_post(self):
        url = reverse('open_pool')
        # A bookmarked or typed choice stays chosen even if it is not cached.
        form = self.client.get(url, {'first': 'OTHER', 'second': 'EVR'})
        self.assertContains(form, 'name="first" id="first" list="coins" data-picks maxlength="31" value="OTHER"')
        self.assertContains(form, 'name="second" id="second" list="coins" data-picks maxlength="31" value="EVR"')
        fee_quote = form.context['service_fee'].token
        confirm_password_recently(self.client)
        with patch('Frontier.house.pools.open_pool', side_effect=ChainError('Refused')) as opening:
            form = self.client.post(url, {'first': 'OTHER', 'second': 'EVR', 'fee': '0.50', 'root_service_fee': fee_quote})
        opening.assert_called_once_with(self.staff, 'OTHER', 'EVR', '0.50', fee_quote=fee_quote)
        self.assertContains(form, 'name="first" id="first" list="coins" data-picks maxlength="31" value="OTHER"')
        self.assertContains(form, 'name="second" id="second" list="coins" data-picks maxlength="31" value="EVR"')

    def test_lending_savings_and_price_menus_offer_uncached_root(self):
        self.assertEqual(coin_choices(self.staff), {'mine': [], 'others': ['LOCALCOIN', 'EVR']})
        lending_page = self.client.get(reverse('open_lending_market'))
        self.assertContains(lending_page, 'LOCALCOIN (Counting House trading currency)')
        savings_page = self.client.get(reverse('open_savings_desk'))
        self.assertContains(savings_page, '<option value="LOCALCOIN">Counting House trading currency</option>', count=1)
        PriceSource.objects.create(name='Local prices', reporter=self.staff,
                                   channel_asset='LOCALCOIN~PRICE', open_action=self.action)
        price_page = self.client.get(reverse('submit_price'), {'coin': 'LOCALCOIN'})
        self.assertContains(price_page, 'title="LOCALCOIN" selected')
        self.assertContains(price_page, 'Price of one coin, in EVR')
        self.assertEqual(price_page.context['coins']['others'], ['LOCALCOIN'])

        LendingMarket.objects.create(coin='LOCALCOIN', receipt_asset='LOCALCOIN/LEND_1',
                                     vault=self.treasury, opened_by=self.staff, open_action=self.action)
        self.assertNotContains(self.client.get(reverse('open_lending_market')), 'LOCALCOIN (Counting House trading currency)')

    def test_held_root_appears_only_once(self):
        asset = TrackedAsset.objects.create(symbol='LOCALCOIN', network_mode='testnet')
        TrackedAssetHolding.objects.create(asset=asset, user=self.staff, quantity=1)
        with patch('Chain.page.held_coins', return_value=[('LOCALCOIN', Decimal(1))]):
            self.assertEqual(coin_choices(self.staff), {'mine': [('LOCALCOIN', Decimal(1))], 'others': ['EVR']})
            for name in ('open_pool', 'open_savings_desk'):
                self.assertContains(self.client.get(reverse(name)), '<option value="LOCALCOIN">', count=1)
            page = self.client.get(reverse('open_lending_market'))
            self.assertContains(page, 'LOCALCOIN (Counting House trading currency), you have 1')

    def test_pending_or_other_network_issuer_is_not_the_suggested_currency(self):
        self.action.status = ChainAction.STATUS_SENT
        self.action.save(update_fields=['status'])
        page = self.client.get(reverse('counting_house'))
        self.assertNotContains(page, 'Counting House trading currency:')
        with patch('Chain.page.elsewhere.exists', return_value=True):
            page = self.client.get(reverse('open_pool'))
            self.assertContains(page, 'name="first" id="first" list="coins" data-picks maxlength="31" value="EVR"')
            self.assertNotContains(page, '<option value="LOCALCOIN">')
        self.assertEqual(coin_choices(self.staff), {'mine': [], 'others': ['EVR']})

        self.action.status = ChainAction.STATUS_CONFIRMED
        self.action.save(update_fields=['status'])
        with patch('Settings.middleware.site_network', return_value='mainnet'):
            page = self.client.get(reverse('counting_house'))
            self.assertNotContains(page, 'Counting House trading currency:')
            self.assertNotContains(page, 'Open a pool with LOCALCOIN')

    def test_other_pairs_remain_available_and_prices_remain_in_evr(self):
        self.client.force_login(self.reader)
        self.assertEqual(pools.order_pair('APPLE', 'LOCALCOIN'), ('APPLE', 'LOCALCOIN'))
        self.assertEqual(pools.order_pair('LOCALCOIN', 'EVR'), ('EVR', 'LOCALCOIN'))
        self.assertEqual(pools.order_pair('APPLE', 'EVR'), ('EVR', 'APPLE'))
        self.assertEqual(prices.trusted_price('EVR'), Decimal(1))
        a = TokenPool(coin_a='EVR', coin_b='APPLE', share_asset='LOCALCOIN/POOL_1', pk=1)
        b = TokenPool(coin_a='APPLE', coin_b='LOCALCOIN', share_asset='LOCALCOIN/POOL_2', pk=2)
        states = [
            pools.PoolState(pool=pool, reserve_a=Decimal(100), reserve_b=Decimal(100), shares_out=Decimal(10),
                            units_a=8, units_b=8, is_ready=True)
            for pool in (a, b)
        ]
        with patch('Frontier.house.pools.list_pools', return_value=states):
            page = self.client.get(reverse('counting_house'))
            self.assertContains(page, f'{reverse("swap")}?pool=1')
            self.assertContains(page, f'{reverse("swap")}?pool=2')
            self.assertContains(page, '<small>Counting House trading currency</small>', count=1)
