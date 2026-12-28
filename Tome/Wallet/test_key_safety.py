import os
import subprocess
import sys
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.conf import settings
from django.contrib.auth.models import User
from django.core import serializers
from django.core.exceptions import FieldError
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import SimpleTestCase, TestCase, TransactionTestCase, override_settings
from django.urls import reverse

from Media.address_metadata import AddressMetadataTagError, _sign_metadata_message
from Settings.models import UserProfile
from Tome import rpc_client
from Wallet.encryption import CIPHERTEXT_PREFIX, SecretDecryptionError, decrypt_secret
from Wallet.models import SafeTradeCredentials, UserWallet, WalletAddress
from Wallet.node_keys import import_key_to_node
from Wallet.rpc import broadcast_signed_transaction


SECRET_WIF = 'L1SecretWifThatMustNotLeak'
SEED = '00112233445566778899aabbccddeeff'


def raw_values(model, *columns):
    with connection.cursor() as cursor:
        cursor.execute(f'SELECT {", ".join(columns)} FROM {model._meta.db_table}')
        return cursor.fetchone()


class RpcGuardTests(SimpleTestCase):
    def tearDown(self):
        rpc_client.clear_active_network_mode()
        rpc_client.clear_active_rpc_endpoint_mode()

    @patch('Tome.rpc_client.requests.post')
    def test_public_endpoint_never_receives_private_keys(self, mock_post):
        clients = (rpc_client.RoutedEvrmoreClient(), rpc_client.PublicRpcClient('https://public.example/rpc'))
        calls = (
            ('importprivkey', (SECRET_WIF, 'label', False)),
            ('signmessagewithprivkey', (SECRET_WIF, 'message')),
            ('signrawtransaction', ('00', None, [SECRET_WIF], 'ALL')),
            ('SignRawTransaction', ('00', [], [SECRET_WIF])),
            ('signrawtransactionwithkey', ('00', [SECRET_WIF])),
            ('importmulti', ([{'keys': [SECRET_WIF]}],)),
        )
        for client in clients:
            for method, args in calls:
                with self.subTest(client=type(client).__name__, method=method):
                    with self.assertRaises(rpc_client.KeyExposureError) as raised:
                        getattr(client, method)(*args)
                    self.assertNotIn(SECRET_WIF, str(raised.exception))
                    self.assertIn('Local', str(raised.exception))
        mock_post.assert_not_called()

    @patch('Tome.rpc_client.requests.post')
    def test_public_endpoint_still_serves_calls_without_keys(self, mock_post):
        mock_post.return_value.json.return_value = {'result': 5}
        self.assertEqual(rpc_client.RoutedEvrmoreClient().getblockcount(), 5)
        self.assertEqual(rpc_client.RoutedEvrmoreClient().signrawtransaction('00'), 5)

    @patch('Tome.rpc_client.RoutedEvrmoreClient._get_local_client')
    def test_local_endpoint_may_sign_with_keys(self, mock_local):
        rpc_client.set_active_rpc_endpoint_mode('local')
        rpc_client.RoutedEvrmoreClient().signrawtransaction('00', None, [SECRET_WIF], 'ALL')
        mock_local.return_value.signrawtransaction.assert_called_once()

    @patch('Tome.rpc_client.RoutedEvrmoreClient._get_local_client')
    def test_broadcast_gates(self, mock_local):
        rpc_client.set_active_rpc_endpoint_mode('local')
        client = rpc_client.RoutedEvrmoreClient()
        rpc_client.set_active_network_mode('mainnet')
        for method in ('sendrawtransaction', 'sendtoaddress', 'transferfromaddress', 'issue'):
            with self.subTest(method=method), self.assertRaises(rpc_client.BroadcastBlockedError):
                getattr(client, method)('x')
        client.getblockcount()
        with override_settings(MAINNET_BROADCAST_ENABLED=True):
            client.sendrawtransaction('00')
            with override_settings(CHAIN_BROADCAST_PAUSED=True), self.assertRaises(rpc_client.BroadcastBlockedError):
                client.sendrawtransaction('00')
        rpc_client.set_active_network_mode('testnet')
        client.sendrawtransaction('00')
        self.assertEqual(mock_local.return_value.sendrawtransaction.call_count, 2)

    @patch('Tome.rpc_client.RoutedEvrmoreClient._get_local_client')
    def test_a_paused_broadcast_is_known_not_to_be_sent(self, mock_local):
        rpc_client.set_active_rpc_endpoint_mode('local')
        with override_settings(CHAIN_BROADCAST_PAUSED=True), self.assertRaises(rpc_client.BroadcastBlockedError):
            broadcast_signed_transaction('00')
        mock_local.return_value.sendrawtransaction.assert_not_called()

    @patch('Tome.rpc_client.requests.post')
    def test_direct_mainnet_client_is_gated_even_when_the_thread_is_on_testnet(self, mock_post):
        rpc_client.set_active_network_mode('testnet')
        client = rpc_client.PublicRpcClient(settings.EVRMORE_PUBLIC_RPC_MAINNET_URL)
        with self.assertRaises(rpc_client.BroadcastBlockedError):
            client.sendrawtransaction('00')
        mock_post.assert_not_called()


