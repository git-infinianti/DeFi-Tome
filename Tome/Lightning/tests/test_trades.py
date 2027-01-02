from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.apps import apps
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from DeFi.models import OfferHold
from Lightning import buyer, chain, lnd, nostr, offers, seller, steps, worker
from Lightning.models import LightningListing, LightningNode, LightningPurchase, LightningSale, SharedOffer
from Chain.chain import ChainError
from Tome.rpc_client import BroadcastBlockedError
from Wallet.management.commands.rotate_wallet_encryption import ENCRYPTED_FIELDS
from Wallet.replacement import end_bitcoin_listings, wallet_commitments
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from .fakes import FakeNode, TradeTestCase, make_invoice

SECRET = '11' * 32


class ListingTests(TradeTestCase):
    def create(self, price=1000, low=1, high=5):
        return seller.create_listing(self.anna, 'GOLD', price, low, high)

    def test_new_listing_has_its_own_keys(self):
        one, two = self.create(), self.create()
        self.assertTrue(one.is_active)
        for name in ('offer_id', 'refund_key', 'nostr_key'):
            self.assertNotEqual(getattr(one, name), getattr(two, name))

    def test_what_cannot_be_listed(self):
        for options in ({'price': 0}, {'low': 0}, {'low': 6}, {'high': 11}, {'price': 9_000_000}, {'price': 1.5}):
            with self.subTest(options), self.assert_refused():
                self.create(**options)
        with patch('DeFi.holds.check', side_effect=ChainError('You need 1.1 EVR.')), self.assert_refused('EVR'):
            self.create()
        with patch('DeFi.holds.deposit', side_effect=ChainError('Refused.')), self.assert_refused('Refused'):
            self.create()
        self.assertFalse(LightningListing.objects.exists())

    def test_node_with_real_bitcoin_is_refused(self):
        self.node.network = 'mainnet'
        with self.assert_refused('real bitcoin'):
            self.create()


class HeldTests(TradeTestCase):
    """Listings whose items wait at an address of the site."""

    def setUp(self):
        super().setUp()
        self.listing = seller.create_listing(self.anna, 'GOLD', 1000, 1, 3, total=5)
        self.home = self.listing.hold.vault.address

    def test_items_move_when_it_is_posted(self):
        self.assertEqual((self.listing.hold.quantity, self.listing.hold.status), (5, 'open'))
        for total in (2, 11, 0):
            with self.subTest(total), self.assert_refused():
                seller.create_listing(self.anna, 'GOLD', 1000, 1, 3, total=total)

    def test_only_what_is_held_can_be_sold(self):
        self.balances['GOLD'] = 0  # none in the wallet
        self.buy(self.listing, 3)
        with self.assert_refused('not that many left'):
            self.buy(self.listing, 3)
        self.buy(self.listing, 2)

    def test_not_for_sale_before_the_items_arrived(self):
        OfferHold.objects.update(status='opening')
        with self.assert_refused('not that many left'):
            self.buy(self.listing, 1)

    def test_left_over_evr_returns_to_the_offer(self):
        purchase = self.buy(self.listing)
        self.assertEqual((purchase.evr_bundle, purchase.sale.evr_bundle), (seller.LOCAL_BUNDLE, seller.LOCAL_BUNDLE))
        self.node.pay(purchase)
        buyer.step_purchase(purchase)
        self.chain.mine(3)
        buyer.step_purchase(purchase)
        self.assertEqual(self.chain.collected_to, ('home of ben', self.home))

    def test_a_buyer_elsewhere_gets_what_the_offer_says(self):
        sale = seller.accept_order(self.listing, self.make_order(self.listing), 'ab' * 32)
        self.assertEqual(sale.evr_bundle, 1)

    def test_seller_without_enough_evr(self):
        self.balances['EVR'] = Decimal('0.1')
        self.buy(self.listing, 1)  # what is held is enough for one
        with self.assert_refused('needs 1.40000000 EVR'):
            self.buy(self.listing, 1)

    def test_uncollected_items_go_back_to_the_offer(self):
        sale = self.paid_sale(self.listing)
        seller.step_sale(sale)
        self.chain.mine(120)
        with patch('Lightning.chain.build_refund', wraps=self.chain.build_refund) as refund:
            seller.step_sale(sale)
        self.assertEqual(refund.call_args.args[-1], self.home)


