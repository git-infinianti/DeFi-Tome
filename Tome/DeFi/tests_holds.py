"""Where offered items wait, with a network in memory. scripts/e2e_regtest.py --only held does it on a real one."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.db import IntegrityError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from DeFi import holds
from DeFi.models import OfferHold, SwapOffer
from Lightning import chain, nostr
from Lightning.models import LightningListing, LightningSale
from Listings.models import BalanceLock, Listing, ListingItem
from Practice.chain import Output, Party, PracticeError, to_sats
from Practice.models import ChainAction
from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress

ITEM = 'ART#One'


class HoldCase(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.ann = User.objects.create_user('ann', password='x')
        self.site = UserWallet.objects.create(user=User.objects.create_user('system'), name='x', entropy='00' * 16)
        self.coins = {}       # address: {coin: amount}
        self.pending = []     # what waits for a block
        self.sent = []        # (kind, payer's change address, moves)
        self.outcome = ChainAction.STATUS_SENT
        self.refusals = []    # raised by the next transactions, in order
        for name in ('perform', 'balance', 'spendable_outputs', 'new_vault', 'user_party', 'call'):
            self.enterContext(patch.object(holds, name, getattr(self, name)))
        self.enterContext(patch.object(holds, 'user_addresses', lambda user: [f'home of {user}']))
        self.enterContext(patch.object(holds, 'refresh_actions', lambda user: None))

    def new_vault(self):
        number = WalletAddress.objects.count()
        return WalletAddress.objects.create(
            wallet=self.site, address=f'vault {number}', wif=f'key {number}', account=0, index=number,
            network_mode='testnet',
        )

    def user_party(self, user):
        return Party(keys={f'home of {user}': 'wif'}, change=f'home of {user}')

    def call(self, method, *args):
        self.assertEqual(method, 'getaddressmempool')
        return self.pending

    def balance(self, addresses, coin):
        addresses = [addresses] if isinstance(addresses, str) else addresses
        return sum((self.coins.get(address, {}).get(coin, Decimal(0)) for address in addresses), Decimal(0))

    def spendable_outputs(self, addresses, coin):
        amount = self.balance(addresses, coin)
        return [Output('00', 0, addresses[0], coin, to_sats(amount))] if amount else []

    def perform(self, user, kind, summary, build, *, details=None, record=None):
        if self.refusals:
            refusal = self.refusals.pop(0)
            if refusal:
                raise refusal
        action = ChainAction.objects.create(
            user=user, kind=kind, summary=summary, txid=f'{ChainAction.objects.count():064x}', status=self.outcome,
        )
        record(action)
        moves = [(to, coin, amount / 100_000_000) for _sender, to, coin, amount, *_rest in build.moves]
        self.sent.append((kind, build.payer, moves))
        for to, coin, amount in moves:
            there = self.coins.setdefault(to, {})
            there[coin] = there.get(coin, Decimal(0)) + Decimal(str(amount))
        if kind == 'offer_return':
            self.coins[next(iter(details_vault(details).values()))] = {}
        return action

    def confirm(self):
        ChainAction.objects.filter(status=ChainAction.STATUS_SENT).update(status=ChainAction.STATUS_CONFIRMED)

    def hold(self, **changes):
        hold = holds.new_hold(self.ann, ITEM, Decimal(1), **changes)
        holds.deposit(hold)
        return hold

    def offer(self, hold=None, **changes):
        return SwapOffer.objects.create(**{
            'initiator': self.ann, 'offer_token': ITEM, 'offer_amount': 1, 'request_token': 'EVR',
            'request_amount': 5, 'hold': hold or self.hold(), **changes,
        })

    def work(self):
        cache.clear()
        holds.work()

    def assert_status(self, hold, status):
        hold.refresh_from_db()
        self.assertEqual(hold.status, status, hold.error)


def details_vault(details):
    return {'vault': OfferHold.objects.get(pk=details['hold']).vault.address}


class DepositTests(HoldCase):
    def test_item_and_evr_move_to_an_address_of_their_own(self):
        one, two = self.hold(), self.hold()
        self.assertNotEqual(one.vault, two.vault)
        self.assertEqual(self.sent[0][2], [(one.vault.address, ITEM, 1), (one.vault.address, 'EVR', 1)])
        self.assertEqual(self.sent[0][1].change, 'home of ann')
        self.assert_status(one, 'open')

    def test_an_address_never_serves_two_offers(self):
        with patch.object(holds, 'new_vault', return_value=self.hold().vault), self.assertRaises(IntegrityError):
            holds.new_hold(self.ann, ITEM, Decimal(1))

    def test_a_refused_move_is_over(self):
        self.refusals = [PracticeError('No.')]
        hold = holds.new_hold(self.ann, ITEM, Decimal(1))
        with self.assertRaises(PracticeError):
            holds.deposit(hold)
        self.assert_status(hold, 'closed')

    def test_an_offer_can_not_be_taken_while_nobody_knows_if_its_item_arrived(self):
        self.outcome = ChainAction.STATUS_SENDING
        offer = self.offer()
        self.assertEqual(offer.hold.status, 'opening')
        self.assertFalse(SwapOffer.objects.open().exists())
        self.work()
        self.assert_status(offer.hold, 'opening')
        ChainAction.objects.update(status=ChainAction.STATUS_CONFIRMED)
        self.work()
        self.assertEqual(SwapOffer.objects.open().get(), offer)

    def test_an_item_that_never_arrived_ends_its_offer(self):
        for status in ('sending', 'sent'):
            with self.subTest(status):
                self.outcome = status
                offer = self.offer()
                self.coins.clear()
                ChainAction.objects.update(status=ChainAction.STATUS_FAILED)
                self.work()
                offer.refresh_from_db()
                self.assertEqual(offer.status, 'cancelled')
                self.assert_status(offer.hold, 'closed')

    def test_an_offer_whose_making_was_interrupted(self):
        offer = self.offer(holds.new_hold(self.ann, ITEM, Decimal(1)))
        self.work()
        self.assert_status(offer.hold, 'opening')
        OfferHold.objects.update(created_at=timezone.now() - timedelta(minutes=11))
        self.work()
        offer.refresh_from_db()
        self.assertEqual((offer.status, self.sent), ('cancelled', []))
        self.assert_status(offer.hold, 'closed')

    def test_what_is_missing_is_said_before_anything_happens(self):
        with self.assertRaisesMessage(PracticeError, 'You have 0 ART#One'):
            holds.check(self.ann, ITEM, 1)
        self.coins['home of ann'] = {ITEM: Decimal(1), 'EVR': Decimal(1)}
        with self.assertRaisesMessage(PracticeError, 'You need 1.1 EVR for this and have 1 EVR'):
            holds.check(self.ann, ITEM, 1)
        self.coins['home of ann']['EVR'] = Decimal('1.1')
        holds.check(self.ann, ITEM, 1)

    def test_what_market_orders_promise_stays_for_them(self):
        self.coins['home of ann'] = {'GOLD': Decimal(10), 'EVR': Decimal(5)}
        lock = BalanceLock.objects.create(user=self.ann, asset_symbol='GOLD', amount=8)
        with self.assertRaisesMessage(PracticeError, 'You have 2 GOLD ready to offer'):
            holds.check(self.ann, 'GOLD', 3)
        holds.check(self.ann, 'GOLD', 2)
        BalanceLock.objects.filter(pk=lock.pk).update(asset_symbol='EVR', amount=4)
        with self.assertRaisesMessage(PracticeError, 'You need 1.1 EVR for this and have 1 EVR'):
            holds.check(self.ann, 'GOLD', 3)


class ReturnTests(HoldCase):
    def assert_returned(self, hold):
        self.work()
        self.assert_status(hold, 'closing')
        kind, payer, moves = self.sent[-1]
        self.assertEqual((kind, moves), ('offer_return', [('home of ann', ITEM, 1)]))
        # All its EVR is spent, and what the network fee leaves goes home.
        self.assertEqual((payer.addresses, payer.change, payer.spend_all), ([hold.vault.address], 'home of ann', True))
        count = len(self.sent)
        self.work()
        self.assertEqual(len(self.sent), count, 'sent twice')
        self.confirm()
        self.work()
        self.assert_status(hold, 'closed')

    def test_however_an_offer_ends_its_item_comes_back(self):
        def expire(offer):
            SwapOffer.objects.filter(pk=offer.pk).update(expires_at=timezone.now())

        for name, end in {
            'taken down': lambda offer: SwapOffer.objects.filter(pk=offer.pk).update(status='cancelled'),
            'refused': lambda offer: SwapOffer.objects.filter(pk=offer.pk).update(status='rejected'),
            'over': expire,
            'deleted': lambda offer: offer.delete(),
        }.items():
            with self.subTest(name):
                offer = self.offer()
                hold = offer.hold
                self.work()
                self.assert_status(hold, 'open')
                end(offer)
                self.assert_returned(hold)

    def test_an_item_stays_while_its_swap_is_being_settled(self):
        offer = self.offer(status='settling', expires_at=timezone.now() - timedelta(days=1))
        self.work()
        self.assert_status(offer.hold, 'open')

    def test_a_payment_that_arrived_here_goes_on_to_the_seller(self):
        offer = self.offer(self.hold(wanted='GOLD'), status='completed')
        self.coins[offer.hold.vault.address] = {'GOLD': Decimal(7), 'EVR': Decimal(1), 'JUNK': Decimal(3)}
        self.work()
        self.assertEqual(self.sent[-1][2], [('home of ann', 'GOLD', 7)])

    def test_the_wallet_pays_when_the_held_evr_is_used_up(self):
        offer = self.offer(status='cancelled')
        self.refusals = [PracticeError('You need 0.01 EVR.'), None]
        self.work()
        self.assertEqual(self.sent[-1][1].addresses, ['home of ann'])
        self.assert_status(offer.hold, 'closing')

    def test_a_refused_return_is_tried_again(self):
        offer = self.offer(status='cancelled')
        self.refusals = [PracticeError('No.'), PracticeError('Still no.')]
        self.work()
        self.assert_status(offer.hold, 'closing')
        self.assertEqual(offer.hold.error, 'Still no.')
        self.assert_returned(offer.hold)

    def test_evr_alone_is_never_given_up_after_a_refusal(self):
        offer = self.offer(status='completed')
        self.coins[offer.hold.vault.address] = {'EVR': Decimal('0.9')}
        self.refusals = [PracticeError('Busy.')]
        self.work()
        self.assert_status(offer.hold, 'closing')
        self.work()
        self.assertEqual(self.sent[-1][:1], ('offer_return',))

    def test_a_return_that_got_lost_is_made_again(self):
        offer = self.offer(status='cancelled')
        there = dict(self.coins[offer.hold.vault.address])
        self.work()
        self.coins[offer.hold.vault.address] = there
        ChainAction.objects.filter(kind='offer_return').update(status=ChainAction.STATUS_FAILED)
        self.work()
        self.assertEqual([kind for kind, *_rest in self.sent], ['offer_deposit', 'offer_return', 'offer_return'])

    def test_waits_for_what_is_on_its_way_and_notices_what_comes_late(self):
        offer = self.offer(status='completed')
        address = offer.hold.vault.address
        self.coins[address] = {}
        self.pending = ['something']
        self.work()
        self.assert_status(offer.hold, 'closing')
        self.pending = []
        self.work()
        self.assert_status(offer.hold, 'closed')
        self.coins[address] = {ITEM: Decimal(1), 'EVR': Decimal('0.5')}
        self.work()
        self.assert_status(offer.hold, 'closing')
        self.assert_returned(offer.hold)

    def test_each_network_looks_after_its_own(self):
        offer = self.offer(status='cancelled')
        with patch('Tome.rpc_client.get_current_network_mode', return_value='mainnet'), \
                patch('Practice.models.get_current_network_mode', return_value='mainnet'):
            self.work()
        self.assert_status(offer.hold, 'open')

    def test_a_listing_for_bitcoin_waits_for_its_sales(self):
        hold = self.hold()
        listing = LightningListing.objects.create(
            seller=self.ann, asset_name=ITEM, price_sats=5, offer_id='1', refund_key=chain.new_key()[0],
            nostr_key=nostr.new_key(), hold=hold,
        )
        sale = LightningSale.objects.create(
            listing=listing, quantity=1, sats=5, evr_bundle=1, asset_name=ITEM, offer_id='2', payment_hash='3',
            timelock=1, status='locked',
        )
        self.work()
        self.assert_status(hold, 'open')
        LightningListing.objects.update(status='ended')
        self.work()
        self.assert_status(hold, 'open')
        sale.status = 'refunded'
        sale.save()
        self.assert_returned(hold)


class PageTests(HoldCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ann)
        confirm_password_recently(self.client)

    def test_taking_an_offer_down(self):
        offer = self.offer()
        url = reverse('cancel_swap_offer', args=[offer.pk])
        self.assertContains(self.client.get(url), 'come back to your wallet')
        with patch('DeFi.views.record_atomic_swap_stage_event') as record:
            page = self.client.post(url, follow=True)
        self.assertEqual(record.call_args.kwargs['payer'], offer.hold)
        self.assertContains(page, 'on its way back to your wallet')
        self.assert_status(offer.hold, 'closing')

    def test_an_offer_without_an_end(self):
        self.offer()
        self.assertContains(self.client.get(reverse('my_swap_offers')), 'When you take it down')
        self.client.force_login(User.objects.create_user('ben'))
        self.assertContains(self.client.get(reverse('available_swap_offers')), 'When the seller takes it down')

    def test_the_page_of_an_item_shows_an_offer_without_an_end(self):
        item = ListingItem.objects.create(title=ITEM, description='', individual_price=5, total_price=5)
        listing = Listing.objects.create(item=item, seller=self.ann, price=5)
        offer = self.offer(listing=listing)
        page = self.client.get(reverse('listing_detail', args=[listing.pk]))
        self.assertEqual(page.context['swap_offer'], offer)

    def test_who_pays_for_records(self):
        hold = self.hold()
        for sats, payer in ((100_000_000, hold.vault.address), (1000, 'home of ann')):
            with patch.object(holds, '_spendable_evr_utxos', return_value=[{'satoshis': sats}]):
                self.assertEqual(holds.fee_key(hold)[0], payer)


class SwapTests(HoldCase):
    def test_everything_happens_in_one_transaction(self):
        offer = self.offer()
        built = []
        with patch.object(holds.AtomicTransaction, 'build', lambda build: built.append(build)):
            holds.build_swap(offer, 'home of ben', 'wif', Decimal(1), Decimal(5))
        moves = [(sender.change, to, coin, sats) for sender, to, coin, sats, *_rest in built[0].moves]
        vault = offer.hold.vault.address
        self.assertEqual(moves, [
            (vault, 'home of ben', ITEM, 10 ** 8), (vault, 'home of ann', 'EVR', 10 ** 8),
            ('home of ben', 'home of ann', 'EVR', 5 * 10 ** 8),
        ])
        self.assertEqual(built[0].payer.change, 'home of ben')
