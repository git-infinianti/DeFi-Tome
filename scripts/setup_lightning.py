#!/usr/bin/env python3
"""Set up a Lightning node for DeFi Tome on this computer.

    python scripts/setup_lightning.py                      with test bitcoin, for testnet
    python scripts/setup_lightning.py --network mainnet    with REAL bitcoin, for mainnet

It installs LND (the Lightning node program) into ~/.defitome/lightning, creates its wallet and
fills in the LIGHTNING_ lines of .env. Running it again is safe: it only adds what is missing and
never replaces a wallet. Guide: .github/docs/LIGHTNING.md

    start, stop      run or stop the node, for example after the computer restarted
    status           is it up to date, and how much can it receive?
    address          where to send bitcoin for the node itself
    connect PEER     connect to another node, written as key@host:port
    open PEER        open a channel (asks first): --sats 200000 --give 100000
    check            test each part and say what is wrong

The two nodes are separate and can run side by side. "start" and "stop" handle both. Everything
else is about the test node unless --network mainnet is given.
"""

import argparse
import base64
import binascii
import hashlib
import http.client
import importlib.metadata
import json
import os
import platform
import re
import secrets
import signal
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.error
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / '.env'
VERSION = 'v0.21.8-beta'
DOWNLOAD = f'https://github.com/lightningnetwork/lnd/releases/download/{VERSION}'
MAX_ARCHIVE = 150 * 1024 * 1024
MAX_PROGRAM = 300 * 1024 * 1024
# From manifest-v0.21.8-beta.txt of the release, whose signature by roasbeef was checked:
# (archive, SHA-256 of the archive, of lnd, of lncli)
RELEASES = {
    ('darwin', 'arm64'): (
        f'lnd-darwin-arm64-{VERSION}.tar.gz',
        '7285680ddda27e6c640b4608d2ec089a1690ba6fd2cafa98e2a0964c4f0b2024',
        '2514858006895be097e64c508edb401996918405569cc9ad9f64b025964e9362',
        '7218852ab2d70ab551c6a3fc79bd251c0e8012d19106416625dadfa88df24220',
    ),
    ('darwin', 'amd64'): (
        f'lnd-darwin-amd64-{VERSION}.tar.gz',
        '8074ff97f4f6ff3a8ec9c7b48300ccad9c7a0c7000f1924816b4ca9aec2fa952',
        'c415c88710099310222f5d48a65c2fa2cc1d720ef82a8742b68a70f9c60375de',
        '15799c6d39c653b048e47dfbab41f14a24c407819e216bde012f4a5942d0d77e',
    ),
    ('windows', 'amd64'): (
        f'lnd-windows-amd64-{VERSION}.zip',
        '5da4ec92aa9aaa5a1ff8a48e11866dcc8b5e470c87576c34594bc08890e0e785',
        '60e6f35365239821c19acb5297de5fa2d3d7a744624452c553714c8183e706aa',
        '5b705e328295ee76bf62b3ac580d5082ae6c7be1221735540b66326accf22167',
    ),
    ('linux', 'amd64'): (
        f'lnd-linux-amd64-{VERSION}.tar.gz',
        '4910a14801e10164ca2ea67f5935e2486874331d56bbd0638a68c6158a8e82c9',
        'daa1a6c0c1c83fd48cc6f283b39ce6882828ecb00205dd03ecd3c539545677e8',
        '5674a245ff3a3a0edca1483689222bdd3d013c09870c1cf08e875341808a7f2d',
    ),
    ('linux', 'arm64'): (
        f'lnd-linux-arm64-{VERSION}.tar.gz',
        'ff7dc069a0b04f20163fa8c5201753684403c31fa62426f0999f5bc115153bc1',
        '4bf72f4161dc4c863b21638fd51f627c5b9006f8e345c7b914906a92c09e3cea',
        '56aa997a043582c9b0ea16e3f76f7b6d8ad3f30cebe7e389eff1cea3491b9414',
    ),
}
# The test networks. Real bitcoin is only used when --network mainnet is given.
FAUCETS = {
    'signet': ('https://signetfaucet.com', 'https://signet257.bublina.eu.org', 'https://faucet.coinbin.org'),
    'testnet4': ('https://mempool.space/testnet4/faucet', 'https://coinfaucet.eu/en/btc-testnet4/'),
    'testnet': ('https://coinfaucet.eu/en/btc-testnet/',),
}
DEFAULT_NETWORK = 'signet'
REAL = 'mainnet'
NETWORKS = (*FAUCETS, REAL)
# The light client can't tell what a transaction costs, so on the main network LND needs a place to ask.
# This one is in LND's own example settings.
FEE_SOURCE = 'https://nodes.lightning.computer/fees/v1/btc-fee-estimates.json'
# Nodes to ask about the rest of the network when this node knows nobody. Connecting moves no
# money. On signet, LND was seen to find no nodes by itself. The first is in the Lightning Labs guide.
FIRST_PEERS = {
    'signet': (
        '022b9e44b3a8093d9512b61f5f83a72d5634201efc49718efd34f2ee851b3afa8e@50.112.25.211:9735',
        '02d37dd04cd27c141708e883e622583792e59de8c93c24c13e5df31fd6aa942102@45.94.168.5:9731',
        '03c3cb5270df8fdb7c8cbe496430871718cc78e8b781c99a30a921a6743c3e07eb@34.138.240.132:9735',
    ),
}
# The packages of requirements.txt that the Lightning pages use directly.
PACKAGES = (
    'Django', 'python-decouple', 'cryptography', 'coincurve', 'base58', 'pycryptodome', 'certifi', 'qrcode',
    'websocket-client',
)
# Enough to be paid. A program with this key cannot spend anything from the node.
PERMISSIONS = (('invoices', 'read'), ('invoices', 'write'), ('info', 'read'))
# For the bitcoin on the Wallet page: watch people's addresses and pass on what they signed.
# Single calls instead of whole groups, because the group for watching could also spend.
WALLET_CALLS = (
    '/walletrpc.WalletKit/ImportPublicKey', '/walletrpc.WalletKit/ListUnspent',
    '/walletrpc.WalletKit/PublishTransaction', '/lnrpc.Lightning/GetTransactions', '/lnrpc.Lightning/GetInfo',
    '/walletrpc.WalletKit/EstimateFee', '/lnrpc.Lightning/NewAddress', '/lnrpc.Lightning/WalletBalance', '/lnrpc.Lightning/ListChannels',
)
# Pays sellers what the node received for them. Kept apart, because this one can spend the node's coins.
PAYOUT_CALLS = ('/walletrpc.WalletKit/FundPsbt', '/walletrpc.WalletKit/FinalizePsbt')
READY = ('RPC_ACTIVE', 'SERVER_ACTIVE')
PEER = re.compile(r'(0[23][0-9a-fA-F]{64})@([A-Za-z0-9.\-]+|\[[0-9a-fA-F:]+\]):(\d{1,5})')
# Sats per virtual byte on test networks. Without this, the light client guesses 50, which a faucet cannot
# pay for. With real bitcoin the node is asked, and never more than the highest is paid.
FEE_RATE, HIGHEST_FEE_RATE = 2, 200
# Virtual bytes of a transaction that opens a channel, about.
OPEN_SIZE = 155


