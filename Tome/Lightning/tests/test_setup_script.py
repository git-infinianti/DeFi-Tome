import hashlib
import importlib.util
import io
import os
import tarfile
import tempfile
import zipfile
from pathlib import Path
from unittest import mock

from django.conf import settings
from django.test import SimpleTestCase


def load_script():
    path = settings.PROJECT_ROOT / 'scripts' / 'setup_lightning.py'
    spec = importlib.util.spec_from_file_location('setup_lightning', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def sha256(data):
    return hashlib.sha256(data).hexdigest()


class SetupScriptTestCase(SimpleTestCase):
    def setUp(self):
        self.script = load_script()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for patcher in (
            mock.patch.object(self.script, 'ROOT', self.folder),
            mock.patch.object(self.script, 'ENV_FILE', self.folder / '.env'),
            mock.patch.object(self.script, 'home', lambda: self.folder / 'home'),
            mock.patch('builtins.print'),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)


class EnvFileTests(SetupScriptTestCase):
    OLD = (
        b'\xef\xbb\xbf# mine\r\nWALLET_ENCRYPTION_KEYS="a=b#c"\r\n\r\n  ODD = 1 \r\n'
        b'LIGHTNING_LND_URL=old\r\nBYTES=\xff\xfe\x0b\r\nLIGHTNING_LND_URL=older\r\nLAST=x'
    )

    def test_only_the_lightning_lines_change(self):
        new = self.script.edit_env(self.OLD, {'LIGHTNING_LND_URL': 'new', 'EVRLIGHT_RELAYS': 'wss://r'})
        self.assertEqual(
            new,
            b'\xef\xbb\xbf# mine\r\nWALLET_ENCRYPTION_KEYS="a=b#c"\r\n\r\n  ODD = 1 \r\n'
            b'LIGHTNING_LND_URL=new\r\nBYTES=\xff\xfe\x0b\r\nLAST=x\r\n'
            b'\r\n# Added by scripts/setup_lightning.py\r\nEVRLIGHT_RELAYS=wss://r\r\n',
        )

    def test_a_commented_example_is_not_a_setting(self):
        data = b'# LIGHTNING_LND_URL=example\n'
        self.assertEqual(self.script.read_env(data), {})
        self.assertTrue(self.script.edit_env(data, {'LIGHTNING_LND_URL': 'x'}).startswith(data))

    def test_other_settings_and_line_breaks_are_refused(self):
        for changes in ({'DJANGO_SECRET_KEY': 'x'}, {'LIGHTNING_LND_URL': 'x\nDJANGO_DEBUG=True'}):
            with self.subTest(changes), self.assertRaises(ValueError):
                self.script.edit_env(b'', changes)

    def test_saving_keeps_a_private_copy_and_does_nothing_the_second_time(self):
        self.script.ENV_FILE.write_bytes(self.OLD)
        for _ in range(2):
            self.script.save_env({'LIGHTNING_LND_URL': 'new'})
        copies = list((self.folder / 'backups').glob('*/env'))
        self.assertEqual([copy.read_bytes() for copy in copies], [self.OLD])
        self.assertEqual(self.script.current_env()['LIGHTNING_LND_URL'], 'new')
        if os.name != 'nt':
            for path in (copies[0], self.script.ENV_FILE):
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)

    def test_a_missing_env_file_starts_from_the_example(self):
        (self.folder / '.env.example').write_text('DJANGO_DEBUG=True\nLIGHTNING_LND_URL=\n')
        self.script.save_env({'LIGHTNING_LND_URL': 'new'})
        self.assertEqual(self.script.ENV_FILE.read_text(), 'DJANGO_DEBUG=True\nLIGHTNING_LND_URL=new\n')

    def test_sharing_is_left_alone_unless_asked_for(self):
        self.assertIsNone(self.script.relay_setting(None))
        self.assertEqual(self.script.relay_setting(['off']), 'off')
        self.assertEqual(self.script.relay_setting(['wss://a.example', 'wss://b.example/x']),
                         'wss://a.example,wss://b.example/x')
        for bad in ('ws://a.example', 'https://a.example', 'wss://a.example,b', 'wss://a.example/ x'):
            with self.subTest(bad), self.assertRaises(self.script.SetupError):
                self.script.relay_setting([bad])