class OrderTests(TradeTestCase):
    def setUp(self):
        super().setUp()
        self.listing = self.make_listing()

    def test_good_order(self):
        old = self.listing.offer_id, self.listing.refund_key
        sale = seller.accept_order(self.listing, self.make_order(self.listing))
        self.assertEqual((sale.status, sale.sats, sale.refund_key), ('waiting', 2002, old[1]))
        self.assertTrue(sale.invoice.startswith('lntb'))
        self.assertEqual(self.chain.sent, [])
        self.listing.refresh_from_db()
        self.assertNotIn(self.listing.offer_id, old)
        self.assertNotIn(self.listing.refund_key, old)

    def test_wrong_orders(self):
        listing = self.listing
        for changes in (
            {'offer_id': 'ab' * 32}, {'quantity': 6}, {'timelock': self.chain.height + 59},
            {'timelock': self.chain.height + 131}, {'script_address': '2' * 35},
            {'pubkey': chain.public_key(listing.refund_key)},
        ):
            with self.subTest(changes), self.assert_refused():
                seller.accept_order(listing, self.make_order(listing, **changes))
        self.assertFalse(LightningSale.objects.exists())
        self.assertEqual(self.node.states, {})

    def test_ended_listing(self):
        order = self.make_order(self.listing)
        seller.end_listing(self.listing)
        with self.assert_refused('not for sale'):
            seller.accept_order(self.listing, order)

    def test_offer_is_sold_once(self):
        first, second = self.make_order(self.listing), self.make_order(self.listing, '22' * 32)
        seller.accept_order(self.listing, first)
        with self.assert_refused('ahead of you'):
            seller.accept_order(self.listing, second)

    def test_offer_is_sold_once_when_two_orders_cross(self):
        first, second = self.make_order(self.listing), self.make_order(self.listing, '22' * 32)
        info = self.node.info

        def someone_is_faster():
            self.node.info = info
            seller.accept_order(self.listing, first)
            return info()

        self.node.info = someone_is_faster
        with self.assert_refused('ahead of you'):
            seller.accept_order(self.listing, second)
        self.assertEqual(LightningSale.objects.get().payment_hash, first['hash'])

    def test_same_order_again_gets_the_same_invoice_only_over_a_relay(self):
        order = self.make_order(self.listing)
        sale = seller.accept_order(self.listing, order, 'ab' * 32)
        self.assertEqual(seller.accept_order(self.listing, order, 'ab' * 32), sale)
        for sender in ('cd' * 32, ''):
            with self.assert_refused('already used'):
                seller.accept_order(self.listing, order, sender)
        self.assertEqual(LightningSale.objects.count(), 1)

    def test_one_buyer_elsewhere_cannot_block_the_others(self):
        for number in ('11', '22'):
            self.listing.refresh_from_db()
            seller.accept_order(self.listing, self.make_order(self.listing, number * 32), 'ab' * 32)
        self.listing.refresh_from_db()
        with self.assert_refused('other orders'):
            seller.accept_order(self.listing, self.make_order(self.listing, '33' * 32), 'ab' * 32)
        seller.accept_order(self.listing, self.make_order(self.listing, '33' * 32), 'cd' * 32)

    def test_worker_leaves_a_sale_alone_while_its_invoice_is_made(self):
        make = self.node.add_hold_invoice

        def worker_comes_by(*args):
            seller.step_sale(LightningSale.objects.get())
            return make(*args)

        self.node.add_hold_invoice = worker_comes_by
        sale = seller.accept_order(self.listing, self.make_order(self.listing))
        self.assert_status(sale, 'waiting')
        self.node.pay(sale)
        seller.step_sale(sale)
        self.assert_status(sale, 'locked')

    def test_unpaid_orders_keep_their_items(self):
        self.balances['GOLD'] = 3
        self.buy(self.listing, 2)
        with self.assert_refused('not that many left'):
            self.buy(self.listing, 2)
        self.buy(self.listing, 1)

    def test_number_of_unpaid_orders_is_limited(self):
        for _number in range(seller.MAX_UNPAID_PER_LISTING):
            self.buy(self.listing, 1)
        with self.assert_refused('Several people'):
            self.buy(self.listing, 1)

    def test_invoice_for_real_bitcoin_is_never_handed_out(self):
        self.node.prefix = 'bc'
        with self.assert_refused('real bitcoin'):
            seller.accept_order(self.listing, self.make_order(self.listing))
        sale = LightningSale.objects.get()
        self.assertEqual((sale.status, sale.invoice), ('cancelled', ''))

    @override_settings(CHAIN_BROADCAST_PAUSED=True)
    def test_no_orders_while_sending_is_paused(self):
        with self.assertRaises(BroadcastBlockedError):
            seller.accept_order(self.listing, self.make_order(self.listing))
        self.assertFalse(LightningSale.objects.exists())


