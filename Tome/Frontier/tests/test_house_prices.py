"""Reported prices: who may report, what counts, and checking a report on the network."""
from contextlib import ExitStack
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import Permission, User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from Tome.rpc_client import using_network_mode
from User.testing import confirm_password_recently

from Frontier.house import prices
from Frontier.house.models import PriceReport, PriceSource, TokenPool
from Frontier.house.price_views import price_chart
from Chain.actions import fail_action
from Chain.chain import NodeUnavailable, Party, ChainError
from Chain.models import ChainAction, MainAsset
from Chain import service_fees
from Wallet.models import UserWallet, WalletAddress

HOME = 'nHome'
SECOND = 'nSecond'
CID = 'QmReport'


def allow_reporting(user):
    user.user_permissions.add(*Permission.objects.filter(codename__in=(
        'add_pricefeeddata', 'change_pricefeedsource', 'add_pricereport', 'change_pricesource',
    )))


class PriceTestCase(TestCase):
    """The network and IPFS are replaced. Actions are saved as if they had been sent."""

    def setUp(self):
        self.anna, self.ben, self.carl = (User.objects.create_user(name, password='x') for name in ('anna', 'ben', 'carl'))
        for user in (self.anna, self.ben):
            allow_reporting(user)
        self.sent = []
        self.files = []
        wallet = UserWallet.objects.create(user=self.carl, entropy='00' * 16)
        treasury = WalletAddress.objects.create(wallet=wallet, address='nTreasury', wif='key', account=0, index=0, network_mode='testnet')
        self.issuer = MainAsset.objects.create(root_name='ROOT', treasury=treasury)
        stack = ExitStack()
        self.addCleanup(stack.close)
        party = Party(keys={HOME: 'k1', SECOND: 'k2'}, change=HOME)
        for name, replacement in {
            'perform': self.perform,
            'publish_metadata': self.publish,
            'normalize_coin': lambda coin: coin.strip().upper(),
            'user_party': lambda user: party,
            'require_issuer': lambda: self.issuer,
            'treasury_party': lambda issuer: Party(keys={'nTreasury': 'k3'}, change='nTreasury'),
            'new_name': lambda issuer, pattern: f'ROOT{pattern.format(f"{PriceSource.objects.count():08d}")}',
            'call': lambda method, *args: {'name': args[0]},
            'spendable_outputs': lambda addresses, coin: [SimpleNamespace(address=SECOND)],
        }.items():
            stack.enter_context(patch.object(prices, name, replacement))

    def perform(self, user, kind, summary, build, *, details=None, record=None):
        action = ChainAction.objects.create(
            user=user, kind=kind, summary=summary, txid=f'{ChainAction.objects.count():064d}', status='sent',
        )
        record(action)
        self.sent.append(build)
        return action

    def publish(self, asset, **details):
        self.files.append((asset, details))
        return CID

    def source(self, user, name=None):
        prices.register_source(user, name or user.username)
        return PriceSource.objects.latest('id')

    def report(self, user, price, coin='GOLD'):
        prices.report_price(user, coin, price, accept_unusual=True)
        return PriceReport.objects.latest('id')

    def sign_in(self, user):
        self.client.force_login(user)
        confirm_password_recently(self.client)

    def messages(self, response):
        return ' '.join(str(message) for message in response.context['messages'])


class SourceTests(PriceTestCase):
    def test_channel_goes_to_the_reporter_and_fits_evrmore(self):
        source = self.source(self.anna, 'Anna')
        issue = self.sent[0].issue
        self.assertEqual((issue['kind'], issue['name'], issue['to'], issue['cid']), ('channel', source.channel_asset, HOME, CID))
        self.assertLessEqual(len(source.channel_asset.partition('~')[2]), 12)
        self.assertEqual(self.files[0][1]['terms']['issued_to'], HOME)
        self.assertEqual([(to, coin, sats) for _, to, coin, sats, *_ in self.sent[0].moves], [('nTreasury', 'ROOT', 100_000_000), ('nTreasury', 'ROOT!', 100_000_000)])

    def test_one_active_source_for_each_person(self):
        source = self.source(self.anna)
        with self.assertRaisesMessage(ChainError, 'only have one'):
            self.source(self.anna, 'Another')
        prices.set_source_active(source, False)
        self.source(self.anna, 'Another')
        with self.assertRaisesMessage(ChainError, 'only have one'):
            prices.set_source_active(source, True)

    def test_names_are_not_reused(self):
        self.source(self.anna, 'Coin desk')
        for name in ('coin DESK', '', 'x' * 61):
            with self.assertRaises(ChainError):
                prices.register_source(self.ben, name)

    def test_undo_deletes_the_source(self):
        source = self.source(self.anna)
        fail_action(source.open_action, 'refused')
        self.assertFalse(PriceSource.objects.exists())


