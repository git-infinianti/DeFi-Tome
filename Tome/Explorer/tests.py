import json
from decimal import Decimal
from unittest.mock import patch

import requests
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from Clubs.models import Club
from Explorer import chain, directory, reading
from Settings.networks import set_site_network
from Tome.rpc_client import BroadcastBlockedError, get_active_network_mode
from Wallet.models import UserWallet, WalletAddress

ANNA, BEN, CARA = (letter * 34 for letter in ('mA', 'mB', 'mC'))
ANNA, BEN, CARA = ANNA[:34], BEN[:34], CARA[:34]
BURN = 'n1issueAssetXXXXXXXXXXXXXXXXWdnemQ'
PAYMENT, ISSUE, TRADE, PENDING, REWARD = (letter * 64 for letter in 'abcde')
MISSING = {'code': -5, 'message': 'No such mempool or blockchain transaction. Use gettransaction for wallet transactions.'}


def evr(n, address, value, kind='pubkeyhash'):
    return {'n': n, 'value': value, 'valueSat': int(Decimal(str(value)) * 10 ** 8),
            'scriptPubKey': {'type': kind, 'addresses': [address], 'hex': '76a9'}}


def asset(n, address, name, amount, kind='transfer_asset', **more):
    return {'n': n, 'value': 0.0, 'valueSat': 0, 'scriptPubKey': {
        'type': kind, 'addresses': [address], 'hex': 'c0', 'asset': {'name': name, 'amount': amount, **more},
    }}


def coin(txid, n, address=None, value=None):
    found = {'txid': txid, 'vout': n, 'scriptSig': {'hex': '00'}, 'sequence': 1}
    return {**found, 'address': address, 'value': value, 'valueSat': int(value * 10 ** 8)} if address else found


def tx(txid, vin, vout, height=None):
    placed = {'height': height, 'blockhash': f'{height:064x}', 'confirmations': 11 - height, 'time': 1000 + height} if height else {}
    return {'txid': txid, 'hash': txid, 'version': 2, 'size': 200, 'vsize': 200, 'locktime': 0, 'vin': vin, 'vout': vout, **placed}