class SaleTests(TradeTestCase):
    def step(self, sale, status):
        seller.step_sale(sale)
        self.assert_status(sale, status)

    def state(self, sale):
        return self.node.states[sale.payment_hash]

    def locked_sale(self):
        sale = self.paid_sale()
        self.step(sale, 'locked')
        return sale

    def refunding_sale(self):
        sale = self.locked_sale()
        self.chain.mine(109)
        self.step(sale, 'locked')
        self.chain.mine()
        self.step(sale, 'refunding')
        return sale

    def test_nothing_is_sent_before_the_payment(self):
        listing = self.make_listing()
        sale = seller.accept_order(listing, self.make_order(listing))
        self.step(sale, 'waiting')
        LightningSale.objects.update(invoice_expires_at=timezone.now() - timedelta(minutes=2))
        self.step(sale, 'cancelled')
        self.assertEqual((self.chain.sent, self.state(sale)), ([], 'CANCELED'))

    def test_whole_sale(self):
        sale = self.locked_sale()
        self.chain.mine()
        self.step(sale, 'locked')
        self.assertEqual(self.state(sale), 'ACCEPTED')
        self.balances['GOLD'] = 0
        self.chain.collect(sale, SECRET)
        self.step(sale, 'completed')
        self.assertEqual((self.state(sale), len(self.chain.sent)), ('SETTLED', 2))
        sale.listing.refresh_from_db()
        self.assertEqual(sale.listing.ended_reason, 'Sold out')

    def test_too_little_time_sends_the_payment_back(self):
        for hold_blocks, waited in ((42, 0), (60, 51)):
            with self.subTest(hold_blocks=hold_blocks):
                sale = self.paid_sale(preimage=f'{hold_blocks}' * 32)
                self.node.hold_blocks = hold_blocks
                self.chain.mine(waited)
                self.step(sale, 'cancelled')
                self.assertEqual((self.chain.sent, self.state(sale)), ([], 'CANCELED'))

    def test_funding_is_saved_before_it_is_sent(self):
        sale, saved = self.paid_sale(), []
        self.chain.on_submit = lambda signed: saved.append(LightningSale.objects.get().funding_tx == signed)
        self.step(sale, 'locked')
        self.assertEqual(saved, [True])

    def test_stop_right_before_sending(self):
        sale = self.paid_sale()
        self.chain.trouble = [SystemExit()]
        with self.assertRaises(SystemExit):
            seller.step_sale(sale)
        self.assert_status(sale, 'sending')
        self.step(sale, 'sending')
        self.step(sale, 'locked')
        self.assertEqual((len(self.chain.made), len(set(self.chain.sent))), (1, 1))

    def test_unclear_answer_sends_the_same_again(self):
        sale = self.paid_sale()
        self.chain.trouble = [BroadcastUncertain('?')] * 3
        while self.chain.trouble:
            self.step(sale, 'sending')
            self.assertEqual(self.state(sale), 'ACCEPTED')
        self.step(sale, 'sending')
        self.step(sale, 'locked')
        self.assertEqual((len(self.chain.made), len(set(self.chain.sent))), (1, 1))

    def test_refused_first_attempt_is_made_again_for_a_while(self):
        sale = self.paid_sale()
        self.chain.trouble = [TransactionRejected('spent')] * 2
        self.step(sale, 'waiting')
        self.assertEqual((self.state(sale), sale.funding_txid), ('ACCEPTED', ''))
        LightningSale.objects.update(invoice_expires_at=timezone.now() - timedelta(minutes=11))
        self.step(sale, 'cancelled')
        self.assertEqual((self.state(sale), self.chain.fundings), ('CANCELED', {}))

    def test_refused_second_attempt_may_still_be_out_there(self):
        sale = self.paid_sale()
        self.chain.trouble = [BroadcastUncertain('?'), TransactionRejected('spent'), TransactionRejected('spent')]
        self.step(sale, 'sending')
        self.step(sale, 'sending')
        self.assertEqual(self.state(sale), 'ACCEPTED')
        self.chain.mine(110)
        self.step(sale, 'cancelled')
        self.assertEqual(self.state(sale), 'CANCELED')
        # It was. The item comes back.
        self.chain.trouble = []
        self.chain.submit(sale.funding_tx)
        worker.run_once()
        self.assert_status(sale, 'refunding')
        self.chain.mine(3)
        self.step(sale, 'refunded')

    def test_item_that_someone_else_put_on_the_lock(self):
        sale = self.locked_sale()
        ours = self.chain.find_funding
        decoy = chain.Funding('ff' * 32, 0, 1, 10 ** 8, 9)
        self.chain.spends[decoy.txid] = ('ee' * 32, None)
        self.chain.known['ee' * 32] = 9
        with patch('Lightning.chain.find_funding', return_value=decoy):
            self.step(sale, 'locked')
            self.chain.collect(sale, SECRET)
            self.step(sale, 'completed')
        self.assertEqual(ours(sale.lock_address, 'GOLD', 2, sale.evr_bundle).txid, sale.funding_txid)

    def test_nothing_is_sent_once_the_payment_is_going_back(self):
        sale = self.paid_sale()
        self.node.hold_blocks = 30
        with patch.object(self.node, 'cancel', side_effect=lnd.LndUnavailable('away')):
            with self.assertRaises(lnd.LndUnavailable):
                seller.step_sale(sale)
        self.node.hold_blocks = 60
        self.step(sale, 'cancelled')
        self.assertEqual((self.chain.sent, self.state(sale)), ([], 'CANCELED'))

    def test_sale_stays_on_the_node_that_holds_the_payment(self):
        sale, old = self.locked_sale(), self.node
        self.node = FakeNode('https://new.example')
        self.nodes[self.node.url] = self.node
        self.chain.collect(sale, SECRET)
        self.step(sale, 'completed')
        self.assertEqual(old.states[sale.payment_hash], 'SETTLED')
        self.assertEqual(self.node.states, {})

    def test_sale_uses_the_newest_access_to_the_same_node(self):
        sale, old = self.locked_sale(), self.node
        self.node = FakeNode()
        self.node.states = old.states
        old.trouble = lnd.LndUnavailable('old macaroon')
        self.chain.collect(sale, SECRET)
        self.step(sale, 'completed')

    def test_node_that_never_comes_back(self):
        listing = self.make_listing()
        waiting = seller.accept_order(listing, self.make_order(listing))
        settling = self.paid_sale(listing, '22' * 32)
        self.step(settling, 'locked')
        self.chain.collect(settling, '22' * 32)
        self.node.trouble = lnd.LndUnavailable('away')
        for sale in (waiting, settling):
            with self.assertRaises(lnd.LndUnavailable):
                seller.step_sale(sale)
        LightningSale.objects.update(invoice_expires_at=timezone.now() - timedelta(hours=25))
        self.step(waiting, 'cancelled')
        self.step(settling, 'attention')

    def test_failed_build_is_tried_again_for_a_while(self):
        sale = self.paid_sale()
        with patch('Lightning.chain.build_funding', side_effect=chain.LightningError('No coins free.')):
            self.step(sale, 'waiting')
            self.assertEqual(self.state(sale), 'ACCEPTED')
            LightningSale.objects.update(invoice_expires_at=timezone.now() - timedelta(minutes=11))
            self.step(sale, 'cancelled')
        self.assertEqual(self.state(sale), 'CANCELED')

    def test_payment_goes_back_only_after_three_confirmations(self):
        sale = self.refunding_sale()
        for _block in range(3):
            self.step(sale, 'refunding')
            self.assertEqual(self.state(sale), 'ACCEPTED')
            self.chain.mine()
        self.step(sale, 'refunded')
        self.assertEqual(self.state(sale), 'CANCELED')

    def test_buyer_who_collects_during_the_refund_still_pays(self):
        sale = self.refunding_sale()
        self.chain.collect(sale, SECRET)
        self.step(sale, 'completed')
        self.assertEqual(self.state(sale), 'SETTLED')

    def test_refused_refund_is_made_again(self):
        sale = self.locked_sale()
        self.chain.mine(110)
        self.chain.trouble = [TransactionRejected('no')]
        self.step(sale, 'locked')
        self.step(sale, 'refunding')
        self.assertEqual(self.state(sale), 'ACCEPTED')

    def test_payment_that_cannot_be_kept_needs_attention(self):
        sale = self.locked_sale()
        self.node.states[sale.payment_hash] = 'CANCELED'
        self.chain.collect(sale, SECRET)
        self.step(sale, 'attention')

    def test_keeping_the_payment_is_tried_until_the_node_answers(self):
        sale = self.locked_sale()
        self.chain.collect(sale, SECRET)
        self.node.trouble = lnd.LndUnavailable('away')
        with self.assertRaises(lnd.LndUnavailable):
            seller.step_sale(sale)
        self.assert_status(sale, 'settling')
        self.assertEqual(sale.preimage, SECRET)
        self.node.trouble = None
        self.step(sale, 'completed')

    def test_one_worker_at_a_time(self):
        sale = self.paid_sale()
        LightningSale.objects.update(busy_until=timezone.now() + timedelta(minutes=1))
        self.step(sale, 'waiting')
        self.assertEqual(self.chain.sent, [])
        # The one who held it has stopped.
        LightningSale.objects.update(busy_until=timezone.now() - timedelta(seconds=1))
        self.chain.on_submit = lambda signed: seller.step_sale(LightningSale.objects.get())
        self.step(sale, 'locked')
        self.assertEqual(len(self.chain.sent), 1)
        self.assertEqual((sale.busy_until, sale.lease), (None, ''))

    def test_someone_else_took_over_after_a_long_wait(self):
        sale, build = self.paid_sale(), self.chain.build_funding

        def slow(*args, **options):
            if not self.chain.made:
                built = build(*args)
                LightningSale.objects.update(busy_until=timezone.now() - timedelta(seconds=1))
                seller.step_sale(LightningSale.objects.get())
                return built
            return build(*args)

        with patch('Lightning.chain.build_funding', slow), self.assert_refused('moved on'):
            seller.step_sale(sale)
        self.assert_status(sale, 'locked')
        self.assertEqual(self.chain.sent, ['signed-2'])

    def test_lease_ends_after_trouble(self):
        sale = self.paid_sale()
        with patch('Lightning.chain.build_funding', side_effect=RuntimeError), self.assertRaises(RuntimeError):
            seller.step_sale(sale)
        self.step(sale, 'locked')

    def test_save_keeps_other_changes(self):
        sale = self.paid_sale()
        LightningSale.objects.update(spend_txid='kept')
        steps.save(sale, error='x' * 300)
        sale.refresh_from_db()
        self.assertEqual((sale.spend_txid, len(sale.error)), ('kept', 255))


