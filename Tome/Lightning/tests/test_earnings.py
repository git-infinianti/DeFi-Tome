"""Selling through the site's own node: who is owed what, and paying it out exactly once."""
from datetime import timedelta
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

from coincurve import PrivateKey
from django.core.management import call_command
from django.db import transaction
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from Lightning import bitcoin, earnings, lnd, seller, worker
from Lightning.errors import LightningError
from Lightning.models import BitcoinAddress, LightningNode, LightningSale, Payout
from User.testing import confirm_password_recently
from Wallet.models import UserWallet
from Wallet.replacement import wallet_commitments

from .fakes import TradeTestCase
from .test_bitcoin import ADDRESS, OTHER, coin

# The base class replaces these two.
node_for, RealClient = lnd.node_for, lnd.LndClient
SITE = {
    'LIGHTNING_LND_URL': 'https://127.0.0.1:1', 'LIGHTNING_LND_MACAROON': 'ab' * 30,
    'LIGHTNING_LND_WALLET_MACAROON': 'ab' * 30, 'LIGHTNING_LND_PAYOUT_MACAROON': 'ab' * 30,
}


class SiteNode:
    """The coins and transactions of the site's node. It spends each coin once, like the real one."""

    host, port = '127.0.0.1', 1

    def __init__(self, *coins):
        self.found, self.listed, self.sent = list(coins), [], []
        self.signed, self.cannot_sign = {}, False
        self.trouble, self.is_lost, self.kept, self.room = None, False, 0, 10 ** 6

    def info(self):
        return lnd.NodeInfo('node', '02', 'signet', True)

    def watch(self, public_key):
        pass

    def coins(self, address):
        return []

    def own_coins(self):
        return list(self.found)

    def reserve(self):
        return self.kept

    def funds(self):
        return sum(item.sats for item in self.found), self.room

    def transactions(self):
        return self.listed

    def signed_payment(self, address, sats, fee_rate, outpoints):
        if self.cannot_sign:
            raise lnd.LndRefused('no')
        coins = [item for item in self.found if earnings._name(item) in outpoints]
        if len(coins) < len(outpoints):
            raise lnd.LndRefused('No such coins.')
        raw, txid = bitcoin._signed(coins, [(sats, bitcoin.output_script(address, 'signet'))], PrivateKey())
        self.signed[raw] = (txid, outpoints, (address, sats))
        return raw

    def publish(self, raw):
        if self.trouble:
            raise self.trouble
        txid, outpoints, payment = self.signed[raw]
        if not set(outpoints) <= {earnings._name(item) for item in self.found}:
            raise lnd.LndRefused('Already spent.')
        self.found = [item for item in self.found if earnings._name(item) not in outpoints]
        self.sent.append(payment)
        self.listed.append({'tx_hash': txid})
        if self.is_lost:
            raise lnd.LndUnavailable('No answer.')


@override_settings(**SITE)
class EarningsCase(TradeTestCase):
    def setUp(self):
        super().setUp()
        UserWallet.objects.create(user=self.anna, name='main', entropy='00' * 16)
        self.node.place = ('127.0.0.1', 1, '')
        self.site = SiteNode(coin(50_000), coin(20_000, number=2))
        self.stand_in('Lightning.lnd.wallet_node', lambda: self.site)
        self.stand_in('Lightning.lnd.payout_node', lambda: self.site)

    def sell(self, preimage='11' * 32, listing=None):
        """A whole sale to someone elsewhere: paid, collected and kept."""
        sale = self.paid_sale(listing, preimage)
        seller.step_sale(sale)
        self.chain.mine()
        seller.step_sale(sale)
        self.chain.collect(sale, preimage)
        seller.step_sale(sale)
        self.assert_status(sale, LightningSale.COMPLETED)
        return sale


