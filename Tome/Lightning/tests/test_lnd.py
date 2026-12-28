import base64
import json
import ssl
import tempfile
import threading
import time
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase, override_settings

from Lightning.errors import LightningError
from Lightning.lnd import (
    InvoiceState, LndClient, LndRefused, LndUnavailable, _is_public, check_node, node_for,
)
from Lightning.models import LightningNode

MACAROON = '02' + 'ab' * 60
PREIMAGE = '11' * 32
HASH = '02d449a31fbb267c8f352e9968a79e3e5fc95c1bbeaa502fd6454ebde5a4bedc'
INFO = {
    'alias': 'my node', 'identity_pubkey': '02' + 'ab' * 32, 'synced_to_chain': True, 'block_height': 500,
    'chains': [{'chain': 'bitcoin', 'network': 'testnet4'}],
}


def new_certificate():
    """A self-signed certificate and its key, as LND makes them."""
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, 'lnd')])
    now = datetime.now(timezone.utc)
    certificate = x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()) \
        .serial_number(1).not_valid_before(now).not_valid_after(now + timedelta(days=1)).sign(key, hashes.SHA256())
    return certificate.public_bytes(serialization.Encoding.PEM).decode(), key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption(),
    ).decode()


def invoice(state, htlcs=()):
    payment_hash = base64.b64encode(bytes.fromhex(HASH)).decode()
    return {'state': state, 'value': '1500', 'r_hash': payment_hash, 'htlcs': list(htlcs)}


def error(code, message):
    return 500, {'code': code, 'message': message, 'details': []}


class FakeLnd(BaseHTTPRequestHandler):
    """Answers with what the test put in server.answers, and remembers what was asked."""

    def do_GET(self):
        size = int(self.headers.get('Content-Length') or 0)
        path = self.path.partition('?')[0]
        body = json.loads(self.rfile.read(size)) if size else None
        self.server.asked.append((self.command, self.path, body, self.headers.get('Grpc-Metadata-macaroon')))
        answer = self.server.answers[path]
        if callable(answer):
            return answer(self)
        status, data = answer if isinstance(answer, tuple) else (200, answer)
        data = data if isinstance(data, bytes) else json.dumps(data).encode()
        self.send_response(status)
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    do_POST = do_GET

    def log_message(self, *_args):
        pass


class ServerCase(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.certificate, key = new_certificate()
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder, 'both.pem')
            path.write_text(cls.certificate + key)
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(path)
        cls.server = ThreadingHTTPServer(('127.0.0.1', 0), FakeLnd)
        cls.server.handle_error = lambda *_args: None
        cls.server.socket = context.wrap_socket(cls.server.socket, server_side=True, do_handshake_on_connect=False)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def setUp(self):
        self.server.asked, self.server.answers = [], {'/v1/getinfo': INFO}

    def lnd(self, certificate=None, **options):
        return LndClient(
            f'https://127.0.0.1:{self.server.server_port}', MACAROON,
            self.certificate if certificate is None else certificate, **{'allow_private': True, **options},
        )


