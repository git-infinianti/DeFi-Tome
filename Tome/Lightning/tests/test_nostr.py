import base64
from copy import deepcopy

from django.test import SimpleTestCase

from Lightning import nostr
from Lightning.errors import LightningError

from . import evrlight_examples as examples

ONE = '0' * 63 + '1'
TWO = '0' * 63 + '2'


class EventTests(SimpleTestCase):
    def test_real_events_are_genuine(self):
        self.assertTrue(nostr.verify_event(examples.REAL_OFFER))
        self.assertTrue(nostr.verify_event(examples.REAL_STATUS))

    def test_an_event_the_original_page_signed_is_genuine(self):
        self.assertTrue(nostr.verify_event(examples.PAGE_EVENT))

    def test_our_event_gets_the_same_id_as_on_the_original_page(self):
        page = examples.PAGE_EVENT
        text = nostr._event_id({**page, 'id': None, 'sig': None})
        self.assertEqual(text, page['id'])

    def test_our_own_event(self):
        event = nostr.make_event(ONE, nostr.KIND_OFFER, 'hello', [('d', 'x')], created_at=5)
        self.assertTrue(nostr.verify_event(event))
        self.assertEqual(event['pubkey'], '79be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798')
        self.assertEqual((event['tags'], event['created_at']), ([['d', 'x']], 5))
        self.assertEqual(set(event), set(nostr.EVENT_FIELDS))

    def test_a_new_key_works(self):
        self.assertTrue(nostr.verify_event(nostr.make_event(nostr.new_key(), 1, '')))

    def test_changed_or_badly_formed_events_are_refused(self):
        good = examples.REAL_STATUS
        changes = [
            {'content': good['content'] + ' '}, {'created_at': good['created_at'] + 1}, {'kind': 1}, {'tags': []},
            {'pubkey': examples.REAL_OFFER['pubkey'][:-1] + '0'}, {'sig': examples.REAL_OFFER['sig']},
            {'id': good['id'].upper()}, {'sig': good['sig'][:-2]}, {'sig': None}, {'id': 7},
            {'created_at': float(good['created_at'])}, {'created_at': True}, {'created_at': -1},
            {'created_at': 10 ** 30},
            {'kind': '30042'}, {'kind': 70000}, {'tags': None}, {'tags': [['d', 1]]}, {'tags': ['d']},
            {'content': None}, {'content': '\ud800'},
        ]
        for change in changes:
            with self.subTest(change=change):
                self.assertFalse(nostr.verify_event({**good, **change}))
        for value in (None, [], 'x', {}, {'id': good['id']}):
            self.assertFalse(nostr.verify_event(value))

    def test_a_correct_id_with_a_wrong_signature_is_refused(self):
        event = deepcopy(examples.REAL_STATUS)
        event['content'] = 'forged'
        event['id'] = nostr._event_id(event)
        self.assertFalse(nostr.verify_event(event))


class PrivateMessageTests(SimpleTestCase):
    def test_official_example(self):
        # The first example in the NIP-44 test file.
        payload = nostr.encrypt(ONE, nostr.public_key(TWO), 'a', nonce=bytes.fromhex(ONE))
        self.assertEqual(nostr.conversation_key(ONE, nostr.public_key(TWO)).hex(),
                         'c41c775356fd92eadc63ff5a0dc1da211b268cbea22316767095b2871ea1412d')
        self.assertEqual(payload, (
            'AgAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAABee0G5VSK0/9YypIObAtDKfYEAjD35uVkHyB0F4DwrcNaCXlCWZ'
            'KaArsGrY6M9wnuTMxWfp1RTN9Xga8no+kF5Vsb'
        ))

    def test_reads_what_the_original_page_wrote(self):
        for payload, text in ((examples.PAGE_PAYLOAD, examples.PAGE_TEXT),
                              (examples.PAGE_LONG_PAYLOAD, examples.PAGE_LONG_TEXT)):
            self.assertEqual(nostr.decrypt(examples.PAGE_READER_KEY, examples.PAGE_WRITER, payload), text)

    def test_message_sizes(self):
        sizes = {1: 32, 32: 32, 33: 64, 64: 64, 65: 96, 256: 256, 257: 320, 321: 384, 1000: 1024, 65535: 65536}
        for length, padded in sizes.items():
            with self.subTest(length=length):
                self.assertEqual(nostr._padded_length(length), padded)
                payload = nostr.encrypt(ONE, nostr.public_key(TWO), 'x' * length)
                self.assertEqual(len(base64.b64decode(payload)), 1 + 32 + 2 + padded + 32)
                self.assertEqual(nostr.decrypt(TWO, nostr.public_key(ONE), payload), 'x' * length)

    def test_empty_and_huge_messages_are_not_sent(self):
        for text in ('', 'x' * 65536):
            with self.assertRaises(LightningError):
                nostr.encrypt(ONE, nostr.public_key(TWO), text)

    def test_altered_messages_are_refused(self):
        raw = base64.b64decode(examples.PAGE_PAYLOAD)
        altered = [base64.b64encode(raw[:at] + bytes([raw[at] ^ 1]) + raw[at + 1:]).decode() for at in (0, 1, 40, -1)]
        for payload in altered + ['', None, '#' + 'A' * 200, 'é' * 140, 'A' * 140, 'A' * 100000,
                                  examples.PAGE_PAYLOAD[:-4], examples.PAGE_PAYLOAD + '\n']:
            with self.subTest(payload=str(payload)[:20]), self.assertRaises(LightningError):
                nostr.decrypt(examples.PAGE_READER_KEY, examples.PAGE_WRITER, payload)

    def test_somebody_else_cannot_read_it(self):
        with self.assertRaises(LightningError):
            nostr.decrypt(ONE, examples.PAGE_WRITER, examples.PAGE_PAYLOAD)

    def test_a_key_that_does_not_exist(self):
        with self.assertRaises(LightningError):
            nostr.decrypt(ONE, 'f' * 64, examples.PAGE_PAYLOAD)
