"""A private Lightning network for tests: one Bitcoin node (btcd), a seller and a buyer (LND).

    with LightningNetwork(workdir, lnd_dir, btcd_dir) as network:
        payment = network.pay(invoice)      # the buyer pays, in the background
        network.mine()
        payment.result(timeout=20)          # {'status': 'SUCCEEDED', 'payment_preimage': ...}
"""
import json
import os
import secrets
import socket
import subprocess
import time
from pathlib import Path

CAPACITY = 10_000_000


def _free_ports(count):
    sockets = [socket.socket() for _ in range(count)]
    try:
        for sock in sockets:
            sock.bind(('127.0.0.1', 0))
        return [sock.getsockname()[1] for sock in sockets]
    finally:
        for sock in sockets:
            sock.close()


def _wait(action, what, timeout=40):
    """Repeat an action until it returns something."""
    deadline, problem = time.monotonic() + timeout, ''
    while time.monotonic() < deadline:
        try:
            answer = action()
            if answer:
                return answer
        except (subprocess.SubprocessError, OSError, ValueError, KeyError, RuntimeError) as exc:
            problem = exc
        time.sleep(0.2)
    raise RuntimeError(f'{what} took longer than {timeout}s: {problem}')


class Payment:
    """A payment that is on its way. It waits as long as the seller holds it."""

    def __init__(self, process):
        self.process = process

    @property
    def is_done(self):
        return self.process.poll() is not None

    def result(self, timeout=30):
        """LND's description of the payment. status is SUCCEEDED or FAILED."""
        output, _ = self.process.communicate(timeout=timeout)
        start = output.find('{')
        if start < 0:
            return {'status': 'FAILED', 'failure_reason': output.strip()}
        return json.JSONDecoder().raw_decode(output[start:])[0]


class LightningNode:
    """One LND. url, certificate and macaroon_hex are what the site needs to use it."""

    def __init__(self, network, name, is_light=False):
        self.network, self.name = network, name
        # A light node follows Bitcoin the way scripts/setup_lightning.py sets it up.
        self.is_light = is_light
        self.folder = network.folder / name
        self.folder.mkdir(parents=True)
        self.rest, self.grpc, self.peer = _free_ports(3)
        self.url = f'https://127.0.0.1:{self.rest}'
        self.certificate_path = self.folder / 'tls.cert'
        self.fee_url = ''
        self.process = None
        self.macaroon_hex = ''

    @property
    def certificate(self):
        return self.certificate_path.read_text()

    def start(self):
        network = self.network
        bitcoin = ['--bitcoin.node=neutrino', f'--neutrino.connect=127.0.0.1:{network.peer_port}'] if self.is_light else [
            '--bitcoin.node=btcd', f'--btcd.rpchost=127.0.0.1:{network.rpc_port}', '--btcd.rpcuser=test',
            f'--btcd.rpcpass={network.password}', f'--btcd.rpccert={network.folder / "btcd.cert"}',
        ]
        if self.fee_url:
            bitcoin.append(f'--fee.url={self.fee_url}')
        self.process = network.run(f'{self.name}.log', [
            network.lnd_dir / 'lnd', f'--lnddir={self.folder}', '--noseedbackup', f'--alias={self.name}',
            f'--rpclisten=127.0.0.1:{self.grpc}', f'--restlisten=127.0.0.1:{self.rest}',
            f'--listen=127.0.0.1:{self.peer}', '--bitcoin.regtest', '--trickledelay=50', *bitcoin,
        ])
        _wait(lambda: self.cli('getinfo'), f'the start of {self.name}')

    def _command(self, *arguments):
        return [str(self.network.lnd_dir / 'lncli'), f'--lnddir={self.folder}', '--network=regtest',
                f'--rpcserver=127.0.0.1:{self.grpc}', *map(str, arguments)]

    def cli(self, *arguments):
        answer = subprocess.run(self._command(*arguments), capture_output=True, text=True, timeout=30)
        if answer.returncode:
            raise RuntimeError(f'lncli {arguments[0]}: {answer.stderr.strip()}')
        return json.loads(answer.stdout)

    def bake(self, *permissions):
        """A macaroon, in hex, that allows only these things."""
        answer = subprocess.run(
            self._command('bakemacaroon', *permissions), capture_output=True, text=True, timeout=30, check=True,
        )
        return answer.stdout.strip()

    @property
    def pubkey(self):
        return self.cli('getinfo')['identity_pubkey']