class SetupError(Exception):
    """A problem to show as one message."""


class NodeDown(SetupError):
    """The node does not answer."""


# Files


def write_private(path, data):
    """Write a new file that only this account can read. Never replaces one."""
    with open(path, 'xb', opener=lambda name, flags: os.open(name, flags, 0o600)) as file:
        file.write(data)


def private_folder(path):
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def file_hash(path):
    with open(path, 'rb') as file:
        return hashlib.file_digest(file, 'sha256').hexdigest()


# .env


def env_name(line):
    """Return the setting name of one line, or None for comments and the rest."""
    name, separator, _ = line.removeprefix(b'\xef\xbb\xbf').partition(b'=')
    return name.strip().decode('utf-8', 'replace') if separator else None


def read_env(data):
    """Return the settings in an .env file, read the way the site does: a later line wins."""
    values = {}
    for line in data.split(b'\n'):
        name = env_name(line)
        if name and not name.startswith('#'):
            value = line.partition(b'=')[2].decode('utf-8', 'replace').strip()
            if len(value) > 1 and value[0] == value[-1] and value[0] in '\'"':
                value = value[1:-1]
            values[name] = value
    return values


def edit_env(data, changes):
    """Replace or add Lightning settings. Every other byte of the file stays as it is."""
    for name, value in changes.items():
        if not name.startswith(('LIGHTNING_', 'EVRLIGHT_')) or '\n' in value or '\r' in value:
            raise ValueError(f'Refusing to write {name}')
    newline = b'\r\n' if b'\r\n' in data else b'\n'
    remaining = dict(changes)
    result = []
    for line in re.findall(rb'[^\n]*\n|[^\n]+', data):
        name = env_name(line)
        if name in changes:
            if name in remaining:
                result.append(f'{name}={remaining.pop(name)}'.encode() + newline)
            continue
        result.append(line)
    if remaining:
        if result and not result[-1].endswith(b'\n'):
            result[-1] += newline
        if result:
            result.append(newline)
        result.append(b'# Added by scripts/setup_lightning.py' + newline)
        result += [f'{name}={value}'.encode() + newline for name, value in remaining.items()]
    return b''.join(result)


def save_env(changes):
    """Write the settings that differ to .env, after a private copy of the old file."""
    target = ENV_FILE.resolve()
    is_new = not target.exists()
    example = ROOT / '.env.example'
    data = target.read_bytes() if not is_new else example.read_bytes() if example.exists() else b''
    current = read_env(data)
    changes = {name: value for name, value in changes.items() if current.get(name) != value}
    if not changes:
        print('.env already has these settings.')
        return
    if is_new:
        print('There was no .env, so it starts as a copy of .env.example.')
    else:
        folder = ROOT / 'backups' / f'{datetime.now():%Y-%m-%d-%H%M%S-%f}'
        private_folder(folder)
        write_private(folder / 'env', data)
        print(f'The old .env is kept in {folder}.')
    partial = target.with_name('.env.partial')
    partial.unlink(missing_ok=True)
    write_private(partial, edit_env(data, changes))
    partial.replace(target)
    print(f'Wrote {", ".join(changes)} to .env.')


def current_env():
    return read_env(ENV_FILE.read_bytes()) if ENV_FILE.exists() else {}


# Python packages


def in_virtual_environment():
    return sys.prefix != sys.base_prefix


def missing_packages(requirements):
    """Return the lines of requirements.txt for the needed packages that are not installed."""
    pins = {line.partition('==')[0].strip().lower(): line.strip() for line in requirements.splitlines()}
    missing = []
    for name in PACKAGES:
        try:
            importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            if name.lower() not in pins:
                raise SetupError(f'{name} is not in requirements.txt. Get the newest code with git pull.') from None
            missing.append(pins[name.lower()])
    return missing