class FakeNode:
    """A small chain: ten blocks, a payment, an issuance, a trade and one payment that still waits."""

    def __init__(self):
        self.calls = []
        self.networks = set()
        self.transactions = {found['txid']: found for found in (
            tx(REWARD, [{'coinbase': '00', 'sequence': 1}], [evr(0, CARA, 100)], 1),
            tx(ISSUE, [coin(REWARD, 0, CARA, 100)], [
                evr(0, BURN, 50), evr(1, CARA, 49.5),
                asset(2, BEN, 'GOLD!', 1, 'new_asset'), asset(3, BEN, 'GOLD', 1000, 'new_asset'),
            ], 7),
            tx(PAYMENT, [coin(REWARD, 0, ANNA, 20)], [evr(0, BEN, 5), evr(1, ANNA, 14.99)], 8),
            tx(TRADE, [coin(PAYMENT, 1, ANNA, 14.99), coin(ISSUE, 3)], [
                asset(0, ANNA, 'GOLD', 250), asset(1, BEN, 'GOLD', 750), evr(2, BEN, 10), evr(3, ANNA, 4.98),
            ], 9),
            tx(PENDING, [coin(TRADE, 3, ANNA, 4.98)], [evr(0, CARA, 2), evr(1, ANNA, 2.97)]),
        )}
        self.assets = {
            'GOLD': {'name': 'GOLD', 'amount': 1000, 'units': 2, 'reissuable': 1, 'has_ipfs': 0},
            'GOLD#ONE': {'name': 'GOLD#ONE', 'amount': 1, 'units': 0, 'reissuable': 0, 'has_ipfs': 0},
            '#FANS': {'name': '#FANS', 'amount': 3, 'units': 0, 'reissuable': 0, 'has_ipfs': 0},
            'SILVER': {'toll_amount': 0.5, 'toll_address': 'x', 'name': 'SILVER', 'amount': 5, 'units': 0, 'reissuable': 0, 'has_ipfs': 0},
        }

    def __call__(self, method, *args):
        self.calls.append((method, *args))
        self.networks.add(get_active_network_mode())
        return getattr(self, method)(*args)

    def getblockchaininfo(self):
        return {'chain': 'test', 'blocks': 10, 'headers': 10, 'bestblockhash': f'{10:064x}', 'difficulty': 2.5}

    def getblockhash(self, height):
        return f'{height:064x}'

    def getblock(self, known_hash):
        height = int(known_hash, 16)
        if height > 10:
            raise Exception(str({'code': -5, 'message': 'Block not found'}))
        inside = [found['txid'] for found in self.transactions.values() if found.get('height') == height and height > 1]
        return {'hash': known_hash, 'height': height, 'time': 1000 + height, 'confirmations': 11 - height, 'size': 300,
                'tx': [REWARD, *inside], 'difficulty': 2.5}

    def getblockheader(self, known_hash):
        return {'time': 1000 + int(known_hash, 16), 'difficulty': 2.5}

    def getchaintxstats(self, _blocks, known_hash):
        return {'txcount': int(known_hash, 16) * 3}

    def getrawtransaction(self, txid, _verbose):
        if txid not in self.transactions:
            raise Exception(str(MISSING))
        return self.transactions[txid]

    def getrawmempool(self, _verbose):
        return {PENDING: {'time': 1011, 'size': 200, 'fee': 0.01}}

    def validateaddress(self, address):
        return {'isvalid': address in (ANNA, BEN, CARA, BURN)}

    def getaddressbalance(self, _addresses, _assets):
        return [{'assetName': 'GOLD', 'balance': 250 * 10 ** 8, 'received': 250 * 10 ** 8},
                {'assetName': 'EVR', 'balance': 498000000, 'received': 1997000000}]

    def getaddressdeltas(self, question):
        name = question.get('assetName', 'EVR')
        found = []
        for made in self.transactions.values():
            height = made.get('height')
            if height is None or not question['start'] <= height <= question['end']:
                continue
            read = reading.read(made)
            for address, coins in read['net'].items():
                if address in question['addresses'] and name in coins:
                    found.append({'assetName': name, 'satoshis': coins[name], 'txid': made['txid'], 'height': height,
                                  'blockindex': 1, 'index': 0, 'address': address})
        return found

    def getaddressmempool(self, _addresses, _assets):
        return [{'assetName': 'EVR', 'satoshis': -201000000, 'txid': PENDING}]

    def listtagsforaddress(self, _address):
        return ['#KYC']

    def listaddressesfortag(self, _badge):
        return [ANNA]

    def listaddressrestrictions(self, _address):
        return []

    def getassetdata(self, name):
        return self.assets.get(name)

    def listassets(self, pattern, _verbose, count, start):
        names = [name for name in self.assets if pattern in ('*', name)][start:start + count]
        return {name: {**self.assets[name], 'block_height': 7} for name in names}

    def listaddressesbyasset(self, name, only_total, *_paging):
        held = {'GOLD': {ANNA: 250, BEN: 750}, 'GOLD!': {BEN: 1}}.get(name, {})
        return len(held) if only_total else held

    def getnetworkinfo(self):
        return {'subversion': '/Evrmore:1.1.0/', 'connections': 3, 'relayfee': 0.01}

    def getmininginfo(self):
        return {'networkhashps': 2_500_000}

    def getmempoolinfo(self):
        return {'size': 1, 'bytes': 200}

    def getpeerinfo(self):
        return [{'addr': '203.0.113.9:8820', 'subver': '/Evrmore:1.1.0/'}]

    def verifymessage(self, _address, signature, message):
        return (signature, message) == ('good', 'two\nlines')

    def decoderawtransaction(self, _raw):
        return {key: value for key, value in self.transactions[PENDING].items()}

    def sendrawtransaction(self, _raw):
        return PENDING


