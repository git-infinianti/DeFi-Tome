from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from unittest.mock import patch

from .models import UserProfile
from Tome import rpc_client


class SettingsNetworkModeTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user(
			username='network-user',
			email='network@example.com',
			password='safe-password-123',
		)
		self.client.login(username='network-user', password='safe-password-123')

	def test_user_profile_defaults_to_testnet(self):
		self.client.get(reverse('settings'))
		profile = UserProfile.objects.get(user=self.user)
		self.assertEqual(profile.network_mode, 'testnet')

	def test_change_network_mode_to_mainnet(self):
		response = self.client.post(
			reverse('change_network_mode'),
			{'network_mode': 'mainnet'},
			follow=True,
		)

		self.assertEqual(response.status_code, 200)
		profile = UserProfile.objects.get(user=self.user)
		self.assertEqual(profile.network_mode, 'mainnet')

	def test_changing_network_returns_only_to_pages_of_this_site(self):
		page = reverse('asset_creation_wizard')
		for wanted, result in ((page, page), ('https://example.com/', reverse('settings')), ('//example.com', reverse('settings'))):
			response = self.client.post(reverse('change_network_mode'), {'network_mode': 'testnet', 'next': wanted})
			self.assertRedirects(response, result, fetch_redirect_response=False)

	def test_invalid_network_mode_is_rejected(self):
		UserProfile.objects.create(user=self.user, network_mode='testnet')

		response = self.client.post(
			reverse('change_network_mode'),
			{'network_mode': 'invalid-network'},
			follow=True,
		)

		self.assertEqual(response.status_code, 200)
		profile = UserProfile.objects.get(user=self.user)
		self.assertEqual(profile.network_mode, 'testnet')


class RoutedRpcClientTests(TestCase):
	def tearDown(self):
		rpc_client.clear_active_network_mode()

	def test_normalize_network_mode_defaults_to_testnet(self):
		self.assertEqual(rpc_client.normalize_network_mode(None), 'testnet')
		self.assertEqual(rpc_client.normalize_network_mode('invalid'), 'testnet')
		self.assertEqual(rpc_client.normalize_network_mode('mainnet'), 'mainnet')

	@override_settings(
		RPC_MAINNET_URL='http://127.0.0.1:8819/', RPC_MAINNET_USER='main', RPC_MAINNET_PASSWORD='pw',
		RPC_TESTNET_URL='http://192.0.2.7:18819/', RPC_TESTNET_USER='test', RPC_TESTNET_PASSWORD='pw',
	)
	@patch('Tome.rpc_client.requests.post')
	def test_each_network_uses_only_its_own_node(self, mock_post):
		mock_post.return_value.json.return_value = {'result': 5}
		routed_client = rpc_client.RoutedEvrmoreClient()
		for network_mode, url, user in (
			('testnet', 'http://192.0.2.7:18819', 'test'),
			('mainnet', 'http://127.0.0.1:8819', 'main'),
			('testnet', 'http://192.0.2.7:18819', 'test'),
		):
			with self.subTest(network_mode=network_mode), rpc_client.using_network_mode(network_mode):
				self.assertEqual(routed_client.getblockcount(), 5)
				self.assertEqual(mock_post.call_args.args[0], url)
				self.assertEqual(mock_post.call_args.kwargs['auth'], (user, 'pw'))

	@override_settings(RPC_TESTNET_URL='http://127.0.0.1:18819/')
	@patch('Tome.rpc_client.requests.post', side_effect=ConnectionError('node is off'))
	def test_a_node_that_does_not_answer_is_not_replaced_by_another(self, mock_post):
		with self.assertLogs('Tome.rpc_client', 'WARNING'), self.assertRaises(ConnectionError):
			rpc_client.RoutedEvrmoreClient().getblockcount()
		mock_post.assert_called_once()
