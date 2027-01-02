"""Choosing an existing main asset for the Counting House without issuing it again."""
from dataclasses import replace
from decimal import Decimal
from unittest.mock import patch

from django.test import SimpleTestCase
from django.urls import reverse

from Chain import issuer
from Chain.chain import EVR, AtomicTransaction, ChainError, Output, Party, to_sats
from Chain.models import ChainAction, MainAsset
from Quibloom.test_coin import CoinTestCase, FEE
from Wallet.rpc import TransactionRejected

PASSWORD = 'house-setup-test-password'
ROOT = 'DEFITOME'


class ExistingAssetSetupTests(CoinTestCase):
    def setUp(self):
        super().setUp()
        MainAsset.objects.all().delete()
        self.staff.set_password(PASSWORD)
        self.staff.save()
        self.client.force_login(self.staff)
        self.units[ROOT] = 0
        self.supply[ROOT] = 1_000_000
        self.reissuable.add(ROOT)
        self.cids[ROOT] = 'original-metadata'
        self.ledger['staff', ROOT] = to_sats(1_000_000)
        self.ledger['staff', ROOT + '!'] = to_sats(1)
        self.ledger['staff', EVR] = to_sats(600)
        self.treasury = self.address('issuer-vault')
        self.enterContext(patch('Chain.issuer.call', self.issuer_rpc))
        self.enterContext(patch('Chain.issuer.user_addresses', lambda user: [user.username]))
        self.enterContext(patch('Chain.issuer.user_party', lambda user: Party({user.username: 'key'}, user.username)))
        self.vault = self.enterContext(patch('Chain.issuer.new_vault', return_value=self.treasury))
        self.metadata = self.enterContext(patch('Chain.issuer.publish_metadata', return_value='new-metadata'))
        self.url = reverse('house_setup')

    def issuer_rpc(self, method, *args):
        if method == 'getaddressbalance':
            addresses = args[0]['addresses']
            return [
                {'assetName': asset, 'balance': sats}
                for (address, asset), sats in self.ledger.items() if address in addresses and sats
            ]
        return self.call(method, *args)

    def post(self, **changes):
        fields = {'setup_mode': 'existing', 'setup_network': 'testnet',
                  'existing_root': ROOT, 'confirm_password': PASSWORD, **changes}
        return self.client.post(self.url, fields, follow=True)

    def test_only_control_tokens_of_valid_main_assets_appear(self):
        for asset in ('SUB/COIN!', 'ABC#ITEM!', 'A!', 'ABC__DEF!', 'ABC_!', 'SOME_COIN!'):
            self.ledger['staff', asset] = to_sats(1)
        self.units.update({'SOME_COIN': 0, 'FIXED': 0})
        self.reissuable.add('SOME_COIN')
        self.ledger['staff', 'FIXED!'] = to_sats(1)
        self.ledger['staff', 'ORDINARY'] = to_sats(999)
        self.ledger['anna', 'OTHER!'] = to_sats(1)
        page = self.client.get(self.url)
        self.assertEqual(page.context['owned_roots'], [ROOT, 'SOME_COIN'])
        self.assertContains(page, '<option value="DEFITOME">DEFITOME</option>', html=True)
        self.assertEqual(page.context['fixed_roots'], ['FIXED'])
        self.assertNotContains(page, '<option value="FIXED">')
        self.assertContains(page, 'Reissue and use for 100')
        self.assertContains(page, 'These main assets have a fixed supply')
        self.assertContains(page, 'Create a new main asset')
        self.vault.assert_not_called()
        self.assertFalse(ChainAction.objects.exists())

    def test_asset_in_another_wallet_requires_control_token_in_admin_wallet(self):
        self.ledger['staff', ROOT + '!'] = 0
        self.ledger['anna', ROOT + '!'] = to_sats(1)
        page = self.client.get(self.url)
        self.assertContains(page, 'No eligible control tokens were found')
        self.assertNotContains(page, '<option value="DEFITOME">')
        refused = self.post()
        self.assertContains(refused, 'Your admin wallet must hold the spendable DEFITOME! control token')
        self.vault.assert_not_called()
        self.assertFalse(ChainAction.objects.exists())

    def test_adopt_reissues_with_metadata_and_transfers_control_after_password(self):
        page = self.post(confirm_password='')
        self.assertTemplateUsed(page, 'site/confirm_password.html')
        self.assertContains(page, 'Reissue DEFITOME with Counting House metadata and one additional unit')
        self.assertFalse(ChainAction.objects.exists())
        done = self.post()
        self.assertContains(done, 'The Counting House is being set up')
        root = MainAsset.objects.get()
        self.assertEqual((root.root_name, root.treasury, root.network_mode), (ROOT, self.treasury, 'testnet'))
        self.assertEqual(root.action.status, ChainAction.STATUS_SENT)
        built = self.signed[root.action.txid]
        self.assertEqual(built.issue['kind'], 'reissue')
        self.assertEqual(built.issue['name'], ROOT)
        self.assertEqual(built.issue['quantity'], 1)
        self.assertEqual(built.issue['cid'], 'new-metadata')
        self.assertTrue(built.issue['reissuable'])
        self.assertEqual(built.issue['to'], self.treasury.address)
        self.assertEqual([(to, asset, sats) for _, to, asset, sats, *_ in built.moves],
                         [(self.treasury.address, ROOT + '!', to_sats(1))])
        self.assertEqual(self.held('staff', EVR), 500 - FEE)
        self.assertEqual(self.held('staff', ROOT), 1_000_000)
        self.assertEqual(self.held('staff', ROOT + '!'), 0)
        self.assertEqual(self.held(self.treasury.address, ROOT + '!'), 1)
        self.assertEqual(self.supply[ROOT], 1_000_001)
        self.assertEqual(self.held(self.treasury.address, ROOT), 1)
        self.assertIn(ROOT, self.reissuable)
        self.assertEqual(self.cids[ROOT], 'new-metadata')
        self.assertEqual(root.action.details['previous_metadata'], 'original-metadata')
        self.assertEqual(root.action.details['metadata'], 'new-metadata')
        self.metadata.assert_called_once()
        self.assertEqual(self.metadata.call_args.args, (ROOT,))
        self.assertEqual(self.metadata.call_args.kwargs['name'], 'DeFi Tome Counting House')
        with self.assertRaisesMessage(ChainError, 'being set up'):
            issuer.require_issuer()
        self.confirm()
        self.assertEqual(issuer.treasury_party().change, self.treasury.address)
        self.assertEqual(issuer.require_issuer().root_name, ROOT)

    def test_reject_replay_and_invalid_mode_or_network(self):
        self.assertContains(self.post(setup_network='mainnet'), 'The network changed')
        self.assertContains(self.post(setup_network=''), 'The network changed')
        self.assertContains(self.post(setup_mode='wrong'), 'Choose whether')
        self.assertContains(self.post(existing_root='ABC/SUB'), 'Use 3 to 16 letters')
        self.assertFalse(ChainAction.objects.exists())
        self.post()
        self.assertContains(self.post(), 'already set up')
        self.assertEqual(ChainAction.objects.count(), 1)

    def test_rejected_transaction_leaves_no_issuer_and_can_retry(self):
        self.answers = [TransactionRejected('no')]
        self.post()
        self.assertFalse(MainAsset.objects.exists())
        self.assertEqual(self.held('staff', ROOT + '!'), 1)
        self.assertEqual(ChainAction.objects.get().status, ChainAction.STATUS_FAILED)
        self.post()
        self.assertEqual(MainAsset.objects.get().root_name, ROOT)

    def test_non_staff_cannot_select_or_submit(self):
        self.client.force_login(self.anna)
        self.assertEqual(self.client.get(self.url).status_code, 302)
        self.assertEqual(self.client.post(self.url, {'setup_mode': 'existing', 'existing_root': ROOT}).status_code, 302)
        self.assertFalse(MainAsset.objects.exists())
        self.assertFalse(ChainAction.objects.exists())

    def test_fresh_creation_still_works_and_costs_500_evr(self):
        self.assertContains(self.post(setup_mode='new', root_name=ROOT), 'already taken')
        self.assertFalse(ChainAction.objects.exists())
        self.post(setup_mode='new', root_name='NEWROOT')
        root = MainAsset.objects.get()
        self.assertEqual(root.root_name, 'NEWROOT')
        self.assertEqual(self.signed[root.action.txid].issue['kind'], 'main')
        self.assertTrue(self.signed[root.action.txid].issue['reissuable'])
        self.assertEqual(self.metadata.call_args.args, ('NEWROOT',))
        self.assertEqual(self.metadata.call_args.kwargs['name'], 'DeFi Tome Counting House')
        self.assertEqual(self.held('staff', EVR), 100 - FEE)
        self.assertEqual(self.held('staff', ROOT + '!'), 1)

    def test_nonreissuable_asset_is_never_allowed_even_if_control_token_is_held(self):
        self.reissuable.discard(ROOT)
        page = self.client.get(self.url)
        self.assertEqual(page.context['owned_roots'], [])
        self.assertEqual(page.context['fixed_roots'], [ROOT])
        self.assertContains(self.post(), 'is not reissuable')
        self.assertFalse(ChainAction.objects.exists())
        self.assertFalse(MainAsset.objects.exists())
        self.assertEqual(self.held('staff', ROOT + '!'), 1)
        self.metadata.assert_not_called()
        self.vault.assert_not_called()

    def test_node_rejection_of_metadata_reissue_does_not_leave_setup_or_change_supply(self):
        self.answers = [TransactionRejected('no')]
        self.post()
        self.assertEqual(self.supply[ROOT], 1_000_000)
        self.assertEqual(self.cids[ROOT], 'original-metadata')
        self.assertEqual(self.held('staff', ROOT + '!'), 1)
        self.assertFalse(MainAsset.objects.exists())

    def test_insufficient_evr_does_not_move_control_token_or_reissue(self):
        self.ledger['staff', EVR] = to_sats(99)
        page = self.post()
        self.assertContains(page, 'including network costs')
        self.assertFalse(ChainAction.objects.exists())
        self.assertFalse(MainAsset.objects.exists())
        self.assertEqual(self.held('staff', ROOT + '!'), 1)
        self.assertEqual(self.supply[ROOT], 1_000_000)


