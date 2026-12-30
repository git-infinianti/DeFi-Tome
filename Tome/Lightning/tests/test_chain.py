import json
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from coincurve import PublicKey
from django.core.cache import cache
from django.test import SimpleTestCase

from Lightning import chain
from Lightning.errors import LightningError
from Practice.chain import PracticeError
from Tome.rpc_client import get_active_network_mode, using_network_mode
from Wallet.rpc import TransactionRejected

TRADE = json.loads((Path(__file__).parent / 'testnet_trade.json').read_text())
SCRIPT = bytes.fromhex(TRADE['script'])
FUNDING = chain.Funding(TRADE['funding_txid'], 1, 0, 200_000_000, 5)


class FakeNode:
    """Answers node calls from a dictionary. A missing one fails the way the node does."""

    errors = {
        'getspentinfo': "{'code': -5, 'message': 'Unable to get spent info'}",
        'getrawtransaction': "{'code': -5, 'message': 'No such mempool or blockchain transaction. Use gettransaction'}",
    }

    def __init__(self, **answers):
        self.answers = answers

    def __call__(self, method, *args):
        assert get_active_network_mode() == 'testnet', f'{method} went to {get_active_network_mode()}'
        answer = self.answers.get(method, KeyError)
        if callable(answer) and answer is not KeyError:
            answer = answer(*args)
        if answer is KeyError:
            raise Exception(self.errors.get(method, f'{method} failed'))
        return answer


def transactions(txid, _verbose):
    """The two real transactions, as getrawtransaction gives them."""
    known = {TRADE['funding_txid']: ('funding_hex', 7), TRADE['collect_txid']: ('collect_hex', 3)}
    if txid not in known:
        return KeyError
    name, confirmations = known[txid]
    return {'hex': TRADE[name], 'confirmations': confirmations}


class NodeCase(SimpleTestCase):
    def setUp(self):
        # Whatever the visitor has selected, everything here must use the test network.
        mode = using_network_mode('mainnet')
        mode.__enter__()
        self.addCleanup(mode.__exit__, None, None, None)

    def node(self, **answers):
        patcher = patch('Tome.rpc_client.RPC._call_node', FakeNode(**answers))
        patcher.start()
        self.addCleanup(patcher.stop)


class LockTests(SimpleTestCase):
    def test_same_script_and_address_as_the_real_trade(self):
        script = chain.lock_script(
            TRADE['payment_hash'], TRADE['buyer_pubkey'], TRADE['refund_pubkey'], TRADE['timelock'],
        )
        self.assertEqual(script.hex(), TRADE['script'])
        self.assertEqual(chain.lock_address(script), TRADE['address'])

    def test_timelock_is_written_as_short_as_possible(self):
        cases = {17: '0111', 127: '017f', 128: '028000', 255: '02ff00', 32768: '03008000', 8388608: '0400008000'}
        for timelock, number in cases.items():
            script = chain.lock_script(
                TRADE['payment_hash'], TRADE['buyer_pubkey'], TRADE['refund_pubkey'], timelock,
            )
            self.assertIn(f'67{number}b17521', script.hex())
            self.assertEqual(chain._read_lock(script).timelock, timelock)

    def test_bad_parts_are_refused(self):
        good = [TRADE['payment_hash'], TRADE['buyer_pubkey'], TRADE['refund_pubkey'], TRADE['timelock']]
        for position, values in (
            (0, ('', 'zz' * 32, good[0][:-2], good[0] + '00', None)),
            (1, ('', '02' + 'ff' * 32, '04' + good[1][2:], good[1][2:])),
            (2, ('02' + 'ff' * 32, 5)),
            (3, (0, 16, 500_000_000, -5, True, '1723424', 1723424.0)),
        ):
            for value in values:
                with self.assertRaises(LightningError, msg=f'{position} {value}'):
                    chain.lock_script(*[value if at == position else part for at, part in enumerate(good)])

    def test_other_scripts_are_not_read_as_a_lock(self):
        for script in (b'', SCRIPT[:-1], SCRIPT + b'\x00', SCRIPT.replace(b'\x20\x88', b'\x21\x88', 1)):
            with self.assertRaises(LightningError):
                chain._read_lock(script)

    def test_keys(self):
        private, public = chain.new_key()
        self.assertEqual(chain.public_key(private), public)
        self.assertEqual((len(private), len(public)), (64, 66))
        for bad in ('', '00' * 32, 'ff' * 32, 'xy' * 32):
            with self.assertRaises(LightningError):
                chain.public_key(bad)


