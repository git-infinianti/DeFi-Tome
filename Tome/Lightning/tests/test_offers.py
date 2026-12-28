import json
from decimal import Decimal

from django.test import SimpleTestCase

from Lightning import chain, nostr, offers
from Lightning.errors import LightningError
from Lightning.models import LightningListing, LightningPurchase

from . import evrlight_examples as examples

KEY = '0' * 63 + '1'
OTHER_KEY = '0' * 63 + '2'


def listing(**changes):
    values = {
        'asset_name': 'TOME', 'price_sats': 1000, 'min_quantity': 2, 'max_quantity': 50,
        'evr_bundle': Decimal('1.00000000'), 'offer_id': 'ab' * 32, 'refund_key': KEY, 'nostr_key': OTHER_KEY,
    }
    return LightningListing(**{**values, **changes})


class OfferTests(SimpleTestCase):
    def test_what_a_listing_says(self):
        self.assertEqual(json.dumps(offers.offer_content(listing())), json.dumps({
            'offer_id': 'ab' * 32,
            'pubkey': '0279be667ef9dcbbac55a06295ce870b07029bfcdb2dce28d959f2815b16f81798',
            'seller_pubkey': 'c6047f9441ed7d6d3045406e95c07cd85c778e4b8cef3ca7abac09b95c709ee5',
            'asset_name': 'TOME', 'asset_min_amount': 2, 'asset_max_amount': 50,
            'fee_type': 'absolute', 'fee': 1, 'rate_asset_per_btc': 100000,
            'evr_bundle_amount': 1, 'rate_evr_per_btc': 100000000,
            'network': 'testnet', 'buyer_protocol_version': 3,
        }))

    def test_a_buyer_pays_the_price_and_two_sats(self):
        for price, quantity, bundle in ((1, 1, '1'), (3, 7, '0.1'), (333, 999, '2.5'), (9_999_998, 1, '0.00003')):
            content = offers.offer_content(listing(price_sats=price, evr_bundle=Decimal(bundle)))
            offer = offers.parse_offer(json.dumps(content))
            with self.subTest(price=price):
                self.assertEqual(offers.price_sats(offer, quantity), price * quantity + 2)

    def test_our_offers_can_be_read_back(self):
        for item in (listing(), listing(price_sats=3, evr_bundle=Decimal('0.5')), listing(asset_name='TOME#one')):
            content = offers.offer_content(item)
            self.assertEqual(offers.parse_offer(json.dumps(content)), content)

    def test_reads_a_real_offer(self):
        offer = offers.parse_offer(examples.REAL_OFFER['content'])
        self.assertEqual(offer, json.loads(examples.REAL_OFFER['content']))
        self.assertEqual(offers.price_sats(offer, 15), 79)

    def test_no_fee_is_fine(self):
        self.assertEqual(offers.parse_offer(self.changed(fee=0))['fee'], 0)

    def changed(self, **changes):
        return json.dumps({**json.loads(examples.REAL_OFFER['content']), **changes})

    def test_bad_offers_are_refused(self):
        changes = [
            {'extra': 1}, {'network': 'mainnet'}, {'network': None}, {'buyer_protocol_version': 2},
            {'buyer_protocol_version': '3'}, {'buyer_protocol_version': True}, {'offer_id': 'AB' * 32},
            {'offer_id': 5}, {'offer_id': 'ab' * 31}, {'pubkey': '02' + 'f' * 64},
            {'pubkey': '04' + 'a' * 64}, {'pubkey': None},
            {'seller_pubkey': 'x' * 64}, {'asset_name': 'swapasset'}, {'asset_name': ' TOME'},
            {'asset_name': 'TOME/SUB'},
            {'asset_name': '$TOME'}, {'asset_name': '#TOME'}, {'asset_name': 'TOME!'}, {'asset_name': 'EVR'},
            {'asset_name': '<b>'}, {'asset_name': None}, {'asset_name': ['TOME']}, {'asset_name': 'A' * 40},
            {'asset_min_amount': 0}, {'asset_min_amount': 41}, {'asset_min_amount': '1'}, {'asset_min_amount': True},
            {'asset_max_amount': 21e9 + 1}, {'asset_max_amount': float('nan')}, {'fee_type': 'other'}, {'fee_type': []},
            {'fee': -1}, {'fee': 101}, {'fee': None}, {'rate_asset_per_btc': 0}, {'rate_asset_per_btc': float('inf')},
            {'rate_asset_per_btc': 10 ** 400}, {'rate_evr_per_btc': -1}, {'evr_bundle_amount': 0.00002},
            {'evr_bundle_amount': 1001},
        ]
        for change in changes:
            with self.subTest(change=str(change)[:60]), self.assertRaises(LightningError):
                offers.parse_offer(self.changed(**change))
        incomplete = json.loads(self.changed())
        del incomplete['asset_name']
        for text in ('', '[]', 'null', '{', '[' * 4000, ' ' * 5000, None, json.dumps(incomplete), '9' * 4090):
            with self.subTest(text=str(text)[:20]), self.assertRaises(LightningError):
                offers.parse_offer(text)


