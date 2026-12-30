import json
import threading
import time
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

from django.core.cache import cache
from django.core.management import call_command
from django.utils import timezone

from Lightning import buyer, market, nostr, offers, seller, worker
from Lightning.errors import LightningError
from Lightning.models import LightningPurchase, LightningSale, SharedOffer, WorkerState

from .fakes import TradeTestCase, make_invoice


class OneRound(threading.Event):
    """Stops the worker when it wants to rest."""

    def wait(self, timeout=None):
        self.set()


class RoundTests(TradeTestCase):
    def late_purchase(self):
        """A purchase elsewhere that was given up, but had been paid at the last moment."""
        listing = self.make_listing()
        offer = SharedOffer.objects.create(
            author=nostr.public_key(listing.nostr_key), offer_id=listing.offer_id, asset_name='GOLD',
            content=offers.offer_content(listing), event_at=timezone.now(),
        )
        purchase = buyer.buy_shared(self.ben, offer, 2)
        invoice = make_invoice(purchase.payment_hash, 2002)
        LightningPurchase.objects.update(status='waiting', invoice=invoice)
        buyer.cancel(purchase)
        self.assert_status(purchase, 'expired')
        self.chain.lock(purchase)
        return purchase

    def test_one_failing_trade_does_not_stop_the_others(self):
        listing = self.make_listing()
        bad, good = self.paid_sale(listing), self.paid_sale(listing, '22' * 32)
        build = self.chain.build_funding

        def fail_once(user, address, *args, **options):
            if address == bad.lock_address:
                raise RuntimeError('boom')
            return build(user, address, *args)

        with patch('Lightning.chain.build_funding', fail_once), self.assertLogs('Lightning.worker', 'ERROR'):
            worker.run_once()
        self.assert_status(bad, 'waiting')
        self.assert_status(good, 'locked')

    def test_late_payment_revives_the_purchase(self):
        purchase = self.late_purchase()
        worker.run_once()
        self.assert_status(purchase, 'locked')
        self.chain.mine(3)
        worker.run_once()
        self.assert_status(purchase, 'collecting')
        self.chain.mine()
        worker.run_once()
        self.assert_status(purchase, 'completed')

    def test_late_payment_near_the_time_limit_does_not(self):
        purchase = self.late_purchase()
        self.chain.mine(91)
        worker.run_once()
        self.assert_status(purchase, 'expired')
        self.assertEqual(len(self.chain.sent), 1)

    def test_run_once_command(self):
        sale, out = self.paid_sale(), StringIO()
        call_command('run_lightning', '--once', stdout=out)
        self.assertIn('Done.', out.getvalue())
        self.assert_status(sale, 'locked')

    def test_command_runs_until_stopped(self):
        with patch('Lightning.worker.run_forever', side_effect=KeyboardInterrupt) as run:
            call_command('run_lightning', stdout=StringIO())
        run.assert_called_once()

    def test_second_worker_rests(self):
        sale = self.paid_sale()
        state = WorkerState.objects.create(
            name='main', holder='other', held_until=timezone.now() + timedelta(seconds=30),
        )
        worker.run_forever(OneRound())
        self.assert_status(sale, 'waiting')
        WorkerState.objects.filter(pk=state.pk).update(held_until=timezone.now() - timedelta(seconds=1))
        worker.run_forever(OneRound())
        self.assert_status(sale, 'locked')

    def test_failed_round_does_not_end_the_worker(self):
        with patch('Lightning.worker.run_once', side_effect=RuntimeError), \
                self.assertLogs('Lightning.worker', 'ERROR'):
            worker.run_forever(OneRound())


