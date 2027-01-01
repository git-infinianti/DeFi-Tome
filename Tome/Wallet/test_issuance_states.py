"""Items recently created on the portfolio page: where each one stands, from the site's own node."""
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from Wallet.models import AssetCreationRequest, UserWallet, WalletAddress

SETTLED = '1' * 64
CONFIRMING = '2' * 64
WAITING = '3' * 64
GONE = '4' * 64


def fake_node(method, *args):
    if method == 'getblockchaininfo':
        return {'blocks': 1_763_830, 'headers': 1_763_830, 'bestblockhash': 'f' * 64}
    if method == 'getrawtransaction':
        txid = args[0]
        if txid == SETTLED:
            # A remembered answer: the node said 2,700 earlier, the chain has grown since.
            return {'txid': txid, 'vout': [], 'confirmations': 2_700, 'height': 1_761_122}
        if txid == CONFIRMING:
            return {'txid': txid, 'vout': [], 'confirmations': 2, 'height': 1_763_829}
        if txid == WAITING:
            return {'txid': txid, 'vout': []}
        raise Exception("{'code': -5, 'message': 'No such mempool or blockchain transaction.'}")
    raise AssertionError(f'unexpected call {method}')


class IssuanceStatesTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(username='maker', password='pass12345')
        self.client.force_login(self.user)

    def made(self, txid, name='DEFITOME', kind='main', network='testnet', creator=None):
        return AssetCreationRequest.objects.create(
            creator=creator or self.user, network_mode=network, asset_kind=kind, asset_name=name,
            source_address='msmLKdT7example', status=AssetCreationRequest.STATUS_BROADCAST, broadcast_txid=txid,
        )

    @patch('Wallet.views._active_network_mode', return_value='testnet')
    @patch('Explorer.chain.rpc_call', side_effect=fake_node)
    def test_each_item_says_where_it_stands(self, _node, _network):
        for txid in (SETTLED, CONFIRMING, WAITING, GONE):
            self.made(txid)

        states = self.client.get(reverse('issuance_states')).json()

        self.assertEqual(states[SETTLED]['state'], 'settled')
        # Counted from the chain's height now, the same as the explorer page.
        self.assertEqual(states[SETTLED]['text'], 'Settled, 2,709 confirmations')
        self.assertEqual(states[CONFIRMING], {**states[CONFIRMING], 'state': 'confirming', 'text': '2 confirmations'})
        self.assertEqual(states[WAITING]['state'], 'waiting')
        self.assertEqual(states[GONE]['state'], 'missing')

    @patch('Wallet.views._active_network_mode', return_value='testnet')
    @patch('Explorer.chain.rpc_call', side_effect=ConnectionError('refused'))
    def test_a_node_that_is_off_is_not_called_pending(self, _node, _network):
        self.made(SETTLED)

        states = self.client.get(reverse('issuance_states')).json()

        self.assertEqual(states[SETTLED]['state'], 'unknown')
        self.assertEqual(states[SETTLED]['text'], "Can't check right now")

    @patch('Wallet.views._active_network_mode', return_value='testnet')
    @patch('Explorer.chain.rpc_call', side_effect=fake_node)
    def test_only_own_items_on_this_network_are_looked_up(self, node, _network):
        other = User.objects.create_user(username='someone', password='pass12345')
        self.made(SETTLED)
        self.made(CONFIRMING, creator=other)
        self.made(WAITING, network='mainnet')

        states = self.client.get(reverse('issuance_states')).json()

        self.assertEqual(list(states), [SETTLED])
        asked = {call.args[1] for call in node.call_args_list if call.args[0] == 'getrawtransaction'}
        self.assertEqual(asked, {SETTLED})

    def test_signed_out_visitors_are_sent_to_sign_in(self):
        self.client.logout()
        response = self.client.get(reverse('issuance_states'))
        self.assertEqual(response.status_code, 302)

    @patch('Wallet.views._active_network_mode', return_value='testnet')
    @patch('Explorer.chain.rpc_call', side_effect=AssertionError('the page must not wait on the node'))
    def test_portfolio_lists_items_with_site_names_and_explorer_links(self, _node, _network):
        wallet = UserWallet.objects.create(user=self.user, name='Maker', entropy='test-entropy', passphrase='')
        WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='msmLKdT7example', wif='L1wif', account=0, index=0, is_change=False,
        )
        self.made(SETTLED, name='TST0806073526~TOME0808', kind='messaging_channel')
        self.made(CONFIRMING, name='#TOME0808', kind='qualifier')

        response = self.client.get(reverse('portfolio'))

        self.assertContains(response, f'data-issuance-state="{SETTLED}"')
        self.assertContains(response, reverse('transaction_detail', args=[SETTLED]))
        self.assertContains(response, 'Messaging channel')
        self.assertContains(response, 'Badge')
        self.assertNotContains(response, 'Pending confirmation')
