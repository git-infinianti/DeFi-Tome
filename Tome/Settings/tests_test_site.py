import importlib.util
import json
import os
import sqlite3
import ssl
import subprocess
import sys
import tempfile
from datetime import timedelta
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import certifi
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase, override_settings
from django.utils import timezone

from Tome.certificates import ensure_authorities

STATUS = 'Settings.management.commands.site_status'


def load_deploy_script(name):
    path = settings.PROJECT_ROOT / 'deploy' / f'{name}.py'
    spec = importlib.util.spec_from_file_location(f'deploy_{name}', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class SiteStatusTests(TestCase):
    def node_check(self, blocks, headers, peers):
        output = StringIO()
        with patch(f'{STATUS}.RPC') as rpc:
            rpc.getblockchaininfo.return_value = {'blocks': blocks, 'headers': headers}
            rpc.getnetworkinfo.return_value = {'connections': peers}
            call_command('site_status', '--synced', stdout=output)
        return output.getvalue()

    def test_a_node_level_with_its_peers_is_ready(self):
        self.assertIn('up to date', self.node_check(1000, 1000, 3))

    def test_scheduled_jobs_wait_for_a_node_that_is_not_ready(self):
        for case in ((10, 1000, 3), (0, 0, 3), (1000, 1000, 0)):
            with self.subTest(case), self.assertRaises(CommandError):
                self.node_check(*case)

    def test_status_reports_a_node_and_ipfs_that_do_not_answer(self):
        output = StringIO()
        with (
            patch(f'{STATUS}.RPC') as rpc,
            patch(f'{STATUS}.requests.post', side_effect=ConnectionError),
        ):
            rpc.getblockchaininfo.side_effect = ConnectionError
            call_command('site_status', stdout=output)
        self.assertIn('[--] Testnet node', output.getvalue())
        self.assertIn('[--] IPFS', output.getvalue())
        self.assertIn('[--] Other copies: off', output.getvalue())

    @override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
    def test_status_says_what_copies_share(self):
        from DeFi import shared_swaps
        from Lightning import nostr, relays
        from Lightning.models import WorkerState
        from Settings.management.commands.site_status import sharing_report

        def note(key, network, **more):
            return nostr.make_event(
                key, shared_swaps.KIND_SWAP, json.dumps({'network': network, **more}), [['t', shared_swaps.TOPIC]],
            )
        self.assertIn('worker is not running', sharing_report('testnet')[1])
        WorkerState.objects.create(name='main', held_until=timezone.now() + timedelta(seconds=30))
        with patch('Lightning.relays.exchange', return_value=relays.Exchange()):
            self.assertEqual(sharing_report('testnet'), (False, 'no answer from wss://relay.invalid'))
        other = nostr.new_key()
        events = [
            note(shared_swaps.site_key(), 'testnet'), note(other, 'testnet'), note(other, 'testnet', x=1), note(other, 'mainnet'),
            note(other, 'testnet', ended=True),
        ]
        with patch('Lightning.relays.exchange', return_value=relays.Exchange(events, set(), {'wss://relay.invalid'})):
            is_ready, text = sharing_report('testnet')
        self.assertTrue(is_ready)
        self.assertIn('sent from here: 1 swap; from 1 other copy on Testnet: 2 swaps; 1 more on the other network', text)


class DeployScriptTests(SimpleTestCase):
    def test_docker_always_shares_with_other_copies(self):
        text = (settings.PROJECT_ROOT / 'deploy' / 'compose.yaml').read_text()
        service = text.split('\n  sharing:\n')[1].split('\n\n')[0]
        self.assertIn('run_lightning', service)
        self.assertNotIn('profiles', service)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_setup_never_replaces_existing_secrets(self):
        setup = load_deploy_script('setup')
        with patch.object(setup, 'HERE', self.folder), patch('builtins.print'):
            setup.main()
            first = (self.folder / '.env').read_text()
            setup.main()
        self.assertEqual((self.folder / '.env').read_text(), first)
        self.assertRegex(first, r'WALLET_ENCRYPTION_KEYS=[\w-]{43}=\n')

    def test_jobs_run_beside_a_site_without_docker(self):
        jobs = load_deploy_script('jobs')
        source, log = self.folder / 'db.sqlite3', self.folder / 'jobs.log'
        with sqlite3.connect(source) as connection:
            connection.execute('CREATE TABLE wallets (name TEXT)')
        done = []

        def stop(_seconds):
            # The first wait ends the first round, and the jobs go on in the second.
            if len(done) == 3:
                raise SystemExit
        def manage(*command):
            done.append(command)
            return False, 'no node'
        with patch.object(jobs.time, 'sleep', stop), patch.object(jobs, 'manage', manage):
            jobs.start_beside_site([source], self.folder / 'backups', log).join(10)
        self.assertEqual(done, [
            *[('site_status', '--synced', '--network', name) for name in ('testnet', 'mainnet')],
            # Staff hear of trouble even while no node is ready.
            ('check_alerts',),
        ])
        self.assertIn('waiting for the mainnet node: no node', log.read_text())
        copies = list((self.folder / 'backups').glob('*/db.sqlite3'))
        self.assertEqual(len(copies), 1)
        self.assertEqual(copies[0].parent.stat().st_mode & 0o77, 0)

    def test_backup_copies_data_and_drops_only_the_oldest_days(self):
        jobs = load_deploy_script('jobs')
        source = self.folder / 'db.sqlite3'
        with sqlite3.connect(source) as connection:
            connection.execute('CREATE TABLE wallets (name TEXT)')
            connection.execute("INSERT INTO wallets VALUES ('kept')")
        backups = self.folder / 'backups'
        for day in range(1, 16):
            (backups / f'2020-01-{day:02}').mkdir(parents=True)

        with patch('builtins.print'):
            jobs.back_up([source, self.folder / 'missing.db'], backups)

        folders = sorted(path.name for path in backups.iterdir())
        self.assertEqual(len(folders), jobs.KEEP_DAYS)
        self.assertEqual(folders[0], '2020-01-03')
        with sqlite3.connect(backups / folders[-1] / 'db.sqlite3') as copy:
            self.assertEqual(copy.execute('SELECT name FROM wallets').fetchall(), [('kept',)])

    def test_docker_starts_the_bot_by_name_after_the_site(self):
        text = (settings.PROJECT_ROOT / 'deploy' / 'compose.yaml').read_text()
        service = text.split('\n  bot:\n')[1].split('\n\n')[0]
        self.assertIn('Evrmore-Bot.git#main', service)
        # Without a profile the first "up" builds the bot too, and a failed download stops the site.
        self.assertIn('profiles: [started-by-name]', service)
        for name in ('test-site.sh', 'test-site.cmd'):
            script = (settings.PROJECT_ROOT / name).read_text()
            with self.subTest(name):
                site = script.index('up -d --build --remove-orphans')
                if name.endswith('.cmd'):
                    self.assertLess(site, script.index('build bot'))
                self.assertLess(script.index('build bot'), script.index('up -d --no-build --pull never bot'))

    def test_docker_can_switch_real_coins_off_in_its_env_file(self):
        text = (settings.PROJECT_ROOT / 'deploy' / 'compose.yaml').read_text()
        self.assertIn('MAINNET_BROADCAST_ENABLED: ${MAINNET_BROADCAST_ENABLED:-True}', text)
        self.assertIn('\nMAINNET_BROADCAST_ENABLED=True\n', load_deploy_script('setup').TEMPLATE)

    def test_docker_passes_the_email_settings_on(self):
        text = (settings.PROJECT_ROOT / 'deploy' / 'compose.yaml').read_text()
        for name in (
            'EMAIL_BACKEND', 'EMAIL_HOST', 'EMAIL_PORT', 'EMAIL_USE_TLS', 'EMAIL_USE_SSL',
            'EMAIL_HOST_USER', 'EMAIL_HOST_PASSWORD', 'DEFAULT_FROM_EMAIL',
        ):
            self.assertIn(f'    {name}: ${{{name}:-', text)
        self.assertIn('\nEMAIL_HOST_USER=\nEMAIL_HOST_PASSWORD=\n', load_deploy_script('setup').TEMPLATE)

    def test_emails_are_sent_once_an_account_is_set(self):
        def loaded(**given):
            names = ('EMAIL_BACKEND', 'EMAIL_HOST_USER', 'EMAIL_HOST_PASSWORD', 'DEFAULT_FROM_EMAIL')
            code = 'from Tome import settings as s; print(s.EMAIL_BACKEND, s.DEFAULT_FROM_EMAIL, s.EMAIL_HOST_PASSWORD)'
            done = subprocess.run(
                [sys.executable, '-c', code], cwd=settings.BASE_DIR, capture_output=True, text=True, check=True,
                env={**os.environ, 'PYTHONUTF8': '1', 'DJANGO_DEBUG': 'True', **dict.fromkeys(names, ''), **given},
            )
            return done.stdout.split()[:3]
        account = {'EMAIL_HOST_USER': 'me@example.com', 'EMAIL_HOST_PASSWORD': 'secret'}
        console = 'django.core.mail.backends.console.EmailBackend'
        ours = 'Settings.mail.EmailBackend'
        self.assertEqual(loaded(), [console, 'no-reply@defitome.com'])
        self.assertEqual(loaded(EMAIL_HOST_USER='me@example.com')[0], console)
        self.assertEqual(loaded(**account), [ours, 'me@example.com', 'secret'])
        self.assertEqual(loaded(**account, EMAIL_BACKEND=console)[0], console)
        self.assertEqual(loaded(**account, EMAIL_BACKEND='django.core.mail.backends.smtp.EmailBackend')[0], ours)
        spaced = {**account, 'EMAIL_HOST': 'smtp.gmail.com', 'EMAIL_HOST_PASSWORD': 'abcd efgh\u00a0ijkl mnop'}
        self.assertEqual(loaded(**spaced)[2], 'abcdefghijklmnop')
        self.assertEqual(loaded(**account, DEFAULT_FROM_EMAIL='hi@example.com')[1], 'hi@example.com')


class CertificateTests(SimpleTestCase):
    def test_python_without_authorities_gets_those_of_certifi(self):
        without = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        with patch.dict(os.environ), patch('ssl.create_default_context', return_value=without):
            os.environ.pop('SSL_CERT_FILE', None)
            ensure_authorities()
            self.assertEqual(os.environ['SSL_CERT_FILE'], certifi.where())
            os.environ['SSL_CERT_FILE'] = '/my/own.pem'
            ensure_authorities()
            self.assertEqual(os.environ['SSL_CERT_FILE'], '/my/own.pem')

    def test_authorities_of_the_computer_are_left_alone(self):
        own = ssl.create_default_context(cafile=certifi.where())
        with patch.dict(os.environ), patch('ssl.create_default_context', return_value=own):
            os.environ.pop('SSL_CERT_FILE', None)
            ensure_authorities()
            self.assertNotIn('SSL_CERT_FILE', os.environ)