class CallTests(ServerCase):
    def test_info(self):
        info = check_node(self.lnd())
        self.assertEqual((info.name, info.pubkey), ('my node', '02' + 'ab' * 32))
        self.assertEqual((info.network, info.synced), ('testnet4', True))
        self.assertEqual(self.server.asked, [('GET', '/v1/getinfo', None, MACAROON)])

    def test_only_a_synced_test_network_node_is_good(self):
        for change in ({'synced_to_chain': False},
                       {'chains': [{'network': 'mainnet'}]}, {'chains': [{'network': 'simnet'}]},
                       {'chains': []}, {'identity_pubkey': 'x'}):
            self.server.answers['/v1/getinfo'] = {**INFO, **change}
            with self.assertRaises(LightningError, msg=change):
                check_node(self.lnd())

    def test_macaroon_only_goes_to_the_expected_certificate(self):
        other, _key = new_certificate()
        for certificate in (other, ''):
            with self.assertRaisesMessage(LndUnavailable, 'expected certificate'):
                self.lnd(certificate).info()
        self.assertEqual(self.server.asked, [])

    def test_private_addresses_are_refused_before_connecting(self):
        with patch('Lightning.lnd.socket.create_connection') as connect, \
                self.assertRaisesMessage(LndUnavailable, 'public internet'):
            self.lnd(allow_private=False).info()
        connect.assert_not_called()

    def test_many_dead_addresses_do_not_hold_up_the_others(self):
        found = [(2, 1, 6, '', (f'8.8.8.{number}', 443)) for number in range(1, 100)]
        with patch('Lightning.lnd.socket.getaddrinfo', return_value=found), \
                patch('Lightning.lnd.socket.create_connection', side_effect=TimeoutError) as connect:
            with self.assertRaises(LndUnavailable):
                LndClient('https://node.example.com', MACAROON).info()
        self.assertEqual(connect.call_count, 3)
        self.assertTrue(all(call.args[1] <= 4 for call in connect.call_args_list))

    def test_client_can_be_made_again(self):
        for url in ('https://node.example.com', 'https://[2001:db8::1]:8080/lnd/'):
            for certificate in ('', new_certificate()[0]):
                client = LndClient(url, MACAROON, certificate, allow_private=True)
                again = LndClient(**client.details())
                self.assertEqual(again.details(), client.details())
                self.assertEqual((again.place, again.certificate), (client.place, client.certificate))

    def test_connects_to_the_address_that_was_checked(self):
        found = [(2, 1, 6, '', ('8.8.8.8', 443))]
        with patch('Lightning.lnd.socket.getaddrinfo', return_value=found) as lookup, \
                patch('Lightning.lnd.socket.create_connection', side_effect=OSError) as connect:
            with self.assertRaises(LndUnavailable):
                LndClient('https://node.example.com', MACAROON).info()
            self.assertEqual(lookup.call_count, 1)
            self.assertEqual(connect.call_args.args[0], ('8.8.8.8', 443))
            # One private address among public ones is enough to refuse.
            lookup.return_value = [*found, (2, 1, 6, '', ('10.0.0.5', 443))]
            connect.reset_mock()
            with self.assertRaisesMessage(LndUnavailable, 'public internet'):
                LndClient('https://node.example.com', MACAROON).info()
            connect.assert_not_called()

    def test_redirects_and_strange_answers_are_not_followed(self):
        def redirect(handler):
            handler.send_response(302)
            handler.send_header('Location', '/v1/getinfo')
            handler.end_headers()
        large = b'"' + b'x' * 1_000_001 + b'"'
        for answer in (redirect, (200, b'<html>'), (200, b'[]'), (200, large), (502, b'Bad gateway')):
            self.server.asked = []
            self.server.answers['/start'] = answer
            with self.assertRaises(LndUnavailable):
                self.lnd()._call('GET', '/start')
            self.assertEqual(len(self.server.asked), 1)

    def test_a_slow_answer_is_cut_off(self):
        def drip(in_headers):
            def answer(handler):
                handler.send_response(200)
                if not in_headers:
                    handler.send_header('Content-Length', '100')
                    handler.end_headers()
                handler.wfile.flush()
                for _ in range(40):
                    time.sleep(0.1)
                    handler.connection.sendall(b'a')
            return answer
        for in_headers in (True, False):
            self.server.answers['/v1/getinfo'] = drip(in_headers)
            started = time.monotonic()
            with patch('Lightning.lnd.TIMEOUT', 0.5), self.assertRaises(LndUnavailable):
                self.lnd().info()
            self.assertLess(time.monotonic() - started, 2)

    def test_errors(self):
        cases = (
            (error(2, 'invoice with payment hash already exists'), LndRefused),
            (error(2, 'verification failed: signature mismatch after caveat verification'), LndUnavailable),
            (error(14, 'connection closed'), LndUnavailable),
            (error(2, 'wallet locked, unlock it to enable full RPC access'), LndUnavailable),
            ((404, {'error': 'page not found'}), LndUnavailable),
        )
        for answer, wanted in cases:
            self.server.answers['/v2/invoices/hodl'] = answer
            with self.assertRaises(LightningError) as caught:
                self.lnd().add_hold_invoice(HASH, 5, '', 600, 80)
            self.assertIs(type(caught.exception), wanted, answer)