class ExplorerTestCase(TestCase):
    def setUp(self):
        self.node = FakeNode()
        patcher = patch('Explorer.chain.rpc_call', self.node)
        patcher.start()
        self.addCleanup(patcher.stop)
        # The tools ask the node by themselves.
        patcher = patch('Explorer.views.rpc_call', self.node)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.forget()
        self.addCleanup(self.forget)

    def forget(self):
        cache.clear()
        directory.forget()

    def page(self, url_name, /, *args, status=200, **query):
        response = self.client.get(reverse(url_name, args=args), query)
        self.assertEqual(response.status_code, status, response.content[:500])
        return response

    def assertContains(self, response, text, count=None, status_code=None, **more):
        super().assertContains(response, text, count, status_code or response.status_code, **more)

    def sign_in(self):
        user = User.objects.create_user('anna', password='pw')
        wallet = UserWallet.objects.create(user=user, name='Main', entropy='00' * 16)
        WalletAddress.objects.create(wallet=wallet, network_mode='testnet', address=ANNA, wif='x', account=0, index=0)
        self.client.force_login(user)
        return user


class ReadingTests(ExplorerTestCase):
    def read(self, txid):
        return reading.read(self.node.transactions[txid])

    def told(self, txid):
        found = self.read(txid)
        return found['title'], [(part['coin'], part['sats'] / 10 ** 8) for part in found['amounts']]

    def test_a_payment_leaves_out_the_change(self):
        self.assertEqual(self.told(PAYMENT), ('Sent', [('EVR', 5.0)]))
        found = self.read(PAYMENT)
        self.assertEqual([row['address'] for row in found['got']], [BEN])
        self.assertEqual(found['gave'][0]['amounts'], [{'coin': 'EVR', 'sats': 501000000}])
        self.assertEqual(found['fee'], 1000000)
        self.assertFalse(found['may_hold_change'])

    def test_a_trade_an_issuance_and_a_reward(self):
        self.assertEqual(self.told(TRADE), ('Traded', [('GOLD', 250.0), ('EVR', 10.0)]))
        self.assertEqual(self.told(ISSUE), ('Made an asset', [('GOLD', 1000.0)]))
        self.assertEqual(self.read(ISSUE)['got'][-1]['burn'], 'cost of making an asset')
        self.assertEqual(self.told(REWARD), ('Reward for making a block', [('EVR', 100.0)]))
        self.assertIsNone(self.read(REWARD)['fee'])

    def test_change_to_a_new_address_is_not_called_a_payment(self):
        raw = tx(PAYMENT, [coin(REWARD, 0, ANNA, 20)], [evr(0, BEN, 5), evr(1, CARA, 14.99)], 8)
        found = reading.read(raw)
        self.assertEqual((found['title'], found['tail']), ('Moved', 'to 2 addresses'))
        self.assertTrue(found['may_hold_change'])

    def test_without_spentindex_inputs_are_looked_up(self):
        raw = {**self.node.transactions[TRADE], 'vin': [coin(PAYMENT, 1), coin(ISSUE, 3)]}
        self.assertEqual(reading.read(raw)['fee'], self.read(TRADE)['fee'])

    def test_unknown_inputs_are_not_guessed(self):
        found = reading.read(tx(PAYMENT, [coin('f' * 64, 0)], [evr(0, BEN, 5)], 8))
        self.assertFalse(found['inputs_known'])
        self.assertIsNone(found['fee'])
        self.assertEqual(found['net'], {})

    def test_tags_and_rules(self):
        def told(script):
            raw = {'n': 0, 'value': 0, 'scriptPubKey': {'type': 'nullassetdata', **script}}
            return reading.read(tx(PAYMENT, [coin(REWARD, 0, ANNA, 20)], [raw, evr(1, ANNA, 19)], 8))['title']
        data = {'asset_name': '#KYC', 'qualifier_type': 'adding qualifier', 'address': BEN}
        self.assertEqual(told({'asset_data': data}), 'Gave an address the badge #KYC')
        self.assertEqual(told({'asset_data': {**data, 'qualifier_type': 'removing qualifier'}}), 'Took the badge #KYC away from an address')
        data = {'asset_name': '$GOLD', 'restricted_type': 'freezing address', 'address': BEN}
        self.assertEqual(told({'asset_data': data}), 'Froze $GOLD at one address')
        self.assertEqual(told({'asset_data': {**data, 'restricted_type': 'unfreezing address'}}), 'Unfroze $GOLD at one address')
        # As a node of version 1.1.0 wrote it.
        self.assertEqual(told({'hex': 'c050500806244c454d4f4e01'}), 'Froze $LEMON for everyone')
        self.assertEqual(told({'hex': 'c050500806244c454d4f4e00'}), 'Unfroze $LEMON for everyone')

    def test_notes_are_shown_only_when_they_are_text(self):
        def note(data):
            return reading.read_output({'scriptPubKey': {'type': 'nulldata', 'asm': f'OP_RETURN {data}'}})['note']
        self.assertEqual(note('hello'.encode().hex()), 'hello')
        self.assertEqual(note('ff00ff00'), '')
        self.assertEqual(note('aa21a9ed' + '41' * 32), '')

    def test_titles_from_the_side_of_an_address(self):
        found = self.read(PAYMENT)
        self.assertEqual(reading.title_for(found, {'EVR': 5}), 'Received')
        self.assertEqual(reading.title_for(found, {'EVR': -5}), 'Sent')
        self.assertEqual(reading.title_for(found, {'EVR': 0}), 'Moved within this address')
        self.assertEqual(reading.title_for(self.read(TRADE), {'EVR': -5, 'GOLD': 1}), 'Traded')
        self.assertEqual(reading.title_for(None, {'EVR': 5}), 'Received')