class ReportTests(PriceTestCase):
    def test_message_returns_to_the_address_that_holds_the_channel(self):
        source = self.source(self.anna)
        report = self.report(self.anna, '2.50')
        [(_sender, address, coin, sats, message, expires)] = self.sent[-1].moves
        self.assertEqual((address, coin, sats, message), (SECOND, source.channel_asset, 100_000_000, CID))
        self.assertEqual(expires, int(report.expires_at.timestamp()))
        self.assertEqual(report.expires_at.microsecond, 0)
        asset, details = self.files[-1]
        self.assertEqual(asset, source.channel_asset)
        self.assertEqual(
            {key: details['terms'][key] for key in ('coin', 'price_evr', 'source', 'expires_at')},
            {'coin': 'GOLD', 'price_evr': '2.5', 'source': 'anna', 'expires_at': report.expires_at.isoformat()},
        )

    def test_refusals(self):
        with self.assertRaisesMessage(ChainError, 'Register a price source'):
            self.report(self.anna, '1')
        self.source(self.anna)
        for price in ('0', '-1', 'abc', 'NaN', '0.000000001'):
            with self.assertRaises(ChainError):
                self.report(self.anna, price)
        with self.assertRaisesMessage(ChainError, 'always costs 1'):
            self.report(self.anna, '2', coin='EVR')
        with patch.object(prices, 'spendable_outputs', return_value=[]):
            with self.assertRaisesMessage(ChainError, 'no longer holds'):
                self.report(self.anna, '2')
        with patch.object(prices, 'call', return_value=None):
            with self.assertRaisesMessage(ChainError, 'not in a block yet'):
                self.report(self.anna, '2')
        self.assertFalse(PriceReport.objects.exists())

    def test_far_from_the_current_price_needs_a_yes(self):
        self.source(self.anna)
        self.report(self.anna, '10')
        for price in ('15.00000001', '4.99999999'):
            with self.assertRaises(prices.UnusualPrice):
                prices.report_price(self.anna, 'GOLD', price)
        prices.report_price(self.anna, 'GOLD', '15')

    def test_far_from_the_pool_price_needs_a_yes(self):
        self.source(self.anna)
        with (
            patch.object(prices, '_pool_coins', return_value={'GOLD'}),
            patch.object(prices, 'live_pool_price', return_value=Decimal('10')),
            self.assertRaisesMessage(prices.UnusualPrice, 'swap pool, 10 EVR'),
        ):
            prices.report_price(self.anna, 'GOLD', '20')

    def test_undo_deletes_the_report(self):
        self.source(self.anna)
        report = self.report(self.anna, '2')
        fail_action(report.action, 'refused')
        self.assertFalse(PriceReport.objects.exists())