class PurchaseTests(TradeTestCase):
    """Both sides are on this site, except where a seller elsewhere is asked."""

    def step(self, purchase, status):
        purchase = LightningPurchase.objects.get(pk=purchase.pk)
        buyer.step_purchase(purchase)
        self.assert_status(purchase, status)
        return purchase

    def locked_purchase(self):
        purchase = self.buy()
        self.node.pay(purchase)
        return self.step(purchase, 'locked')

    def is_secret_out(self):
        return any(preimage for _txid, preimage in self.chain.spends.values())

    def test_own_listing(self):
        with self.assert_refused('your own'):
            buyer.buy_listing(self.anna, self.make_listing(), 1)

    def test_whole_purchase(self):
        purchase = self.step(self.buy(), 'waiting')
        self.node.pay(purchase)
        self.step(purchase, 'locked')
        self.chain.mine(3)
        purchase = self.step(purchase, 'collecting')
        self.assertEqual(self.chain.sent[-1], purchase.spend_tx)
        self.chain.mine()
        purchase = self.step(purchase, 'completed')
        self.assertEqual(purchase.sale.status, 'completed')
        self.assertEqual(self.node.states[purchase.payment_hash], 'SETTLED')

    def test_secret_stays_until_enough_blocks_have_the_item(self):
        purchase = self.locked_purchase()
        self.chain.mine(2)
        self.step(purchase, 'locked')
        self.assertFalse(self.is_secret_out())
        self.assertEqual(len(self.chain.sent), 1)
        self.chain.mine()
        self.step(purchase, 'collecting')
        self.assertTrue(self.is_secret_out())

    def test_secret_stays_when_the_time_limit_is_near(self):
        purchase = self.locked_purchase()
        self.chain.mine(91)
        self.step(purchase, 'expired')
        self.assertEqual(len(self.chain.sent), 1)

    def test_last_block_to_collect(self):
        purchase = self.locked_purchase()
        self.chain.mine(90)
        self.step(purchase, 'collecting')

    def test_other_quantity_on_the_lock_does_not_count(self):
        purchase = self.buy()
        self.chain.lock(purchase, quantity=1)
        self.chain.mine()
        self.step(purchase, 'waiting')

    def test_collecting_goes_on_once_the_secret_is_out(self):
        purchase = self.locked_purchase()
        self.chain.mine(90)
        self.chain.trouble = [TransactionRejected('busy')]
        self.step(purchase, 'locked')
        self.chain.mine(9)
        self.step(purchase, 'collecting')
        self.assertTrue(self.is_secret_out())

    def test_lost_collection_is_sent_again(self):
        purchase = self.locked_purchase()
        self.chain.mine(3)
        self.chain.trouble = [BroadcastUncertain('?')]
        self.step(purchase, 'collecting')
        self.step(purchase, 'collecting')
        self.assertEqual(len(set(self.chain.sent)), 2)
        self.assertTrue(self.is_secret_out())

    def test_collecting_does_not_need_the_sellers_node(self):
        purchase = self.locked_purchase()
        self.chain.mine(3)
        with patch.object(self.node, 'trouble', lnd.LndUnavailable('away')):
            self.step(purchase, 'collecting')
            self.chain.mine()
            self.step(purchase, 'completed')

    def test_cancel(self):
        purchase = self.buy()
        buyer.cancel(purchase)
        self.assert_status(purchase, 'expired')
        self.assert_status(purchase.sale, 'cancelled')
        self.assertEqual(self.node.states[purchase.payment_hash], 'CANCELED')

    def test_payment_arrives_while_cancelling(self):
        """Either the item is sent or the payment goes back, never both."""
        purchase, cancel = self.buy(), self.node.cancel

        def paid_just_now(payment_hash):
            self.node.pay(purchase)
            seller.step_sale(LightningSale.objects.get())
            worker.run_once()
            cancel(payment_hash)

        self.node.cancel = paid_just_now
        buyer.cancel(purchase)
        worker.run_once()
        self.assertEqual((self.chain.sent, self.node.states[purchase.payment_hash]), ([], 'CANCELED'))
        self.assert_status(purchase, 'expired')
        self.assert_status(purchase.sale, 'cancelled')

    def test_cancelling_while_the_worker_is_on_it(self):
        purchase = self.buy()
        LightningSale.objects.update(busy_until=timezone.now() + timedelta(minutes=1), lease='other')
        with self.assert_refused('moment'):
            buyer.cancel(purchase)
        self.assert_status(purchase, 'waiting')

    def test_cancelling_while_the_node_goes_away(self):
        purchase, cancel = self.buy(), self.node.cancel
        with patch.object(self.node, 'cancel', side_effect=lnd.LndUnavailable('away')):
            buyer.cancel(purchase)
        self.assert_status(purchase, 'expired')
        self.node.pay(purchase)
        worker.run_once()
        self.assert_status(purchase.sale, 'cancelled')
        self.assertEqual((self.chain.sent, cancel(purchase.payment_hash)), ([], None))

    def test_wallet_is_not_replaced_during_a_trade(self):
        purchase = self.locked_purchase()
        for user in (self.anna, self.ben):
            self.assertIn('Wait for your trades in progress to finish.', wallet_commitments(user))
        self.assertIn('End what you have for sale for bitcoin.', wallet_commitments(self.anna))
        end_bitcoin_listings(self.anna)
        self.assertNotIn('End what you have for sale for bitcoin.', wallet_commitments(self.anna))
        for user in (self.anna, self.ben):
            self.assertIn('Wait for your trades in progress to finish.', wallet_commitments(user))
        LightningSale.objects.update(status='completed')
        LightningPurchase.objects.update(status='completed')
        self.assertEqual((wallet_commitments(self.anna), wallet_commitments(self.ben)), ([], []))

    def test_every_secret_moves_to_the_new_key(self):
        purchase = self.locked_purchase()
        LightningNode.objects.create(user=self.anna, url='https://node.example', macaroon='ab' * 30)
        old, new = Fernet.generate_key().decode(), Fernet.generate_key().decode()
        records = [record for model, _fields in ENCRYPTED_FIELDS for record in model.objects.all()]
        with override_settings(WALLET_ENCRYPTION_KEYS=[old]):
            for record in records:
                record.save()
        with override_settings(WALLET_ENCRYPTION_KEYS=[new, old]):
            call_command('rotate_wallet_encryption', stdout=StringIO())
        with override_settings(WALLET_ENCRYPTION_KEYS=[new]):
            fresh = LightningPurchase.objects.get(pk=purchase.pk)
            self.assertEqual((fresh.preimage, fresh.lock_key), (purchase.preimage, purchase.lock_key))
            for model in apps.get_app_config('Lightning').get_models():
                for record in model.objects.all():
                    for field in model._meta.fields:
                        getattr(record, field.name)

    def test_no_cancelling_after_the_payment(self):
        purchase = self.buy()
        self.node.pay(purchase)
        with self.assert_refused('has arrived'):
            buyer.cancel(purchase)
        self.assertEqual(self.node.states[purchase.payment_hash], 'ACCEPTED')
        self.step(purchase, 'locked')
        with self.assert_refused('no longer'):
            buyer.cancel(purchase)


