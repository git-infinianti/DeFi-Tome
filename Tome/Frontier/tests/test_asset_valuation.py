from datetime import timedelta
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from Chain.models import ChainAction
from Frontier.house import pools, valuation
from Frontier.house.models import PriceReport, PriceSource, TokenPool
from Settings import evr_price
from Settings.networks import set_site_network
from Tome.rpc_client import using_network_mode
from Wallet.models import UserWallet, WalletAddress, TrackedAsset, TrackedAssetHolding

D = Decimal
MARKET = {'usd_rate': D('0.0000072')}


class AssetValueTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(evr_price, 'snapshot_path', return_value=self.folder / evr_price.FILENAME))
        self.enterContext(patch.object(valuation, 'snapshot_path', return_value=self.folder / evr_price.FILENAME))
        self.now = timezone.now()
        self.user = User.objects.create_user('owner', password='pw')
        self.wallet = UserWallet.objects.create(user=self.user, entropy='00' * 16, evr_liquidity_testnet=D('100'))
        self.vault = WalletAddress.objects.create(wallet=self.wallet, network_mode='testnet', address='nVault', wif='key', account=0, index=0)
        self.sequence = 0
        evr_price.write_snapshot(evr_price.snapshot_path(), {'quotes': {
            source: {'price': '0.0000072', 'updated_at': self.now.isoformat()} for source in evr_price.SOURCES
        }})

    def action(self, network='testnet', status=ChainAction.STATUS_CONFIRMED):
        self.sequence += 1
        return ChainAction.objects.create(user=self.user, kind='test', status=status, network_mode=network,
                                          txid=f'{self.sequence:064x}', summary='fixture')

    def source(self, network='testnet', *, active=True, status=ChainAction.STATUS_CONFIRMED):
        action = self.action(network, status)
        return PriceSource.objects.create(name='source', reporter=self.user, channel_asset=f'ROOT~PRC_{self.sequence}',
                                          open_action=action, network_mode=network, is_active=active)

    def report(self, price, source, *, coin='GOLD', status=ChainAction.STATUS_CONFIRMED, expiry=None):
        return PriceReport.objects.create(source=source, coin=coin, price_evr=D(price), action=self.action(source.network_mode, status),
                                          expires_at=expiry or self.now + timedelta(hours=1), metadata_cid='QmReport')

    def snapshot(self, network='testnet', *, checked_at=None, quotes=None):
        evr_price.write_snapshot(valuation.pool_path(network), {'network': network, 'quotes': quotes or {
            'GOLD': {'evr': '1000', 'asset': '500', 'checked_at': (checked_at or self.now).isoformat()},
            'SILVER': {'evr': '50', 'asset': '200', 'checked_at': (checked_at or self.now).isoformat()},
        }})

    def test_report_priority_and_exact_quantity_with_no_rpc(self):
        self.snapshot()
        source = self.source()
        self.report('3', source)
        self.report('100', source, status=ChainAction.STATUS_SENT)
        self.report('99', self.source(active=False))
        self.report('100', self.source(status=ChainAction.STATUS_SENT))
        self.report('50', self.source(), expiry=self.now - timedelta(seconds=1))
        self.report('500', self.source('mainnet'))
        with patch.object(pools, 'load_state') as rpc:
            values = valuation.estimates(['GOLD', 'SILVER', 'MISSING', 'ROOT!', 'ROOT#ONE'], 'testnet', MARKET)
        rpc.assert_not_called()
        self.assertEqual(set(values), {'GOLD', 'SILVER'})
        self.assertEqual(values['GOLD']['unit_evr'], '3')
        self.assertEqual(values['GOLD']['source'], 'Counting House report')
        self.assertEqual(values['GOLD']['sources'], 1)
        self.assertEqual(values['SILVER']['unit_evr'], '0.25')
        self.assertEqual(values['SILVER']['source'], 'Counting House EVR pool spot')
        self.assertEqual(values['SILVER']['pool_reserve'], '50')
        held = valuation.holding(values['GOLD'], D('12.5'), MARKET)
        self.assertEqual(held['total_evr'], '37.5')
        self.assertEqual(held['total_usd'], '0.00027')

    @override_settings(COUNTING_HOUSE_MIN_PRICE_SOURCES=2)
    def test_minimum_sources_then_median(self):
        self.snapshot()
        self.report('3', self.source())
        self.assertEqual(valuation.estimates(['GOLD'], 'testnet', MARKET)['GOLD']['unit_evr'], '2')
        self.report('5', self.source())
        self.assertEqual(valuation.estimates(['GOLD'], 'testnet', MARKET)['GOLD']['unit_evr'], '4')

    def test_cross_network_and_stale_prices_are_excluded(self):
        self.snapshot(checked_at=self.now - timedelta(minutes=31))
        self.snapshot('mainnet')
        self.assertEqual(valuation.estimates(['GOLD'], 'testnet', MARKET), {})
        self.assertEqual(valuation.estimates(['GOLD'], 'mainnet', MARKET)['GOLD']['unit_evr'], '2')
        evr_price.write_snapshot(valuation.pool_path('testnet'), {'network': 'mainnet', 'quotes': {'GOLD': {
            'evr': '5', 'asset': '1', 'checked_at': self.now.isoformat()}}})
        self.assertEqual(valuation.estimates(['GOLD'], 'testnet', MARKET), {})

    def test_market_unavailable_keeps_evr_values(self):
        self.snapshot()
        value = valuation.estimates(['GOLD'], 'testnet', {})['GOLD']
        self.assertEqual(value['unit_evr'], '2')
        self.assertIsNone(value['unit_usd'])
        self.assertIsNone(valuation.holding(value, D(1), {})['total_usd'])

    def test_pool_snapshot_reads_funded_direct_evr_pool_only(self):
        direct = TokenPool.objects.create(network_mode='testnet', coin_a='EVR', coin_b='GOLD', share_asset='ROOT/POOLG',
                                          vault=self.vault, opened_by=self.user, open_action=self.action())
        TokenPool.objects.create(network_mode='testnet', coin_a='GOLD', coin_b='SILVER', share_asset='ROOT/POOLS',
                                 vault=self.vault, opened_by=self.user, open_action=self.action())
        TokenPool.objects.create(network_mode='testnet', coin_a='EVR', coin_b='EMPTY', share_asset='ROOT/POOLE',
                                 vault=self.vault, opened_by=self.user, open_action=self.action())
        TokenPool.objects.create(network_mode='testnet', coin_a='EVR', coin_b='PENDING', share_asset='ROOT/POOLP',
                                 vault=self.vault, opened_by=self.user, open_action=self.action(status=ChainAction.STATUS_SENT))
        def state(pool):
            if pool.pk == direct.pk:
                return pools.PoolState(pool, D(1000), D(200), D(100), True)
            return pools.PoolState(pool, is_ready=True)
        with using_network_mode('testnet'), patch.object(pools, 'load_state', side_effect=state) as read:
            self.assertEqual(valuation.refresh_pools(now=self.now), 0)
        self.assertEqual(read.call_count, 2)
        result = valuation.estimates(['GOLD', 'EMPTY', 'PENDING', 'SILVER'], 'testnet', MARKET)
        self.assertEqual(set(result), {'GOLD'})
        self.assertEqual(result['GOLD']['unit_evr'], '5')

    def test_wallet_page_displays_total_and_unpriced_items(self):
        self.snapshot()
        for symbol, amount, kind in [('GOLD', '12.5', 'main'), ('ROOT#ONE', '1', 'unique')]:
            asset = TrackedAsset.objects.create(symbol=symbol, network_mode='testnet', asset_type=kind)
            TrackedAssetHolding.objects.create(asset=asset, user=self.user, quantity=D(amount))
        set_site_network('testnet')
        self.client.force_login(self.user)
        with patch.object(pools, 'load_state') as rpc:
            response = self.client.get(reverse('portfolio'))
        rpc.assert_not_called()
        self.assertContains(response, '2 EVR / $0.0000144')
        self.assertContains(response, '25 EVR / $0.00018')
        self.assertContains(response, 'No current Counting House price')
        self.assertContains(response, 'testnet assets have no real value')
        self.assertContains(response, 'Simulated equivalent: $0.00072')