class PriceTests(SimpleTestCase):
    def price(self, quantity, rate, bundle=2, evr_rate=100000000, fee_type='percentage', fee=2):
        return offers.price_sats({'rate_asset_per_btc': rate, 'evr_bundle_amount': bundle, 'rate_evr_per_btc': evr_rate,
                                  'fee_type': fee_type, 'fee': fee}, quantity)

    def test_same_as_the_original_page(self):
        # Worked out by the original buyer page. The first three end in exactly a half on
        # paper, but JavaScript's approximation is just under it, so they go down.
        self.assertEqual(self.price(241, 12500000, fee=5), 2026)
        self.assertEqual(self.price(1676, 12500000, fee=5), 14080)
        self.assertEqual(self.price(946, 12500000, fee=5), 7948)
        self.assertEqual(self.price(1836, 12500000, fee=5), 15425)
        self.assertEqual(self.price(2961, 12500000, fee=5), 24875)
        self.assertEqual(self.price(1535, 20000000, bundle=.5, fee_type='absolute', fee=1), 7676)
        self.assertEqual(self.price(3828, 800000000, bundle=.5, fee_type='absolute', fee=.5), 480)

    def test_limits(self):
        self.assertEqual(self.price(1, 10, bundle=0, fee=0), 10_000_000)
        self.assertEqual(self.price(1, 2e8, bundle=0, fee=0), 1)
        for quantity, rate in ((1, 9.99), (1, 3e8), (1, 1e-320), (0, 1000), (-1, 1000)):
            with self.subTest(quantity=quantity, rate=rate), self.assertRaises(LightningError):
                self.price(quantity, rate, bundle=0, fee=0)
        with self.assertRaises(LightningError):
            self.price(1, 0)


class RequestTests(SimpleTestCase):
    def setUp(self):
        self.purchase = LightningPurchase(
            offer_id='ab' * 32, quantity=7, payment_hash='cd' * 32, buyer_pubkey=chain.public_key(KEY),
            lock_address='2Mt3sRJiQArJ9q5YDERwprgCqtUhFGNcdJj', timelock=1728755,
        )

    def changed(self, **changes):
        return json.dumps({**json.loads(offers.request_message(self.purchase)), **changes})

    def test_request(self):
        text = offers.request_message(self.purchase)
        self.assertEqual(json.loads(text), {
            'offer_id': 'ab' * 32, 'asset_amount': 7, 'hash': 'cd' * 32,
            'script_address': '2Mt3sRJiQArJ9q5YDERwprgCqtUhFGNcdJj', 'pubkey': chain.public_key(KEY),
            'timelock': 1728755, 'network': 'testnet', 'buyer_protocol_version': 3,
        })
        self.assertEqual(offers.parse_request(text), {
            'offer_id': 'ab' * 32, 'asset_amount': 7, 'hash': 'cd' * 32, 'pubkey': chain.public_key(KEY),
            'script_address': '2Mt3sRJiQArJ9q5YDERwprgCqtUhFGNcdJj', 'timelock': 1728755,
        })

    def test_a_whole_number_may_be_written_with_a_point(self):
        amount = offers.parse_request(self.changed(asset_amount=7.0, note='ignored'))['asset_amount']
        self.assertIs(type(amount), int)

    def test_bad_requests_are_refused(self):
        changes = [
            {'network': 'mainnet'}, {'buyer_protocol_version': 4}, {'offer_id': '../x'}, {'offer_id': None},
            {'asset_amount': 1.5}, {'asset_amount': 0}, {'asset_amount': '7'}, {'asset_amount': None},
            {'asset_amount': True}, {'asset_amount': 10 ** 12}, {'asset_amount': float('nan')}, {'hash': '0' * 64},
            {'hash': 'CD' * 32}, {'hash': None},
            {'pubkey': '05' + 'a' * 64}, {'pubkey': 'zz' * 33},
            {'script_address': 'mfWxJ45yp2SFn7UciZyNpvDKrzbhyfKrY8'},
            {'script_address': 5}, {'timelock': 500_000_000}, {'timelock': 0}, {'timelock': 1.5}, {'timelock': '9'},
        ]
        for change in changes:
            with self.subTest(change=change), self.assertRaises(LightningError):
                offers.parse_request(self.changed(**change))
        for text in ('', '[]', '{}', 'x', '[' * 2000, 'x' * 3000, None):
            with self.subTest(text=str(text)[:20]), self.assertRaises(LightningError):
                offers.parse_request(text)

    def test_it_survives_the_private_message(self):
        text = offers.request_message(self.purchase)
        sent = nostr.encrypt(KEY, nostr.public_key(OTHER_KEY), text)
        self.assertEqual(nostr.decrypt(OTHER_KEY, nostr.public_key(KEY), sent), text)


class ReplyTests(SimpleTestCase):
    def test_invoice(self):
        self.assertEqual(offers.parse_reply(' LNTB10U1PJ\n'), ('invoice', 'lntb10u1pj'))

    def test_refusal(self):
        self.assertEqual(offers.parse_reply('{"error": "Sold out"}'), ('error', 'Sold out'))
        self.assertEqual(offers.parse_reply('{"error": "a\\u0000b\\u202ec\\ud800\\n"}'), ('error', 'abc'))
        self.assertEqual(len(offers.parse_reply(json.dumps({'error': 'x' * 5000}))[1]), offers.MAX_ERROR_CHARS)
        self.assertEqual(offers.parse_reply('{"error": ""}'), ('error', 'The seller refused, without saying why.'))

    def test_anything_else_is_refused(self):
        for text in ('', 'hello', '{}', '{"error": 5}', '["error"]', 'lntb1<script>', '[' * 5000, 'ln' + 'x' * 9000):
            with self.subTest(text=str(text)[:20]), self.assertRaises(LightningError):
                offers.parse_reply(text)
