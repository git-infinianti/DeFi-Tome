"""Hardening: what a transaction sends back as change when the one sending is not the one paying.

Evrmore does not pass on an EVR output under 546 satoshis. A vault, a till or a town pot that sends EVR for someone else
must never be left with such an output, or the whole payout is refused by the node every time it is tried.
"""
from contextlib import ExitStack
from unittest.mock import patch

from django.test import SimpleTestCase

from Chain.chain import DUST, EVR, AtomicTransaction, ChainError, Output, Party, to_amount


def _output(address, sats, n):
    return Output(f'{n:064x}', 0, address, EVR, sats)


class NonPayerChangeTests(SimpleTestCase):
    """The payer's own change is already kept above dust. These are about every other sender."""

    def setUp(self):
        self.outputs = {}
        self.built = []
        stack = ExitStack()
        self.addCleanup(stack.close)
        chain = 'Chain.chain.'
        stack.enter_context(patch(chain + 'spendable_outputs', side_effect=lambda addresses, coin: [
            output for address in addresses for output in self.outputs.get((address, coin), [])
        ]))
        stack.enter_context(patch(chain + 'create_raw_transaction', side_effect=self._raw))
        stack.enter_context(patch(chain + '_resolve_fee_satoshis', return_value=100_000))
        stack.enter_context(patch(chain + '_estimate_signed_tx_size_bytes', return_value=300))
        stack.enter_context(patch(chain + 'sign_raw_transaction', return_value='signed'))
        stack.enter_context(patch(chain + 'signed_transaction_id', return_value='ab' * 32))
        stack.enter_context(patch.object(AtomicTransaction, '_verify'))
        stack.enter_context(patch.object(AtomicTransaction, '_check_holders'))
        self.person = Party(keys={'person': 'k1'}, change='person')
        self.outputs['person', EVR] = [_output('person', 10 * 10**8, 1)]

    def _raw(self, inputs, outputs):
        self.built.append(outputs)
        return 'raw'

    def _evr_outputs(self):
        sent = {}
        for output in self.built[-1]:
            for address, value in output.items():
                if isinstance(value, str):
                    sent[address] = sent.get(address, 0) + round(float(value) * 10**8)
        return sent

    def _assert_no_dust(self):
        for address, sats in self._evr_outputs().items():
            self.assertGreaterEqual(sats, DUST, f'{address} would get {sats} satoshis, which the network refuses')

    def test_a_vault_is_never_left_with_dust(self):
        """A vault spends all it has. 100 satoshis left over can't stay there, so the payout is refused in words."""
        vault = Party(keys={'vault': 'k2'}, change='vault', spend_all=True)
        self.outputs['vault', EVR] = [_output('vault', 5000 + 100, 2)]
        build = AtomicTransaction(self.person)
        build.move(vault, 'person', EVR, to_amount(5000))
        with self.assertRaisesMessage(ChainError, 'too little'):
            build.build()

    def test_a_vault_paying_out_everything_is_fine(self):
        vault = Party(keys={'vault': 'k2'}, change='vault', spend_all=True)
        self.outputs['vault', EVR] = [_output('vault', 5000, 2)]
        build = AtomicTransaction(self.person)
        build.move(vault, 'person', EVR, to_amount(5000))
        build.build()
        self.assertNotIn('vault', self._evr_outputs())
        self._assert_no_dust()

    def test_another_sender_takes_one_more_coin_instead(self):
        """A sender that does not spend everything picks another output, so its change is not dust."""
        till = Party(keys={'till': 'k3'}, change='till')
        self.outputs['till', EVR] = [_output('till', 5000 + 100, 2), _output('till', 3000, 3)]
        build = AtomicTransaction(self.person)
        build.move(till, 'person', EVR, to_amount(5000))
        build.build()
        self.assertEqual(self._evr_outputs().get('till'), 3100)
        self._assert_no_dust()

    def test_another_sender_with_nothing_more_is_refused_in_words(self):
        till = Party(keys={'till': 'k3'}, change='till')
        self.outputs['till', EVR] = [_output('till', 5000 + 100, 2)]
        build = AtomicTransaction(self.person)
        build.move(till, 'person', EVR, to_amount(5000))
        with self.assertRaisesMessage(ChainError, 'too little'):
            build.build()

    def test_an_evr_payout_under_dust_is_refused_in_words(self):
        till = Party(keys={'till': 'k3'}, change='till')
        self.outputs['till', EVR] = [_output('till', 10_000, 2)]
        build = AtomicTransaction(self.person)
        build.move(till, 'other', EVR, to_amount(DUST - 1))
        with self.assertRaisesMessage(ChainError, 'too small'):
            build.build()

    def test_the_payer_still_pays_the_network_fee(self):
        """The vault's EVR out is exactly what it sent plus what it keeps: the network fee comes from the payer."""
        vault = Party(keys={'vault': 'k2'}, change='vault', spend_all=True)
        self.outputs['vault', EVR] = [_output('vault', 6000 + DUST, 2)]
        build = AtomicTransaction(self.person)
        build.move(vault, 'other', EVR, to_amount(6000))
        build.build()
        sent = self._evr_outputs()
        self.assertEqual((sent['other'], sent['vault']), (6000, DUST))
        self.assertEqual(sent['person'], 10 * 10**8 - 100_000)
