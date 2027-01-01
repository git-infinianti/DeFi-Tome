"""The promise of version 1: every route is described or locked, and answers as described."""
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from django.urls import URLResolver, get_resolver, resolve, reverse

from . import openapi
from .rpc import evrmore_rpc

BLOCK_HASH = 'ab' * 32


def v1_routes():
    """Names of the routes that API/urls.py serves under v1/."""
    resolver = next(
        pattern for pattern in get_resolver().url_patterns
        if isinstance(pattern, URLResolver) and str(pattern.pattern) == 'api/'
    )
    return {pattern.name: str(pattern.pattern) for pattern in resolver.url_patterns if str(pattern.pattern).startswith('v1/')}


def as_url(path):
    return '/api/v1' + path.replace('{asset_name}', 'GOLD').replace('{block_hash}', BLOCK_HASH).replace('{address}', 'EAddress')


class ContractTests(TestCase):
    def setUp(self):
        cache.clear()
        self.document = openapi.document()

    def test_every_route_is_described_or_locked(self):
        described = {resolve(as_url(path)).url_name for path in self.document['paths']}
        self.assertEqual(set(v1_routes()) - described - set(openapi.LOCKED), set())
        self.assertEqual(described & set(openapi.LOCKED), set())

    def test_described_methods_are_the_ones_served(self):
        for path, operations in self.document['paths'].items():
            for method in operations:
                with self.subTest(path=path, method=method), patch.object(evrmore_rpc, 'client'):
                    other = 'post' if method == 'get' else 'get'
                    # A keyed endpoint asks for the key first.
                    allowed = (405, 401) if operations[method].get('security') else (405,)
                    self.assertIn(getattr(self.client, other)(as_url(path)).status_code, allowed)

    def test_locked_routes_only_refuse(self):
        for name in ('asset_issue', 'asset_transfer'):
            with self.subTest(name=name):
                response = self.client.post(reverse(name), HTTP_X_API_KEY='nope')
                # Not taken for an asset called "issue" any more.
                self.assertIn(response.status_code, (401, 403))
                self.assertFalse(response.json()['success'])

    def test_the_document_is_served_with_the_version(self):
        response = self.client.get(reverse('api_openapi'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['API-Version'], '1')
        self.assertEqual(response.json()['info']['version'], openapi.VERSION)
        self.assertNotIn('API-Version', self.client.get(reverse('api_docs')))

    def test_answers_have_the_described_fields(self):
        answers = {
            'get_blockchain_info': {'chain': 'test', 'blocks': 5, 'difficulty': 1.5},
            'list_assets': ['GOLD'], 'get_asset_data': {'name': 'GOLD'}, 'get_block': {'hash': BLOCK_HASH},
            'get_address_balance': {'balance': 1}, 'get_address_txids': ['t1'], 'get_address_utxos': [{'txid': 't1'}],
        }
        with patch.multiple(evrmore_rpc, **{name: lambda *args, value=value: value for name, value in answers.items()}):
            for path, operations in self.document['paths'].items():
                if 'get' not in operations or path == '/openapi.json':
                    continue
                with self.subTest(path=path):
                    response = self.client.get(as_url(path))
                    self.assertEqual(response.status_code, 200, response.content)
                    self.assertEqual(response['API-Version'], '1')
                    schema = operations['get']['responses']['200']['content']['application/json']['schema']
                    self.assertEqual(set(schema['required']) - set(response.json()), set())
                    self.assertEqual(set(response.json()) - set(schema['properties']), set())

    def test_sub_and_unique_assets_have_a_page(self):
        with patch.object(evrmore_rpc, 'get_asset_data', return_value={'name': 'GOLD/BAR#1'}) as data:
            response = self.client.get('/api/v1/assets/GOLD/BAR%231/')
        self.assertEqual(response.status_code, 200)
        data.assert_called_once_with('GOLD/BAR#1')

    def test_errors_have_one_shape(self):
        with patch.object(evrmore_rpc, 'list_assets', side_effect=RuntimeError('node secrets')):
            broken = self.client.get(reverse('assets_list'))
        wrong = self.client.get(reverse('assets_list'), {'count': 'many'})
        keyless = self.client.post(reverse('rpc_execute'), '{}', content_type='application/json')
        for response in (broken, wrong, keyless):
            with self.subTest(status=response.status_code):
                self.assertFalse(response.json()['success'])
                self.assertIsInstance(response.json()['error'], str)
        self.assertNotIn('secrets', broken.json()['error'])