class PageTests(ExplorerTestCase):
    def test_overview_shows_what_happened(self):
        page = self.page('explorer')
        self.assertContains(page, 'Blockchain Explorer')
        self.assertContains(page, 'Traded')
        self.assertContains(page, 'On its way')
        self.assertContains(page, 'No new block for a while')
        self.assertNotContains(page, 'Your latest payments')

    def test_overview_shows_your_own_payments(self):
        self.sign_in()
        self.assertContains(self.page('explorer'), 'Your latest payments')

    def test_payment_page(self):
        self.sign_in()
        page = self.page('transaction_detail', PAYMENT)
        self.assertContains(page, 'It went through')
        self.assertContains(page, '<span class="badge">You</span>')
        self.assertContains(page, '0.01 EVR')
        page = self.page('transaction_detail', PENDING)
        self.assertContains(page, 'On its way')
        self.assertContains(page, 'data-live="15"')

    def test_block_pages(self):
        self.assertContains(self.page('block_detail', 9), 'Traded')
        self.assertNotContains(self.page('block_detail', 10), 'Newer block')
        self.assertContains(self.page('block_detail', 11, status=404), 'does not exist yet')
        self.assertContains(self.page('explorer_blocks'), reverse('block_detail', args=[0]))
        self.assertEqual(self.page('explorer_blocks', date='1970-01-01').context['blocks'][0]['height'], 10)
        self.assertContains(self.page('explorer_blocks', date='nonsense'), 'not a day')

    def test_a_day_is_found_by_block_times(self):
        self.assertEqual(chain.height_at(1006), 6)
        self.assertEqual(chain.height_at(1), 0)
        self.assertEqual(chain.height_at(5000), 10)

    def test_address_page(self):
        page = self.page('explorer_address', ANNA)
        self.assertContains(page, '4.98 EVR')
        self.assertEqual([row['txid'] for row in page.context['rows']], [TRADE, PAYMENT])
        self.assertContains(page, '#KYC')
        self.assertContains(page, 'On its way')
        only = self.page('explorer_address', ANNA, coin='GOLD')
        self.assertEqual([row['txid'] for row in only.context['rows']], [TRADE])
        self.assertContains(self.page('explorer_address', 'mWrong', status=404), 'not an address')

    def test_history_stops_reading_once_it_has_enough(self):
        with patch('Explorer.chain.status', return_value={'height': 2_000_000}):
            asked = []
            with patch('Explorer.chain._changes', side_effect=lambda _a, _c, start, end: asked.append((start, end)) or [1] * 30):
                self.assertEqual(len(chain.history([ANNA], ['EVR'], 26)), 26)
                self.assertEqual(asked, [(1_995_000, 2_000_000)])
                asked.clear()
                chain.history([ANNA], ['EVR'], 40)
        self.assertEqual(asked[1][1], asked[0][0] - 1)

    def test_asset_explorer(self):
        page = self.page('explorer_assets')
        self.assertContains(page, 'All 4 coins and items')
        self.assertEqual([row['name'] for row in self.page('explorer_assets', q='gold', sort='name').context['rows']], ['GOLD', 'GOLD#ONE'])
        self.assertEqual([row['name'] for row in self.page('explorer_assets', kind='unique').context['rows']], ['GOLD#ONE'])
        self.assertContains(self.page('explorer_assets', q='zinc'), 'No asset matches')
        # Any nonsense in the address still gives a page.
        self.page('explorer_assets', kind='x', sort='y', page='z')

    def test_asset_valuation_uses_the_displayed_network(self):
        from Frontier.house import valuation
        from Settings.evr_price import display_amount
        def estimates(coins, network, market):
            rate = Decimal(7 if network == 'mainnet' else 2)
            return {'GOLD': {'unit_evr': display_amount(rate), 'source': 'Counting House report'}}
        with patch.object(valuation, 'estimates', side_effect=estimates):
            self.assertContains(self.page('explorer_assets'), '2 EVR')
            self.assertContains(self.page('explorer_asset_detail', 'GOLD'), '2 EVR')
            other = self.page('explorer_asset_detail', 'GOLD', network='mainnet')
            self.assertContains(other, '7 EVR')
            self.assertNotContains(other, 'Testnet values are simulated')

    def test_asset_page_tells_who_holds_and_runs_it(self):
        page = self.page('explorer_asset_detail', 'GOLD')
        self.assertEqual([(row['address'], row['share']) for row in page.context['holders']], [(BEN, 75), (ANNA, 25)])
        self.assertEqual(page.context['controller'], BEN)
        self.assertEqual(page.context['born_txid'], ISSUE)
        self.assertEqual([row['txid'] for row in page.context['moves']], [TRADE, ISSUE])
        self.assertContains(page, 'GOLD#ONE')

    def test_asset_page_tells_what_the_creator_earns(self):
        self.assertContains(self.page('explorer_asset_detail', 'SILVER'), 'Its creator earns')
        self.assertNotContains(self.page('explorer_asset_detail', 'GOLD'), 'Its creator earns')

    def test_badge_page_leads_to_its_club(self):
        page = self.page('explorer_asset_detail', '#FANS')
        self.assertContains(page, 'Who has this badge')
        self.assertNotContains(page, 'See the club')
        owner = User.objects.create_user('owner')
        wallet = UserWallet.objects.create(user=owner, name='w', entropy='e', passphrase='')
        vault = WalletAddress.objects.create(wallet=wallet, network_mode='testnet', account=0, index=0, address=BEN)
        Club.objects.create(network_mode='testnet', badge='#FANS', owner=owner, vault=vault, title='Fans')
        self.assertContains(self.page('explorer_asset_detail', '#FANS'), 'See the club Fans')

    def test_control_tokens_have_a_page(self):
        page = self.page('explorer_asset_detail', 'GOLD!')
        self.assertContains(page, 'This is the key to')
        self.assertContains(self.page('explorer_asset_detail', 'ZINC!', status=404), 'No asset named ZINC!')

    def test_network_page(self):
        page = self.page('explorer_network')
        self.assertContains(page, '2.5 MH/s')
        self.assertContains(page, '<svg', count=3 + 1)  # and the logo of the site
        self.assertNotContains(page, '203.0.113.9')

    def test_a_link_can_name_its_network(self):
        page = self.page('explorer_asset_detail', 'GOLD', network='mainnet')
        self.assertContains(page, 'This is what Mainnet records')
        self.assertContains(page, f'{reverse("explorer_address", args=[BEN])}?network=mainnet')
        self.assertEqual(self.node.networks, {'mainnet'})
        self.assertNotContains(self.page('explorer_asset_detail', 'GOLD'), 'This is what')

    def test_networks_are_remembered_apart(self):
        self.page('explorer')
        self.node.networks.clear()
        set_site_network('mainnet')
        self.assertContains(self.page('explorer'), 'Mainnet')
        self.assertEqual(self.node.networks, {'mainnet'})