class SharedPurchaseTests(TradeTestCase):
    """Buying from a seller elsewhere, who is asked over a relay."""

    def setUp(self):
        super().setUp()
        self.key = nostr.new_key()
        listing = self.make_listing(nostr_key=self.key)
        self.offer = SharedOffer.objects.create(
            author=nostr.public_key(self.key), offer_id=listing.offer_id, asset_name='GOLD',
            content=offers.offer_content(listing), event_at=timezone.now(),
        )
        self.purchase = buyer.buy_shared(self.ben, self.offer, 2)

    def reply(self, text, key=None):
        key, me = key or self.key, nostr.public_key(self.purchase.nostr_key)
        self.relay.events.append(
            nostr.make_event(key, nostr.KIND_MESSAGE, nostr.encrypt(key, me, text), [['p', me]]),
        )

    def step(self, status):
        buyer.step_purchase(self.purchase)
        self.assert_status(self.purchase, status)

    def test_quantity(self):
        with self.assert_refused('quantity'):
            buyer.buy_shared(self.ben, self.offer, 6)

    def test_the_seller_is_asked_without_the_secret(self):
        self.step('asking')
        self.step('asking')
        event, = self.relay.published
        text = nostr.decrypt(self.key, event['pubkey'], event['content'])
        self.assertEqual(offers.parse_request(text)['hash'], self.purchase.payment_hash)
        self.assertNotIn(self.purchase.preimage, text)

    def test_good_invoice(self):
        invoice = make_invoice(self.purchase.payment_hash, 2002)
        self.reply(invoice)
        self.step('waiting')
        self.assertEqual(self.purchase.invoice, invoice)

    def test_wrong_invoices_are_not_shown(self):
        right = self.purchase.payment_hash
        for invoice in (
            make_invoice(right, 2003), make_invoice('ab' * 32, 2002), make_invoice(right, 2002, prefix='bc'),
            make_invoice(right, 2002, final_cltv=301), 'lntb1broken',
        ):
            with self.subTest(invoice[:12]):
                LightningPurchase.objects.update(status='asking', error='')
                self.relay.events = []
                self.reply(invoice)
                self.step('failed')
                self.assertEqual(self.purchase.invoice, '')
                self.assertTrue(self.purchase.error)

    def test_answer_from_someone_else_does_not_count(self):
        self.reply(make_invoice(self.purchase.payment_hash, 2002), key=nostr.new_key())
        self.step('asking')

    def test_refusal_and_silence(self):
        self.reply('{"error": "Sold out."}')
        self.step('failed')
        self.assertIn('Sold out.', self.purchase.error)
        self.relay.events = []
        LightningPurchase.objects.update(status='asking', created_at=timezone.now() - timedelta(minutes=3))
        self.step('failed')
        self.assertIn('did not answer', self.purchase.error)
