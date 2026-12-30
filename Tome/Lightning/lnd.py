"""Talk to a Lightning node (LND) about held payments, over its REST interface.

A held payment arrives at the node but is only kept once the secret behind it is known.
Only invoices are ever made, looked up, accepted and cancelled. The site's own node also watches
people's bitcoin addresses and passes on transactions. Only signed_payment can use the node's money, with
a key of its own, to pay sellers what the site received for them.
"""
import base64
import hashlib
import http.client
import ipaddress
import json
import re
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from django.conf import settings

from Tome.rpc_client import (
    NETWORK_MAINNET,
    BroadcastBlockedError,
    assert_broadcast_allowed,
    get_current_network_mode,
)

from .errors import LightningError

# Seconds for a whole call, however many addresses the node's name leads to.
TIMEOUT = 10
CONNECT_TIMEOUT = 4
MAX_ADDRESSES = 3
MAX_ANSWER = 1_000_000
# The list of transactions holds each one in full.
MAX_TRANSACTIONS_ANSWER = 20_000_000
# Passing on a transaction can take a while.
PUBLISH_TIMEOUT = 40
TEST_NETWORKS = ('testnet', 'testnet4', 'signet', 'regtest')
REAL_NETWORKS = ('mainnet',)
STATES = ('OPEN', 'ACCEPTED', 'SETTLED', 'CANCELED')
# gRPC codes for a caller who is not allowed in, and for trouble that passes.
_NOT_ALLOWED = (7, 16)
_TEMPORARY = (1, 4, 8, 10, 14)
# LND has no code of its own for a macaroon that it cannot read or does not know.
_MACAROON_TROUBLE = ('macaroon', 'permission denied', 'verification failed', 'unmarshal v')
_CERTIFICATE = re.compile(r'-----BEGIN CERTIFICATE-----([A-Za-z0-9+/=\s]+)-----END CERTIFICATE-----')
# Addresses that lead to another, perhaps private, IPv4 address.
_NAT64 = ipaddress.ip_network('64:ff9b::/96')


class LndUnavailable(LightningError):
    """No usable answer. What was asked may or may not have happened, so ask again later."""


class LndRefused(LightningError):
    """The node definitely did not do it. detail is the node's own reason."""

    def __init__(self, message, code=0, detail=''):
        super().__init__(message)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class NodeInfo:
    name: str
    pubkey: str
    network: str
    synced: bool


@dataclass(frozen=True)
class Coin:
    """An unspent output on a bitcoin address."""

    txid: str
    index: int
    sats: int
    confirmations: int


@dataclass(frozen=True)
class InvoiceState:
    """An invoice as the node sees it. The two heights are 0 unless a payment is held."""

    state: str
    sats: int
    accept_height_expiry: int   # the Bitcoin block at which the held payment goes back
    height: int                 # the node's newest Bitcoin block


def _hex(value, label):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-fA-F]{64}', value):
        raise LightningError(f'The {label} is not valid.')
    return bytes.fromhex(value)


def _is_public(address):
    ip = ipaddress.ip_address(address.partition('%')[0])
    if ip.version == 6:
        if ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        elif ip.sixtofour or ip.teredo or ip in _NAT64:
            return False
    return ip.is_global and not ip.is_multicast


class _Connection(http.client.HTTPSConnection):
    """One request to one checked address. The certificate is checked before anything is sent."""

    def __init__(self, host, port, address, certificate, connect_timeout, timeout):
        context = ssl.create_default_context()
        if certificate:
            # Trust exactly this certificate, which is compared below, and no authority.
            context.check_hostname = False
            context.verify_mode = ssl.CERT_NONE
        super().__init__(host, port, timeout=timeout, context=context)
        self.address = address
        self.connect_timeout = connect_timeout
        self.certificate = certificate

    def connect(self):
        plain = socket.create_connection((self.address, self.port), self.connect_timeout)
        plain.settimeout(self.timeout)
        self.sock = self._context.wrap_socket(plain, server_hostname=self.host, do_handshake_on_connect=False)
        # http.client forgets the socket once the answer starts, and it may still have to be cut.
        self.line = self.sock

    def shake_hands(self):
        self.sock.do_handshake()
        if self.certificate and self.sock.getpeercert(binary_form=True) != self.certificate:
            raise ssl.SSLCertVerificationError('The node shows another certificate.')

    def cut(self):
        """End a call that takes too long, whatever it is waiting for."""
        try:
            socket.socket.shutdown(self.line, socket.SHUT_RDWR)
        except OSError:
            pass