class SearchTests(ExplorerTestCase):
    def leads_to(self, text, name, argument):
        response = self.client.get(reverse('explorer'), {'search': text})
        self.assertRedirects(response, reverse(name, args=[argument]), fetch_redirect_response=False)

    def test_everything_can_be_looked_up(self):
        self.leads_to('7', 'block_detail', 7)
        self.leads_to(' #7 ', 'block_detail', 7)
        self.leads_to(f'{7:064x}', 'block_detail', 7)
        self.leads_to(PAYMENT, 'transaction_detail', PAYMENT)
        self.leads_to(PAYMENT.upper(), 'transaction_detail', PAYMENT)
        self.leads_to(ANNA, 'explorer_address', ANNA)
        self.leads_to('gold', 'explorer_asset_detail', 'GOLD')
        self.leads_to('GOLD!', 'explorer_asset_detail', 'GOLD!')
        self.leads_to('gold#one', 'explorer_asset_detail', 'GOLD#ONE')

    def test_part_of_a_name_leads_to_the_list(self):
        response = self.client.get(reverse('explorer'), {'search': 'silv'})
        self.assertRedirects(response, reverse('explorer_assets') + '?q=silv', fetch_redirect_response=False)

    def test_nothing_found_says_so(self):
        self.assertContains(self.page('explorer', search='<b>zinc', status=404), '&lt;b&gt;zinc')
        self.assertContains(self.page('explorer', search='4000', status=404), 'Block 4,000 does not exist yet')
        self.assertContains(self.page('explorer', search='f' * 64, status=404), 'Look on Mainnet')

    def test_suggestions(self):
        self.assertEqual(self.page('explorer_suggest', q='go').json()['names'], ['GOLD', 'GOLD#ONE'])


