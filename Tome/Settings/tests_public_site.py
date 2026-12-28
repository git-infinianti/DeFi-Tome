import importlib.util
from unittest import mock

from cryptography.fernet import Fernet
from django.conf import settings
from django.test import SimpleTestCase


def load_script():
    path = settings.PROJECT_ROOT / 'scripts' / 'public_site.py'
    spec = importlib.util.spec_from_file_location('public_site', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PublicSiteSettingsTests(SimpleTestCase):
    def setUp(self):
        self.script = load_script()
        self.old_key = Fernet.generate_key().decode()

    def test_development_secrets_are_replaced_and_the_wallet_key_is_kept(self):
        changes = self.script.missing_secrets({'DJANGO_SECRET_KEY': ''}, self.old_key)

        self.assertGreater(len(changes['DJANGO_SECRET_KEY']), 50)
        new_key, kept_key = changes['WALLET_ENCRYPTION_KEYS'].split(',')
        self.assertEqual(kept_key, self.old_key)
        self.assertNotEqual(new_key, self.old_key)

    def test_secrets_that_are_already_set_are_left_alone(self):
        current = {
            'DJANGO_SECRET_KEY': 'mine', 'EVRMORE_AUTH_JWT_SECRET': 'mine', 'WALLET_ENCRYPTION_KEYS': self.old_key,
        }
        self.assertEqual(self.script.missing_secrets(current, self.old_key), {})

    def test_public_settings_keep_the_domains_already_allowed(self):
        changes = self.script.public_settings(
            {'DJANGO_ALLOWED_HOSTS': 'localhost, www.other.example,*'}, 'tome.example',
        )
        self.assertEqual(changes['DJANGO_DEBUG'], 'False')
        self.assertEqual(changes['DJANGO_ALLOWED_HOSTS'], 'tome.example,localhost,127.0.0.1,www.other.example')
        self.assertEqual(changes['DJANGO_CSRF_TRUSTED_ORIGINS'], 'https://tome.example')

    def test_other_lines_of_the_env_file_survive(self):
        text = '# note\nDJANGO_DEBUG=True\nRPC_TESTNET_USER=me\nDJANGO_DEBUG=True\n'
        written = self.script.write_settings(text, {'DJANGO_DEBUG': 'False', 'NEW': 'a=b'})
        self.assertIn('# note\nDJANGO_DEBUG=False\nRPC_TESTNET_USER=me\n', written)
        self.assertEqual(self.script.read_settings(written), {
            'DJANGO_DEBUG': 'False', 'RPC_TESTNET_USER': 'me', 'NEW': 'a=b',
        })

    def test_only_a_plain_domain_name_is_accepted(self):
        for host, valid in (('defitome.com', True), ('https://defitome.com', False), ('a b.com', False), ('com', False)):
            self.assertEqual(bool(self.script.HOST_PATTERN.fullmatch(host)), valid, host)

    def test_a_missing_package_stops_the_script_before_it_changes_anything(self):
        find_spec = importlib.util.find_spec
        with (
            mock.patch('sys.argv', ['public_site.py', 'tome.example']),
            mock.patch('importlib.util.find_spec', lambda name: None if name == 'waitress' else find_spec(name)),
            mock.patch.object(self.script, 'prepare') as prepare,
            self.assertRaisesRegex(SystemExit, 'Nothing was changed.*waitress'),
        ):
            self.script.main()
        prepare.assert_not_called()