class NodeKeyImportTests(SimpleTestCase):
    def tearDown(self):
        rpc_client.clear_active_rpc_endpoint_mode()

    @patch('Wallet.node_keys.RPC')
    def test_public_mode_skips_the_import(self, mock_rpc):
        rpc_client.set_active_rpc_endpoint_mode('public')
        self.assertFalse(import_key_to_node(SECRET_WIF, 'EAddress'))
        mock_rpc.importprivkey.assert_not_called()

    @patch('Wallet.node_keys.RPC')
    def test_local_mode_labels_the_key_with_its_address(self, mock_rpc):
        rpc_client.set_active_rpc_endpoint_mode('local')
        self.assertTrue(import_key_to_node(SECRET_WIF, 'EAddress'))
        mock_rpc.importprivkey.assert_called_once_with(SECRET_WIF, 'defitome-EAddress', False)

    @patch('Wallet.node_keys.RPC')
    def test_failed_import_logs_no_secret(self, mock_rpc):
        rpc_client.set_active_rpc_endpoint_mode('local')
        mock_rpc.importprivkey.side_effect = RuntimeError(f'rejected {SECRET_WIF}')
        with self.assertLogs('Wallet.node_keys', 'WARNING') as logs:
            self.assertFalse(import_key_to_node(SECRET_WIF, 'EAddress'))
        self.assertNotIn(SECRET_WIF, ' '.join(logs.output))

    @patch('Tome.rpc_client.requests.post')
    def test_metadata_signing_explains_that_a_local_node_is_needed(self, mock_post):
        rpc_client.set_active_rpc_endpoint_mode('public')
        with self.assertRaisesRegex(AddressMetadataTagError, 'Local'):
            _sign_metadata_message('EAddress', SECRET_WIF, 'message')
        mock_post.assert_not_called()


class WalletCreationTests(TestCase):
    def _create(self, endpoint_mode):
        user = User.objects.create_user('creator', password='testpass123')
        UserProfile.objects.update_or_create(user=user, defaults={'rpc_endpoint_mode': endpoint_mode})
        self.client.force_login(user)
        with patch('Tome.rpc_client.requests.post', side_effect=ConnectionError('no node')) as mock_post, \
                patch('Tome.rpc_client.RoutedEvrmoreClient._get_local_client') as mock_local:
            mock_local.return_value.importprivkey.side_effect = ConnectionError('no node')
            response = self.client.post(reverse('portfolio'), {'wallet_name': 'Mine', 'passphrase': 'extra words'})
        return user, response, mock_post

    def test_wallet_creation_works_without_a_node(self):
        for endpoint_mode in ('public', 'local'):
            with self.subTest(endpoint_mode=endpoint_mode):
                User.objects.filter(username='creator').delete()
                user, response, mock_post = self._create(endpoint_mode)
                self.assertRedirects(response, reverse('portfolio'), fetch_redirect_response=False)
                wallet = UserWallet.objects.get(user=user)
                self.assertEqual(wallet.addresses.count(), 1)
                mock_post.assert_not_called()


class EncryptedFieldTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('owner', password='testpass123')
        self.wallet = UserWallet.objects.create(user=self.user, entropy=SEED, passphrase='extra words')

    def test_database_holds_only_ciphertext(self):
        WalletAddress.objects.create(wallet=self.wallet, address='E1', wif=SECRET_WIF, account=0, index=0)
        SafeTradeCredentials.objects.create(user=self.user, api_key='key', api_secret='secret')
        stored = (
            *raw_values(UserWallet, 'entropy', 'passphrase'),
            *raw_values(WalletAddress, 'wif'),
            *raw_values(SafeTradeCredentials, 'api_key', 'api_secret'),
        )
        for value in stored:
            self.assertTrue(value.startswith(CIPHERTEXT_PREFIX))
        wallet = UserWallet.objects.get()
        self.assertEqual((wallet.entropy, wallet.passphrase), (SEED, 'extra words'))
        self.assertEqual(WalletAddress.objects.get().wif, SECRET_WIF)
        self.assertEqual(SafeTradeCredentials.objects.get().api_secret, 'secret')

    def test_update_paths_encrypt_and_empty_values_stay_empty(self):
        UserWallet.objects.update(passphrase='')
        self.assertEqual(raw_values(UserWallet, 'passphrase'), ('',))
        self.wallet.entropy = 'changed'
        UserWallet.objects.bulk_update([self.wallet], ['entropy'])
        self.assertTrue(raw_values(UserWallet, 'entropy')[0].startswith(CIPHERTEXT_PREFIX))
        self.assertEqual(UserWallet.objects.get().entropy, 'changed')

    def test_secrets_cannot_be_queried_by_value(self):
        with self.assertRaises(FieldError):
            UserWallet.objects.filter(entropy=SEED).exists()

    def test_dumpdata_stays_encrypted_and_loads_back(self):
        dump = serializers.serialize('json', UserWallet.objects.all())
        self.assertNotIn(SEED, dump)
        restored = next(serializers.deserialize('json', dump)).object
        self.assertEqual(restored.entropy, SEED)

    def test_wrong_key_raises_a_clear_error(self):
        with override_settings(WALLET_ENCRYPTION_KEYS=[Fernet.generate_key().decode()]):
            with self.assertRaisesRegex(SecretDecryptionError, 'WALLET_ENCRYPTION_KEYS'):
                UserWallet.objects.get()

    def test_rotation_moves_every_row_to_the_first_key(self):
        old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        with override_settings(WALLET_ENCRYPTION_KEYS=[old]):
            self.wallet.save()
        with override_settings(WALLET_ENCRYPTION_KEYS=[new, old]):
            call_command('rotate_wallet_encryption', stdout=StringIO())
        with override_settings(WALLET_ENCRYPTION_KEYS=[new]):
            self.assertEqual(UserWallet.objects.get().entropy, SEED)
        with override_settings(WALLET_ENCRYPTION_KEYS=[old]):
            before = raw_values(UserWallet, 'entropy')
            with self.assertRaisesRegex(CommandError, 'Nothing was changed'):
                call_command('rotate_wallet_encryption', stdout=StringIO())
            self.assertEqual(raw_values(UserWallet, 'entropy'), before)

    def test_admin_forms_do_not_show_secrets(self):
        SafeTradeCredentials.objects.create(user=self.user, api_key='visible-key', api_secret='visible-secret')
        self.client.force_login(User.objects.create_superuser('root', password='testpass123'))
        for url in (
            reverse('admin:Wallet_userwallet_change', args=[self.wallet.pk]),
            reverse('admin:Wallet_safetradecredentials_change', args=[SafeTradeCredentials.objects.get().pk]),
        ):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 200)
            for secret in (SEED, 'extra words', 'visible-key', 'visible-secret'):
                self.assertNotContains(response, secret)