class LightningNetwork:
    """Start-up takes a few seconds. stop ends every process it started."""

    def __init__(self, workdir, lnd_dir, btcd_dir):
        self.folder = Path(workdir) / 'lightning'
        self.folder.mkdir(parents=True)
        self.lnd_dir, self.btcd_dir = Path(lnd_dir), Path(btcd_dir)
        self.rpc_port, self.peer_port = _free_ports(2)
        self.password = secrets.token_hex(16)
        self.processes = []
        self.bitcoin = None
        self.seller = LightningNode(self, 'seller')
        self.buyer = LightningNode(self, 'buyer')

    def __enter__(self):
        try:
            self.start()
        except BaseException:
            self.stop()
            raise
        return self

    def __exit__(self, *_exc):
        self.stop()

    def run(self, log, command, **options):
        """Start a program that stop will end."""
        environment = {**os.environ, 'HOME': str(self.folder)}
        with open(self.folder / log, 'ab') as output:
            process = subprocess.Popen(
                [str(part) for part in command], stdin=subprocess.DEVNULL, env=environment,
                **{'stdout': output, 'stderr': subprocess.STDOUT, **options},
            )
        self.processes.append(process)
        return process

    def stop(self):
        self._end(reversed(self.processes))

    @staticmethod
    def _end(processes):
        """End programs one after another. LND is slow to end once its Bitcoin node is gone."""
        for process in processes:
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=10)

    # ---------- Bitcoin ----------

    def _start_bitcoin(self, *options):
        self.bitcoin = self.run('btcd.log', [
            self.btcd_dir / 'btcd', '--regtest', f'--datadir={self.folder / "btcd"}',
            f'--logdir={self.folder / "logs"}',
            f'--configfile={self.folder / "btcd.conf"}', '--txindex', '--nodnsseed',
            f'--listen=127.0.0.1:{self.peer_port}', f'--rpclisten=127.0.0.1:{self.rpc_port}',
            '--rpcuser=test', f'--rpcpass={self.password}',
            f'--rpccert={self.folder / "btcd.cert"}', f'--rpckey={self.folder / "btcd.key"}', *options,
        ])
        _wait(lambda: self.bitcoin_rpc('getblockcount') is not None, 'the start of btcd')

    def bitcoin_rpc(self, *arguments):
        answer = subprocess.run([
            str(self.btcd_dir / 'btcctl'), '--regtest', f'--configfile={self.folder / "btcctl.conf"}',
            f'--rpcserver=127.0.0.1:{self.rpc_port}', '--rpcuser=test', f'--rpcpass={self.password}',
            f'--rpccert={self.folder / "btcd.cert"}', *map(str, arguments),
        ], capture_output=True, text=True, timeout=60)
        if answer.returncode:
            raise RuntimeError(f'btcctl {arguments[0]}: {answer.stderr.strip()}')
        return answer.stdout.strip()

    @property
    def height(self):
        return int(self.bitcoin_rpc('getblockcount'))

    def mine(self, blocks=1):
        """Add Bitcoin blocks, and wait until both Lightning nodes have seen them."""
        self.bitcoin_rpc('generate', blocks)
        height = self.height
        for node in (self.seller, self.buyer):
            _wait(lambda node=node: self._has_seen(node, height), f'{node.name} reading the new blocks')

    @staticmethod
    def _has_seen(node, height):
        info = node.cli('getinfo')
        return info['block_height'] >= height and info['synced_to_chain']

    # ---------- Lightning ----------

    def start(self):
        (self.folder / 'btcd.conf').touch()
        (self.folder / 'btcctl.conf').touch()
        self._start_bitcoin()
        self.buyer.start()
        address = self.buyer.cli('newaddress', 'p2wkh')['address']
        # btcd only learns whom to pay for blocks when it starts.
        self._end([self.buyer.process, self.bitcoin])
        self._start_bitcoin(f'--miningaddr={address}')
        # Coins from blocks can be spent after 100 more, and SegWit needs three rounds of 144.
        self.bitcoin_rpc('generate', 450)
        self.buyer.start()
        self.seller.start()
        self.seller.macaroon_hex = self.seller.bake('info:read', 'invoices:read', 'invoices:write')
        self.mine()
        _wait(lambda: int(self.buyer.cli('walletbalance')['confirmed_balance']) > 2 * CAPACITY, "the buyer's coins")
        seller = self.seller.pubkey
        self.buyer.cli('connect', f'{seller}@127.0.0.1:{self.seller.peer}')
        _wait(lambda: self.buyer.cli('openchannel', f'--node_key={seller}', f'--local_amt={CAPACITY}'), 'the channel')
        self.mine(6)
        _wait(lambda: all(
            any(channel['active'] for channel in node.cli('listchannels')['channels'])
            for node in (self.seller, self.buyer)
        ), 'opening the channel')
        _wait(lambda: self.buyer.cli('queryroutes', seller, 1000)['routes'], "the buyer's way to the seller")

    def pay(self, invoice, timeout=600):
        """The buyer pays an invoice in the background."""
        return Payment(self.run(
            'pay.log', self.buyer._command('payinvoice', '--force', '--json', f'--timeout={timeout}s', invoice),
            stdout=subprocess.PIPE, text=True,
        ))
