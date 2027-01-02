from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import requests
from django.contrib.auth.models import AnonymousUser
from django.core.management import call_command
from django.core.management.base import CommandError
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from Settings import evr_price as prices
from Settings.context_processors import theme_context
from Settings.networks import set_site_network
from Settings.tests_zmq import jobs_module

NOW = datetime(2027, 1, 2, 3, 23, tzinfo=timezone.utc)


def cmc_payload(price='0.0000072', *, timestamp=NOW, symbol='EVR'):
    return {'status': {'error_code': '0'}, 'data': [
        {'id': 31424, 'slug': 'evrmore', 'symbol': symbol,
         'quote': [{'id': 2781, 'symbol': 'USD', 'price': Decimal(price),
                    'last_updated': timestamp.isoformat()}]}
    ]}


def gecko_payload(price='0.0000074', *, timestamp=NOW):
    return {'evrmore': {'usd': Decimal(price), 'last_updated_at': int(timestamp.timestamp())}}


class PriceReferenceTests(SimpleTestCase):
    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / prices.FILENAME
        self.enterContext(patch.object(prices, 'snapshot_path', return_value=self.path))
        self.enterContext(patch.object(prices, '_now', return_value=NOW))
        self.enterContext(patch.object(prices, 'config', return_value=''))

    def seed(self, cmc=None, gecko=None, *, now=NOW):
        with patch.object(prices, '_get', side_effect=[cmc or cmc_payload(), gecko or gecko_payload()]) as calls:
            self.assertEqual(prices.refresh(now=now), [])
        return calls

    def test_real_provider_formats_and_shared_reference(self):
        calls = self.seed()
        self.assertEqual(calls.call_args_list[0].args[:2], (
            'https://pro-api.coinmarketcap.com/public-api/v3/cryptocurrency/quotes/latest',
            {'id': '31424', 'convert': 'USD'}))
        self.assertEqual(calls.call_args_list[1].args[1]['ids'], 'evrmore')
        self.assertEqual(calls.call_args_list[1].args[1]['vs_currencies'], 'usd')
        with patch.object(prices, '_get') as fetch:
            contexts = []
            for network in ('mainnet', 'testnet'):
                request = RequestFactory().get('/')
                request.user, request.site_network = AnonymousUser(), network
                context = theme_context(request)
                contexts.append(context['evr_market_reference'])
                html = render_to_string('site/evr_price.html', context)
                self.assertIn('$0.0000073', html)
                self.assertIn('CoinMarketCap', html)
                self.assertIn('CoinGecko', html)
                self.assertIn('$0.0000072', html)
                self.assertIn('$0.0000074', html)
                self.assertEqual('testnet coins have no market value' in html, network == 'testnet')
            self.assertEqual(contexts[0], contexts[1])
            fetch.assert_not_called()
        self.assertEqual(contexts[0]['source_count'], 2)

    def test_keyed_mode_and_alternative_quote_envelope(self):
        row = cmc_payload()['data'][0]
        row['quote'] = {'USD': row['quote'][0]}
        payload = {'status': {'error_code': 0}, 'data': {'31424': row}}
        with patch.object(prices, 'config', side_effect=['cmc-secret', 'cg-secret']), \
                patch.object(prices, '_get', side_effect=[payload, gecko_payload()]) as calls:
            self.assertEqual(prices.refresh(), [])
        self.assertEqual(calls.call_args_list[0].args[0],
                         'https://pro-api.coinmarketcap.com/v3/cryptocurrency/quotes/latest')
        self.assertEqual(calls.call_args_list[0].args[2], {'X-CMC_PRO_API_KEY': 'cmc-secret'})
        self.assertEqual(calls.call_args_list[1].args[2], {'x-cg-demo-api-key': 'cg-secret'})
        self.assertNotIn('secret', self.path.read_text())

    def test_failed_source_preserves_original_timestamp_then_expires(self):
        self.seed()
        later = NOW + timedelta(minutes=20)
        with patch.object(prices, '_get', side_effect=[requests.Timeout(), gecko_payload(timestamp=later)]):
            self.assertEqual(prices.refresh(now=later), [prices.COINMARKETCAP])
        row = prices.reference(now=later)['sources'][0]
        self.assertTrue(row['cached'])
        self.assertEqual(row['updated'], NOW)
        future = NOW + timedelta(minutes=31)
        view = prices.reference(now=future)
        self.assertTrue(view['sources'][0]['stale'])
        self.assertEqual(view['price'], '0.0000074')
        self.assertEqual(view['source_count'], 1)
        with patch.object(prices, '_get', side_effect=requests.Timeout()):
            self.assertEqual(prices.refresh(now=future), list(prices.SOURCES))
        view = prices.reference(now=NOW + timedelta(hours=2))
        self.assertIsNone(view['price'])
        self.assertEqual(view['source_count'], 0)
        self.assertEqual(view['sources'][0]['price'], '0.0000072')

    def test_disagreement_shows_range_not_average(self):
        self.seed(cmc=cmc_payload('0.000006'), gecko=gecko_payload('0.000009'))
        view = prices.reference()
        self.assertIsNone(view['price'])
        self.assertEqual(view['range'], '$0.000006–$0.000009')
        self.assertEqual(view['source_count'], 2)

    def test_invalid_missing_or_future_quotes_not_used(self):
        invalid = [cmc_payload('NaN'), cmc_payload('0'), cmc_payload('-1'), cmc_payload(symbol='OTHER'),
                   cmc_payload(timestamp=NOW + timedelta(hours=1)), {'status': {'error_code': 1001}}, None]
        for payload in invalid:
            with self.subTest(payload=payload), patch.object(prices, '_get', side_effect=[payload, {}]):
                self.path.unlink(missing_ok=True)
                self.assertEqual(prices.refresh(), list(prices.SOURCES))
                self.assertIsNone(prices.reference()['price'])

    def test_older_quote_does_not_replace_newer_quote(self):
        self.seed()
        with patch.object(prices, '_get', side_effect=[cmc_payload(timestamp=NOW - timedelta(minutes=1)), gecko_payload()]):
            self.assertEqual(prices.refresh(), [prices.COINMARKETCAP])
        self.assertEqual(prices.reference()['sources'][0]['updated'], NOW)

    def test_missing_or_corrupt_snapshot_is_unavailable(self):
        self.assertIsNone(prices.reference()['price'])
        self.path.write_text('{broken', encoding='utf-8')
        self.assertIsNone(prices.reference()['price'])
        self.path.write_text('null', encoding='utf-8')
        self.assertIsNone(prices.reference()['price'])

    def test_command_and_no_node_scheduler(self):
        with patch.object(prices, '_get', side_effect=[cmc_payload(), gecko_payload()]):
            output = StringIO()
            call_command('refresh_evr_price', stdout=output)
            self.assertIn('Both sources responded', output.getvalue())
        with patch.object(prices, '_get', side_effect=requests.Timeout()):
            with self.assertRaises(CommandError):
                call_command('refresh_evr_price', stderr=StringIO())
        jobs = jobs_module()
        with patch.object(jobs, 'manage', return_value=(False, 'offline')) as manage, \
                patch.object(jobs, 'save_status'), patch.object(jobs, 'log'):
            jobs.reconcile_round({}, {}, set(), None, {}, periodic=True)
        self.assertEqual([c.args for c in manage.call_args_list if c.args[0] == 'refresh_evr_price'],
                         [('refresh_evr_price',)])

    def test_http_requests_have_timeout_and_do_not_follow_redirects(self):
        with patch.object(prices.requests, 'get') as get:
            get.return_value.status_code = 429
            with self.assertRaises(ValueError):
                prices.coinmarketcap(NOW)
        self.assertEqual(get.call_args.kwargs['timeout'], prices.TIMEOUT)
        self.assertFalse(get.call_args.kwargs['allow_redirects'])


class PricePageTests(TestCase):
    def test_login_page_displays_the_same_real_price_in_both_networks(self):
        with TemporaryDirectory() as folder, patch.object(prices, 'snapshot_path', return_value=Path(folder) / prices.FILENAME), \
                patch.object(prices, '_now', return_value=NOW), patch.object(prices, 'config', return_value=''), \
                patch.object(prices, '_get', side_effect=[cmc_payload(), gecko_payload()]) as fetch:
            prices.refresh()
            for network in ('testnet', 'mainnet'):
                set_site_network(network)
                response = self.client.get(reverse('login'))
                self.assertContains(response, '$0.0000073')
                self.assertContains(response, 'CoinMarketCap')
                self.assertContains(response, 'CoinGecko')
                self.assertContains(response, f'data-network="{network}"')
                if network == 'testnet':
                    self.assertContains(response, 'testnet coins have no market value')
                else:
                    self.assertNotContains(response, 'testnet coins have no market value')
            self.assertEqual(fetch.call_count, 2)