def install_packages():
    if not in_virtual_environment():
        activate = r'.venv\Scripts\activate' if os.name == 'nt' else 'source .venv/bin/activate'
        raise SetupError(
            'Nothing was changed. Use the Python environment that runs the site. In the project folder:\n'
            f'    {activate}\n    python scripts/setup_lightning.py'
        )
    missing = missing_packages((ROOT / 'requirements.txt').read_text(encoding='utf-8'))
    if not missing:
        print('The Python packages are installed.')
        return
    print(f'Installing into {sys.prefix}: {", ".join(missing)}')
    # "-c" keeps whatever else they bring along at the versions of requirements.txt too.
    command = [sys.executable, '-m', 'pip', 'install', '-c', str(ROOT / 'requirements.txt'), *missing]
    if subprocess.run(command).returncode:
        raise SetupError('The packages could not be installed. See the message above.')


# The LND program


def release_for(system, machine):
    """Return the release entry for this computer."""
    cpu = {'x86_64': 'amd64', 'amd64': 'amd64', 'arm64': 'arm64', 'aarch64': 'arm64'}.get(machine.lower())
    release = RELEASES.get((system.lower(), cpu))
    if not release:
        raise SetupError(f'There is no LND download for this computer ({system}, {machine}).')
    return release


def download(url, target, expected):
    """Save url as target, and delete it again unless its SHA-256 is the expected one."""
    context = ssl.create_default_context()
    try:  # Python from python.org on a Mac has no certificates of its own.
        import certifi

        context.load_verify_locations(certifi.where())
    except ImportError:
        pass
    digest, size = hashlib.sha256(), 0
    try:
        with urllib.request.urlopen(url, timeout=60, context=context) as answer, open(target, 'wb') as file:
            while block := answer.read(1024 * 1024):
                size += len(block)
                if size > MAX_ARCHIVE:
                    raise SetupError('The LND download is larger than it should be. Nothing was installed.')
                digest.update(block)
                file.write(block)
    except (OSError, http.client.HTTPException) as exc:
        raise SetupError(f'LND could not be downloaded: {exc}') from None
    if digest.hexdigest() != expected:
        target.unlink()
        raise SetupError('The LND download does not match its known checksum. It was deleted and not installed.')


def extract(archive, wanted, folder):
    """Copy only the wanted {path in the archive: file name} out of it, and check each SHA-256.

    Paths from the archive are never used to write, so it cannot place files elsewhere.
    """
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        ready = []
        is_zip = archive.name.endswith('.zip')
        with zipfile.ZipFile(archive) if is_zip else tarfile.open(archive, 'r:gz') as source:
            for path, (name, expected) in wanted.items():
                try:
                    member = source.getinfo(path) if is_zip else source.getmember(path)
                except KeyError:
                    raise SetupError(f'{path} is missing from the LND download.') from None
                size = member.file_size if is_zip else member.size
                if (member.is_dir() if is_zip else not member.isreg()) or size > MAX_PROGRAM:
                    raise SetupError(f'{path} in the LND download is not an ordinary file.')
                partial = Path(temporary) / name
                with source.open(member) if is_zip else source.extractfile(member) as data, open(partial, 'wb') as file:
                    while block := data.read(1024 * 1024):
                        file.write(block)
                if file_hash(partial) != expected:
                    raise SetupError(f'{path} in the LND download does not match its known checksum.')
                partial.chmod(0o700)
                ready.append(partial)
        for partial in ready:
            partial.replace(folder / partial.name)


def programs():
    """Return the folder of this LND version and {file name: SHA-256} of its programs."""
    _, _, lnd_hash, lncli_hash = release_for(platform.system(), platform.machine())
    suffix = '.exe' if os.name == 'nt' else ''
    return home() / 'bin' / VERSION, {f'lnd{suffix}': lnd_hash, f'lncli{suffix}': lncli_hash}


def programs_are_genuine():
    folder, hashes = programs()
    return all((folder / name).is_file() and file_hash(folder / name) == value for name, value in hashes.items())


def install_lnd():
    archive, archive_hash, *_ = release_for(platform.system(), platform.machine())
    folder, hashes = programs()
    if programs_are_genuine():
        print(f'LND {VERSION} is installed.')
        return
    private_folder(folder)
    print(f'Downloading LND {VERSION} (about 50 MB) from github.com/lightningnetwork/lnd')
    with tempfile.TemporaryDirectory(dir=folder) as temporary:
        path = Path(temporary) / archive
        download(f'{DOWNLOAD}/{archive}', path, archive_hash)
        top = archive.removesuffix('.zip').removesuffix('.tar.gz')
        extract(path, {f'{top}/{name}': (name, value) for name, value in hashes.items()}, folder)
    print(f'Checked its checksum and installed it in {folder}')


# The node


def home():
    return Path.home() / '.defitome' / 'lightning'


def chosen_network(asked):
    """Return the network asked for, or the test network set up last. Real bitcoin has to be asked for."""
    remembered = home() / 'network'
    saved = remembered.read_text(encoding='utf-8').strip() if remembered.exists() else ''
    return asked or (saved if saved in FAUCETS else DEFAULT_NETWORK)


def free_port(first):
    for port in range(first, first + 50):
        with socket.socket() as probe:
            try:
                probe.bind(('127.0.0.1', port))
            except OSError:
                continue
            return port
    raise SetupError(f'No free port between {first} and {first + 49}.')


