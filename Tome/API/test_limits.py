from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .limits import MAX_PAGE, NODE_TROUBLE
from .rpc import evrmore_rpc

BLOCK_HASH = 'ab' * 32
NOW = 1_800_000_000.0


class LimitTestCase(TestCase):
    def setUp(self):
        cache.clear()
        clock = patch('API.limits.time.time', return_value=NOW)
        clock.start()
        self.addCleanup(clock.stop)


class QueryCheckTests(LimitTestCase):
    def test_page_size_is_capped(self):
        url = reverse('assets_list')
        for count in ('1000', '0', '-5', 'abc', str(MAX_PAGE + 1)):
            with self.subTest(count=count), patch.object(evrmore_rpc, 'list_assets') as list_assets:
                response = self.client.get(url, {'count': count})
                self.assertEqual(response.status_code, 400)
                self.assertIn('count', response.json()['error'])
                list_assets.assert_not_called()

    def test_largest_page_reaches_the_node(self):
        with patch.object(evrmore_rpc, 'list_assets', return_value=['GOLD']) as list_assets:
            response = self.client.get(reverse('assets_list'), {'count': str(MAX_PAGE), 'start': '20'})
        self.assertEqual(response.status_code, 200)
        list_assets.assert_called_once_with('*', False, MAX_PAGE, 20)

    def test_start_may_not_be_negative(self):
        with patch.object(evrmore_rpc, 'list_assets') as list_assets:
            response = self.client.get(reverse('assets_list'), {'start': '-1'})
        self.assertEqual(response.status_code, 400)
        list_assets.assert_not_called()

    def test_long_asset_filter_is_refused(self):
        with patch.object(evrmore_rpc, 'list_assets') as list_assets:
            response = self.client.get(reverse('assets_list'), {'asset': 'A' * 101})
        self.assertEqual(response.status_code, 400)
        list_assets.assert_not_called()

    def test_block_needs_a_real_hash_and_verbosity(self):
        with patch.object(evrmore_rpc, 'get_block', return_value={}) as get_block:
            wrong_hash = self.client.get(reverse('block_info', kwargs={'block_hash': 'not-a-hash'}))
            too_verbose = self.client.get(reverse('block_info', kwargs={'block_hash': BLOCK_HASH}), {'verbosity': '9'})
            fine = self.client.get(reverse('block_info', kwargs={'block_hash': BLOCK_HASH}), {'verbosity': '2'})
        self.assertEqual(wrong_hash.status_code, 400)
        self.assertEqual(too_verbose.status_code, 400)
        self.assertEqual(fine.status_code, 200)
        get_block.assert_called_once_with(BLOCK_HASH, 2)

    def test_transaction_range_must_run_forward(self):
        url = reverse('address_transactions', kwargs={'address': 'EVRTestAddress123456789'})
        with patch.object(evrmore_rpc, 'get_address_txids', return_value=[]) as get_txids:
            backwards = self.client.get(url, {'start': '200', 'end': '100'})
            not_a_number = self.client.get(url, {'start': 'x'})
            forwards = self.client.get(url, {'start': '100', 'end': '200'})
        self.assertEqual(backwards.status_code, 400)
        self.assertEqual(not_a_number.status_code, 400)
        self.assertEqual(forwards.status_code, 200)
        get_txids.assert_called_once_with(['EVRTestAddress123456789'], 100, 200)


class NodeErrorTests(LimitTestCase):
    def test_node_error_text_stays_in_the_log(self):
        secret = 'http://rpcuser:hunter2@10.0.0.5:8819 refused'
        with patch.object(evrmore_rpc, 'get_blockchain_info', side_effect=Exception(secret)):
            with self.assertLogs('API.limits', level='ERROR') as logged:
                response = self.client.get(reverse('blockchain_info'))
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json()['error'], NODE_TROUBLE)
        self.assertNotIn('hunter2', response.content.decode())
        self.assertIn('hunter2', '\n'.join(logged.output))


@override_settings(API_PUBLIC_REQUESTS_PER_MINUTE=3, API_KEYED_REQUESTS_PER_MINUTE=2)
class RateLimitTests(LimitTestCase):
    def _info(self, address='203.0.113.7', **headers):
        with patch.object(evrmore_rpc, 'get_blockchain_info', return_value={'chain': 'test'}):
            return self.client.get(reverse('blockchain_info'), REMOTE_ADDR=address, **headers)

    def test_visitor_is_refused_past_the_limit(self):
        for _ in range(3):
            self.assertEqual(self._info().status_code, 200)
        refused = self._info()
        self.assertEqual(refused.status_code, 429)
        self.assertEqual(refused['Retry-After'], '60')
        self.assertEqual(self._info('198.51.100.9').status_code, 200)

    def test_count_starts_over_the_next_minute(self):
        for _ in range(4):
            self._info()
        with patch('API.limits.time.time', return_value=NOW + 60):
            self.assertEqual(self._info().status_code, 200)

    def test_open_views_share_one_count(self):
        self._info()
        self._info()
        with patch.object(evrmore_rpc, 'list_assets', return_value=[]):
            self.assertEqual(self.client.get(reverse('assets_list'), REMOTE_ADDR='203.0.113.7').status_code, 200)
            self.assertEqual(self.client.get(reverse('assets_list'), REMOTE_ADDR='203.0.113.7').status_code, 429)

    def test_cloudflare_header_counts_only_from_the_tunnel(self):
        for number in range(4):
            response = self._info(HTTP_CF_CONNECTING_IP=f'192.0.2.{number}')
        self.assertEqual(response.status_code, 429)
        for number in range(3):
            self.assertEqual(self._info('127.0.0.1', HTTP_CF_CONNECTING_IP=f'192.0.2.{number}').status_code, 200)

    @override_settings(API_PUBLIC_REQUESTS_PER_MINUTE=0)
    def test_zero_means_no_limit(self):
        for _ in range(10):
            self.assertEqual(self._info().status_code, 200)

    def test_keyed_views_have_their_own_count(self):
        url = reverse('rpc_execute')
        for _ in range(2):
            self.assertEqual(self.client.post(url, '{}', content_type='application/json').status_code, 401)
        self.assertEqual(self.client.post(url, '{}', content_type='application/json').status_code, 429)
        self.assertEqual(self._info('127.0.0.1').status_code, 200)

    def test_docs_state_the_limits(self):
        page = self.client.get(reverse('api_docs')).content.decode()
        self.assertIn('3 requests a minute', page)
        self.assertIn('2 a minute', page)