class TroubleTests(ExplorerTestCase):
    def test_a_silent_node_never_gives_made_up_numbers(self):
        with patch('Explorer.chain.rpc_call', side_effect=requests.ConnectionError('off')) as call:
            for name, args in (('explorer', []), ('block_detail', [5]), ('transaction_detail', [PAYMENT]), ('explorer_assets', []),
                               ('explorer_address', [ANNA]), ('explorer_network', [])):
                self.assertContains(self.page(name, *args, status=503), 'No answer from the network', status_code=503)
            # The others didn't have to wait for the node.
            self.assertEqual(call.call_count, 1)

    def test_a_missing_index_is_named(self):
        for message, index in (
            ('No information available for address', 'addressindex'),
            ('No such mempool transaction. Use -txindex to enable blockchain transaction queries.', 'txindex'),
        ):
            problem = chain.reason(Exception(str({'code': -5, 'message': message})))
            self.assertIsInstance(problem, chain.IndexOff)
            self.assertIn(f'{index}=1', str(problem))
        with patch('Explorer.chain.rpc_call', return_value='_This rpc call is not functional unless -assetindex is enabled_'):
            with self.assertRaises(chain.IndexOff):
                chain.ask('listaddressesbyasset', 'GOLD', True)

    def test_errors_of_both_clients_are_understood(self):
        self.assertIsInstance(chain.reason(Exception('RPC error (-5): Block not found')), chain.NotOnChain)
        self.assertIsInstance(chain.reason(Exception(str(MISSING))), chain.NotOnChain)
        self.assertIn('starting', str(chain.reason(Exception(str({'code': -28, 'message': 'Loading block index...'})))))
        self.assertNotIsInstance(chain.reason(Exception('offline')), chain.NotOnChain)

    def test_the_asset_list_survives_a_failing_node(self):
        self.page('explorer_assets')
        directory._lists['testnet']['read_at'] -= directory.FRESH_SECONDS + 1
        with patch('Explorer.directory._read_all', side_effect=Exception('off')), patch('threading.Thread') as thread:
            self.page('explorer_assets')
            thread.call_args.kwargs['target'](*thread.call_args.kwargs['args'])
        self.assertContains(self.page('explorer_assets'), 'GOLD')