class TrustedPriceTests(PriceTestCase):
    def setUp(self):
        super().setUp()
        self.sources = [self.source(user) for user in (self.anna, self.ben, self.carl)]

    def test_median_of_the_newest_report_of_each_source(self):
        self.report(self.anna, '100')
        self.report(self.anna, '2')
        self.assertEqual(prices.trusted_price('GOLD'), Decimal('2'))
        self.report(self.ben, '3.00000001')
        self.assertEqual(prices.trusted_price('GOLD'), Decimal('2.500000005'))
        self.report(self.carl, '900')
        self.assertEqual(prices.trusted_price('GOLD'), Decimal('3.00000001'))

    def test_evr_is_one_and_an_unknown_coin_has_no_price(self):
        self.assertEqual(prices.trusted_price('EVR'), 1)
        with self.assertRaisesMessage(ChainError, 'Nobody has reported'):
            prices.trusted_price('GOLD')

    def test_expired_failed_and_inactive_reports_do_not_count(self):
        old, failed, off = (self.report(user, '2') for user in (self.anna, self.ben, self.carl))
        PriceReport.objects.filter(pk=old.pk).update(expires_at=timezone.now())
        ChainAction.objects.filter(pk=failed.action_id).update(status='failed')
        prices.set_source_active(off.source, False)
        with self.assertRaises(ChainError):
            prices.trusted_price('GOLD')

    def test_confidence_in_words(self):
        self.report(self.anna, '100')
        [summary] = prices.list_prices()
        self.assertIn('Only one source', summary.confidence)
        self.report(self.ben, '102')
        [summary] = prices.list_prices()
        self.assertEqual((summary.lowest, summary.highest), (100, 102))
        self.assertEqual(summary.confidence, '2 sources agree closely. They are 2.0% apart.')
        self.report(self.ben, '200')
        self.assertIn('2 sources differ. They are 66.7% apart', prices.list_prices()[0].confidence)

    def test_new_loans_count_with_the_extremes_of_the_last_day(self):
        def report(price, hours_ago):
            made = self.report(self.anna, price)
            at = timezone.now() - timedelta(hours=hours_ago)
            PriceReport.objects.filter(pk=made.pk).update(created_at=at, expires_at=at + timedelta(hours=24))
        report('9', 30)
        report('2', 20)
        report('3', 10)
        report('2.5', 1)
        self.assertEqual(prices.trusted_price('GOLD'), Decimal('2.5'))
        self.assertEqual(prices.price_range('GOLD'), (Decimal(2), Decimal(3)))
        self.assertEqual(prices.price_range('EVR'), (1, 1))
        with self.assertRaises(ChainError):
            prices.price_range('SILVER')
        with using_network_mode('mainnet'), self.assertRaises(ChainError):
            prices.price_range('GOLD')

    def test_paying_off_counts_every_price_since_the_start_of_the_wait(self):
        def report(user, price, minutes_ago):
            made = self.report(user, price)
            at = timezone.now() - timedelta(minutes=minutes_ago)
            PriceReport.objects.filter(pk=made.pk).update(created_at=at, expires_at=at + timedelta(hours=24))
        report(self.anna, '9', 300)
        report(self.anna, '4', 90)
        report(self.anna, '2', 30)
        report(self.anna, '2.5', 5)
        since = timezone.now() - timedelta(minutes=60)
        # 4 still counted an hour ago, 9 no longer did.
        self.assertEqual(prices.price_range('GOLD', since=since), (Decimal(2), Decimal(4)))
        self.assertEqual(prices.price_range('GOLD', since=timezone.now() - timedelta(minutes=10)), (Decimal(2), Decimal('2.5')))
        # A second source changes the combined price, not the newest report alone.
        report(self.ben, '3', 20)
        self.assertEqual(prices.price_range('GOLD', since=since), (Decimal(2), Decimal(4)))
        self.assertEqual(prices.trusted_price('GOLD'), Decimal('2.75'))

    def test_a_report_that_ran_out_during_the_wait_still_counted(self):
        made = self.report(self.anna, '7')
        at = timezone.now() - timedelta(hours=24, minutes=30)
        PriceReport.objects.filter(pk=made.pk).update(created_at=at, expires_at=at + timedelta(hours=24))
        self.report(self.ben, '2')
        self.assertEqual(prices.price_range('GOLD', since=timezone.now() - timedelta(hours=1)), (Decimal(2), Decimal(7)))
        self.assertEqual(prices.price_range('GOLD', since=timezone.now() - timedelta(minutes=10)), (Decimal(2), Decimal(2)))

    def test_lending_can_need_several_sources(self):
        self.report(self.anna, '2')
        with self.settings(COUNTING_HOUSE_MIN_PRICE_SOURCES=2):
            with self.assertRaisesMessage(ChainError, 'Only 1 of the 2 price sources'):
                prices.trusted_price('GOLD')
            with self.assertRaisesMessage(ChainError, 'Only 1 of the 2'):
                prices.price_range('GOLD')
            self.assertEqual(prices.trusted_price('EVR'), 1)
            self.report(self.ben, '4')
            self.assertEqual(prices.trusted_price('GOLD'), Decimal(3))
            # Two reports of one source count once.
            prices.set_source_active(self.sources[1], False)
            self.report(self.anna, '3')
            with self.assertRaisesMessage(ChainError, 'Only 1 of the 2'):
                prices.trusted_price('GOLD')
        self.assertEqual(prices.trusted_price('GOLD'), Decimal(3))

    def test_history_follows_reports_and_their_end(self):
        start = timezone.now() - timedelta(hours=60)
        for user, price, hours in ((self.anna, '2', 0), (self.ben, '4', 10), (self.anna, '6', 50)):
            report = self.report(user, price)
            created = start + timedelta(hours=hours)
            PriceReport.objects.filter(pk=report.pk).update(created_at=created, expires_at=created + prices.VALID_FOR)
        reports, changes = prices.coin_history('GOLD')
        self.assertEqual(len(reports), 3)
        self.assertEqual([change.price for change in changes], [2, 3, 4, None, 6])
        chart = price_chart(changes, timezone.now())
        self.assertEqual(chart['path'].count('M'), 2)
        self.assertEqual((chart['low'], chart['high'], len(chart['points'])), (2, 6, 3))
        # A later page starts with what was still valid before it.
        _reports, changes = prices.coin_history('GOLD', limit=2)
        self.assertEqual([change.price for change in changes], [3, 4, None, 6])