class TransactionTests(SimpleTestCase):
    def test_real_signatures_match_the_signature_hash(self):
        transaction = chain.Transaction.parse(TRADE['collect_hex'])
        self.assertEqual(transaction.serialize().hex(), TRADE['collect_hex'])
        self.assertEqual(transaction.txid, TRADE['collect_txid'])
        buyer = PublicKey(bytes.fromhex(TRADE['buyer_pubkey']))
        for position, (_txid, _index, script, _sequence) in enumerate(transaction.inputs):
            signature, preimage, pushed = chain._pushes(script)
            self.assertEqual((preimage.hex(), pushed), (TRADE['preimage'], SCRIPT))
            self.assertEqual(signature[-1], chain.SIGHASH_ALL)
            digest = transaction.signature_hash(position, SCRIPT)
            self.assertTrue(buyer.verify(signature[:-1], digest, hasher=None))
            digest = transaction.signature_hash(1 - position, SCRIPT)
            self.assertFalse(buyer.verify(signature[:-1], digest, hasher=None))

    def test_broken_transactions_are_refused(self):
        raw = TRADE['funding_hex']
        for broken in ('', 'zz', raw[:-2], raw + '00', raw[:200], None):
            with self.assertRaises(LightningError):
                chain.Transaction.parse(broken)


class ReadingTests(NodeCase):
    def funding_node(self, sats=2_600_000_000, **answers):
        mined = [{'txid': TRADE['funding_txid'], 'satoshis': sats, 'height': 1723328}]
        self.node(**{'getaddressdeltas': mined, 'getaddressmempool': [], 'getrawtransaction': transactions, **answers})

    def find(self, asset='SWAPASSET', quantity=26, evr=2, address=TRADE['address']):
        return chain.find_funding(address, asset, quantity, evr)

    def test_finds_the_real_funding(self):
        self.funding_node()
        self.assertEqual(self.find(), chain.Funding(TRADE['funding_txid'], 1, 0, 200_000_000, 7))
        self.assertIsNotNone(self.find(evr=Decimal('1.5')))
        self.assertIsNone(self.find(evr=Decimal('2.00000001')))
        self.assertIsNone(self.find(quantity=25))

    def test_the_transaction_decides_and_not_the_index(self):
        self.funding_node(sats=2_700_000_000)
        self.assertIsNone(self.find(quantity=27))
        self.funding_node()
        self.assertIsNone(self.find(asset='SWAPASSET2'))
        self.assertIsNone(self.find(address=chain.lock_address(b'another')))

    def test_finds_a_funding_before_its_block(self):
        waiting = {'txid': TRADE['funding_txid'], 'assetName': 'SWAPASSET', 'satoshis': -2_600_000_000}
        self.funding_node(getaddressdeltas=[], getaddressmempool=[{**waiting, 'prevtxid': '00' * 32}])
        self.assertIsNotNone(self.find())
        self.funding_node(getaddressdeltas=[], getaddressmempool=[{**waiting, 'prevtxid': 'ab' * 32}])
        self.assertIsNone(self.find())

    def test_a_node_that_lies_or_fails_is_an_error_and_not_an_answer(self):
        swapped = {'hex': TRADE['collect_hex'], 'confirmations': 1}
        self.funding_node(getrawtransaction=swapped)
        with self.assertRaises(LightningError):
            self.find()
        self.node()
        for action in (self.find, chain.height):
            with self.assertRaisesMessage(LightningError, 'did not answer'):
                action()

    def test_confirmations(self):
        self.node(getrawtransaction=transactions)
        self.assertEqual(chain.confirmations(TRADE['funding_txid']), 7)
        self.assertIsNone(chain.confirmations('ab' * 32))
        with patch.object(FakeNode, 'errors', {}), self.assertRaises(LightningError):
            chain.confirmations('ab' * 32)

    def test_reads_the_preimage_from_the_real_collection(self):
        self.node(getspentinfo={'txid': TRADE['collect_txid']}, getrawtransaction=transactions)
        self.assertEqual(chain.find_spend(FUNDING), chain.Spend(TRADE['collect_txid'], 3, TRADE['preimage']))

    def test_one_opened_output_is_enough(self):
        def spent(output):
            return {'txid': TRADE['collect_txid']} if output['index'] == FUNDING.evr_index else KeyError
        self.node(getspentinfo=spent, gettxout={'value': 0}, getrawtransaction=transactions)
        self.assertEqual(chain.find_spend(FUNDING).preimage_hex, TRADE['preimage'])

    def test_not_opened(self):
        self.node(gettxout={'value': 0})
        self.assertIsNone(chain.find_spend(FUNDING))
        # The funding itself is gone, for example after its block was replaced.
        self.node(gettxout=None)
        self.assertIsNone(chain.find_spend(FUNDING))

    def test_a_node_without_spentindex_is_noticed(self):
        self.node(gettxout=None, getrawtransaction=transactions)
        with self.assertRaisesMessage(LightningError, 'spentindex=1'):
            chain.find_spend(FUNDING)

    def test_selling_needs_spentindex(self):
        cache.clear()
        self.addCleanup(cache.clear)
        held = [{'txid': TRADE['funding_txid']}]
        self.node(getaddressutxos=held, getrawtransaction=transactions)
        with self.assertRaisesMessage(LightningError, 'spentindex=1'):
            chain.check_spent_index(['address'], 'SWAPASSET')
        self.node(getaddressutxos=held, getrawtransaction=transactions, getspentinfo={'txid': TRADE['funding_txid']})
        chain.check_spent_index(['address'], 'SWAPASSET')


