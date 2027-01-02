from django.contrib.auth.models import User
from django.test import TestCase

from Chain import service_fees
from Chain.chain import AtomicTransaction, ChainError, Party, to_sats
from Chain.models import ChainAction, MainAsset
from Tome.rpc_client import using_network_mode
from Wallet.models import UserWallet, WalletAddress


class ServiceFeeTests(TestCase):
    def setUp(self):
        user = User.objects.create_user('staff')
        wallet = UserWallet.objects.create(user=user, entropy='00' * 16)
        for network, name in [('mainnet', 'REAL'), ('testnet', 'TEST')]:
            with using_network_mode(network):
                treasury = WalletAddress.objects.create(wallet=wallet, address=f'{network}-treasury',
                    network_mode=network, wif='key', account=0, index=0)
                action = ChainAction.objects.create(user=user, kind='setup', status=ChainAction.STATUS_CONFIRMED,
                    txid=('a' if network == 'mainnet' else 'b') * 64)
                MainAsset.objects.create(root_name=name, treasury=treasury, action=action)

    def test_network_specific_actual_root_never_owner_token(self):
        with self.settings(ROOT_SERVICE_FEE_MAINNET=2, ROOT_SERVICE_FEE_TESTNET=3):
            with using_network_mode('testnet'):
                fee = service_fees.quote()
                self.assertEqual((fee.coin, fee.address, fee.amount), ('TEST', 'testnet-treasury', 3))
            with using_network_mode('mainnet'):
                main = service_fees.quote()
                self.assertEqual((main.coin, main.address, main.amount), ('REAL', 'mainnet-treasury', 2))
                with self.assertRaises(ChainError):
                    main.check(fee.token)
                with self.assertRaises(ChainError):
                    main.check('')
                build = AtomicTransaction(Party({'payer': 'key'}, 'payer'))
                main.check(main.token).add_to(build)
                self.assertEqual(build.moves, [(build.payer, 'mainnet-treasury', 'REAL', to_sats(2), '', 0)])

    def test_disabled_and_pending_leave_no_new_fee(self):
        with using_network_mode('testnet'):
            positive = service_fees.quote()
            with self.settings(ROOT_SERVICE_FEE_TESTNET=0):
                disabled = service_fees.quote()
                build = AtomicTransaction(Party({'payer': 'key'}, 'payer'))
                disabled.check(disabled.token).add_to(build)
                self.assertEqual(build.moves, [])
                with self.assertRaises(ChainError):
                    disabled.check(positive.token)
            ChainAction.objects.here().update(status=ChainAction.STATUS_SENT)
            self.assertEqual(service_fees.quote().amount, 0)
            MainAsset.objects.here().delete()
            self.assertEqual(service_fees.quote().amount, 0)
