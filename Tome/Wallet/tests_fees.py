"""Who pays the network fee, and with which coins."""
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase

from Wallet import rpc

EVR = 100000000


def coin(txid, satoshis, asset=None):
    return {'txid': txid, 'outputIndex': 0, 'satoshis': satoshis, 'assetName': asset or 'EVR'}


class FeePayerTests(SimpleTestCase):
    def setUp(self):
        self.confirmed = {'site': [coin('site-evr', 5 * EVR), coin('token', EVR, 'ROOT~NEWS')], 'player': []}
        self.unconfirmed = {}
        for name, stand_in in {
            '_get_address_utxos': lambda address, asset_name=None: self.confirmed.get(address, []),
            '_own_unconfirmed_utxos': lambda address: self.unconfirmed.get(address, []),
            '_mempool_spent_outpoints': lambda: set(),
            '_resolve_fee_satoshis': lambda *_args, **_kwargs: EVR // 100,
            'create_raw_transaction': lambda **_kwargs: 'raw',
            '_estimate_signed_tx_size_bytes': lambda *_args: 400,
        }.items():
            patcher = patch.object(rpc, name, side_effect=stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def send(self, **options):
        return rpc.create_raw_asset_transfer_transaction(
            from_address='site', to_address='site', asset_name='ROOT~NEWS', asset_quantity=1,
            chain_unconfirmed=True, **options,
        )

    def test_the_fee_payer_funds_the_fee_and_gets_the_change(self):
        self.confirmed['player'] = [coin('player-evr', EVR)]
        built = self.send(fee_address='player')
        self.assertEqual([item['txid'] for item in built['inputs']], ['token', 'player-evr'])
        self.assertEqual(built['outputs'][-1], {'player': '0.99000000'})

    def test_the_sender_never_steps_in_for_the_fee_payer(self):
        with self.assertRaises(rpc.InsufficientFeeBalance):
            self.send(fee_address='player')

    def test_the_sender_pays_by_default(self):
        self.assertEqual([item['txid'] for item in self.send()['inputs']], ['token', 'site-evr'])

    def test_confirmed_coins_are_spent_before_unconfirmed_change(self):
        self.confirmed['player'] = [coin('small', EVR // 10)]
        self.unconfirmed['player'] = [coin('change', 9 * EVR)]
        self.assertEqual(self.send(fee_address='player')['inputs'][-1]['txid'], 'small')

    def test_a_shortage_names_the_amounts(self):
        self.confirmed['player'] = [coin('a', EVR)]
        rpc.require_evr_with_fees('player', Decimal('0.97'), 3)
        with self.assertRaisesMessage(rpc.InsufficientFeeBalance, 'You need about 1.03 EVR ready to spend, including '
                                      'about 0.03 EVR for network fees. Your wallet has 1 EVR ready.'):
            rpc.require_evr_with_fees('player', Decimal('1'), 3)
