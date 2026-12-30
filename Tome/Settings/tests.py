from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from unittest.mock import patch

from DeFi.models import SwapOffer
from Listings.models import DecPokerGameInstance, DecPokerHand
from Poker.models import PokerSeat, PokerTable
from Wallet.models import UserWallet, WalletAddress, WalletProfile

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

	def test_test_only_parts_are_closed_on_mainnet(self):
		pages = (
			'testnet_home', 'lending_home', 'rates_marketplace', 'price_feeds', 'dec_poker_lobby', 'dec_poker_practice',
			'poker_new', 'casino_stats', 'lightning_sell', 'lightning_home',
		)
		self.client.force_login(self.user)
		for name in pages:
			with self.subTest(name):
				self.assertNotEqual(self.client.get(reverse(name)).status_code, 409)
		set_site_network('mainnet')
		for name in pages:
			with self.subTest(name):
				self.assertContains(self.client.get(reverse(name)), 'closed on Mainnet', status_code=409)
		answer = self.client.get(reverse('lightning_home'), headers={'accept': 'application/json'})
		self.assertIn('closed', answer.json()['error'])
		for name in ('home', 'available_swap_offers', 'markets', 'my_swap_offers', 'my_swap_history', 'my_orders', 'learn'):
			with self.subTest(name):
				page = self.client.get(reverse(name))
				self.assertEqual(page.status_code, 200)
				self.assertNotContains(page, reverse('lightning_sell'))
				self.assertNotContains(page, 'pay=bitcoin')

	def test_a_started_game_can_be_finished(self):
		table = PokerTable.objects.create(name='Friday', host=self.user, status=PokerTable.STATUS_WAITING)
		PokerSeat.objects.create(table=table, player=self.user, position=0)
		set_site_network('mainnet')
		self.client.force_login(self.user)
		self.assertContains(
			self.client.get(reverse('dec_poker_lobby')), reverse('poker_table', args=[table.pk]), status_code=409,
		)
		self.assertNotEqual(self.client.get(reverse('poker_table', args=[table.pk])).status_code, 409)
		self.assertEqual(self.client.post(reverse('poker_join', args=[table.pk])).status_code, 409)

	def vault(self):
		wallet = UserWallet.objects.create(user=self.admin, name='Main', entropy='11' * 16)
		address = WalletAddress.objects.create(wallet=wallet, address='mVault', wif='w', network_mode='testnet', account=0, index=0,
		)
		return WalletProfile.objects.create(wallet=wallet, address=address, network_mode='testnet', name='Vault')

	def test_a_dealt_hand_can_be_finished_and_seen(self):
		hands = DecPokerHand.objects
		game = DecPokerGameInstance.objects.create(
			creator=self.admin, manager_account=self.admin, title='Emerald', reward_asset_name='CHIP',
			system_fee_address='mFee', reward_supply=1000, reward_per_win=10, entry_fee_evr=1, vault_profile=self.vault(),
		)
		url = reverse('dec_poker_instance', args=[game.pk])
		hand = hands.create(
			game_instance=game, player=self.user, wager_evr=1, opening_wager_evr=1,
			settlement_status=DecPokerHand.SETTLEMENT_STATUS_AWAITING_CHOICE, idempotency_key='k', result='lose',
		)
		set_site_network('mainnet')
		self.client.force_login(self.user)
		for action, is_open in (('play_hand', False), (' Play_Hand ', False), ('', False), ('CHOOSE', True)):
			with self.subTest(action):
				self.assertEqual(self.client.post(url, {'action': action}).status_code != 409, is_open)
		self.assertContains(self.client.get(reverse('dec_poker_lobby')), 'waiting for your choice', status_code=409)
		hands.update(settlement_status=DecPokerHand.SETTLEMENT_STATUS_SETTLED)
		self.assertEqual(self.client.post(url, {'action': 'choose'}).status_code, 409)
		self.assertNotEqual(self.client.get(url).status_code, 409)
		hands.update(created_at=timezone.now() - timedelta(days=2))
		self.assertEqual(self.client.get(url).status_code, 409)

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