class ToolTests(ExplorerTestCase):
    def post(self, **fields):
        return self.client.post(reverse('explorer_tools'), fields)

    def test_checking_a_signature(self):
        fields = {'action': 'verify', 'address': ANNA, 'message': 'two\r\nlines'}
        self.assertContains(self.post(**fields, signature='good'), 'The signature is right')
        self.assertContains(self.post(**fields, signature='bad'), 'does not match')

    def test_reading_sends_nothing(self):
        page = self.post(action='read', raw='02 00\n')
        self.assertContains(page, 'Sign in')
        self.assertEqual(page.context['transaction']['title'], 'Sent')
        self.assertNotIn('sendrawtransaction', [call[0] for call in self.node.calls])
        self.assertContains(self.post(action='read', raw='xyz'), 'not a complete transaction')

    def test_only_signed_in_people_can_send(self):
        self.post(action='send', raw='0200')
        self.assertNotIn('sendrawtransaction', [call[0] for call in self.node.calls])
        self.sign_in()
        self.assertRedirects(self.post(action='send', raw='0200'), reverse('transaction_detail', args=[PENDING]))

    def test_the_stop_switch_also_counts_here(self):
        self.sign_in()
        self.node.sendrawtransaction = lambda _raw: (_ for _ in ()).throw(BroadcastBlockedError('Paused.'))
        self.assertContains(self.post(action='send', raw='0200'), 'Paused.')


class ApiTests(ExplorerTestCase):
    def data(self, url_name, /, *args, status=200, **query):
        return json.loads(self.page(url_name, *args, status=status, **query).content)

    def test_everything_answers(self):
        self.assertEqual(self.data('explorer_api_status')['height'], 10)
        self.assertEqual(self.data('explorer_api_block', '9')['tx'], [REWARD, TRADE])
        found = self.data('explorer_api_transaction', PAYMENT)
        self.assertEqual((found['fee'], found['got']), ('0.01', [{'address': BEN, 'amounts': {'EVR': '5'}}]))
        self.assertEqual(self.data('explorer_api_waiting')['count'], 1)
        self.assertEqual(self.data('explorer_api_address', ANNA)['balances'], {'EVR': '4.98', 'GOLD': '250'})
        self.assertEqual(self.data('explorer_api_assets', q='silver')['assets'][0]['amount'], '5')
        self.assertEqual(self.data('explorer_api_asset', name='GOLD')['amount'], '1000')
        self.page('explorer_api')

    def test_problems_have_a_status(self):
        self.assertIn('error', self.data('explorer_api_block', 'x', status=404))
        self.assertIn('error', self.data('explorer_api_status', network='moon', status=400))
        with patch('Explorer.api.LIMIT_PER_MINUTE', 1):
            cache.clear()
            self.data('explorer_api_status')
            self.data('explorer_api_status', status=429)


class AmountTests(SimpleTestCase):
    def test_amounts_are_exact(self):
        self.assertEqual(chain.to_sats(0.1), 10_000_000)
        self.assertEqual(chain.to_sats('21000000000.12345678'), 2_100_000_000_012_345_678)
        self.assertEqual(chain.to_sats(None), 0)
