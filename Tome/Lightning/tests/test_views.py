"""The Lightning pages. Trading and both nodes are replaced by stand-ins."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.messages import get_messages
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from DeFi.models import SwapOffer
from Lightning import chain, nostr
from Lightning.errors import LightningError
from Lightning.holdings import held_assets
from Lightning.models import LightningListing, LightningNode, LightningPurchase, LightningSale, SharedOffer
from Listings.models import TradingPair
from Practice.chain import NodeUnavailable
from Quibloom.test_game import open_garden
from Settings.networks import set_site_network
from Tome.rpc_client import get_active_network_mode
from User.testing import confirm_password_recently
from Wallet.models import TrackedAsset, TrackedAssetHolding, UserWallet

INVOICE = 'lntb10u1' + 'q' * 200
MACAROON = '0201036c6e64'


@override_settings(LIGHTNING_LND_URL='', EVRLIGHT_RELAYS=[])
class PageTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.number = 0
        self.anna = User.objects.create_user('anna', password='pw')
        self.ben = User.objects.create_user('ben', password='pw')
        for user in (self.anna, self.ben):
            UserWallet.objects.create(user=user, name='main', entropy='00' * 16)
        self.refund_key, self.nostr_key = chain.new_key()[0], nostr.new_key()
        self.listing = self.make_listing()
        self.sellable = self.stand_in('Lightning.views.seller.sellable', return_value=10)
        self.create = self.stand_in('Lightning.views.seller.create_listing', return_value=self.listing)
        self.end = self.stand_in('Lightning.views.seller.end_listing')
        self.buy = self.stand_in('Lightning.views.buyer.buy_listing')
        self.buy_shared = self.stand_in('Lightning.views.buyer.buy_shared')
        self.step = self.stand_in('Lightning.views.buyer.step_purchase')
        self.cancel = self.stand_in('Lightning.views.buyer.cancel')
        self.lnd_client = self.stand_in('Lightning.views.lnd.LndClient')
        self.node_for = self.stand_in('Lightning.views.lnd.node_for', return_value=object())
        self.check_node = self.stand_in(
            'Lightning.views.lnd.check_node',
            return_value=SimpleNamespace(name='my node', pubkey='02', network='testnet4', synced=True),
        )
        self.has_relays = self.stand_in('Lightning.views.relays.is_configured', return_value=False)
        # Until Settings/test_only.py is gone.
        self.stand_in('Settings.middleware.closed_part', return_value=None, create=True)
        self.held = self.stand_in('Lightning.views.held_assets', return_value=({'GOLD': 5}, True))

    def stand_in(self, target, **kwargs):
        patcher = patch(target, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def next(self):
        self.number += 1
        return f'{self.number:064x}'

    def make_listing(self, **changes):
        return LightningListing.objects.create(**{
            'seller': self.anna, 'asset_name': 'GOLD', 'price_sats': 1000, 'min_quantity': 1, 'max_quantity': 5,
            'offer_id': self.next(), 'refund_key': self.refund_key, 'nostr_key': self.nostr_key,
            **changes,
        })

    def record(self, **changes):
        return {
            'quantity': 1, 'sats': 1000, 'evr_bundle': Decimal(1), 'asset_name': 'GOLD', 'offer_id': self.next(),
            'payment_hash': self.next(), 'buyer_pubkey': '02', 'refund_pubkey': '03', 'timelock': 1,
            'lock_address': '2abc', **changes,
        }

    def make_purchase(self, **changes):
        return LightningPurchase.objects.create(**self.record(**{
            'buyer': self.ben, 'lock_key': 'secret-lock', 'destination': 'mBen', 'status': LightningPurchase.WAITING,
            'invoice': INVOICE, 'invoice_expires_at': timezone.now() + timedelta(minutes=10), **changes,
        }))

    def make_sale(self, **changes):
        return LightningSale.objects.create(**self.record(**{
            'listing': self.listing, 'refund_key': 'secret-refund', 'invoice': INVOICE, **changes,
        }))

    def make_shared(self, **changes):
        number = self.next()
        return SharedOffer.objects.create(**{
            'author': number, 'offer_id': number, 'asset_name': 'SILVER', 'event_at': timezone.now(),
            'content': {
                'asset_min_amount': 2, 'asset_max_amount': 4, 'rate_asset_per_btc': 10_000_000,
                'evr_bundle_amount': 1, 'rate_evr_per_btc': 100_000_000, 'fee_type': 'absolute', 'fee': 1,
            }, **changes,
        })

    def assert_no_keys(self, page):
        for key in ('secret-', self.refund_key, self.nostr_key):
            self.assertNotContains(page, key)

    def sign_in(self, user):
        self.client.force_login(user)
        confirm_password_recently(self.client)

    def message(self, response):
        return ' '.join(str(message) for message in get_messages(response.wsgi_request))

    def offer_url(self, listing=None):
        return reverse('lightning_offer', args=[(listing or self.listing).token])


class HomeTests(PageTestCase):
    def test_shows_what_is_for_sale_to_everyone(self):
        self.make_listing(asset_name='OVER', status=LightningListing.STATUS_ENDED)
        page = self.client.get(reverse('lightning_home'))
        self.assertContains(page, self.offer_url())
        self.assertContains(page, 'Sold by anna')
        self.assertNotContains(page, 'OVER')
        self.assertNotContains(page, 'From other places')
        self.assertContains(page, 'Cash App only works with real bitcoin')

    def test_sold_out_items_are_left_out(self):
        self.sellable.return_value = 0
        self.assertContains(self.client.get(reverse('lightning_home')), 'Nothing is for sale at the moment')

    def test_asks_a_silent_network_only_once(self):
        self.make_listing(asset_name='OTHER')
        self.sellable.side_effect = LightningError('no answer')
        page = self.client.get(reverse('lightning_home'))
        self.assertContains(page, 'GOLD')
        self.assertContains(page, 'OTHER')
        self.assertEqual(self.sellable.call_count, 1)

    def test_offers_from_elsewhere(self):
        self.has_relays.return_value = True
        self.assertContains(self.client.get(reverse('lightning_home')), 'No one elsewhere is offering')
        self.make_shared()
        self.make_shared(asset_name='QUIET', event_at=timezone.now() - timedelta(minutes=16))
        self.make_shared(asset_name='TAKEN', is_open=False)
        self.make_shared(asset_name='OURS', offer_id=self.listing.offer_id)
        self.make_shared(asset_name='BROKEN', content={})
        page = self.client.get(reverse('lightning_home'))
        self.assertContains(page, 'Outside this site', count=1)
        self.assertContains(page, 'SILVER')
        for name in ('QUIET', 'TAKEN', 'OURS', 'BROKEN'):
            self.assertNotContains(page, name)


class OfferTests(PageTestCase):
    def test_opens_signed_out_with_a_preview_for_links(self):
        page = self.client.get(self.offer_url())
        self.assertContains(page, '<meta property="og:title" content="GOLD for 1,000 sats">')
        self.assertContains(page, 'property="og:description"')
        self.assertContains(page, f'content="http://testserver{self.offer_url()}"')
        self.assertContains(page, 'Sign in to buy')

    def test_buying_signed_out_returns_here_after_signing_in(self):
        response = self.client.post(self.offer_url(), {'quantity': 3})
        self.assertEqual(response.status_code, 302)
        self.assertIn(reverse('login'), response.url)
        self.assertIn('quantity%3D3', response.url)
        self.buy.assert_not_called()
        page = self.client.get(self.offer_url() + '?quantity=3')
        self.assertContains(page, '3,002 sats')
        self.assertEqual(self.client.get(self.offer_url() + '?quantity=²').status_code, 200)

    def test_buys_and_shows_the_payment_page(self):
        self.sign_in(self.ben)
        self.buy.return_value = purchase = self.make_purchase()
        response = self.client.post(self.offer_url(), {'quantity': 2})
        self.assertRedirects(response, reverse('lightning_purchase', args=[purchase.token]))
        self.buy.assert_called_once_with(self.ben, self.listing, 2)

    def test_needs_no_password(self):
        # Buying spends nothing from the wallet here, and people who signed in with Google have no password.
        self.client.force_login(self.ben)
        self.buy.return_value = self.make_purchase()
        self.client.post(self.offer_url(), {'quantity': 2})
        self.buy.assert_called_once()

    def test_buying_happens_on_the_network_of_the_site(self):
        real = self.make_listing(network_mode='mainnet')
        self.sign_in(self.ben)
        for network, here, elsewhere in (('testnet', self.listing, real), ('mainnet', real, self.listing)):
            set_site_network(network)
            purchase, networks = self.make_purchase(network_mode=network), []
            self.buy.side_effect = lambda *args: networks.append(get_active_network_mode()) or purchase
            self.client.post(self.offer_url(here), {'quantity': 1})
            self.assertEqual(networks, [network])
            for ask in (self.client.get, self.client.post):
                self.assertEqual(ask(self.offer_url(elsewhere), {'quantity': 1}).status_code, 404)

    def test_a_purchase_can_be_seen_through_after_the_site_switched(self):
        self.sign_in(self.ben)
        purchase, networks = self.make_purchase(), []
        set_site_network('mainnet')
        self.step.side_effect = lambda record: networks.append(get_active_network_mode())
        self.assertContains(
            self.client.get(reverse('lightning_purchase', args=[purchase.token])), 'Only test coins are used here',
        )
        self.client.post(reverse('lightning_purchase_status', args=[purchase.token]))
        self.assertEqual(networks, ['testnet'])

    def test_pages_say_when_the_bitcoin_is_real(self):
        set_site_network('mainnet')
        self.listing = self.make_listing(network_mode='mainnet')
        self.sign_in(self.ben)
        for url in (self.offer_url(), reverse('lightning_sell'), reverse('lightning_node')):
            page = self.client.get(url)
            self.assertContains(page, 'This is real bitcoin and real EVR')
            self.assertNotContains(page, 'test EVR')
            self.assertNotContains(page, 'test network')

    def test_quantity_has_to_fit(self):
        self.sign_in(self.ben)
        self.sellable.return_value = 3
        for wrong in ('0', '4', '1.5', ''):
            page = self.client.post(self.offer_url(), {'quantity': wrong})
            self.assertContains(page, 'role="alert"')
        self.buy.assert_not_called()

    def test_a_refusal_is_explained(self):
        self.sign_in(self.ben)
        self.buy.side_effect = LightningError('The seller is not ready.')
        response = self.client.post(self.offer_url(), {'quantity': 1})
        self.assertRedirects(response, self.offer_url(), fetch_redirect_response=False)
        self.assertIn('The seller is not ready.', self.message(response))
        # The next attempt is not held back by the failed one.
        self.buy.side_effect, self.buy.return_value = None, self.make_purchase()
        self.assertIn('/purchase/', self.client.post(self.offer_url(), {'quantity': 1}).url)

    def test_sellers_cannot_buy_their_own(self):
        self.sign_in(self.anna)
        page = self.client.get(self.offer_url())
        self.assertContains(page, 'QR code of the link')
        self.assertNotContains(page, 'Buy with Bitcoin</button>')
        self.assertIn('own listing', self.message(self.client.post(self.offer_url(), {'quantity': 1})))
        self.buy.assert_not_called()

    def test_needs_a_wallet(self):
        self.sign_in(User.objects.create_user('new', password='pw'))
        self.assertContains(self.client.get(self.offer_url()), 'Create your wallet first')
        response = self.client.post(self.offer_url(), {'quantity': 1})
        self.assertRedirects(response, reverse('portfolio'), fetch_redirect_response=False)
        self.buy.assert_not_called()

    def test_three_unpaid_purchases_at_most(self):
        self.sign_in(self.ben)
        self.make_purchase()
        self.make_purchase(status=LightningPurchase.ASKING, invoice='')
        paid = self.make_purchase(sale=self.make_sale(status=LightningSale.SENDING))
        self.make_purchase(status=LightningPurchase.COMPLETED)
        self.buy.return_value = paid
        self.client.post(self.offer_url(), {'quantity': 1})
        self.buy.assert_called_once()
        self.make_purchase()
        response = self.client.post(self.offer_url(), {'quantity': 1})
        self.assertIn('3 purchases waiting', self.message(response))
        self.buy.assert_called_once()

    def test_ended_and_sold_out(self):
        self.sellable.return_value = 0
        self.assertContains(self.client.get(self.offer_url()), 'Sold out for now')
        ended = self.make_listing(status=LightningListing.STATUS_ENDED)
        page = self.client.get(self.offer_url(ended))
        self.assertContains(page, 'Not for sale any more')
        self.sign_in(self.ben)
        self.client.post(self.offer_url(ended), {'quantity': 1})
        self.buy.assert_not_called()

    def test_total(self):
        url = reverse('lightning_offer_total', args=[self.listing.token])
        self.assertEqual(self.client.get(url, {'quantity': 4}).json(), {'sats': 4002})
        self.assertEqual(self.client.get(url, {'quantity': 9}).json(), {'error': 'Choose at most 5.'})

    def test_notes_are_shown_as_text(self):
        listing = self.make_listing(note='<script>alert(1)</script>')
        self.assertNotContains(self.client.get(self.offer_url(listing)), '<script>alert(1)')

    def test_shared_offer(self):
        shared = self.make_shared()
        url = reverse('lightning_shared_offer', args=[shared.offer_id])
        self.assertContains(self.client.get(url), 'Not for sale any more')
        self.has_relays.return_value = True
        page = self.client.get(url)
        self.assertContains(page, 'Offered from outside this site')
        self.assertContains(page, '22 sats')
        total = self.client.get(reverse('lightning_shared_offer_total', args=[shared.offer_id]), {'quantity': 3})
        self.assertEqual(total.json(), {'sats': 32})
        self.sign_in(self.ben)
        self.buy_shared.return_value = purchase = self.make_purchase()
        self.assertRedirects(
            self.client.post(url, {'quantity': 3}), reverse('lightning_purchase', args=[purchase.token]),
        )
        self.buy_shared.assert_called_once_with(self.ben, shared, 3)


class PurchaseTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in(self.ben)

    def status(self, purchase):
        return self.client.post(reverse('lightning_purchase_status', args=[purchase.token]))

    def test_shows_the_code_to_pay(self):
        purchase = self.make_purchase()
        page = self.client.get(reverse('lightning_purchase', args=[purchase.token]))
        self.assertContains(page, 'data:image/svg+xml')
        self.assertContains(page, f'href="lightning:{INVOICE}"')
        self.assertContains(page, 'data-expires=')
        self.assert_no_keys(page)
        self.step.assert_not_called()

    def test_only_for_its_buyer(self):
        purchase = self.make_purchase()
        self.sign_in(self.anna)
        self.assertEqual(self.client.get(reverse('lightning_purchase', args=[purchase.token])).status_code, 404)
        self.assertEqual(self.status(purchase).status_code, 404)
        cancel = self.client.post(reverse('lightning_purchase_cancel', args=[purchase.token]))
        self.assertEqual(cancel.status_code, 404)
        self.step.assert_not_called()
        self.cancel.assert_not_called()

    def test_status_moves_the_purchase_on(self):
        purchase = self.make_purchase()

        def deliver(record):
            LightningPurchase.objects.filter(pk=record.pk).update(status='completed', spend_txid='ab' * 32)

        self.step.side_effect = deliver
        answer = self.status(purchase).json()
        self.assertFalse(answer['is_open'])
        self.assertFalse(answer['can_cancel'])
        self.assertIn('It is yours', answer['html'])
        self.assertIn(reverse('transaction_detail', args=['ab' * 32]) + '?network=testnet', answer['html'])
        self.assertIn(reverse('explorer_asset_detail', args=['GOLD']) + '?network=testnet', answer['html'])
        self.status(purchase)
        self.step.assert_called_once()

    def test_status_changes_nothing_by_get(self):
        url = reverse('lightning_purchase_status', args=[self.make_purchase().token])
        self.assertEqual(self.client.get(url).status_code, 405)

    def test_a_silent_network_does_not_break_the_page(self):
        self.step.side_effect = NodeUnavailable('The network did not answer.')
        answer = self.status(self.make_purchase()).json()
        self.assertEqual(answer['problem'], 'The network did not answer.')
        self.assertTrue(answer['is_open'])

    def test_every_state_is_explained(self):
        soon, past = timezone.now() + timedelta(minutes=5), timezone.now() - timedelta(minutes=5)
        for changes, words, shows_code in (
            ({'status': 'asking', 'invoice': ''}, 'Asking the seller', False),
            ({'status': 'waiting', 'invoice_expires_at': soon}, 'Scan to pay', True),
            ({'status': 'waiting', 'invoice_expires_at': past}, 'has run out', False),
            ({'status': 'waiting', 'sale': self.make_sale(status='sending')}, 'Payment received', False),
            ({'status': 'locked'}, 'locked for you', False),
            ({'status': 'collecting'}, 'On its way', False),
            ({'status': 'expired'}, 'goes back to your Lightning wallet', False),
            ({'status': 'failed', 'error': 'The seller said no.'}, 'The seller said no.', False),
        ):
            with self.subTest(words):
                page = self.client.get(reverse('lightning_purchase', args=[self.make_purchase(**changes).token]))
                self.assertContains(page, words)
                self.assertEqual('data:image/svg+xml' in page.content.decode(), shows_code)

    def test_cancel(self):
        purchase = self.make_purchase()
        url = reverse('lightning_purchase_cancel', args=[purchase.token])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertRedirects(self.client.post(url), reverse('lightning_purchase', args=[purchase.token]))
        self.cancel.assert_called_once_with(purchase)


class SellTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in(self.anna)
        self.form = {'asset': 'GOLD', 'price_sats': 500, 'min_quantity': 1, 'max_quantity': 5, 'note': 'Shiny'}

    def test_explains_that_a_node_is_needed(self):
        self.node_for.return_value = None
        self.assertContains(self.client.get(reverse('lightning_sell')), 'Connect my node')
        self.client.post(reverse('lightning_sell'), self.form)
        self.create.assert_not_called()

    def test_puts_something_up_for_sale(self):
        response = self.client.post(reverse('lightning_sell'), self.form)
        self.assertRedirects(response, self.offer_url())
        self.create.assert_called_once_with(self.anna, 'GOLD', 500, 1, 5, note='Shiny', is_shared=False)

    def test_sharing_is_only_offered_with_relays(self):
        self.assertNotContains(self.client.get(reverse('lightning_sell')), 'is_shared')
        self.client.post(reverse('lightning_sell'), {**self.form, 'is_shared': 'on'})
        self.assertFalse(self.create.call_args.kwargs['is_shared'])
        self.has_relays.return_value = True
        self.assertContains(self.client.get(reverse('lightning_sell')), 'other sites that run DeFi Tome')
        self.assertContains(self.client.get(reverse('lightning_sell')), 'id_is_shared" checked')
        self.client.post(reverse('lightning_sell'), {**self.form, 'is_shared': 'on'})
        self.assertTrue(self.create.call_args.kwargs['is_shared'])

    def test_refuses_what_makes_no_sense(self):
        for changes in (
            {'asset': 'SILVER'}, {'price_sats': 0}, {'min_quantity': 6}, {'max_quantity': 6}, {'min_quantity': 0},
            {'price_sats': 6_000_000, 'min_quantity': 2}, {'note': 'x' * 281},
        ):
            with self.subTest(changes):
                page = self.client.post(reverse('lightning_sell'), {**self.form, **changes})
                self.assertContains(page, 'role="alert"')
        self.create.assert_not_called()

    def test_asset_in_the_link(self):
        page = self.client.get(reverse('lightning_sell') + '?asset=gold')
        self.assertContains(page, '<option value="GOLD" selected>')
        self.assertContains(self.client.get(reverse('lightning_sell') + '?asset=TIN'), 'have TIN on this network')
        self.assertContains(self.client.get(reverse('lightning_sell') + '?asset=GOLD!'), 'be sold here')

    def test_works_while_the_network_is_silent(self):
        self.held.return_value = ({'GOLD': 5}, False)
        self.assertContains(self.client.get(reverse('lightning_sell')), 'reached right now')

    def test_asks_for_the_password(self):
        self.client.force_login(self.anna)
        session = self.client.session
        session.pop('password_confirmed_at', None)
        session.save()
        self.client.post(reverse('lightning_sell'), self.form)
        self.client.post(reverse('lightning_end', args=[self.listing.token]))
        self.create.assert_not_called()
        self.end.assert_not_called()

    def test_my_page_and_ending_a_listing(self):
        self.make_sale(status=LightningSale.ATTENTION, error='The payment was too late.')
        self.assertRedirects(self.client.get(reverse('lightning_mine')), reverse('my_swap_history'))
        page = self.client.get(reverse('my_swap_offers'))
        self.assertContains(page, '1 to 5 at a time')
        self.assertContains(page, f'data-copy="http://testserver{self.offer_url()}"')
        page = self.client.get(reverse('my_swap_history'))
        self.assertContains(page, 'The payment was too late.')
        self.assertContains(page, 'Needs attention')
        url = reverse('lightning_end', args=[self.listing.token])
        self.assertRedirects(self.client.post(url), reverse('my_swap_offers'))
        self.end.assert_called_once_with(self.listing)
        self.sign_in(self.ben)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.assertEqual(self.client.get(url).status_code, 405)


class HeldAssetsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('anna')
        asset = TrackedAsset.objects.create(symbol='GOLD', network_mode='testnet', asset_type='main')
        TrackedAssetHolding.objects.create(user=self.user, asset=asset, quantity=Decimal('3.5'))

    @patch('Lightning.holdings.user_addresses', return_value=['one', 'two'])
    def test_adds_up_what_can_be_sold(self, _addresses):
        balances = {'GOLD': 1.5, 'GOLD!': 1, 'GOLD#1': 1, 'GOLD~NEWS': 1, '#KYC': 1, '$GOLD': 9, 'TIN': 0.2}
        with patch('Lightning.holdings.call', return_value=balances):
            self.assertEqual(held_assets(self.user), ({'GOLD': 3, 'GOLD#1': 2}, True))

    @patch('Lightning.holdings.user_addresses', return_value=['one'])
    @patch('Lightning.holdings.call', side_effect=NodeUnavailable('no answer'))
    def test_falls_back_to_what_was_seen_before(self, _call, _addresses):
        self.assertEqual(held_assets(self.user), ({'GOLD': 3}, False))


class NodeTests(PageTestCase):
    def setUp(self):
        super().setUp()
        self.sign_in(self.anna)
        self.url = reverse('lightning_node')
        self.form = {'url': 'https://node.example.com:8080/', 'macaroon': MACAROON, 'certificate': ''}

    def test_saves_a_node_that_works(self):
        self.assertRedirects(self.client.post(self.url, self.form), self.url)
        node = LightningNode.objects.get(user=self.anna)
        self.assertEqual((node.url, node.macaroon, node.name), ('https://node.example.com:8080', MACAROON, 'my node'))
        self.lnd_client.assert_called_once_with('https://node.example.com:8080', MACAROON, '', allow_private=False)
        page = self.client.get(self.url)
        self.assertContains(page, 'testnet4')
        self.assertNotContains(page, MACAROON)

    def test_saves_nothing_when_the_check_fails(self):
        self.check_node.side_effect = LightningError('This node is on the real Bitcoin network.')
        page = self.client.post(self.url, self.form)
        self.assertContains(page, 'real Bitcoin network')
        self.assertNotContains(page, MACAROON)
        self.assertFalse(LightningNode.objects.exists())

    def test_files(self):
        for content in (bytes.fromhex(MACAROON), MACAROON.encode() + b'\n'):
            self.client.post(self.url, {
                'url': 'https://node.example.com', 'macaroon_file': SimpleUploadedFile('invoice.macaroon', content),
                'certificate_file': SimpleUploadedFile('tls.cert', b'-----BEGIN CERTIFICATE-----\nabc'),
            })
            node = LightningNode.objects.get(user=self.anna)
            self.assertEqual(node.macaroon, MACAROON)
            self.assertTrue(node.certificate.startswith('-----BEGIN'))
            node.delete()

    def test_refuses_wrong_details(self):
        for changes in (
            {'url': 'http://node.example.com'}, {'macaroon': 'xyz'}, {'macaroon': ''}, {'certificate': 'hello'},
        ):
            with self.subTest(changes):
                self.assertContains(self.client.post(self.url, {**self.form, **changes}), 'alert-error')
        self.lnd_client.assert_not_called()

    def test_another_node_has_to_wait_for_sales_in_progress(self):
        self.make_sale(status=LightningSale.LOCKED)
        self.lnd_client.return_value.lookup.return_value = None
        self.assertContains(self.client.post(self.url, self.form), 'sale in progress')
        self.assertFalse(LightningNode.objects.exists())
        self.lnd_client.return_value.lookup.return_value = object()
        self.assertRedirects(self.client.post(self.url, self.form), self.url)

    def test_remove(self):
        LightningNode.objects.create(user=self.anna, url='https://node.example.com', macaroon=MACAROON)
        remove = reverse('lightning_node_remove')
        sale = self.make_sale(status=LightningSale.LOCKED)
        self.client.post(remove)
        self.assertTrue(LightningNode.objects.exists())
        sale.status = LightningSale.COMPLETED
        sale.save()
        self.client.post(remove)
        self.assertTrue(LightningNode.objects.exists())
        self.listing.status = LightningListing.STATUS_ENDED
        self.listing.save()
        self.client.post(remove)
        self.assertFalse(LightningNode.objects.exists())

    @override_settings(LIGHTNING_LND_URL='https://127.0.0.1:8080')
    def test_staff_use_the_node_of_the_site(self):
        self.sign_in(User.objects.create_user('boss', password='pw', is_staff=True))
        self.assertContains(self.client.get(self.url), 'This site has its own Lightning node')
        self.sign_in(self.anna)
        self.assertNotContains(self.client.get(self.url), 'This site has its own Lightning node')


class ElsewhereTests(PageTestCase):
    """The links from pages that were already there."""

    def asset_page(self, name='GOLD', **query):
        with patch('Explorer.views._rpc_call', return_value={'amount': 1, 'units': 0, 'reissuable': 0}):
            return self.client.get(reverse('explorer_asset_detail', args=[name]), query)

    def hold(self, user, *names):
        for name in names:
            asset = TrackedAsset.objects.create(
                symbol=name, network_mode='testnet',
                asset_type='administrator' if name.endswith('!') else 'main',
            )
            TrackedAssetHolding.objects.create(user=user, asset=asset, quantity=2)

    def test_asset_page_shows_the_cheapest(self):
        cheapest = self.make_listing(price_sats=10)
        self.make_listing(price_sats=1, status=LightningListing.STATUS_ENDED)
        page = self.asset_page()
        self.assertContains(page, self.offer_url(cheapest))
        self.assertNotContains(page, self.offer_url())
        self.assertNotContains(page, 'Sell for Bitcoin')
        self.assertNotContains(self.asset_page('GOLD!'), 'Buy with Bitcoin</h2>')

    def test_asset_page_lets_owners_sell(self):
        self.hold(self.ben, 'TIN')
        self.sign_in(self.ben)
        self.assertContains(self.asset_page('TIN'), reverse('lightning_sell') + '?asset=TIN')

    def test_asset_page_only_on_the_test_network(self):
        set_site_network('mainnet')
        self.sign_in(self.ben)
        self.assertNotContains(self.asset_page(), self.offer_url())
        self.assertNotContains(self.asset_page(network='testnet'), self.offer_url())

    def test_wallet_and_menu(self):
        self.hold(self.ben, 'GOLD', 'GOLD!')
        self.sign_in(self.ben)
        page = self.client.get(reverse('portfolio'))
        self.assertContains(page, reverse('lightning_sell') + '?asset=GOLD"', count=1)
        self.assertContains(page, 'Sell for Bitcoin', count=1)

    def make_market(self, network='testnet'):
        return TradingPair.objects.create(base_token='GOLD', quote_token='EVR', network_mode=network, is_active=True)

    def test_swaps_show_both_ways_to_pay(self):
        SwapOffer.objects.create(
            initiator=self.anna, offer_token='ART#ONE', offer_amount=1, request_token='EVR', request_amount=7,
            network_mode='testnet', expires_at=timezone.now() + timedelta(days=1),
        )
        self.has_relays.return_value = True
        self.make_shared()
        self.make_listing(asset_name='OVER', status=LightningListing.STATUS_ENDED)
        self.sign_in(self.ben)
        self.assertRedirects(
            self.client.get(reverse('lightning_home')), reverse('available_swap_offers') + '?pay=bitcoin',
        )
        url, shown = reverse('available_swap_offers'), ('ART#ONE', '>GOLD<', '>SILVER<')
        for query, expected in (
            ({}, shown), ({'pay': 'bitcoin'}, shown[1:]), ({'pay': 'coins'}, shown[:1]),
            ({'coin': 'gold'}, shown[1:2]), ({'pay': 'nonsense'}, shown),
        ):
            page = self.client.get(url, query)
            for name in shown:
                self.assertEqual(name in page.content.decode(), name in expected, (query, name))
        self.assertNotContains(page, 'OVER')
        self.assertContains(self.client.get(reverse('home')), self.offer_url())
        # Nothing here may wait for a node.
        self.sellable.assert_not_called()

    def test_your_own_offers_are_not_offered_to_you(self):
        self.sign_in(self.anna)
        for name in ('available_swap_offers', 'home', 'markets'):
            self.assertNotContains(self.client.get(reverse(name)), self.offer_url())
        self.assertContains(self.client.get(reverse('my_swap_offers')), self.offer_url())

    def test_what_is_known_to_be_sold_out_is_left_out(self):
        self.sign_in(self.ben)
        with patch('Lightning.market.seller.known_left', return_value=0):
            self.assertNotContains(self.client.get(reverse('available_swap_offers')), self.offer_url())

    def test_purchases_are_among_my_swaps(self):
        purchase = self.make_purchase()
        self.sign_in(self.ben)
        page = self.client.get(reverse('my_swap_history'))
        self.assertContains(page, reverse('lightning_purchase', args=[purchase.token]))
        self.assertContains(page, 'Waiting for your payment')
        self.assert_no_keys(page)

    def test_markets_show_the_best_price_of_each_coin(self):
        cheapest = self.make_listing(price_sats=10)
        self.make_listing(asset_name='ART#ONE', max_quantity=1)
        self.make_market()
        self.sign_in(self.ben)
        page = self.client.get(reverse('markets'))
        self.assertContains(page, 'GOLD/BTC', count=1)
        self.assertContains(page, self.offer_url(cheapest))
        self.assertNotContains(page, self.offer_url())
        self.assertNotContains(page, 'ONE/BTC')

    def test_one_market(self):
        pair = self.make_market()
        self.sign_in(self.anna)
        page = self.client.get(reverse('dex_orderbook', args=[pair.pair_slug]))
        self.assertContains(page, 'Yours')
        self.assertContains(page, reverse('lightning_sell') + '?asset=GOLD')
        # On mainnet this is another coin, with offers of its own.
        set_site_network('mainnet')
        pair = self.make_market('mainnet')
        self.sign_in(self.ben)
        page = self.client.get(reverse('dex_orderbook', args=[pair.pair_slug]))
        self.assertNotContains(page, self.offer_url())
        self.assertContains(page, reverse('lightning_sell'))

    def test_casino_coins(self):
        for coin in ('GOLD', 'GOLD', 'EVR'):
            open_garden(coin=coin)
        self.sign_in(self.ben)
        page = self.client.get(reverse('dec_poker_lobby'))
        self.assertContains(page, 'Game coins for Bitcoin')
        self.assertContains(page, self.offer_url(), count=1)
        self.assertNotContains(page, reverse('lightning_sell') + '?asset=EVR')

    def test_the_chosen_item_goes_along_between_the_forms(self):
        self.sign_in(self.anna)
        balances = {'ART#ONE': Decimal(1)}
        with patch('Listings.views._get_user_asset_balances', return_value=(balances, None)):
            page = self.client.get(reverse('create_listing') + '?asset=ART%23ONE')
        self.assertRegex(page.content.decode(), 'value="ART#ONE" title="[^"]*" selected')
        self.assertContains(page, reverse('lightning_sell'))
        self.assertContains(self.client.get(reverse('lightning_sell')), reverse('create_listing'))

    def test_admin_never_shows_keys(self):
        boss = User.objects.create_superuser('boss', password='pw')
        LightningNode.objects.create(user=self.anna, url='https://node.example.com', macaroon=MACAROON)
        purchase, sale = self.make_purchase(preimage='secret-preimage'), self.make_sale(preimage='secret-preimage')
        self.client.force_login(boss)
        for record in (self.listing, purchase, sale, self.anna.lightning_nodes.get(), self.make_shared()):
            page = self.client.get(reverse(f'admin:Lightning_{record._meta.model_name}_change', args=[record.pk]))
            self.assertEqual(page.status_code, 200)
            self.assert_no_keys(page)
            self.assertNotContains(page, MACAROON)