class Node:
    """An LND node, reached through its REST interface with its own certificate pinned."""

    def __init__(self, network, folder=None, server=''):
        if network not in NETWORKS:
            raise SetupError(f'{network} is not a Bitcoin network that can be used.')
        self.network = network
        self.is_real = network == REAL
        self.command = 'python scripts/setup_lightning.py' + (f' --network {REAL}' if self.is_real else '')
        self.folder = folder or home() / network
        self.server = server
        self.config = self.folder / 'lnd.conf'
        self.password = self.folder / 'wallet-password'
        self.certificate = self.folder / 'tls.cert'
        self.data = self.folder / 'data' / 'chain' / 'bitcoin' / network
        self.admin = self.data / 'admin.macaroon'
        self.invoices = self.folder / 'invoices.macaroon'
        self.wallet = self.folder / 'wallet.macaroon'
        self.payouts = self.folder / 'payouts.macaroon'
        self.pid_file = self.folder / 'lnd.pid'
        self.process = None

    def exists(self):
        return bool(self.server) or self.config.exists()

    def address(self):
        if self.server:
            host, _, port = self.server.partition(':')
            return host, int(port)
        found = re.search(r'^restlisten=127\.0\.0\.1:(\d+)\s*$', self.config.read_text(encoding='utf-8'), re.M)
        if not found:
            raise SetupError(f'{self.config} has no "restlisten=127.0.0.1:" line.')
        return '127.0.0.1', int(found[1])

    @property
    def url(self):
        return 'https://{}:{}'.format(*self.address())

    def call(self, method, path, body=None, macaroon=None, timeout=30):
        """Send one request and return the answer. Never goes through a proxy."""
        if not self.exists():
            raise SetupError(f'Lightning is not set up yet. Run: {self.command}')
        if not self.certificate.exists():
            raise NodeDown('The Lightning node is not running.')
        headers = {'Content-Type': 'application/json'}
        if macaroon:
            if not macaroon.exists():
                raise SetupError(f'{macaroon} is missing. Run: {self.command}')
            headers['Grpc-Metadata-macaroon'] = macaroon.read_bytes().hex()
        connection = None
        try:
            context = ssl.create_default_context(cafile=self.certificate)
            # LND's own certificate lacks a field that Python 3.13 insists on.
            context.verify_flags &= ~ssl.VERIFY_X509_STRICT
            connection = http.client.HTTPSConnection(*self.address(), context=context, timeout=timeout)
            connection.request(method, path, json.dumps(body) if body is not None else None, headers)
            answer = connection.getresponse()
            result = json.loads(answer.read(20_000_000) or b'{}')
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise NodeDown(f'The Lightning node does not answer ({type(exc).__name__}).') from None
        finally:
            if connection:
                connection.close()
        if answer.status != 200:
            message = result.get('message') or result.get('error') if isinstance(result, dict) else ''
            raise SetupError(f'The Lightning node said: {message or answer.status}')
        return result

    def get(self, path):
        return self.call('GET', path, macaroon=self.admin)

    def state(self):
        """Return LND's own state name, or 'DOWN'."""
        try:
            return self.call('GET', '/v1/state', timeout=5).get('state', 'DOWN')
        except NodeDown:
            return 'DOWN'

    def info(self):
        """Return /v1/getinfo, after checking that the node is on the network it should be on."""
        info = self.get('/v1/getinfo')
        networks = [chain.get('network') for chain in info.get('chains', [])]
        if networks != [self.network]:
            raise SetupError(f'This node is not on Bitcoin {self.network}. It will not be used.')
        return info

    # Files

    def configure(self):
        """Write lnd.conf on the first run, and the wallet password it unlocks itself with."""
        private_folder(home())
        private_folder(self.folder)
        if not self.password.exists():
            if (self.data / 'wallet.db').exists():
                raise SetupError(
                    f'There is a wallet in {self.data}, but its password file {self.password} is gone.\n'
                    'Put the file back from a backup, or restore the wallet from its 24 words. Nothing was changed.'
                )
            write_private(self.password, secrets.token_urlsafe(32).encode())
        if self.config.exists():
            return
        # Each network has its own ports, so that a second node never takes those of the first.
        offset = 100 * NETWORKS.index(self.network)
        lines = [
            '# Written once by scripts/setup_lightning.py. Everything listens on this computer only.',
            '[Application Options]',
            'alias=defitome',
            f'listen=127.0.0.1:{free_port(19735 + offset)}',
            f'rpclisten=127.0.0.1:{free_port(20009 + offset)}',
            f'restlisten=127.0.0.1:{free_port(20180 + offset)}',
            f'wallet-unlock-password-file={self.password.as_posix()}',
            'wallet-unlock-allow-create=true',
            '',
            '[logging]',
            '# The log is in the logs folder, which LND keeps small.',
            'logging.console.disable=true',
            '',
            '[Bitcoin]',
            f'# {"The main Bitcoin network, with real bitcoin" if self.is_real else "A Bitcoin test network"}, '
            'followed with the built-in light client.',
            f'bitcoin.{self.network}=true',
            'bitcoin.node=neutrino',
            '',
        ]
        if self.is_real:
            lines += ['[fee]', f'fee.url={FEE_SOURCE}', '']
        write_private(self.config, '\n'.join(lines).encode())

    # Running

    def running_pid(self):
        """Return the process id from the last start, if that process is still this node."""
        try:
            pid = int(self.pid_file.read_text(encoding='utf-8'))
            if os.name == 'nt':
                command = ['tasklist', '/FI', f'PID eq {pid}', '/FO', 'CSV', '/NH']
                expected = '"lnd.exe"'
            else:
                command, expected = ['ps', '-ww', '-p', str(pid), '-o', 'command='], f'--lnddir={self.folder}'
            shown = subprocess.run(command, capture_output=True, text=True).stdout
        except (OSError, ValueError):
            return None
        return pid if expected in shown else None

    def start(self):
        """Start the node unless it runs, and return its state once it answers."""
        if (state := self.state()) != 'DOWN':
            return state
        if self.server:
            raise NodeDown('The Lightning node is not running yet. Wait a minute and try again.')
        if not self.exists():
            raise SetupError(f'Lightning is not set up yet. Run: {self.command}')
        if not programs_are_genuine():
            raise SetupError(f'LND is missing or was changed. Run: {self.command}')
        if not self.running_pid():
            print('Starting the Lightning node')
            options = {'start_new_session': True}
            if os.name == 'nt':
                options = {'creationflags': subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP}
            with open(self.folder / 'start.log', 'wb') as log:
                self.process = subprocess.Popen(
                    # The network is given again here, so that editing lnd.conf cannot switch the kind of bitcoin.
                    [programs()[0] / ('lnd.exe' if os.name == 'nt' else 'lnd'),
                     f'--lnddir={self.folder}', f'--configfile={self.config}', f'--bitcoin.{self.network}'],
                    stdin=subprocess.DEVNULL, stdout=log, stderr=log, cwd=self.folder, **options,
                )
            self.pid_file.write_text(str(self.process.pid), encoding='utf-8')
        for _ in range(90):
            if self.process and self.process.poll() is not None:
                break
            # "Locked" lasts a moment, until the node has read its password file.
            if (state := self.state()) not in ('DOWN', 'WAITING_TO_START', 'LOCKED'):
                return state
            time.sleep(1)
        raise SetupError(f'The Lightning node did not start. {self.log_hint()}')

    def log_hint(self):
        logs = self.folder / 'logs' / 'bitcoin' / self.network / 'lnd.log'
        return f'Look at the end of {self.folder / "start.log"} and {logs}'

    def wait_ready(self):
        """Wait until the node takes orders. It may still be catching up with the network."""
        for _ in range(60):
            if self.state() in READY:
                try:
                    return self.info()
                except NodeDown:
                    pass
            time.sleep(1)
        raise SetupError(f'The Lightning node is taking long to start. {self.log_hint()}')

    def stop(self):
        """Stop the node cleanly. Return whether it was running."""
        if self.server:
            raise SetupError('In Docker, stop it together with the site.')
        pid = self.running_pid()
        if self.state() == 'DOWN' and not pid:
            return False
        try:
            self.call('POST', '/v1/stop', {}, self.admin)
        except SetupError:
            if not pid:
                raise
            os.kill(pid, signal.SIGTERM)  # no wallet yet, so it takes no orders
        for _ in range(60):
            if self.process:
                self.process.poll()  # lets a finished child disappear
            if not self.running_pid() and self.state() == 'DOWN':
                self.pid_file.unlink(missing_ok=True)
                return True
            time.sleep(1)
        raise SetupError('The Lightning node is still shutting down. Look again in a minute with "status".')

    # Wallet

    def create_wallet(self):
        """Create the wallet after the owner wrote its words down. The words are never saved."""
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise SetupError('No wallet was created: run this in a terminal, because it shows 24 words once.')
        words = self.call('GET', '/v1/genseed')['cipher_seed_mnemonic']
        kind = 'the REAL bitcoin of this node' if self.is_real else 'your test bitcoin'
        print(f'\nThese 24 words are the key to {kind}. Write them down on paper, in order.')
        print('They are shown only now, and are not saved anywhere.\n')
        for row in range(0, 24, 4):
            print('   '.join(f'{number + 1:2}. {words[number]:<9}' for number in range(row, row + 4)))
        place = secrets.randbelow(24)
        while ask(f'\nWhen you have them all, type word number {place + 1}: ').lower() != words[place]:
            print('That is not the word. Check your list.')
        password = base64.b64encode(self.password.read_bytes().strip()).decode()
        self.call('POST', '/v1/initwallet', {
            'wallet_password': password, 'cipher_seed_mnemonic': words,
        }, timeout=120)
        print('The wallet is created.')

    def bake_macaroons(self):
        """Save the site's keys: for invoices, for the bitcoin in people's wallets, and for paying sellers."""
        for path, permissions in (
            (self.invoices, PERMISSIONS), (self.wallet, [('uri', call) for call in WALLET_CALLS]),
            (self.payouts, [('uri', call) for call in PAYOUT_CALLS]),
        ):
            if path.exists():
                continue
            answer = self.call('POST', '/v1/macaroon', {
                'permissions': [{'entity': entity, 'action': action} for entity, action in permissions],
            }, self.admin)
            write_private(path, bytes.fromhex(answer['macaroon']))

    # Peers and channels

    def connect(self, peer):
        key, host = parse_peer(peer)
        try:
            self.call('POST', '/v1/peers', {
                'addr': {'pubkey': key, 'host': host}, 'perm': False, 'timeout': '20',
            }, self.admin)
        except NodeDown:
            raise
        except SetupError as exc:
            if 'already connected' not in str(exc):
                raise

    def find_others(self, info):
        """Connect to a few known nodes if this one is up to date and still alone."""
        if not info.get('synced_to_chain') or info.get('num_peers'):
            return
        for peer in FIRST_PEERS.get(self.network, ()):
            try:
                self.connect(peer)
            except SetupError:
                continue  # it may be gone; any one of them is enough

    def channels(self):
        """Return (open channels, how many are opening, sats that can be received, sats that can be sent)."""
        found = self.get('/v1/channels').get('channels', [])
        opening = len(self.get('/v1/channels/pending').get('pending_open_channels', []))

        def usable(side):
            # Each side must keep a small reserve in every channel.
            return sum(
                max(0, int(channel.get(f'{side}_balance', 0)) - int(channel.get(f'{side}_chan_reserve_sat', 0)))
                for channel in found if channel.get('active')
            )

        return found, opening, usable('remote'), usable('local')