class ReissueTransactionTests(SimpleTestCase):
    def test_reissue_builder_pays_exact_burn_and_returns_change_to_admin(self):
        payer = Party({'admin': 'admin-key'}, 'admin')
        root_input = Output('01' * 32, 0, 'admin', ROOT + '!', to_sats(1))
        fee_input = Output('02' * 32, 1, 'admin', EVR, to_sats(105))
        build = AtomicTransaction(payer)
        build.reissue_asset(ROOT, 'treasury', 1, owner=replace(payer, change='treasury'),
                            metadata_cid='cid', reissuable=True)
        def decoded(method, raw):
            self.assertEqual(method, 'decoderawtransaction')
            self.assertEqual(raw, 'raw')
            return {
                'vin': [{'txid': output.txid, 'vout': output.index} for output in (root_input, fee_input)],
                'vout': [
                    {'value': 100, 'scriptPubKey': {'type': 'pubkeyhash', 'addresses': ['burn']}},
                    {'value': 4.99, 'scriptPubKey': {'type': 'pubkeyhash', 'addresses': ['admin']}},
                    {'value': 0, 'scriptPubKey': {'type': 'transfer_asset', 'addresses': ['treasury'],
                                                 'asset': {'name': ROOT + '!', 'amount': 1}}},
                    {'value': 0, 'scriptPubKey': {'type': 'reissue_asset', 'hex': '00', 'addresses': ['treasury'],
                                                 'asset': {'name': ROOT, 'amount': 1, 'reissuable': 1, 'ipfs_hash': 'cid'}}},
                ],
            }
        with (
            patch('Chain.chain.spendable_outputs', side_effect=lambda _, asset: [fee_input if asset == EVR else root_input]),
            patch('Chain.chain._resolve_burn_address', return_value='burn') as burn,
            patch('Chain.chain._resolve_fee_satoshis', return_value=to_sats('0.01')),
            patch('Chain.chain._estimate_signed_tx_size_bytes', return_value=500),
            patch('Chain.chain.create_raw_transaction', return_value='raw') as raw,
            patch('Chain.chain.call', side_effect=decoded),
            patch('Chain.chain.sign_raw_transaction', return_value='signed') as sign,
            patch('Chain.chain.signed_transaction_id', return_value='03' * 32),
        ):
            result = build.build()
        burn.assert_called_once_with('reissue_or_remint_asset')
        self.assertEqual(raw.call_args.args[1], [
            {'burn': '100.00000000'},
            {'admin': '4.99000000'},
            {'treasury': {'transfer': {ROOT + '!': 1.0}}},
            {'treasury': {'_reissue_asset': {'asset_name': ROOT, 'asset_quantity': 1,
                                             'reissuable': True, 'ipfs_hash': 'cid'}}},
        ])
        sign.assert_called_once_with('raw', wif_keys=['admin-key'])
        self.assertEqual(result['fee'], Decimal('0.01'))