class AssetTests(NodeCase):
    def test_names(self):
        for name, wanted in (
            ('apples', 'APPLES'), ('root/part', 'ROOT/PART'), ('root#Tag-1', 'ROOT#Tag-1'), ('A/B', None),
            ('ROOT/PART#x', 'ROOT/PART#x'), ('EVR', None), ('ROOT!', None), ('ROOT~NEWS', None), ('$ROOT', None),
            ('#KYC', None), ('', None), (None, None), ('AB', None), ('A' * 31, None),
            ('ROOT\n', 'ROOT'), ('RO OT', None),
        ):
            if wanted:
                self.assertEqual(chain.check_asset_name(name), wanted)
            else:
                with self.assertRaises(LightningError, msg=name):
                    chain.check_asset_name(name)
        self.assertEqual(chain.check_asset_name('ROOT#Tag', shared=True), 'ROOT#Tag')
        with self.assertRaises(LightningError):
            chain.check_asset_name('ROOT/PART', shared=True)

    def test_units(self):
        self.node(getassetdata={'name': 'APPLES', 'units': 2, 'toll_amount': 0})
        self.assertEqual(chain.asset_units('APPLES'), 2)
        self.node(getassetdata={'name': 'APPLES', 'units': 0, 'amount': 500})
        self.assertEqual(chain.asset_facts('APPLES'), (0, 500))
        self.node(getassetdata={'name': 'APPLES', 'units': 2, 'toll_amount': 0.0001})
        with self.assertRaisesMessage(LightningError, 'toll'):
            chain.asset_units('APPLES')
        self.node(getassetdata=None)
        with self.assertRaisesMessage(LightningError, 'does not exist'):
            chain.asset_units('APPLES')