def parse_peer(text):
    found = PEER.fullmatch(text.strip())
    if not found or not 0 < int(found[3]) < 65536:
        raise SetupError('Write the other node as key@host:port. The key is 66 letters and digits.')
    return found[1].lower(), f'{found[2]}:{found[3]}'


# Commands


def ask(question):
    try:
        return input(question).strip()
    except EOFError:
        raise SetupError('\nNo answer, so nothing more was done.') from None


def agreed(question, yes=False):
    return yes or ask(f'{question} Type yes to go on: ').lower() == 'yes'


def show_sync(info):
    if info.get('synced_to_chain'):
        print(f'Up to date with Bitcoin {info["chains"][0]["network"]}, block {info["block_height"]}.')
    else:
        print(f'Still catching up with the Bitcoin network, at block {info["block_height"]}. This goes on alone.')


def require_sync(info):
    if not info.get('synced_to_chain'):
        raise SetupError('The node is still catching up. Try again when "status" says it is up to date.')


def wait_for_sync(node, seconds):
    info = node.info()
    deadline = time.monotonic() + seconds
    if not info.get('synced_to_chain'):
        print(f'Catching up with Bitcoin {node.network}. Waiting up to {seconds} seconds')
    while not info.get('synced_to_chain') and time.monotonic() < deadline:
        time.sleep(3)
        info = node.info()
    show_sync(info)
    return info


