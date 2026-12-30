import importlib.util
import sqlite3
import tempfile
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase, TestCase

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


class DeployScriptTests(SimpleTestCase):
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
            if len(done) == 2:
                raise SystemExit
        def manage(*command):
            done.append(command)
            return False, 'no node'
        with patch.object(jobs.time, 'sleep', stop), patch.object(jobs, 'manage', manage):
            jobs.start_beside_site([source], self.folder / 'backups', log).join(10)
        self.assertEqual(done, [('site_status', '--synced', '--network', name) for name in ('testnet', 'mainnet')])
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