class VerifyTests(PriceTestCase):
    def setUp(self):
        super().setUp()
        self.source(self.anna)
        self.saved = self.report(self.anna, '2.5')
        self.valid_until = self.saved.expires_at
        self.origin = SECOND
        self.message = CID
        self.terms = self.files[-1][1]['terms']
        self.found = 'found'
        for target, replacement in (
            ('call', self.node), ('lookup_transaction', lambda txid: self.found),
            ('fetch_metadata_json', lambda cid: {'practice': self.terms}),
        ):
            patcher = patch.object(prices, target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)

    def node(self, _method, txid, _verbose):
        def output(address, **more):
            return {'scriptPubKey': {'addresses': [address], 'asset': {'name': self.saved.source.channel_asset, **more}}}
        if txid == 'before':
            return {'vin': [], 'vout': [{'scriptPubKey': {'addresses': [HOME]}}, output(self.origin)]}
        return {
            'vin': [{'txid': 'before', 'vout': 0}, {'txid': 'before', 'vout': 1}],
            'vout': [{'scriptPubKey': {'addresses': [HOME]}}, output(
                SECOND, message=self.message, expire_time=int(self.valid_until.timestamp()),
            )],
        }

    def wrong(self):
        self.saved.refresh_from_db()
        return [finding.label for finding in prices.verify_report(self.saved) if not finding.matches]

    def test_matching_report(self):
        self.assertEqual(self.wrong(), [])

    def test_differences_are_named(self):
        PriceReport.objects.update(price_evr=Decimal('99'))
        self.assertEqual(self.wrong(), ['Price in EVR'])
        PriceReport.objects.update(price_evr=Decimal('2.5'), expires_at=timezone.now() + timedelta(days=9))
        self.assertEqual(self.wrong(), ['Valid until'])
        PriceReport.objects.update(expires_at=self.valid_until)
        self.origin = 'nStranger'
        self.assertEqual(self.wrong(), ['Sent by the holder of the channel'])
        self.origin, self.message = SECOND, 'QmOther'
        self.assertEqual(self.wrong(), ['Message'])

    def test_missing_transaction_and_missing_file(self):
        self.found = prices.TRANSACTION_ABSENT
        self.assertEqual(self.wrong(), ['Transaction'])
        self.found = 'found'
        with patch.object(prices, 'fetch_metadata_json', side_effect=ValueError('gone')):
            with self.assertRaisesMessage(ChainError, 'could not be loaded'):
                prices.verify_report(self.saved)

    def test_page_shows_the_result_to_anyone(self):
        url = reverse('price_history', args=['GOLD'])
        self.assertContains(self.client.get(url, {'check': self.saved.pk}), 'This report matches the network')
        PriceReport.objects.update(price_evr=Decimal('99'))
        self.assertContains(self.client.get(url, {'check': self.saved.pk}), 'does not match the network')
        with patch.object(prices, 'call', side_effect=NodeUnavailable('The node is off')):
            self.assertContains(self.client.get(url, {'check': self.saved.pk}), 'The node is off')
        self.assertEqual(self.client.get(url, {'check': 9999}).status_code, 404)
        self.assertNotContains(self.client.get(url, {'check': 'x'}), 'id="check"')


