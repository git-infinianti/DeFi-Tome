import hashlib

from coincurve import PrivateKey
from django.test import SimpleTestCase

from Lightning.bolt11 import CHARSET, _checksum, decode
from Lightning.errors import LightningError

# The first example of the BOLT 11 specification, and the public key it gives for all of them.
DONATION = (
    'lnbc1pvjluezsp5zyg3zyg3zyg3zyg3zyg3zyg3zyg3zyg3zyg3zyg3zyg3zyg3zygspp5qqqsyqcyq5rqwzqfqqqsyqcyq5rqwzqfqqqsyqcy'
    'q5rqwzqfqypqdpl2pkx2ctnv5sxxmmwwd5kgetjypeh2ursdae8g6twvus8g6rfwvs8qun0dfjkxaq9qrsgq357wnc5r2ueh7ck6q93dj32dlq'
    'nls087fxdwk8qakdyafkq3yap9us6v52vjjsrvywa6rt52cm9r9zqt8r2t7mlcwspyetp5h2tztugp9lfyql'
)
EXAMPLE_KEY = '03e7156ae33b0a208d0744199163177e909e80176e55d97a2f221ede0f934dd9ad'
# Made by a real LND 0.21.8 on a private network.
FROM_LND = (
    'lnbcrt15u1p4n9whspp504tlxvc93rv6m883d3frem0jnlnrlw3m6z8uy5g354edr2kvafxsdqdw3jhxapqu2p2ccqzzsxqzjcsp5s6srj7s5u'
    '4ccsgclnyccy4e40mj6v3rxx3nu45peku9v0x4yy3ns9qxpqysgqr2987g3xcs8pevfes95e6agz9qe68gup5knv3l822xz0ls8pmwa9gqpptd'
    '0vuyk6stat2p24xuehznr7uweznyla9gr6knnt5m2cdtsppmsmh2'
)
KEY = PrivateKey(b'\x07' * 32)


def words(data):
    bits = ''.join(f'{byte:08b}' for byte in data)
    bits += '0' * (-len(bits) % 5)
    return [int(bits[at:at + 5], 2) for at in range(0, len(bits), 5)]


def field(tag, value):
    return [CHARSET.index(tag), len(value) >> 5, len(value) & 31, *value]


def make(prefix='lntb10u', fields=(), key=KEY, hash_field=True):
    """An invoice signed with a test key."""
    data = [0, 0, 0, 0, 0, 0, 9]
    if hash_field:
        data += field('p', words(b'\x01' * 32))
    for item in fields:
        data += item
    size = (5 * len(data) + 7) // 8
    bits = ''.join(f'{word:05b}' for word in data).ljust(size * 8, '0')
    message = prefix.encode() + int(bits, 2).to_bytes(size, 'big')
    data += words(key.sign_recoverable(hashlib.sha256(message).digest(), hasher=None))
    expanded = [ord(letter) >> 5 for letter in prefix] + [0] + [ord(letter) & 31 for letter in prefix]
    total = _checksum(expanded + data + [0] * 6) ^ 1
    return prefix + '1' + ''.join(CHARSET[word] for word in data + [total >> 5 * (5 - at) & 31 for at in range(6)])


class DecodeTests(SimpleTestCase):
    def test_specification_example(self):
        for text in (DONATION, DONATION.upper(), f' lightning:{DONATION}\n'):
            invoice = decode(text)
            self.assertEqual(invoice.payee, EXAMPLE_KEY)
            self.assertEqual(invoice.payment_hash, '0001020304050607080900010203040506070809000102030405060708090102')
            self.assertEqual((invoice.network_prefix, invoice.sats, invoice.created_at), ('bc', None, 1496314658))
            self.assertEqual((invoice.expiry_seconds, invoice.min_final_cltv), (3600, 18))

    def test_invoice_from_lnd(self):
        invoice = decode(FROM_LND)
        self.assertEqual((invoice.network_prefix, invoice.sats, invoice.created_at), ('bcrt', 1500, 1798486768))
        self.assertEqual((invoice.expiry_seconds, invoice.min_final_cltv), (600, 80))
        self.assertEqual(invoice.payment_hash, '7d57f3330588d9ad9cf16c523cedf29fe63fba3bd08fc25111a572d1aaccea4d')
        self.assertEqual(invoice.payee, '0300d625acb19daaefeb5fec8bb497cbfc06ae38c2ede6becbfb00f8346cda53a8')

    def test_amounts(self):
        cases = {
            'lntb': None, 'lntb2': 200_000_000, 'lntb20m': 2_000_000, 'lnbcrt2500u': 250_000,
            'lntbs10n': 1, 'lntb10000p': 1, 'lntb123450n': 12_345,
        }
        for prefix, sats in cases.items():
            self.assertEqual(decode(make(prefix)).sats, sats, prefix)
        for prefix in ('lntb1n', 'lntb10001p', 'lntb1p', 'lntb0u', 'lntb01u', 'lntb5x', 'lnxx10u', 'lntb' + '9' * 5000):
            with self.assertRaises(LightningError, msg=prefix):
                decode(make(prefix))

    def test_every_changed_letter_is_noticed(self):
        for at in range(len(FROM_LND)):
            changed = FROM_LND[:at] + ('q' if FROM_LND[at] != 'q' else 'p') + FROM_LND[at + 1:]
            with self.assertRaises(LightningError):
                decode(changed)

    def test_payee_field_must_be_the_signer(self):
        named = field('n', words(KEY.public_key.format()))
        self.assertEqual(decode(make(fields=[named])).payee, KEY.public_key.format().hex())
        with self.assertRaises(LightningError):
            decode(make(fields=[named], key=PrivateKey(b'\x08' * 32)))

    def test_ambiguous_or_incomplete_invoices_are_refused(self):
        again = field('p', words(b'\x02' * 32))
        for broken in (
            make(hash_field=False), make(fields=[again]), make(fields=[field('x', [1]), field('x', [2])]),
            make(fields=[field('x', [31] * 10)]), make(fields=[[1, 0, 9, 1]]), make(fields=[[1]]),
            '', None, 'lntb', 'lntb1', 'hello', DONATION[:-1], DONATION[0].upper() + DONATION[1:], 'lntb1\u212a',
        ):
            with self.assertRaises(LightningError):
                decode(broken)

    def test_fields_of_another_length_are_skipped(self):
        odd = field('p', words(b'\x02' * 31))
        self.assertEqual(decode(make(fields=[odd])).payment_hash, '01' * 32)