class DownloadTests(SetupScriptTestCase):
    def test_each_computer_gets_its_own_download(self):
        for system, machine, name in (
            ('Darwin', 'arm64', 'darwin-arm64'), ('Darwin', 'x86_64', 'darwin-amd64'),
            ('Windows', 'AMD64', 'windows-amd64'), ('Linux', 'x86_64', 'linux-amd64'),
            ('Linux', 'aarch64', 'linux-arm64'),
        ):
            with self.subTest(name):
                archive, *hashes = self.script.release_for(system, machine)
                self.assertTrue(archive.startswith(f'lnd-{name}-v'))
                self.assertEqual([len(value) for value in hashes], [64, 64, 64])
        for system, machine in (('Linux', 'armv7l'), ('Windows', 'ARM64'), ('FreeBSD', 'amd64')):
            with self.subTest(system), self.assertRaises(self.script.SetupError):
                self.script.release_for(system, machine)

    def test_a_download_with_another_checksum_is_deleted(self):
        target = self.folder / 'lnd.tar.gz'
        with (
            mock.patch.object(self.script.urllib.request, 'urlopen', return_value=io.BytesIO(b'changed')),
            self.assertRaisesMessage(self.script.SetupError, 'checksum'),
        ):
            self.script.download('https://example.com', target, sha256(b'original'))
        self.assertFalse(target.exists())

    def archives(self, name, data, link=False):
        """Return the same entry as a tar and as a zip. A link exists only in the tar."""
        tar = self.folder / 'a.tar.gz'
        with tarfile.open(tar, 'w:gz') as file:
            for path in ('../escaped', name):
                member = tarfile.TarInfo(path)
                if link and path == name:
                    member.type, member.linkname = tarfile.SYMTYPE, '/etc/passwd'
                    file.addfile(member)
                else:
                    member.size = len(data)
                    file.addfile(member, io.BytesIO(data))
        yield tar
        if not link:
            packed = self.folder / 'a.zip'
            with zipfile.ZipFile(packed, 'w') as file:
                file.writestr('../escaped', data)
                file.writestr(name, data)
            yield packed

    def test_only_the_wanted_file_leaves_the_archive(self):
        for archive in self.archives('top/lnd', b'program'):
            with self.subTest(archive.name):
                target = self.folder / f'{archive.name}-out' / 'bin'
                target.mkdir(parents=True)
                self.script.extract(archive, {'top/lnd': ('lnd', sha256(b'program'))}, target)
                self.assertEqual([path.name for path in target.iterdir()], ['lnd'])
                self.assertEqual((target / 'lnd').read_bytes(), b'program')
                self.assertEqual([path.name for path in target.parent.iterdir()], ['bin'])

    def test_a_changed_program_or_a_link_is_not_installed(self):
        target = self.folder / 'bin'
        target.mkdir()
        (target / 'lnd').write_bytes(b'working')
        cases = [*self.archives('top/lnd', b'changed'), *self.archives('top/lnd', b'', link=True)]
        for archive in cases:
            with self.subTest(archive.name), self.assertRaises(self.script.SetupError):
                self.script.extract(archive, {'top/lnd': ('lnd', sha256(b'program'))}, target)
        self.assertEqual((target / 'lnd').read_bytes(), b'working')
        self.assertEqual([path.name for path in target.iterdir()], ['lnd'])


