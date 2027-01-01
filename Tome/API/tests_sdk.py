"""The Python client in sdk/python, against this site's real views over HTTP."""
import io
import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import LiveServerTestCase, SimpleTestCase, override_settings

from .models import APIKey
from .rpc import evrmore_rpc

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'sdk' / 'python'))
from defitome import MAX_PAGE, ApiError, Client, RateLimited, VersionMismatch  # noqa: E402


class LiveClientTests(LiveServerTestCase):
    def setUp(self):
        cache.clear()
        self.waits = []
        self.tome = Client(self.live_server_url, sleep=self.waits.append)

    def test_reads(self):
        with patch.object(evrmore_rpc, 'get_blockchain_info', return_value={'chain': 'test', 'blocks': 7}):
            self.assertEqual(self.tome.info()['blockchain']['blocks'], 7)
            self.assertEqual(self.tome.blockchain_info(), {'chain': 'test', 'blocks': 7})
        with patch.object(evrmore_rpc, 'get_address_utxos', return_value=[{'txid': 'a'}]) as utxos:
            self.assertEqual(self.tome.address_utxos('EAddress'), [{'txid': 'a'}])
        utxos.assert_called_once_with(['EAddress'])
        with patch.object(evrmore_rpc, 'get_asset_data', return_value={'name': 'GOLD/BAR'}) as data:
            self.assertEqual(self.tome.asset('GOLD/BAR')['asset'], {'name': 'GOLD/BAR'})
        data.assert_called_once_with('GOLD/BAR')
        self.assertEqual(self.tome.openapi()['openapi'], '3.1.0')
        self.assertTrue(self.tome.procedures())

    def test_every_asset_a_page_at_a_time(self):
        names = [f'GOLD{number}' for number in range(5)]
        with patch.object(evrmore_rpc, 'list_assets', side_effect=lambda asset, verbose, count, start: names[start:start + count]) as listing:
            self.assertEqual(list(self.tome.iter_assets('GOLD*', page=2)), names)
        self.assertEqual([call.args[3] for call in listing.call_args_list], [0, 2, 4])
        with self.assertRaises(ValueError):
            self.tome.assets(count=MAX_PAGE + 1)

    def test_errors_carry_the_sites_text(self):
        with self.assertRaises(ApiError) as caught:
            self.tome.block('not-a-hash')
        self.assertEqual(caught.exception.status, 400)
        self.assertIn('64 hexadecimal', caught.exception.error)

    @override_settings(API_PUBLIC_REQUESTS_PER_MINUTE=1)
    def test_a_rate_limit_is_waited_out_then_raised(self):
        with patch.object(evrmore_rpc, 'get_blockchain_info', return_value={}):
            self.tome.blockchain_info()
            with self.assertRaises(RateLimited) as caught:
                self.tome.blockchain_info()
        self.assertEqual((caught.exception.retry_after, self.waits), (60, [60, 60]))

    def test_node_commands_need_a_key_and_are_never_retried(self):
        with self.assertRaises(ValueError):
            self.tome.execute('getblockcount')
        user = User.objects.create_user('builder')
        APIKey.objects.create(user=user, name='test', key_hash=APIKey.hash_key('secret-key'), key_prefix='secret-k')
        keyed = Client(self.live_server_url, api_key='secret-key', sleep=self.waits.append)
        with patch.object(evrmore_rpc, 'client') as node:
            node.getblockcount.return_value = 42
            self.assertEqual(keyed.execute('getblockcount'), 42)
        with self.assertRaises(ApiError) as caught:
            keyed.execute('dumpprivkey', 'E1')
        self.assertEqual(caught.exception.status, 403)
        with self.assertRaises(ApiError) as caught:
            Client(self.live_server_url, api_key='wrong').execute('getblockcount')
        self.assertEqual(caught.exception.status, 401)


class FakeAnswer(io.BytesIO):
    def __init__(self, body, headers):
        super().__init__(json.dumps(body).encode())
        self.status, self.headers = 200, headers


class OfflineClientTests(SimpleTestCase):
    def test_another_major_version_is_refused(self):
        tome = Client('https://tome.example.com', opener=lambda request, timeout: FakeAnswer({'success': True}, {'API-Version': '2'}))
        with self.assertRaises(VersionMismatch):
            tome.info()

    def test_a_long_rate_limit_is_not_waited_for(self):
        def limited(request, timeout):
            raise urllib.error.HTTPError(request.full_url, 429, 'Too many', {'Retry-After': '3600'}, io.BytesIO(b'{"error": "slow down"}'))
        waits = []
        with self.assertRaises(RateLimited) as caught:
            Client('https://tome.example.com', opener=limited, sleep=waits.append).info()
        self.assertEqual((caught.exception.retry_after, caught.exception.error, waits), (3600, 'slow down', []))

    def test_the_url_and_key_are_sent(self):
        seen = []

        def record(request, timeout):
            seen.append(request)
            return FakeAnswer({'success': True, 'asset': {}}, {'API-Version': '1'})
        Client('https://tome.example.com/', api_key='k', opener=record).asset('GOLD/SUB#1')
        self.assertEqual(seen[0].full_url, 'https://tome.example.com/api/v1/assets/GOLD/SUB%231/')
        self.assertEqual(seen[0].headers['Authorization'], 'Bearer k')