class InvoiceTests(ServerCase):
    def test_add(self):
        self.server.answers['/v2/invoices/hodl'] = {'payment_request': 'lntb1'}
        self.assertEqual(self.lnd().add_hold_invoice(HASH, 1500, 'Item', 600, 80), 'lntb1')
        self.assertEqual(self.server.asked[0][2], {
            'hash': base64.b64encode(bytes.fromhex(HASH)).decode(), 'value': '1500', 'memo': 'Item',
            'expiry': '600', 'cltv_expiry': '80', 'private': True,
        })
        for bad in ((HASH, 0, '', 600, 80), (HASH, 1.5, '', 600, 80), ('ab', 5, '', 600, 80), (HASH, 5, '', 600, None)):
            with self.assertRaises(LightningError):
                self.lnd().add_hold_invoice(*bad)

    def lookup(self, answer):
        self.server.answers['/v2/invoices/lookup'] = answer
        return self.lnd().lookup(HASH)

    def test_lookup(self):
        self.assertEqual(self.lookup(invoice('OPEN')), InvoiceState('OPEN', 1500, 0, 0))
        self.assertEqual(self.server.asked[0][1], '/v2/invoices/lookup?payment_hash='
                         + base64.urlsafe_b64encode(bytes.fromhex(HASH)).decode().replace('=', '%3D'))
        held = [{'state': state, 'expiry_height': height} for state, height in (
            ('ACCEPTED', 560), ('CANCELED', 510), ('ACCEPTED', 555))]
        self.assertEqual(self.lookup(invoice('ACCEPTED', held)), InvoiceState('ACCEPTED', 1500, 555, 500))
        self.assertIsNone(self.lookup(error(5, 'not found')))
        self.assertIsNone(self.lookup(error(2, 'unable to locate invoice')))

    def test_unclear_lookups_are_not_answers(self):
        for answer in (error(2, 'database trouble'), invoice('ACCEPTED'), invoice('NEW'), {},
                       {**invoice('OPEN'), 'r_hash': base64.b64encode(b'x' * 32).decode()}):
            with self.assertRaises(LndUnavailable, msg=answer):
                self.lookup(answer)

    def test_settle_and_cancel(self):
        settle, cancel = '/v2/invoices/settle', '/v2/invoices/cancel'
        self.server.answers.update({settle: {}, cancel: {}})
        self.lnd().settle(PREIMAGE)
        self.lnd().cancel(HASH)
        self.assertEqual([item[2] for item in self.server.asked], [
            {'preimage': base64.b64encode(b'\x11' * 32).decode()},
            {'payment_hash': base64.b64encode(bytes.fromhex(HASH)).decode()},
        ])
        self.server.answers.update({settle: error(2, 'no'), cancel: error(2, 'no')})
        absent, held = error(5, 'not found'), invoice('ACCEPTED', [{'state': 'ACCEPTED', 'expiry_height': 9}])
        for found, settled, cancelled in (
            (invoice('SETTLED'), None, LndRefused),
            (invoice('CANCELED'), LndRefused, None),
            (absent, LndUnavailable, None),
            (held, LndUnavailable, LndUnavailable),
            (error(14, 'busy'), LndUnavailable, LndUnavailable),
        ):
            self.server.answers['/v2/invoices/lookup'] = found
            for action, value, wanted in ((self.lnd().settle, PREIMAGE, settled), (self.lnd().cancel, HASH, cancelled)):
                try:
                    action(value)
                    result = None
                except LightningError as exc:
                    result = type(exc)
                self.assertIs(result, wanted, (found, action.__name__))


class AddressTests(SimpleTestCase):
    def test_public_addresses(self):
        for address in ('8.8.8.8', '2606:4700::1111'):
            self.assertTrue(_is_public(address), address)
        for address in ('127.0.0.1', '10.1.2.3', '169.254.169.254', '100.64.0.1', '0.0.0.0', '224.0.1.1', '::1',
                        'fe80::1%eth0',
                        'fd00::1', '::ffff:127.0.0.1', '::ffff:10.0.0.1', '2002:7f00:1::', '64:ff9b::7f00:1'):
            self.assertFalse(_is_public(address), address)

    def test_bad_settings_are_refused(self):
        for url in ('http://node.example.com', 'node.example.com:8080', 'https://', 'https://user:pw@node.example.com',
                    'https://node.example.com/?a=1', 'https://node.example.com:99999', 'https://a b',
                    'https://a.com/\r\nX: 1', ''):
            with self.assertRaises(LightningError, msg=url):
                LndClient(url, MACAROON)
        for macaroon in ('', 'zz' * 60, 'ab', MACAROON + 'a', MACAROON[:-2] + '\u0661\u0661'):
            with self.assertRaises(LightningError, msg=macaroon):
                LndClient('https://node.example.com', macaroon)
        for certificate in ('hello', '-----BEGIN CERTIFICATE-----\nAAAA\n-----END CERTIFICATE-----'):
            with self.assertRaises(LightningError):
                LndClient('https://node.example.com', MACAROON, certificate)


class NodeForTests(TestCase):
    def setUp(self):
        self.staff = User.objects.create_user('staff', is_staff=True)
        self.person = User.objects.create_user('person')

    @override_settings(LIGHTNING_LND_URL='')
    def test_own_node(self):
        self.assertIsNone(node_for(self.person))
        for user, allowed in ((self.person, False), (self.staff, True)):
            LightningNode.objects.create(user=user, url='https://node.example.com:8080', macaroon=MACAROON)
            client = node_for(user)
            self.assertEqual((client.host, client.port, client.macaroon), ('node.example.com', 8080, MACAROON))
            self.assertIs(client.allow_private, allowed)

    def test_the_sites_node_is_for_staff(self):
        certificate, _key = new_certificate()
        with tempfile.TemporaryDirectory() as folder:
            macaroon, path = Path(folder, 'invoices.macaroon'), Path(folder, 'tls.cert')
            macaroon.write_bytes(bytes.fromhex(MACAROON))
            path.write_text(certificate)
            for values in ((str(macaroon), str(path)), (MACAROON, certificate.encode().hex())):
                with override_settings(LIGHTNING_LND_URL='https://127.0.0.1:8080', LIGHTNING_LND_MACAROON=values[0],
                                       LIGHTNING_LND_CERT=values[1]):
                    client = node_for(self.staff)
                    self.assertEqual(client.macaroon, MACAROON)
                    self.assertTrue(client.allow_private and client.certificate)
                    self.assertIsNone(node_for(self.person))
        with override_settings(LIGHTNING_LND_URL='https://127.0.0.1:8080', LIGHTNING_LND_MACAROON='/nowhere/x'):
            with self.assertRaisesMessage(LightningError, 'LIGHTNING_LND_MACAROON'):
                node_for(self.staff)