class LndClient:
    """One Lightning node.

    With a certificate, exactly that one is accepted. Without, a public authority must vouch for it.
    Unless allow_private, the node must be on the public internet, so that nobody can use this
    site to reach machines behind it.
    """

    def __init__(self, url, macaroon_hex, certificate_pem='', allow_private=False):
        try:
            parts = urlsplit(str(url).strip())
            self.host, self.port = parts.hostname, parts.port or 443
        except ValueError:
            self.host = None
        if not self.host or not re.fullmatch(r'[A-Za-z0-9.:-]+', self.host) or parts.scheme != 'https' \
                or parts.username is not None or parts.password is not None or parts.query or parts.fragment \
                or not re.fullmatch(r'[A-Za-z0-9._~/-]*', parts.path):
            raise LightningError('The node address must look like https://node.example.com:8080')
        self.path = parts.path.rstrip('/')
        self.macaroon = re.sub(r'\s', '', str(macaroon_hex or ''))
        if not re.fullmatch('(?:[0-9a-fA-F]{2}){20,4000}', self.macaroon):
            raise LightningError('The macaroon must be pasted as hex: only the characters 0-9 and a-f.')
        self.certificate = self._certificate(certificate_pem)
        self.allow_private = allow_private

    def __repr__(self):
        return f'<LndClient {self.host}:{self.port}>'

    @property
    def place(self):
        return self.host, self.port, self.path

    def details(self):
        """What it takes to make this client again."""
        host = f'[{self.host}]' if ':' in self.host else self.host
        return {
            'url': f'https://{host}:{self.port}{self.path}', 'macaroon_hex': self.macaroon,
            'certificate_pem': ssl.DER_cert_to_PEM_cert(self.certificate) if self.certificate else '',
            'allow_private': self.allow_private,
        }

    @staticmethod
    def _certificate(pem):
        if not str(pem or '').strip():
            return b''
        match = _CERTIFICATE.search(str(pem))
        try:
            der = base64.b64decode(''.join(match[1].split()), validate=True) if match else b''
        except ValueError:
            der = b''
        if len(der) < 64:
            raise LightningError('The certificate must be the whole text of the tls.cert file.')
        return der

    # ---------- Asking ----------

    def _addresses(self):
        try:
            found = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError) as exc:
            raise LndUnavailable('The Lightning node was not found. Check its address.') from exc
        addresses = list(dict.fromkeys(item[4][0] for item in found))
        if not self.allow_private and not all(_is_public(address) for address in addresses):
            raise LndUnavailable('The Lightning node must have an address on the public internet.')
        return addresses

    def _call(self, method, path, body=None, timeout=None, largest=MAX_ANSWER):
        """The node's answer to one call. Tries each of the host's checked addresses until one connects."""
        timeout = timeout or TIMEOUT
        connection, addresses, started = None, self._addresses(), time.monotonic()

        def left():
            return max(0.1, started + timeout - time.monotonic())

        for address in addresses[:MAX_ADDRESSES]:
            connection = _Connection(
                self.host, self.port, address, self.certificate, min(CONNECT_TIMEOUT, left()), timeout,
            )
            try:
                connection.connect()
                break
            except OSError:
                connection = None
        if connection is None:
            raise LndUnavailable('The Lightning node did not answer. Check that it is running and can be reached.')
        timer = threading.Timer(left(), connection.cut)
        timer.daemon = True
        timer.start()
        try:
            connection.shake_hands()
            connection.request(
                method, self.path + path, json.dumps(body) if body is not None else None,
                {'Grpc-Metadata-macaroon': self.macaroon, 'Accept': 'application/json', 'Connection': 'close'},
            )
            response = connection.getresponse()
            status, answer = response.status, response.read(largest + 1)
        except ssl.SSLCertVerificationError as exc:
            raise LndUnavailable(
                'The Lightning node did not show the expected certificate, so nothing was sent to it.'
            ) from exc
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise LndUnavailable('The Lightning node did not answer. Try again in a moment.') from exc
        finally:
            timer.cancel()
            connection.close()
        return self._read(status, answer, largest)

    @staticmethod
    def _read(status, answer, largest=MAX_ANSWER):
        try:
            data = json.loads(answer) if len(answer) <= largest else None
        except (ValueError, RecursionError):
            data = None
        if not isinstance(data, dict):
            raise LndUnavailable('The answer did not come from a Lightning node. Check its address.')
        if status == 200:
            return data
        code, detail = data.get('code'), str(data.get('message') or data.get('error') or '')[:300]
        reason = detail.lower()
        if code in _NOT_ALLOWED or status in (401, 403) or any(word in reason for word in _MACAROON_TROUBLE):
            # Not a final no: the owner can fix this while a payment is waiting.
            raise LndUnavailable('The Lightning node did not accept the macaroon. It must allow info and invoices.')
        if type(code) is not int or code in _TEMPORARY or 'wallet' in reason or 'start' in reason:
            raise LndUnavailable('The Lightning node is not ready. It may be locked or still starting.')
        raise LndRefused('The Lightning node refused this.', code, detail)

    # ---------- What a node can be asked ----------

    def info(self):
        data = self._call('GET', '/v1/getinfo')
        try:
            chain, pubkey = data['chains'][0], data['identity_pubkey']
            if not re.fullmatch('0[23][0-9a-f]{64}', pubkey):
                raise ValueError('The public key is not valid.')
            return NodeInfo(
                str(data.get('alias') or '')[:64], pubkey, str(chain['network']), data.get('synced_to_chain') is True,
            )
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise self._unclear() from exc

    @staticmethod
    def _unclear():
        return LndUnavailable('The Lightning node sent an answer that cannot be used.')

    def add_hold_invoice(self, payment_hash_hex, sats, memo, expiry_seconds, cltv_expiry):
        """Make an invoice whose payment is held until settle or cancel. Returns the invoice text."""
        payment_hash = _hex(payment_hash_hex, 'payment hash')
        for number in (sats, expiry_seconds, cltv_expiry):
            if type(number) is not int or number <= 0:
                raise LightningError('The invoice needs whole numbers above zero.')
        data = self._call('POST', '/v2/invoices/hodl', {
            'hash': base64.b64encode(payment_hash).decode(),
            'value': str(sats),
            'memo': str(memo)[:600],
            'expiry': str(expiry_seconds),
            'cltv_expiry': str(cltv_expiry),
            # Adds the way to channels that are not announced, without which many nodes cannot be paid.
            'private': True,
        })
        request = data.get('payment_request')
        if not isinstance(request, str) or not request:
            raise self._unclear()
        return request

    def lookup(self, payment_hash_hex):
        """The invoice's state, or None when the node has no invoice for this hash."""
        key = base64.urlsafe_b64encode(_hex(payment_hash_hex, 'payment hash')).decode()
        try:
            data = self._call('GET', f'/v2/invoices/lookup?payment_hash={key.replace("=", "%3D")}')
        except LndRefused as exc:
            if exc.code == 5 or 'unable to locate invoice' in exc.detail or 'no existing invoices' in exc.detail:
                return None
            raise LndUnavailable('The Lightning node could not look up the invoice.') from exc
        try:
            state, sats, expiry = data['state'], int(data['value']), 0
            if state not in STATES or base64.b64decode(data['r_hash']).hex() != payment_hash_hex.lower():
                raise ValueError('This is another invoice.')
            if state == 'ACCEPTED':
                expiry = min(int(htlc['expiry_height']) for htlc in data['htlcs'] if htlc['state'] == 'ACCEPTED')
        except (KeyError, TypeError, ValueError) as exc:
            raise self._unclear() from exc
        return InvoiceState(state, sats, expiry, self._height() if expiry else 0)

    def _height(self):
        height = self._call('GET', '/v1/getinfo').get('block_height')
        if type(height) is not int or height <= 0:
            raise self._unclear()
        return height

    def settle(self, preimage_hex):
        """Keep a held payment by showing its secret. Doing it twice is fine.

        LndRefused means that the payment can never be kept, because it went back.
        """
        preimage = _hex(preimage_hex, 'payment secret')
        self._finish(
            '/v2/invoices/settle', {'preimage': base64.b64encode(preimage).decode()},
            hashlib.sha256(preimage).hexdigest(), done=('SETTLED',), too_late=('CANCELED',),
        )

    def cancel(self, payment_hash_hex):
        """Send a held payment back and close the invoice. Doing it twice is fine, or without an invoice.

        LndRefused means that the payment was already kept.
        """
        payment_hash = _hex(payment_hash_hex, 'payment hash')
        self._finish(
            '/v2/invoices/cancel', {'payment_hash': base64.b64encode(payment_hash).decode()},
            payment_hash_hex, done=('CANCELED', None), too_late=('SETTLED',),
        )

    def _finish(self, path, body, payment_hash_hex, done, too_late):
        """Settle or cancel. The invoice's state decides what a refusal means, not its wording."""
        try:
            self._call('POST', path, body)
        except LndRefused as exc:
            found = self.lookup(payment_hash_hex)
            state = found and found.state
            if state in done:
                return
            if state in too_late:
                raise
            raise LndUnavailable('The Lightning node could not do this yet. Try again in a moment.') from exc

    # ---------- Bitcoin addresses of the people here ----------

    def watch(self, public_key):
        """Follow the coins on the address of a public key. The node cannot spend them. Twice is fine."""
        try:
            self._call('POST', '/v2/wallet/key/import', {
                'public_key': base64.b64encode(public_key).decode(), 'address_type': 'WITNESS_PUBKEY_HASH',
            })
        except LndRefused as exc:
            if 'already exists' not in exc.detail:
                raise

    def coins(self, address):
        """The unspent coins on a watched address."""
        return self._unspent('imported', 0, address)

    def own_coins(self):
        """The node's own unspent coins that are in a block."""
        return self._unspent('default', 1)

    def _unspent(self, account, min_confs, address=None):
        data = self._call('POST', '/v2/wallet/utxos', {
            'min_confs': min_confs, 'max_confs': 2 ** 31 - 1, 'account': account,
        }, largest=MAX_TRANSACTIONS_ANSWER)
        try:
            return [
                Coin(
                    _hex(item['outpoint']['txid_str'], 'transaction').hex(), int(item['outpoint'].get('output_index') or 0),
                    int(item['amount_sat']), int(item.get('confirmations') or 0),
                )
                for item in data.get('utxos') or [] if address in (None, item['address'])
            ]
        except (KeyError, TypeError, ValueError, AttributeError) as exc:
            raise self._unclear() from exc

    def transactions(self):
        """Every transaction the node follows, as it describes them."""
        found = self._call('GET', '/v1/transactions', largest=MAX_TRANSACTIONS_ANSWER).get('transactions') or []
        if not isinstance(found, list):
            raise self._unclear()
        return found

    def publish(self, raw):
        """Pass on a signed transaction. LndRefused means that the network does not have it."""
        data = self._call(
            'POST', '/v2/wallet/tx', {'tx_hex': base64.b64encode(raw).decode()}, timeout=PUBLISH_TIMEOUT,
        )
        if data.get('publish_error'):
            raise LndRefused('The Bitcoin network refused this.', detail=str(data['publish_error'])[:300])

    def signed_payment(self, address, sats, fee_rate, outpoints):
        """A signed transaction that pays from these coins of the node, and no others. It is not sent.

        The node keeps the coins aside for ten minutes.
        """
        funded = self._call('POST', '/v2/wallet/psbt/fund', {
            'raw': {
                'inputs': [
                    {'txid_str': txid, 'output_index': int(index)}
                    for txid, _, index in (outpoint.partition(':') for outpoint in outpoints)
                ],
                'outputs': {address: str(sats)},
            },
            'sat_per_vbyte': str(fee_rate), 'min_confs': 1,
        }).get('funded_psbt')
        signed = self._call('POST', '/v2/wallet/psbt/finalize', {'funded_psbt': funded}).get('raw_final_tx')
        try:
            return base64.b64decode(signed, validate=True)
        except (TypeError, ValueError) as exc:
            raise self._unclear() from exc

    def deposit_address(self):
        """An address of the node itself, for coins that go into channels."""
        address = self._call('GET', '/v1/newaddress?type=UNUSED_WITNESS_PUBKEY_HASH').get('address')
        if not isinstance(address, str):
            raise self._unclear()
        return address

    def fee_rate(self, blocks):
        """Sats per virtual byte, rounded up, to be in a block within so many blocks."""
        answer = self._call('GET', f'/v2/wallet/estimatefee/{blocks}')
        try:
            per_thousand_weight, lowest = int(answer['sat_per_kw']), int(answer.get('min_relay_fee_sat_per_kw', 1))
        except (KeyError, TypeError, ValueError) as exc:
            raise self._unclear() from exc
        if per_thousand_weight <= 0:
            raise self._unclear()
        if not lowest:
            # The light client has not reached its source of fees since it started. It then answers with the
            # lowest fee there is, and a payment with that could wait for weeks.
            raise LightningError('The Lightning node does not know the network fees yet. Try again in a while.')
        return -(-per_thousand_weight * 4 // 1000)

    def reserve(self):
        """The sats the node must keep outside its channels, to be able to close them."""
        try:
            return int(self._call('GET', '/v1/balance/blockchain').get('reserved_balance_anchor_chan') or 0)
        except (TypeError, ValueError) as exc:
            raise self._unclear() from exc

    def funds(self):
        """What the node itself holds: (sats ready for channels, sats that can be received in sales)."""
        accounts = self._call('GET', '/v1/balance/blockchain').get('account_balance') or {}
        channels = self._call('GET', '/v1/channels').get('channels') or []
        try:
            own = int((accounts.get('default') or {}).get('confirmed_balance') or 0)
            room = sum(
                max(0, int(item.get('remote_balance') or 0) - int(item.get('remote_chan_reserve_sat') or 0))
                for item in channels if item.get('active')
            )
        except (TypeError, ValueError, AttributeError) as exc:
            raise self._unclear() from exc
        return own, room


# ---------- Whose node ----------

def setting_name(name):
    """Each network has its own node: LIGHTNING_LND_URL for test bitcoin, LIGHTNING_MAINNET_LND_URL for real."""
    return ('LIGHTNING_MAINNET_LND_' if get_current_network_mode() == NETWORK_MAINNET else 'LIGHTNING_LND_') + name


def site_setting(name):
    """URL, CERT, MACAROON, WALLET_MACAROON or PAYOUT_MACAROON of the site's node on the network in use."""
    return getattr(settings, setting_name(name))


def _setting(value, label):
    """The content of a setting that holds a file's path, or the content itself in hex."""
    value = str(value or '').strip()
    if not value:
        return b''
    if re.fullmatch('(?:[0-9a-fA-F]{2})+', value):
        return bytes.fromhex(value)
    try:
        return Path(value).expanduser().read_bytes()
    except OSError as exc:
        raise LightningError(f"The site's Lightning node is not set up correctly: {label} cannot be read.") from exc


def _site_client(name):
    """The site's own node, with the key that a setting holds."""
    return LndClient(
        site_setting('URL'),
        _setting(site_setting(name), setting_name(name)).hex(),
        _setting(site_setting('CERT'), setting_name('CERT')).decode('utf-8', 'replace'),
        allow_private=True,
    )


def can_pay_out():
    """Whether the site can hand sellers what it receives for them. Until then only staff sell through it."""
    return bool(
        site_setting('URL') and site_setting('WALLET_MACAROON')
        and site_setting('PAYOUT_MACAROON')
    )


def node_for(user):
    """The Lightning node that receives a person's sales, or None.

    That is their own if they connected one, and otherwise the site's. Staff always use the site's.
    """
    from .models import LightningNode
    if user.is_staff and site_setting('URL'):
        return _site_client('MACAROON')
    node = LightningNode.objects.here().filter(user=user).first()
    if node:
        return LndClient(node.url, node.macaroon, node.certificate, allow_private=user.is_staff)
    return _site_client('MACAROON') if can_pay_out() else None


def is_site_node(node):
    if not site_setting('URL'):
        return False
    parts = urlsplit(site_setting('URL').strip())
    return node.place == (parts.hostname, parts.port or 443, parts.path.rstrip('/'))


def payout_node():
    """The site's own node, as the one that pays sellers. Its key can do nothing else."""
    if not can_pay_out():
        raise LightningError('Payouts are not switched on for this site.')
    return _site_client('PAYOUT_MACAROON')


def wallet_node():
    """The site's own node, as the one that watches people's bitcoin addresses, or None if not set up."""
    if not (site_setting('URL') and site_setting('WALLET_MACAROON')):
        return None
    return _site_client('WALLET_MACAROON')


def check_sending():
    """The switches in .env that stop all sending also stop bitcoin."""
    try:
        assert_broadcast_allowed('sendrawtransaction', get_current_network_mode())
    except BroadcastBlockedError as exc:
        raise LightningError(str(exc)) from exc


def check_network(info):
    """Refuse a node whose bitcoin does not fit the network in use: real on mainnet, and test on testnet."""
    if get_current_network_mode() == NETWORK_MAINNET:
        if info.network not in REAL_NETWORKS:
            raise LightningError('This node uses test bitcoin. Mainnet needs one that runs on the main Bitcoin network.')
    elif info.network not in TEST_NETWORKS:
        raise LightningError('This node uses real bitcoin. Testnet needs one that runs on a Bitcoin test network.')


def check_node(client):
    """What the node says about itself. Refuses one with the wrong bitcoin, or one that is behind."""
    info = client.info()
    check_network(info)
    if not info.synced:
        raise LightningError('This node is still catching up with the Bitcoin network. Try again when it is done.')
    return info