class BuildingTests(NodeCase):
    preimage = TRADE['preimage']

    def setUp(self):
        super().setUp()
        self.buyer_key, buyer = chain.new_key()
        self.refund_key, refund = chain.new_key()
        self.script = chain.lock_script(TRADE['payment_hash'], buyer, refund, 200)
        self.asset_sats = 2_600_000_000
        self.node(createrawtransaction=self.create)

    def create(self, inputs, outputs):
        """What the node makes of the request, with the amount that it was asked for or another."""
        (address, evr), (_other, _asset) = outputs.items()
        target = chain._address_script(address, chain.P2PKH_VERSION)
        other = chain._address_script(_other, chain.P2PKH_VERSION)
        return chain.Transaction(b'\x02\0\0\0', [
            (item['txid'], item['vout'], b'', item['sequence']) for item in inputs
        ], [
            (chain.to_sats(evr), target), (0, chain._asset_scripts(other, 'SWAPASSET', self.asset_sats)[0]),
        ], 0).serialize().hex()

    def collect(self, **changes):
        values = {'funding': FUNDING, 'asset': 'SWAPASSET', 'quantity': 26, 'script': self.script,
                  'lock_privkey': self.buyer_key, 'preimage_hex': self.preimage, 'destination': TRADE['destination']}
        return chain.build_collect(**{**values, **changes})

    def refund(self, **changes):
        values = {'funding': FUNDING, 'asset': 'SWAPASSET', 'quantity': 26, 'script': self.script,
                  'refund_privkey': self.refund_key, 'timelock': 200, 'destination': TRADE['destination']}
        return chain.build_refund(**{**values, **changes})

    def check_signed(self, built, key, preimage, locktime, sequence):
        transaction = chain.Transaction.parse(built['signed'])
        self.assertEqual((transaction.txid, transaction.locktime), (built['txid'], locktime))
        fee = FUNDING.evr_sats - transaction.outputs[0][0]
        rate = fee / len(built['signed']) * 2
        self.assertTrue(1000 <= rate < 5000, f'{rate} satoshis per byte')
        public = PublicKey(bytes.fromhex(chain.public_key(key)))
        for position, item in enumerate(transaction.inputs):
            signature, shown, script = chain._pushes(item[2])
            self.assertEqual((shown.hex(), script, item[3]), (preimage, self.script, sequence))
            self.assertTrue(public.verify(signature[:-1], transaction.signature_hash(position, script), hasher=None))

    def test_collect(self):
        self.check_signed(self.collect(), self.buyer_key, self.preimage, 0, 0xffffffff)

    def test_refund(self):
        self.check_signed(self.refund(), self.refund_key, '00' * 32, 200, 0xfffffffe)

    def test_wrong_secret_key_or_place_is_refused(self):
        for changes in ({'preimage_hex': 'ab' * 32}, {'lock_privkey': self.refund_key}, {'script': self.script[:-1]},
                        {'destination': TRADE['address']}, {'destination': 'EXissueAssetXXXXXXXXXXXXXXXXYiYRBD'},
                        {'quantity': 0}, {'quantity': 2.0}, {'asset': 'SWAPASSET!'}):
            with self.assertRaises(LightningError, msg=changes):
                self.collect(**changes)
        for changes in ({'refund_privkey': self.buyer_key}, {'timelock': 201}):
            with self.assertRaises(LightningError, msg=changes):
                self.refund(**changes)

    def test_nothing_is_signed_when_the_node_makes_something_else(self):
        self.asset_sats = 2_500_000_000
        with patch('Lightning.chain._unlock') as unlock, self.assertRaisesMessage(LightningError, 'not signed'):
            self.collect()
        unlock.assert_not_called()

    def test_high_fees_use_the_evr_but_never_more(self):
        with patch('Lightning.chain._resolve_fee_satoshis', return_value=10 ** 12):
            built = self.collect()
        self.assertEqual(chain.Transaction.parse(built['signed']).outputs[0][0], chain.DUST)
        with self.assertRaisesMessage(LightningError, 'not enough EVR'):
            self.collect(funding=chain.Funding(FUNDING.txid, 1, 0, 500, 5))

    def test_problems_with_the_wallet_are_explained(self):
        with patch('Lightning.chain.user_party', side_effect=PracticeError('Create a wallet first.')):
            with self.assertRaisesMessage(LightningError, 'Create a wallet first.'):
                chain.build_funding(None, TRADE['address'], 'SWAPASSET', 1, 1)
        with patch('Lightning.chain.user_party', side_effect=RuntimeError('secret detail')):
            with self.assertRaisesMessage(LightningError, 'nothing was sent'):
                chain.build_funding(None, TRADE['address'], 'SWAPASSET', 1, 1)

    def test_submit_keeps_the_wallet_exceptions(self):
        self.node(testmempoolaccept=[{'allowed': False, 'reject-reason': '64: non-final'}])
        with self.assertRaises(TransactionRejected):
            chain.submit(TRADE['collect_hex'])
        self.node(testmempoolaccept=[{'allowed': True}], sendrawtransaction=TRADE['collect_txid'])
        self.assertEqual(chain.submit(TRADE['collect_hex']), TRADE['collect_txid'])