class SecretMigrationTests(TransactionTestCase):
    before = [('Wallet', '0019_assetcreationrequest')]
    after = [('Wallet', '0021_encrypt_existing_secrets')]

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def _migrate(self, target):
        executor = MigrationExecutor(connection)
        executor.migrate(target)
        return MigrationExecutor(connection).loader.project_state(target).apps

    def test_existing_rows_are_encrypted_and_restored_on_reverse(self):
        apps = self._migrate(self.before)
        user = User.objects.create_user('legacy', password='testpass123')
        wallet = apps.get_model('Wallet', 'UserWallet').objects.create(user_id=user.pk, entropy=SEED, passphrase='')
        apps.get_model('Wallet', 'WalletAddress').objects.create(
            wallet=wallet, address='E1', wif=SECRET_WIF, account=0, index=0,
        )
        apps.get_model('Wallet', 'SafeTradeCredentials').objects.create(
            user_id=user.pk, api_key='key', api_secret='secret',
        )
        self.assertEqual(raw_values(UserWallet, 'entropy', 'passphrase'), (SEED, ''))

        self._migrate(self.after)

        entropy, passphrase = raw_values(UserWallet, 'entropy', 'passphrase')
        self.assertTrue(entropy.startswith(CIPHERTEXT_PREFIX))
        self.assertEqual((decrypt_secret(entropy), passphrase), (SEED, ''))
        self.assertTrue(raw_values(WalletAddress, 'wif')[0].startswith(CIPHERTEXT_PREFIX))
        self.assertEqual(WalletAddress.objects.get().wif, SECRET_WIF)
        self.assertEqual(SafeTradeCredentials.objects.get().api_secret, 'secret')

        self._migrate(self.before)

        self.assertEqual(raw_values(UserWallet, 'entropy'), (SEED,))
        self.assertEqual(raw_values(WalletAddress, 'wif'), (SECRET_WIF,))
        self.assertEqual(raw_values(SafeTradeCredentials, 'api_key', 'api_secret'), ('key', 'secret'))


class DeploymentSettingsTests(SimpleTestCase):
    names = ('DJANGO_SECRET_KEY', 'WALLET_ENCRYPTION_KEYS', 'EVRMORE_AUTH_JWT_SECRET')

    def _load(self, **overrides):
        environment = {**os.environ, 'DJANGO_DEBUG': 'False', **{name: 'configured' for name in self.names}}
        environment.update(overrides)
        return subprocess.run(
            [sys.executable, '-c', (
                'from Tome import settings as s;'
                'print(s.DEBUG, s.SESSION_COOKIE_SECURE, s.CSRF_COOKIE_SECURE, "*" in s.ALLOWED_HOSTS)'
            )],
            cwd=settings.BASE_DIR, env=environment, capture_output=True, text=True,
        )

    def test_each_secret_is_required_outside_development(self):
        for name in self.names:
            with self.subTest(name=name):
                result = self._load(**{name: ''})
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(f'{name} is not set', result.stderr)

    def test_configured_deployment_is_strict(self):
        result = self._load()
        self.assertEqual(result.stdout.split(), ['False', 'True', 'True', 'False'], result.stderr)

    def test_development_needs_no_secrets(self):
        result = self._load(DJANGO_DEBUG='True', **{name: '' for name in self.names})
        self.assertEqual(result.stdout.split(), ['True', 'False', 'False', 'False'], result.stderr)