def own_settings(node):
    prefix = 'LIGHTNING_MAINNET_LND_' if node.is_real else 'LIGHTNING_LND_'
    return {
        f'{prefix}URL': node.url,
        f'{prefix}MACAROON': node.invoices.as_posix(),
        f'{prefix}CERT': node.certificate.as_posix(),
        f'{prefix}WALLET_MACAROON': node.wallet.as_posix(),
        f'{prefix}PAYOUT_MACAROON': node.payouts.as_posix(),
    }


def relay_setting(relays):
    """Return the value for EVRLIGHT_RELAYS, or None to leave it alone. "off" stops sharing."""
    if not relays:
        return None
    if relays == ['off']:
        return 'off'
    for relay in relays:
        if not re.fullmatch(r'(wss|https)://[A-Za-z0-9.\-]+(:\d+)?(/[^\s,\'"]*)?', relay):
            raise SetupError('A relay must look like wss://relay.example.com, or https://site.example.com/relay/')
    return ','.join(dict.fromkeys(relays))


def run_setup(node, args):
    relays = relay_setting(args.relay)
    release_for(platform.system(), platform.machine())
    install_packages()
    current = current_env()
    used = current.get('LIGHTNING_MAINNET_LND_URL' if node.is_real else 'LIGHTNING_LND_URL', '')
    if used and not (node.exists() and used == node.url):
        print(f'.env already uses another Lightning node: {used}')
        print('Sales that are still open there need it to finish.')
        if not agreed(f'Use the one on this computer, on Bitcoin {node.network}, instead?', args.yes):
            raise SetupError('Nothing was changed.')
    if node.is_real and not node.exists():
        print(
            'This node is for REAL bitcoin. Whoever controls this computer or the site can spend what is in it,\n'
            'and it has to stay on while anything is being sold. Start with an amount you can afford to lose.'
        )
        if not agreed('Set it up?', args.yes):
            raise SetupError('Nothing was changed.')
    install_lnd()
    node.configure()
    if node.start() == 'NON_EXISTING':
        try:
            node.create_wallet()
        except (SetupError, KeyboardInterrupt):
            node.stop()
            raise
    else:
        print('The wallet exists and was left alone.')
    node.wait_ready()
    node.bake_macaroons()
    changes = own_settings(node)
    if relays is not None:
        changes['EVRLIGHT_RELAYS'] = relays
        if relays != 'off':
            print('Offers you choose to share will be public, for anyone on these relays to see.')
    save_env(changes)
    if not node.is_real:
        (home() / 'network').write_text(node.network, encoding='utf-8')
    node.find_others(wait_for_sync(node, args.wait))
    print(
        '\nLightning is set up. Restart the site to use it. Next:\n'
        f'    Open Wallet on the site{" while it is on mainnet" if node.is_real else ""}: your bitcoin address is there\n'
        f'    {node.command} status    shows what is still missing\n'
        'You cannot be paid before the node has a channel with room to receive.\n'
        'The steps are in .github/docs/LIGHTNING.md. After a computer restart, run "start".'
    )


def run_wallet(node, args):
    """Create the wallet of a node that something else runs, such as Docker."""
    if node.start() == 'NON_EXISTING':
        node.create_wallet()
    else:
        print('The wallet exists and was left alone.')


def run_start(node, args):
    print(f'Bitcoin {node.network}:')
    if node.start() == 'NON_EXISTING':
        node.stop()
        raise SetupError(f'There is no wallet yet. Run: {node.command}')
    node.wait_ready()
    node.find_others(wait_for_sync(node, args.wait))


def run_stop(node, args):
    if not node.exists():
        raise SetupError('Lightning is not set up on this computer.')
    print(f'Bitcoin {node.network}:')
    print('Stopped.' if node.stop() else 'It was not running.')


def run_status(node, args):
    state = node.state() if node.exists() else 'NOT SET UP'
    if state not in READY:
        shown = {
            'DOWN': f'The Lightning node is not running. Start it with: {node.command} start',
            'NON_EXISTING': f'The Lightning node has no wallet yet. Run: {node.command}',
            'NOT SET UP': f'Lightning is not set up yet. Run: {node.command}',
        }
        raise SetupError(shown.get(state, 'The Lightning node is still starting. Try again in a minute.'))
    info = node.info()
    show_sync(info)
    wallet = node.get('/v1/balance/blockchain')
    channels, opening, receive, send = node.channels()
    print(f'Connected to {info.get("num_peers", 0)} other nodes. This node: {info["identity_pubkey"]}')
    print(f'Wallet: {int(wallet.get("confirmed_balance", 0)):,} sats, '
          f'and {int(wallet.get("unconfirmed_balance", 0)):,} on the way')
    print(f'Channels: {len(channels)}, {sum(bool(channel.get("active")) for channel in channels)} of them working'
          + (f', and {opening} opening' if opening else ''))
    print(f'Can receive about {receive:,} sats and send about {send:,} sats')
    if not receive:
        print('A sale needs room to receive. See "Room to receive" in .github/docs/LIGHTNING.md')