class RelayOrderTests(TradeTestCase):
    def setUp(self):
        super().setUp()
        self.listing = self.make_listing(is_shared=True)
        self.author = nostr.public_key(self.listing.nostr_key)
        self.key = nostr.new_key()

    def ask(self, order, key=None, to=None, age=0):
        key, to = key or self.key, to or self.author
        text = json.dumps({**order, 'network': 'testnet', 'buyer_protocol_version': 3})
        self.relay.events.append(nostr.make_event(
            key, nostr.KIND_MESSAGE, nostr.encrypt(key, to, text), [['p', to]], time.time() - age,
        ))

    def work(self):
        """One round. Returns the answers to the buyers, oldest first."""
        self.relay.published = []
        worker.run_once()
        return [
            nostr.decrypt(self.key, self.author, event['content'])
            for event in self.relay.published if event['kind'] == nostr.KIND_MESSAGE
            if ['p', nostr.public_key(self.key)] in event['tags']
        ]

    def published(self, kind):
        return [event for event in self.relay.published if event['kind'] == kind]

    def test_offer_is_shown_and_renewed_after_a_sale(self):
        self.work()
        shown, = self.published(nostr.KIND_OFFER)
        self.assertEqual(offers.parse_offer(shown['content'])['offer_id'], self.listing.offer_id)
        self.work()
        self.assertEqual(self.published(nostr.KIND_OFFER), [])
        seller.accept_order(self.listing, self.make_order(self.listing))
        self.work()
        shown, = self.published(nostr.KIND_OFFER)
        self.assertNotEqual(offers.parse_offer(shown['content'])['offer_id'], self.listing.offer_id)

    def test_ended_listing_is_withdrawn_once(self):
        seller.end_listing(self.listing)
        self.work()
        status, = self.published(nostr.KIND_STATUS)
        self.assertIn(['d', self.listing.offer_id], status['tags'])
        self.work()
        self.assertEqual(self.relay.published, [])

    def test_order_is_answered_once_with_an_invoice(self):
        self.ask(self.make_order(self.listing))
        sale_invoice, = self.work()
        self.assertEqual(LightningSale.objects.get().invoice, sale_invoice)
        self.assertEqual(self.work(), [])

    def test_repeated_order_gets_the_same_answer(self):
        order = self.make_order(self.listing)
        self.ask(order, age=20)
        first = self.work()
        self.ask(order)
        self.assertEqual(self.work(), first)
        self.assertEqual(LightningSale.objects.count(), 1)

    def test_whoever_asked_first_is_served(self):
        self.ask(self.make_order(self.listing, '22' * 32), key=nostr.new_key(), age=1)
        self.ask(self.make_order(self.listing), age=30)
        answer, = self.work()
        self.assertTrue(answer.startswith('lntb'))

    def test_refused_order_is_told_why(self):
        self.ask(self.make_order(self.listing, quantity=6))
        answer, = self.work()
        self.assertEqual(offers.parse_reply(answer), ('error', 'You can buy 1 to 5 at a time.'))

    def test_messages_that_get_no_answer(self):
        order = self.make_order(self.listing)
        self.ask(order, to=nostr.public_key(nostr.new_key()))
        self.ask(order, age=600)
        self.relay.events.append(
            nostr.make_event(self.key, nostr.KIND_MESSAGE, 'not encrypted', [['p', self.author], ['p']]),
        )
        self.assertEqual(self.work(), [])
        self.assertFalse(LightningSale.objects.exists())


