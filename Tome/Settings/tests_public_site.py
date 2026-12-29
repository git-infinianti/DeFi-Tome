import importlib.util
import sys
import tempfile
import time
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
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


class TunnelTests(SimpleTestCase):
    def setUp(self):
        self.script = load_script()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.script.ENV_FILE = self.folder / '.env'
        self.script.TUNNEL_LOG = self.folder / 'tunnel.log'

    def run_tunnel(self, code, until):
        """Run Python code in place of cloudflared until the output contains some text."""
        tunnel = self.script.Tunnel('cloudflared', 'the-token', 'tome.example')
        tunnel.command = [sys.executable, '-u', '-c', code]
        output = StringIO()
        with redirect_stdout(output):
            tunnel.start()
            try:
                deadline = time.monotonic() + 20
                while until not in output.getvalue() and time.monotonic() < deadline:
                    time.sleep(0.02)
            finally:
                tunnel.stop()
        self.assertIn(until, output.getvalue())
        return tunnel

    def test_the_tunnel_gets_the_token_and_stops_with_the_site(self):
        tunnel = self.run_tunnel(
            'import os, time; assert os.environ["TUNNEL_TOKEN"] == "the-token"; '
            'print("INF Registered tunnel connection"); time.sleep(60)',
            'The tunnel is connected. Open https://tome.example',
        )
        self.assertIsNotNone(tunnel.process.wait(timeout=5))

    def test_a_tunnel_that_stops_is_started_again(self):
        self.run_tunnel('print("ERR no such host")', 'Trying again in 5 seconds')
        self.assertIn('no such host', self.script.TUNNEL_LOG.read_text())

    def test_a_rejected_token_is_not_tried_again(self):
        tunnel = self.run_tunnel('print("Provided Tunnel token is not valid.")', 'rejects CLOUDFLARE_TUNNEL_TOKEN')
        self.assertTrue(tunnel.stopping.is_set())

    def test_the_site_runs_without_a_tunnel_when_the_token_or_program_is_missing(self):
        with redirect_stdout(StringIO()) as output:
            self.assertIsNone(self.script.make_tunnel('tome.example'))
            self.script.ENV_FILE.write_text('CLOUDFLARE_TUNNEL_TOKEN="abc"\n')
            with mock.patch.object(self.script, 'find_cloudflared', return_value=None):
                self.assertIsNone(self.script.make_tunnel('tome.example'))
        self.assertIn('CLOUDFLARE_TUNNEL_TOKEN is not in .env', output.getvalue())
        self.assertIn('brew install cloudflared', output.getvalue())
        with mock.patch.object(self.script, 'find_cloudflared', return_value='/bin/cloudflared'):
            tunnel = self.script.make_tunnel('tome.example')
        self.assertEqual(tunnel.environment['TUNNEL_TOKEN'], 'abc')
        self.assertNotIn('abc', tunnel.command)