def run_address(node, args):
    node.info()
    address = node.get('/v1/newaddress?type=UNUSED_WITNESS_PUBKEY_HASH')['address']
    if node.is_real:
        print(f'Send REAL bitcoin to:\n\n    {address}\n\nIt belongs to this node from then on, for channels and payouts.')
        print('It shows in "status" once it is in a block, not before.')
        return
    print(f'Send TEST bitcoin ({node.network}) to:\n\n    {address}\n\nFree test coins:')
    for faucet in FAUCETS[node.network]:
        print(f'    {faucet}')
    print('They show in "status" once they are in a block, not before. Never send real bitcoin.')


def run_connect(node, args):
    if not args.peer:
        raise SetupError('Use: python scripts/setup_lightning.py connect KEY@HOST:PORT')
    require_sync(node.info())
    node.connect(args.peer)
    print('Connected.')


def owed_to_sellers(node):
    """Return the sats that the site owes to sellers, or None when it can't be asked, as in Docker."""
    manage = ROOT / 'Tome' / 'manage.py'
    if not manage.exists():
        return None
    answer = subprocess.run([sys.executable, str(manage), 'lightning_owed', '--network', 'mainnet' if node.is_real else 'testnet'], capture_output=True, text=True)
    last = answer.stdout.strip().rpartition('\n')[2]
    return int(last) if not answer.returncode and last.isdecimal() else None


def keep_for_sellers(node, sats):
    """Refuse a channel that would use up the coins sellers are waiting for."""
    owed = owed_to_sellers(node)
    if owed is None:
        print('Some coins in this node may belong to sellers. Staff see how much on the bitcoin page.')
        return
    left = int(node.get('/v1/balance/blockchain').get('confirmed_balance', 0)) - sats
    if owed and left < owed:
        raise SetupError(
            f'The site owes {owed:,} sats to sellers, and only {max(0, left):,} would be left to pay them. '
            'Open a smaller channel, or add coins first.'
        )