class RelayOfferTests(TradeTestCase):
    def setUp(self):
        super().setUp()
        self.key = nostr.new_key()
        self.facts = self.enterContext(patch('Lightning.chain.asset_facts', return_value=(0, 1000)))

    def show(self, key=None, age=0, **changes):
        """A seller elsewhere puts an offer on the relay. Returns its content."""
        key = key or self.key
        content = {**offers.offer_content(self.make_listing(nostr_key=key)), **changes}
        self.relay.events.append(
            nostr.make_event(key, nostr.KIND_OFFER, json.dumps(content), created_at=time.time() - age),
        )
        return content

    def tell(self, status, offer_id, key=None, age=0):
        self.relay.events.append(nostr.make_event(
            key or self.key, nostr.KIND_STATUS, json.dumps({'status': status}), [['d', offer_id]], time.time() - age,
        ))

    def work(self):
        cache.clear()
        worker.run_once()

    def known(self):
        return SharedOffer.objects.get(author=nostr.public_key(self.key))

    def test_newest_offer_wins(self):
        self.show(age=60)
        newest = self.show(age=10)
        self.show(age=30)
        self.work()
        self.assertEqual(self.known().offer_id, newest['offer_id'])
        self.relay.events = []
        self.show(age=20)
        self.work()
        self.assertEqual(self.known().offer_id, newest['offer_id'])
        newer = self.show()
        self.work()
        self.assertEqual(self.known().content, newer)

    def test_broken_and_future_offers_are_skipped(self):
        self.show(network='mainnet')
        self.show(key=nostr.new_key(), age=-3600)
        self.relay.events.append(nostr.make_event(nostr.new_key(), nostr.KIND_OFFER, '[' * 9999))
        self.work()
        self.assertFalse(SharedOffer.objects.exists())

    def test_only_the_seller_can_say_that_an_offer_is_taken(self):
        offer = self.show(age=60)
        self.tell('offer_taken', offer['offer_id'], key=nostr.new_key())
        self.tell('funding_failed', offer['offer_id'], age=30)
        self.work()
        self.assertTrue(self.known().is_open)
        self.tell('offer_taken', offer['offer_id'])
        self.work()
        self.assertFalse(self.known().is_open)
        # The old offer is still on the relay, and does not open it again.
        self.work()
        self.assertFalse(self.known().is_open)
        self.show(age=5)
        self.work()
        self.assertTrue(self.known().is_open)

    def repeat(self, content, age=0, tags=()):
        self.relay.events.append(
            nostr.make_event(self.key, nostr.KIND_OFFER, json.dumps(content), tags, time.time() - age),
        )

    def test_statuses_mean_the_same_as_in_evrlight_desktop(self):
        for status, stays_open, opens_when_repeated in (
            ('funding_failed', True, True), ('buyer_never_paid', True, True), ('offer_taken', False, True),
            ('something_new', False, True), ('offer_withdrawn', False, False), ('purchase_delivered', False, False),
        ):
            with self.subTest(status):
                self.key, self.relay.events = nostr.new_key(), []
                offer = self.show(age=60)
                self.tell(status, offer['offer_id'], age=30)
                self.work()
                self.assertEqual(self.known().is_open, stays_open)
                self.repeat(offer, age=10)
                self.work()
                self.assertEqual(self.known().is_open, opens_when_repeated)

    def test_offers_that_run_out(self):
        offer = self.show(age=60, offer_id='ab' * 32)
        self.repeat(offer, 30, [['client', 'evrlight-desktop'], ['expiration', str(int(time.time()) + 100)]])
        self.work()
        self.assertTrue(market.current_shared_offers().exists())
        self.repeat(offer, 10, [['expiration', str(int(time.time()) - 5)]])
        self.work()
        self.assertFalse(market.current_shared_offers().exists())

    def test_offers_of_what_does_not_exist(self):
        self.facts.side_effect = LightningError('GOLD does not exist on the test network yet.')
        self.show(age=60)
        self.work()
        self.assertFalse(SharedOffer.objects.exists())
        self.facts.side_effect = None
        self.show(age=30, asset_min_amount=1001, asset_max_amount=2000)
        self.work()
        self.assertFalse(SharedOffer.objects.exists())
        self.show(age=10, asset_min_amount=1.5, asset_max_amount=3.5)
        self.work()
        card = market.shared_card(self.known())
        self.assertEqual((card['smallest'], card['largest']), (2, 3))

    def test_offer_number_of_someone_else(self):
        offer = self.show(age=60)
        self.work()
        self.show(key=nostr.new_key(), offer_id=offer['offer_id'])
        self.work()
        self.assertEqual(SharedOffer.objects.get().author, nostr.public_key(self.key))

    def test_offer_number_of_someone_else_in_the_same_round(self):
        offer = self.show(age=60)
        self.show(key=nostr.new_key(), offer_id=offer['offer_id'])
        self.work()
        self.assertEqual(SharedOffer.objects.get().author, nostr.public_key(self.key))

    def test_own_offers_are_not_shown_as_someone_elses(self):
        listing = self.make_listing(is_shared=True)
        self.relay.events.append(
            nostr.make_event(listing.nostr_key, nostr.KIND_OFFER, json.dumps(offers.offer_content(listing))),
        )
        self.work()
        self.assertFalse(SharedOffer.objects.exists())