class BalanceTests(EarningsCase):
    def test_a_finished_sale_is_owed_to_its_seller(self):
        sale = self.paid_sale()
        self.assertTrue(sale.is_held_by_site)
        self.assertEqual(earnings.balance(self.anna), 0)
        sale = self.sell('22' * 32)
        self.assertEqual((earnings.balance(self.anna), earnings.balance(self.ben)), (sale.sats, 0))
        self.assertEqual(earnings.owed(), sale.sats)
        out = StringIO()
        call_command('lightning_owed', stdout=out)
        self.assertEqual(out.getvalue().strip(), str(sale.sats))

    @override_settings(LIGHTNING_UPKEEP_PERCENT=Decimal('1'))
    def test_the_site_keeps_what_the_seller_agreed_to(self):
        listing = self.make_listing(upkeep_percent=Decimal('1.5'))
        sale = self.sell(listing=listing)
        # 1.5% of 2,002 sats is 30.03, rounded up. A new rate only counts for new listings.
        self.assertEqual((sale.upkeep_sats, earnings.balance(self.anna), earnings.owed()), (31, 1971, 1971))
        with patch('Lightning.seller.chain.check_spent_index'):
            made = seller.create_listing(self.anna, 'GOLD', 100, 1, 1)
            self.assertEqual(made.upkeep_percent, 1)
            self.anna.is_staff = True
            self.assertEqual(seller.create_listing(self.anna, 'GOLD', 100, 1, 1).upkeep_percent, 0)

    def test_staff_and_own_nodes_are_not_owed_anything(self):
        self.anna.is_staff = True
        self.anna.save()
        self.assertFalse(self.paid_sale().is_held_by_site)
        self.anna.is_staff = False
        self.anna.save()
        self.node.place = ('own.example', 443, '')
        self.assertFalse(self.paid_sale(preimage='22' * 32).is_held_by_site)

    def test_only_what_is_finished_counts(self):
        sale = self.sell()
        for status, _label in LightningSale.STATUS_CHOICES:
            LightningSale.objects.filter(pk=sale.pk).update(status=status)
            self.assertEqual(earnings.balance(self.anna), sale.sats if status == 'completed' else 0, status)

    def test_orders_larger_than_the_room_are_refused(self):
        self.site.room = 100
        with self.assert_refused('cannot receive that much'):
            self.paid_sale()
        self.assertFalse(LightningSale.objects.exists())


class PayoutTests(EarningsCase):
    def setUp(self):
        super().setUp()
        self.sats = self.sell().sats

    def pay_out(self):
        payout = earnings.pay_out(self.anna, 1000)
        payout.refresh_from_db()
        return payout

    def test_pays_everything_to_the_sellers_own_address(self):
        payout = self.pay_out()
        self.assertEqual((payout.status, payout.sats), (Payout.SENT, self.sats))
        self.assertEqual(self.site.sent, [(ADDRESS, self.sats - payout.fee_sats)])
        self.assertTrue(200 < payout.fee_sats < 400)
        self.assertEqual((earnings.balance(self.anna), earnings.owed()), (0, 0))
        self.assertEqual(BitcoinAddress.objects.get().sats, payout.arrives)
        with self.assert_refused('from 1,000 sats'):
            self.pay_out()

    def test_a_higher_fee_than_agreed_is_refused(self):
        fee = earnings.payout_fee(self.sats)
        with self.assert_refused('Look at the new amount'):
            earnings.pay_out(self.anna, fee - 1)
        self.assertEqual((Payout.objects.count(), self.site.sent), (0, []))
        self.assertEqual(earnings.pay_out(self.anna, fee).fee_sats, fee)

    def test_nobody_gets_someone_elses(self):
        with self.assert_refused('from 1,000 sats'):
            earnings.pay_out(self.ben, 1000)
        self.assertEqual(self.site.sent, [])

    def test_two_requests_at_once(self):
        real, others = earnings.balance, []

        def balance(user):
            # Another request comes in between, and is served completely.
            sats = real(user)
            if not others:
                others.append(True)
                earnings.pay_out(user, 1000)
            return sats

        with patch('Lightning.earnings.balance', balance), self.assertRaises(LightningError), transaction.atomic():
            earnings.pay_out(self.anna, 1000)
        self.assertEqual(len(self.site.sent), 1)

    def test_a_lost_answer_is_found_and_not_paid_again(self):
        self.site.is_lost = True
        payout = self.pay_out()
        self.assertEqual((payout.status, earnings.balance(self.anna)), (Payout.SENDING, 0))
        self.assertTrue(wallet_commitments(self.anna))
        worker.run_once()
        payout.refresh_from_db()
        self.assertEqual((payout.status, payout.txid), (Payout.SENT, self.site.listed[0]['tx_hash']))
        self.assertEqual(len(self.site.sent), 1)

    def test_a_lost_request_is_repeated_with_the_same_transaction(self):
        self.site.trouble = lnd.LndUnavailable('No answer.')
        payout = self.pay_out()
        raw = payout.raw_tx
        self.site.trouble = None
        worker.run_once()
        payout.refresh_from_db()
        self.assertEqual((payout.status, payout.raw_tx, len(self.site.sent)), (Payout.SENT, raw, 1))

    def test_other_coins_only_when_the_first_ones_are_surely_gone(self):
        self.site.trouble = lnd.LndUnavailable('No answer.')
        payout = self.pay_out()
        self.site.trouble = None
        self.site.found = [coin(20_000, number=2)]  # a channel took the other one
        worker.run_once()
        self.assertEqual(self.site.sent, [])
        Payout.objects.update(signed_at=timezone.now() - timedelta(hours=2))
        worker.run_once()
        payout.refresh_from_db()
        self.assertEqual((payout.status, len(self.site.sent)), (Payout.SENT, 1))

    def test_a_refusal_is_tried_again(self):
        self.site.trouble = lnd.LndRefused('no')
        payout = self.pay_out()
        self.assertEqual(payout.status, Payout.SENDING)
        self.assertIn('Trying again', payout.error)
        self.site.trouble = None
        worker.run_once()
        payout.refresh_from_db()
        self.assertEqual((payout.status, payout.error), (Payout.SENT, ''))

    def test_signing_fails_first(self):
        self.site.cannot_sign = True
        payout = self.pay_out()
        self.assertEqual((payout.status, payout.raw_tx, earnings.balance(self.anna)), (Payout.SENDING, '', 0))
        self.site.cannot_sign = False
        worker.run_once()
        payout.refresh_from_db()
        self.assertEqual((payout.status, payout.error, len(self.site.sent)), (Payout.SENT, '', 1))

    def test_a_transaction_that_pays_someone_else_is_not_sent(self):
        real = self.site.signed_payment
        self.site.signed_payment = lambda address, sats, *rest: real(OTHER, sats, *rest)
        self.assertEqual(self.pay_out().raw_tx, '')
        self.assertEqual(self.site.sent, [])

    def test_not_enough_coins_changes_nothing(self):
        for coins, kept in (([], 0), ([coin(self.sats)], 0), ([coin(50_000)], 49_000)):
            self.site.found, self.site.kept = coins, kept
            with self.assert_refused('still yours'):
                self.pay_out()
        self.assertEqual((earnings.balance(self.anna), Payout.objects.count()), (self.sats, 0))

    def test_coins_of_a_waiting_payout_are_left_alone(self):
        first = Payout.objects.create(
            user=self.ben, number=1, sats=1000, fee_sats=300, address='x',
            coins=[earnings._name(coin(50_000))],
        )
        self.assertNotEqual(self.pay_out().coins, first.coins)