def network_fee(node):
    """Return what the node says a payment costs, in sats per virtual byte."""
    answer = node.call('GET', '/v2/wallet/estimatefee/6', macaroon=node.wallet)
    if not int(answer.get('min_relay_fee_sat_per_kw', 1)):
        # Without its source, LND answers with the lowest fee there is.
        raise SetupError(f'the node cannot reach its source of network fees, {FEE_SOURCE}. It tries again by itself')
    return -(-int(answer['sat_per_kw']) * 4 // 1000)


def opening_rate(node):
    """Return the sats per virtual byte to open a channel with."""
    if not node.is_real:
        return FEE_RATE
    rate = max(FEE_RATE, network_fee(node))
    if rate > HIGHEST_FEE_RATE:
        raise SetupError(f'Bitcoin network fees are unusually high right now ({rate} sats per byte). Try again later.')
    return rate


def run_open(node, args):
    if not args.peer or not args.sats:
        raise SetupError('Use: python scripts/setup_lightning.py open KEY@HOST:PORT --sats 200000 --give 100000')
    key, _ = parse_peer(args.peer)
    if not 20_000 <= args.sats <= 16_777_215:
        raise SetupError('A channel holds 20,000 to 16,777,215 sats.')
    if not 0 <= args.give < args.sats:
        raise SetupError('--give must be less than --sats.')
    require_sync(node.info())
    keep_for_sellers(node, args.sats)
    rate = opening_rate(node)
    print(f'Open a channel of {args.sats:,} {"REAL" if node.is_real else "test"} sats with\n    {args.peer}')
    print(f'The network fee is about {rate * OPEN_SIZE:,} sats now, and closing the channel later costs a fee too.')
    if args.give:
        print(f'{args.give:,} of them are given to that node for good. You can then receive nearly as much.')
        if node.is_real:
            print('With real bitcoin there are cheaper ways to get room. See "Real bitcoin" in the guide.')
    else:
        print('Nothing is given to that node, so you can receive only after you have paid someone through it.')
    if not agreed('The money stays in the channel until it is closed.', args.yes):
        raise SetupError('Nothing was opened.')
    node.connect(args.peer)
    answer = node.call('POST', '/v1/channels', {
        'node_pubkey': base64.b64encode(bytes.fromhex(key)).decode(),
        'local_funding_amount': str(args.sats),
        'push_sat': str(args.give),
        'sat_per_vbyte': str(rate),
    }, node.admin, timeout=90)
    try:
        txid = binascii.a2b_base64(answer.get('funding_txid_bytes', ''))[::-1].hex()
    except binascii.Error:
        txid = answer.get('funding_txid_str', '')
    print(f'Opening it in transaction {txid}\nIt works after a few blocks. See "status".')


def run_check(node, args):
    """Test each part, and report every problem instead of stopping at the first."""
    problems = 0

    def check(name, test):
        nonlocal problems
        try:
            detail = test()
        except (SetupError, OSError) as exc:
            problems += 1
            print(f'[--] {name}: {exc}')
        else:
            print(f'[ok] {name}{f": {detail}" if detail else ""}')

    def packages():
        if missing := missing_packages((ROOT / 'requirements.txt').read_text(encoding='utf-8')):
            raise SetupError(f'missing {", ".join(missing)}')

    def program():
        if not programs_are_genuine():
            raise SetupError('missing or changed. Run the setup again')
        return VERSION

    def config():
        if not node.exists():
            raise SetupError('missing. Run the setup')
        text = node.config.read_text(encoding='utf-8')
        listening = re.findall(r'^\s*(?:rest|rpc)?listen\s*=\s*(.+?)\s*$', text, re.M)
        if not listening or not all(address.startswith('127.0.0.1:') for address in listening):
            raise SetupError(f'{node.config} opens the node to other computers')

    def private():
        if os.name != 'nt':
            # LND's own files sit inside the first two folders, which nobody else can open.
            for path in (home(), node.folder, node.password, node.invoices, node.wallet, node.payouts, ENV_FILE):
                if path.exists() and path.stat().st_mode & 0o077:
                    raise SetupError(f'other accounts on this computer can read {path}. Run: chmod go= "{path}"')

    def running():
        return f'Bitcoin {node.network}, block {node.info()["block_height"]}'

    def synced():
        if not node.info().get('synced_to_chain'):
            raise SetupError('still catching up. Nothing can be sold yet')

    def limited():
        node.call('GET', '/v1/getinfo', macaroon=node.invoices)
        try:
            node.call('GET', '/v1/balance/blockchain', macaroon=node.invoices)
        except NodeDown:
            raise
        except SetupError:
            return 'can create invoices and cannot spend'
        raise SetupError(f'the key in {node.invoices} allows too much. Delete it and run the setup again')

    def watching():
        node.call('GET', '/v1/balance/blockchain', macaroon=node.wallet)
        try:
            # Without an amount this would be refused anyway, but by the wallet and with other words.
            node.call('POST', '/v1/transactions', {}, macaroon=node.wallet)
        except NodeDown:
            raise
        except SetupError as exc:
            if 'permission denied' in str(exc):
                return "can watch bitcoin addresses and cannot spend the node's coins"
        raise SetupError(f'the key in {node.wallet} allows too much. Delete it and run the setup again')

    def fees():
        if not node.is_real:
            return f'{FEE_RATE} sats per byte on test networks'
        return f'{network_fee(node)} sats per byte right now'

    def paying():
        try:
            # Without an address nothing is made. The answer still tells whether the key would be let in.
            node.call('POST', '/v2/wallet/psbt/fund', {}, macaroon=node.payouts)
        except NodeDown:
            raise
        except SetupError as exc:
            if any(word in str(exc) for word in ('permission denied', 'macaroon')):
                raise SetupError(f'{node.payouts} does not work. Delete it and run the setup again') from None
        return 'can pay sellers, so keep it private'

    def settings():
        current = current_env()
        wrong = [name for name, value in own_settings(node).items() if current.get(name) != value]
        if wrong:
            raise SetupError(f'{", ".join(wrong)} do not point to this node. Run the setup again')

    def room():
        receive = node.channels()[2]
        if not receive:
            raise SetupError('no room to receive yet, so nobody can pay. See .github/docs/LIGHTNING.md')
        return f'about {receive:,} sats'

    for name, test in (
        ('Python packages', packages), ('LND program', program), ('Settings of the node', config),
        ('Private files', private), ('Node', running), ('Up to date', synced),
        ('Key for sales', limited), ('Key for wallets', watching), ('Key for payouts', paying), ('Network fees', fees),
        ('.env', settings), ('Room to receive', room),
    ):
        check(name, test)
    if problems:
        raise SetupError(f'{problems} to fix.')


COMMANDS = {
    'setup': run_setup, 'start': run_start, 'stop': run_stop, 'status': run_status, 'address': run_address,
    'connect': run_connect, 'open': run_open, 'check': run_check, 'wallet': run_wallet,
}


def chosen_nodes(args):
    """Return the nodes that a command is about. Without a network, start and stop handle every one that is set up."""
    node = Node(chosen_network(args.network), args.folder, args.server)
    if args.command in ('start', 'stop') and not args.network and not args.folder:
        real = Node(REAL)
        if real.exists():
            return [node, real] if node.exists() else [real]
    return [node]


def main(arguments=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('command', nargs='?', default='setup', choices=COMMANDS, metavar='command')
    parser.add_argument('peer', nargs='?', help='the other node, as key@host:port')
    parser.add_argument('--network', choices=NETWORKS,
                        help=f'Bitcoin network (first time: {DEFAULT_NETWORK}). mainnet is REAL bitcoin')
    parser.add_argument('--relay', action='append', metavar='wss://...',
                        help='share chosen offers with other EvrLight apps; "off" stops it')
    parser.add_argument('--sats', type=int, default=0, help='size of the channel to open')
    parser.add_argument('--give', type=int, default=0, help='part of it to give to the other node')
    parser.add_argument('--wait', type=int, default=180, help='seconds to wait for the node to catch up')
    parser.add_argument('--yes', action='store_true', help='do not ask before opening a channel or changing nodes')
    # Used by deploy/compose.yaml, where Docker runs the node.
    parser.add_argument('--folder', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--server', default='', help=argparse.SUPPRESS)
    args = parser.parse_args(arguments)
    if sys.version_info < (3, 12):
        sys.exit('Python 3.12 or newer is needed.')
    if args.server and args.command in ('setup', 'start', 'stop', 'check'):
        sys.exit('In Docker use: wallet, status, address, connect or open.')
    try:
        for node in chosen_nodes(args):
            COMMANDS[args.command](node, args)
    except SetupError as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        sys.exit('\nStopped.')


if __name__ == '__main__':
    main()
