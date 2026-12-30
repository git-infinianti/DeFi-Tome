from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch

from DeFi.models import SwapOffer
from Poker.models import PokerSeat, PokerTable

from .networks import network_changed, set_site_network, site_network
from Tome import rpc_client


class SiteNetworkTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user('someone', password='pw')
		self.admin = User.objects.create_superuser('boss', password='pw')
		self.chain = {'chain': 'main'}
		node = self.enterContext(patch('Settings.networks.RPC'))
		node.getblockchaininfo.side_effect = lambda: self.chain
		self.url = reverse('change_network_mode')

	def switch(self, network, user=None, **fields):
		self.client.force_login(user or self.admin)
		return self.client.post(self.url, {'network_mode': network, **fields}, follow=True)

	def test_starts_on_testnet_whatever_the_environment_says(self):
		with self.settings(NETWORK='mainnet', DEFAULT_EVRMORE_NETWORK='mainnet'):
			self.assertEqual(site_network(), 'testnet')
			self.assertNotContains(self.client.get(reverse('login')), 'uses real coins')

	def test_an_admin_moves_everyone_after_a_warning_and_a_password(self):
		SwapOffer.objects.create(
			initiator=self.user, offer_token='ART#ONE', offer_amount=1, request_token='EVR', request_amount=7,
			network_mode='mainnet', expires_at=timezone.now() + timedelta(days=1),
		)
		page = self.switch('mainnet')
		self.assertContains(page, 'all 2 accounts')
		self.assertContains(page, '1 swap offer and 0 market orders')
		self.assertContains(page, 'has no message channel')
		self.switch('mainnet', confirm_password='wrong')
		self.assertEqual(site_network(), 'testnet')
		self.switch('mainnet', confirm_password='pw')
		self.assertEqual(site_network(), 'mainnet')
		self.client.force_login(self.user)
		self.assertContains(self.client.get(reverse('settings')), 'uses real coins')
		self.client.logout()
		self.assertContains(self.client.get(reverse('login')), 'uses real coins')
		# Back takes no password, and no node.
		self.chain = None
		self.switch('testnet')
		self.assertEqual(site_network(), 'testnet')

	def test_nobody_else_can(self):
		self.user.is_staff = True
		self.user.save()
		self.switch('mainnet', self.user, confirm_password='pw')
		self.assertEqual(site_network(), 'testnet')
		self.assertNotContains(self.client.get(reverse('settings')), self.url)

	def test_a_wrong_choice_or_node_changes_nothing(self):
		self.switch('other', confirm_password='pw')
		for self.chain in ({'chain': 'test'}, None):
			self.assertContains(self.switch('mainnet', confirm_password='pw'), 'Nothing was changed')
		self.assertEqual(site_network(), 'testnet')

	def test_the_emergency_switch_is_explained(self):
		with self.settings(MAINNET_BROADCAST_ENABLED=False):
			self.assertContains(self.switch('mainnet'), 'MAINNET_BROADCAST_ENABLED=False')

	def test_a_started_game_can_be_finished(self):
		table = PokerTable.objects.create(name='Friday', host=self.user, status=PokerTable.STATUS_WAITING)
		PokerSeat.objects.create(table=table, player=self.user, position=0)
		set_site_network('mainnet')
		self.client.force_login(self.user)
		self.assertContains(self.client.get(reverse('home')), reverse('poker_table', args=[table.pk]))
		# A page from before the switch can still leave the table, and join no other.
		for name, is_refused in (('poker_join', True), ('poker_leave', False)):
			answer = self.client.post(reverse(name, args=[table.pk]), {'page_network': 'testnet'})
			self.assertEqual(answer.status_code == 409, is_refused)

	def test_a_form_from_before_the_switch_does_nothing(self):
		set_site_network('mainnet')
		self.client.force_login(self.user)
		url = reverse('create_swap_offer')
		self.assertContains(self.client.post(url, {'page_network': 'testnet'}), 'Nothing was sent', status_code=409)
		self.assertNotEqual(self.client.post(url, {'page_network': 'mainnet'}).status_code, 409)
		self.assertNotEqual(self.client.post(reverse('logout'), {'page_network': 'testnet'}).status_code, 409)
		self.assertContains(self.client.get(reverse('home')), 'data-network="mainnet"')

	def test_other_parts_hear_about_a_switch_once(self):
		heard = []
		def hear(sender, previous, network, **_signal):
			heard.append((previous, network))
		network_changed.connect(hear)
		self.addCleanup(network_changed.disconnect, hear)
		set_site_network('testnet')
		set_site_network('mainnet')
		set_site_network('mainnet')
		self.assertEqual(heard, [('testnet', 'mainnet')])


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