class PageTests(EarningsCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.anna)
        confirm_password_recently(self.client)
        self.stand_in('Lightning.views.held_assets', lambda user: ({'GOLD': 5}, True))
        self.stand_in('Lightning.views.seller.sellable', lambda listing: 5)

    def test_selling_needs_no_setup(self):
        page = self.client.get(reverse('lightning_sell'))
        self.assertContains(page, 'Put it up for sale')
        self.assertContains(page, '1% of the price')
        self.assertContains(page, 'This site receives it and holds it for you')
        self.assertContains(self.client.get(reverse('lightning_node')), "You don't need this to sell")
        self.assertNotContains(self.client.get(reverse('my_swap_history')), 'My Lightning node')

    def test_moving_the_bitcoin(self):
        sale = self.sell()
        page = self.client.get(reverse('my_swap_history'))
        self.assertContains(page, 'Move all to my wallet')
        self.assertContains(page, f'{sale.sats - 286:,} sats')
        self.assertContains(self.client.get(reverse('lightning_bitcoin')), 'Move them here')
        self.assertEqual(self.client.get(reverse('lightning_payout')).status_code, 405)
        page = self.client.post(reverse('lightning_payout'), {'fee': '1000'}, follow=True)
        self.assertContains(page, 'on their way to your wallet')
        self.assertNotContains(page, 'Move all to my wallet')
        self.client.post(reverse('lightning_payout'), {'fee': '1000'})
        self.assertEqual(len(self.site.sent), 1)
        self.assertLess(self.site.sent[0][1], sale.sats)

    def test_a_slow_node(self):
        self.sell()
        self.site.is_lost = True
        page = self.client.post(reverse('lightning_payout'), {'fee': '1000'}, follow=True)
        self.assertContains(page, 'still sending your bitcoin')
        self.assertContains(page, 'On the way')

    def test_needs_the_password(self):
        self.sell()
        self.client.force_login(self.anna)
        session = self.client.session
        session.pop('password_confirmed_at', None)
        session.save()
        self.client.post(reverse('lightning_payout'), {'fee': '1000'})
        self.assertEqual(self.site.sent, [])

    @override_settings(LIGHTNING_LND_PAYOUT_MACAROON='')
    def test_staff_learn_what_is_missing(self):
        self.anna.is_staff = True
        self.anna.save()
        self.assertContains(self.client.get(reverse('lightning_sell')), 'Only staff accounts can sell right now')


class WhoseNodeTests(EarningsCase):
    def test_everyone_uses_the_sites_node_unless_they_have_one(self):
        with patch('Lightning.lnd.LndClient', RealClient):
            self.assertTrue(lnd.is_site_node(node_for(self.anna)))
            with override_settings(LIGHTNING_LND_PAYOUT_MACAROON=''):
                self.assertIsNone(node_for(self.anna))
            LightningNode.objects.create(user=self.anna, url='https://own.example', macaroon='ab' * 30)
            self.assertFalse(lnd.is_site_node(node_for(self.anna)))