class PageTests(PriceTestCase):
    def test_everyone_can_read_prices(self):
        self.source(self.anna, 'Anna desk')
        self.report(self.anna, '2.5', coin='FRUIT/APPLE')
        page = self.client.get(reverse('price_feeds'))
        self.assertContains(page, '2.5 EVR')
        self.assertContains(page, 'Anna desk')
        self.assertNotContains(page, 'Report a price')
        self.assertContains(self.client.get(reverse('price_history', args=['FRUIT/APPLE'])), 'Anna desk')
        self.assertContains(self.client.get(reverse('price_history', args=['NOTHING'])), 'Nobody has reported')

    def test_only_reporters_can_change_prices(self):
        for name, data in (
            ('submit_price', {'coin': 'GOLD', 'price': '1'}),
            ('manage_oracle', {'action': 'register', 'name': 'Carl'}),
        ):
            self.assertEqual(self.client.post(reverse(name), data).status_code, 302)
        self.sign_in(self.carl)
        for name in ('submit_price', 'manage_oracle'):
            for method in (self.client.get, self.client.post):
                response = method(reverse(name), {'action': 'register', 'name': 'Carl'}, follow=True)
                self.assertIn('Only site staff', self.messages(response))
        self.assertFalse(PriceSource.objects.exists())

    def test_sending_asks_for_the_password(self):
        self.client.force_login(self.anna)
        for name, data in (
            ('submit_price', {'coin': 'GOLD', 'price': '1'}),
            ('manage_oracle', {'action': 'register', 'name': 'Anna'}),
        ):
            self.assertContains(self.client.post(reverse(name), data), 'Confirm it')
        self.assertFalse(self.sent)

    def test_register_report_and_turn_off(self):
        self.sign_in(self.anna)
        self.assertContains(self.client.get(reverse('submit_price')), 'You need a price source first')
        self.client.post(reverse('manage_oracle'), {'action': 'register', 'name': 'Anna', 'root_service_fee': service_fees.quote().token})
        self.client.post(reverse('submit_price'), {'coin': 'gold', 'price': '10'})
        self.assertEqual(prices.trusted_price('GOLD'), 10)

        unusual = self.client.post(reverse('submit_price'), {'coin': 'gold', 'price': '100'})
        self.assertContains(unusual, 'Is this price right?')
        self.assertContains(unusual, 'value="gold 100"')
        # A yes to one price is not a yes to another.
        self.client.post(reverse('submit_price'), {'coin': 'gold', 'price': '1000', 'accept_unusual': 'gold 100'})
        self.assertEqual(prices.trusted_price('GOLD'), 10)
        self.client.post(reverse('submit_price'), {'coin': 'gold', 'price': '100', 'accept_unusual': 'gold 100'})
        self.assertEqual(prices.trusted_price('GOLD'), 100)

        source = PriceSource.objects.get()
        self.sign_in(self.ben)
        self.client.post(reverse('manage_oracle'), {'action': 'turn_off', 'source': source.pk})
        source.refresh_from_db()
        self.assertFalse(source.is_active)
        self.assertEqual(self.client.post(reverse('manage_oracle'), {'action': 'turn_on', 'source': 'x'}).status_code, 404)

    def test_pool_price_is_shown_apart_and_node_off(self):
        source = self.source(self.anna)
        from Listings.dec_service import _ensure_system_user, _ensure_wallet
        from Wallet.models import WalletAddress
        vault = WalletAddress.objects.create(
            wallet=_ensure_wallet(_ensure_system_user()), network_mode='testnet', address='nVault', wif='k',
            account=0, index=7,
        )
        TokenPool.objects.create(
            coin_a='EVR', coin_b='PEAR', share_asset='ROOT/POOL_1', vault=vault,
            opened_by=self.anna, open_action=source.open_action,
        )
        with patch.object(prices, 'live_pool_price', return_value=Decimal('7.25')):
            page = self.client.get(reverse('price_feeds'))
        self.assertContains(page, 'In the swap pool: 7.25 EVR')
        self.assertContains(page, 'No price right now')
        with patch.object(prices, 'live_pool_price', side_effect=NodeUnavailable('The node is off')):
            page = self.client.get(reverse('price_feeds'))
        self.assertContains(page, 'The node is off')