class NodeTests(SetupScriptTestCase):
    def test_a_node_on_another_network_is_not_used(self):
        for wanted, found in (('signet', 'mainnet'), ('mainnet', 'signet')):
            node = self.script.Node(wanted)
            with (
                mock.patch.object(node, 'get', return_value={'chains': [{'network': found}]}),
                self.assertRaises(self.script.SetupError),
            ):
                node.info()

    def test_real_bitcoin_has_its_own_node_and_has_to_be_named_each_time(self):
        test, real = self.script.Node('signet'), self.script.Node('mainnet')
        test.configure()
        real.configure()
        self.assertNotEqual(test.folder, real.folder)
        self.assertNotEqual(test.url, real.url)
        text = real.config.read_text()
        self.assertIn('bitcoin.mainnet=true', text)
        self.assertIn('fee.url=https://', text)
        self.assertFalse(set(self.script.own_settings(test)) & set(self.script.own_settings(real)))
        (self.folder / 'home' / 'network').write_text('mainnet')
        self.assertEqual(self.script.chosen_network(None), 'signet')

    def test_start_and_stop_handle_both_nodes(self):
        test, real = self.script.Node('signet'), self.script.Node('mainnet')
        for node in (test, real):
            node.configure()
        for arguments, networks in (
            (['start'], ['signet', 'mainnet']), (['stop'], ['signet', 'mainnet']), (['status'], ['signet']),
            (['start', '--network', 'mainnet'], ['mainnet']),
        ):
            seen = []
            with mock.patch.dict(self.script.COMMANDS, {arguments[0]: lambda node, args: seen.append(node.network)}):
                self.script.main(arguments)
            self.assertEqual(seen, networks)

    def test_setting_up_real_bitcoin_asks_first(self):
        with (
            mock.patch.object(self.script, 'install_packages'),
            mock.patch.object(self.script, 'install_lnd') as install,
            mock.patch('builtins.input', return_value=''),
            self.assertRaises(SystemExit),
        ):
            self.script.main(['--network', 'mainnet'])
        install.assert_not_called()

    def test_opening_a_channel_costs_what_the_network_asks(self):
        real = self.script.Node('mainnet')
        for per_thousand, rate in ((250, 2), (2500, 10), (2501, 11)):
            with mock.patch.object(real, 'call', return_value={'sat_per_kw': str(per_thousand)}):
                self.assertEqual(self.script.opening_rate(real), rate)
        with (
            mock.patch.object(real, 'call', return_value={'sat_per_kw': '60000'}),
            self.assertRaisesMessage(self.script.SetupError, 'unusually high'),
        ):
            self.script.opening_rate(real)
        with (
            mock.patch.object(real, 'call', return_value={'sat_per_kw': '253', 'min_relay_fee_sat_per_kw': '0'}),
            self.assertRaisesMessage(self.script.SetupError, 'cannot reach its source of network fees'),
        ):
            self.script.opening_rate(real)

    def test_the_node_listens_on_this_computer_only(self):
        node = self.script.Node('signet')
        node.configure()
        text = node.config.read_text()
        listening = [line for line in text.splitlines() if 'listen=' in line]
        self.assertEqual(len(listening), 3)
        self.assertTrue(all('=127.0.0.1:' in line for line in listening))
        self.assertIn('bitcoin.signet=true', text)
        self.assertNotIn('mainnet', text)

    def test_running_the_setup_again_keeps_the_password_and_settings(self):
        node = self.script.Node('signet')
        node.configure()
        before = node.password.read_bytes(), node.config.read_bytes()
        node.configure()
        self.assertEqual((node.password.read_bytes(), node.config.read_bytes()), before)

    def test_a_wallet_without_its_password_is_not_touched(self):
        node = self.script.Node('signet')
        node.data.mkdir(parents=True)
        (node.data / 'wallet.db').write_bytes(b'wallet')
        with self.assertRaisesMessage(self.script.SetupError, 'password file'):
            node.configure()
        self.assertFalse(node.password.exists())

    def test_another_node_in_use_is_kept_unless_the_owner_agrees(self):
        self.script.ENV_FILE.write_text('LIGHTNING_LND_URL=https://mine.example:8080\n')
        with (
            mock.patch.object(self.script, 'install_packages'),
            mock.patch.object(self.script, 'install_lnd') as install,
            mock.patch('builtins.input', return_value='no'),
            self.assertRaises(SystemExit),
        ):
            self.script.main([])
        install.assert_not_called()
        self.assertEqual(self.script.ENV_FILE.read_text(), 'LIGHTNING_LND_URL=https://mine.example:8080\n')

    def test_a_channel_is_opened_only_after_a_yes(self):
        peer = f'02{"ab" * 32}@node.example:9735'
        with (
            mock.patch.object(self.script.Node, 'info', return_value={'synced_to_chain': True}),
            mock.patch.object(self.script.Node, 'call') as call,
            mock.patch('builtins.input', return_value='') as question,
            self.assertRaisesMessage(SystemExit, 'Nothing was opened'),
        ):
            self.script.main(['open', peer, '--sats', '200000', '--give', '100000'])
        question.assert_called_once()
        call.assert_not_called()

    def test_a_channel_leaves_enough_for_sellers(self):
        node = self.script.Node('signet')
        with (
            mock.patch.object(node, 'get', return_value={'confirmed_balance': '100000'}),
            mock.patch.object(self.script, 'owed_to_sellers', return_value=30_000) as owed,
        ):
            self.script.keep_for_sellers(node, 70_000)
            with self.assertRaisesMessage(self.script.SetupError, 'owes 30,000 sats'):
                self.script.keep_for_sellers(node, 70_001)
            for nothing in (0, None):
                owed.return_value = nothing
                self.script.keep_for_sellers(node, 100_000)

    def test_peer_addresses(self):
        key = '02' + 'AB' * 32
        self.assertEqual(self.script.parse_peer(f'{key}@[::1]:9735'), (key.lower(), '[::1]:9735'))
        for bad in (key, f'{key}@host', f'{key}@host:70000', f'04{"ab" * 32}@host:9735', f'{key}@a/b:1'):
            with self.subTest(bad), self.assertRaises(self.script.SetupError):
                self.script.parse_peer(bad)
