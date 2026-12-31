import json
import re
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from DeFi.models import SharedSwap, SwapOffer
from Lightning.models import LightningListing, SharedOffer
from Listings.models import LimitOrder, SharedMarket, TradingPair
from Settings.networks import set_site_network
from Wallet.models import TrackedAsset, TrackedAssetHolding, UserWallet, WalletAddress

from .models import DiscordLink, DiscordLinkCode

KEY = 'companion-test-key'
DISCORD_ID = '954259451811102740'


@override_settings(COMPANION_BOT_KEY=KEY)
class CompanionTestCase(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('alice', 'alice@example.com', 'safe-password-123')
        self.other = User.objects.create_user('bob', 'bob@example.com', 'safe-password-123')

    def api_get(self, name, *args, key=KEY, **params):
        params.setdefault('network', 'testnet')
        return self.client.get(
            reverse(name, args=args), params, headers={'X-Companion-Key': key},
        )

    def api_post(self, name, body):
        return self.client.post(
            reverse(name), json.dumps(body), content_type='application/json',
            headers={'X-Companion-Key': KEY},
        )

    def redeem(self, code, discord_user_id=DISCORD_ID):
        return self.api_post('companion_api_link', {
            'code': code, 'discord_user_id': discord_user_id, 'discord_username': 'alice#1',
        })


class LinkingTests(CompanionTestCase):
    def test_code_from_the_page_links_the_account(self):
        self.client.force_login(self.user)
        page = self.client.post(reverse('companion_create_code'), follow=True)
        code = re.search(r'/link code:([A-Z2-9-]+)', page.content.decode()).group(1)

        response = self.redeem(code.lower())

        self.assertEqual(response.json(), {'success': True, 'username': 'alice'})
        self.assertEqual(DiscordLink.objects.get().user, self.user)
        self.assertContains(self.client.get(reverse('companion')), 'Connected to alice#1')

    def test_code_is_shown_once_and_stored_hashed(self):
        self.client.force_login(self.user)
        page = self.client.post(reverse('companion_create_code'), follow=True)
        self.assertContains(page, '/link code:')
        self.assertNotContains(self.client.get(reverse('companion')), '/link code:')
        self.assertEqual(len(DiscordLinkCode.objects.get().code_hash), 64)

    def test_code_works_only_once(self):
        code = DiscordLinkCode.issue(self.user)
        self.assertEqual(self.redeem(code).status_code, 200)
        response = self.redeem(code, '111111111111111111')
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json()['code'], 'invalid_code')

    def test_expired_and_replaced_codes_are_refused(self):
        old = DiscordLinkCode.issue(self.user)
        current = DiscordLinkCode.issue(self.user)
        self.assertEqual(self.redeem(old).status_code, 400)
        DiscordLinkCode.objects.update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.redeem(current).status_code, 400)
        self.assertFalse(DiscordLink.objects.exists())

    def test_discord_account_cannot_move_to_another_user(self):
        self.redeem(DiscordLinkCode.issue(self.user))
        response = self.redeem(DiscordLinkCode.issue(self.other))
        self.assertEqual(response.status_code, 409)
        self.assertEqual(DiscordLink.objects.get().user, self.user)

    def test_new_code_replaces_the_users_discord_account(self):
        self.redeem(DiscordLinkCode.issue(self.user))
        self.redeem(DiscordLinkCode.issue(self.user), '111111111111111111')
        self.assertEqual(DiscordLink.objects.get().discord_user_id, '111111111111111111')

    def test_bad_requests_are_refused(self):
        self.assertEqual(self.redeem(DiscordLinkCode.issue(self.user), 'abc').status_code, 400)
        self.assertEqual(self.redeem(None).status_code, 400)
        self.assertEqual(self.api_post('companion_api_link', ['x']).status_code, 400)

    def test_unlink_from_discord_and_from_the_site(self):
        self.redeem(DiscordLinkCode.issue(self.user))
        body = {'discord_user_id': DISCORD_ID}
        self.assertEqual(self.api_post('companion_api_unlink', body).status_code, 200)
        self.assertEqual(self.api_post('companion_api_unlink', body).status_code, 404)

        self.redeem(DiscordLinkCode.issue(self.user))
        self.client.force_login(self.user)
        self.client.post(reverse('companion_disconnect'))
        self.assertFalse(DiscordLink.objects.exists())


class AccessTests(CompanionTestCase):
    def test_wrong_or_missing_key_is_refused(self):
        self.assertEqual(self.api_get('companion_api_markets', key='nope').status_code, 401)
        self.assertEqual(
            self.client.get(reverse('companion_api_markets'), {'network': 'testnet'}).status_code, 401,
        )

    @override_settings(COMPANION_BOT_KEY='')
    def test_companion_is_off_without_a_key(self):
        self.assertEqual(self.api_get('companion_api_markets', key='').status_code, 503)
        self.client.force_login(self.user)
        self.client.post(reverse('companion_create_code'))
        self.assertFalse(DiscordLinkCode.objects.exists())
        self.assertContains(self.client.get(reverse('companion')), 'Not available yet')

    def test_page_needs_login_and_settings_links_to_it(self):
        self.assertEqual(self.client.get(reverse('companion')).status_code, 302)
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse('settings')), reverse('companion'))

    def test_network_is_required(self):
        self.assertEqual(self.api_get('companion_api_offers', network='moon').status_code, 400)


class SummaryTests(CompanionTestCase):
    def setUp(self):
        super().setUp()
        DiscordLink.objects.create(user=self.user, discord_user_id=DISCORD_ID)

    def offer(self, initiator, **extra):
        values = {
            'offer_token': 'ART#1', 'offer_amount': 1, 'request_token': 'EVR',
            'request_amount': Decimal('25.5'), 'expires_at': timezone.now() + timedelta(hours=1),
        }
        return SwapOffer.objects.create(initiator=initiator, **{**values, **extra})

    def account(self, **params):
        return self.api_get('companion_api_account', DISCORD_ID, **params)

    def test_account_reports_the_requested_network_without_secrets(self):
        wallet = UserWallet.objects.create(
            user=self.user, entropy='secret-entropy', passphrase='secret-pass',
            evr_liquidity_testnet=Decimal('12.5'), evr_liquidity_mainnet=Decimal('99'),
        )
        WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='mTestAddress', wif='secret-wif',
            account=0, index=0,
        )
        asset = TrackedAsset.objects.create(symbol='GOLD', network_mode='testnet')
        TrackedAssetHolding.objects.create(asset=asset, user=self.user, quantity=100)
        self.offer(self.user)
        pair = TradingPair.objects.create(base_token='GOLD', quote_token='EVR')
        LimitOrder.objects.create(user=self.user, trading_pair=pair, side='buy', price=1, quantity=1)

        response = self.account()
        data = response.json()
        self.assertEqual(data['wallet']['evr_balance'], '12.5')
        self.assertEqual(data['wallet']['address'], 'mTestAddress')
        self.assertEqual(data['assets'], [{'symbol': 'GOLD', 'quantity': '100'}])
        self.assertEqual((data['open_offers'], data['open_orders']), (1, 1))
        self.assertNotIn('secret', response.content.decode())

        self.assertEqual(self.account(network='mainnet').json()['code'], 'other_network')
        set_site_network('mainnet')
        self.assertEqual(self.account().status_code, 409)
        mainnet = self.account(network='mainnet').json()
        self.assertEqual(mainnet['wallet']['evr_balance'], '99')
        self.assertIsNone(mainnet['wallet']['address'])
        self.assertEqual((mainnet['assets'], mainnet['open_offers'], mainnet['open_orders']), ([], 0, 0))

    def test_the_bot_can_ask_which_network_the_site_is_on(self):
        def ask():
            data = self.api_get('companion_api_network').json()
            return data['network'], data['can_send']
        self.assertEqual(self.api_get('companion_api_network', key='wrong').status_code, 401)
        self.assertEqual(ask(), ('testnet', True))
        with override_settings(CHAIN_BROADCAST_PAUSED=True):
            self.assertEqual(ask(), ('testnet', False))
        set_site_network('mainnet')
        with override_settings(MAINNET_BROADCAST_ENABLED=True):
            self.assertEqual(ask(), ('mainnet', True))
        with override_settings(MAINNET_BROADCAST_ENABLED=False):
            self.assertEqual(ask(), ('mainnet', False))

    def test_account_without_wallet_and_unknown_or_inactive_account(self):
        self.assertIsNone(self.account().json()['wallet'])
        self.assertEqual(self.api_get('companion_api_account', '222222222222').status_code, 404)
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.assertEqual(self.account().status_code, 404)

    def test_offers_show_only_what_the_person_can_accept(self):
        public = self.offer(self.other)
        reserved = self.offer(self.other, counterparty=self.user)
        own = self.offer(self.user)
        self.offer(self.other, network_mode='mainnet')
        self.offer(self.other, status='completed')
        self.offer(self.other, expires_at=timezone.now() - timedelta(minutes=1))

        mine = self.api_get('companion_api_offers', discord_user_id=DISCORD_ID).json()
        self.assertEqual([offer['id'] for offer in mine['offers']], [reserved.id, public.id, own.id])
        self.assertEqual([offer['is_own'] for offer in mine['offers']], [False, False, True])
        self.assertEqual((mine['total'], mine['offers'][2]['path']), (3, reverse('my_swap_offers')))
        self.assertEqual(mine['offers'][0]['request_amount'], '25.5')
        self.assertEqual(mine['offers'][0]['path'], reverse('accept_swap_offer', args=[reserved.id]))

        anyone = self.api_get('companion_api_offers').json()
        self.assertNotIn(reserved.id, [offer['id'] for offer in anyone['offers']])
        self.assertEqual(anyone['total'], 2)

    @override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
    def test_offers_of_other_copies_are_listed_too(self):
        def shared(offer_id, **extra):
            return SharedSwap.objects.create(**{
                'site': 'a' * 64, 'offer_id': offer_id, 'network_mode': 'testnet', 'item': f'FAR#{offer_id}',
                'want': 'EVR', 'price': Decimal('12.5'), 'address': 'mSeller', 'seen_at': timezone.now(), **extra,
            })
        here = self.offer(self.other)
        far = shared('1')
        shared('2', is_open=False)
        shared('3', network_mode='mainnet')
        shared('4', seen_at=timezone.now() - timedelta(hours=1))
        data = self.api_get('companion_api_offers', discord_user_id=DISCORD_ID).json()
        self.assertEqual((data['total'], data['offers'][0]), (2, {
            'id': None, 'offer_token': 'FAR#1', 'offer_amount': '1', 'request_token': 'EVR', 'request_amount': '12.5',
            'expires_at': None, 'is_own': False, 'path': reverse('accept_shared_swap', args=[far.pk]),
        }))
        self.assertEqual(data['offers'][1]['id'], here.id)
        for number in range(5, 20):
            shared(str(number))
        data = self.api_get('companion_api_offers').json()
        self.assertEqual((data['total'], len(data['offers'])), (17, 10))
        with override_settings(EVRLIGHT_RELAYS=[]):
            self.assertEqual(self.api_get('companion_api_offers').json()['total'], 1)

    @override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
    def test_markets_of_other_copies_are_listed_once(self):
        TradingPair.objects.create(base_token='GOLD', quote_token='EVR')
        for site, base in (('a', 'GOLD'), ('a', 'TIN'), ('b', 'TIN')):
            SharedMarket.objects.create(
                site=site * 64, network_mode='testnet', base_token=base, quote_token='EVR', seen_at=timezone.now(),
                last_price=Decimal('3'), last_trade_at=timezone.now(),
            )
        data = self.api_get('companion_api_markets').json()
        self.assertEqual((data['total'], [market['pair'] for market in data['markets']]), (2, ['GOLD/EVR', 'TIN/EVR']))
        self.assertEqual(data['markets'][1], {
            'pair': 'TIN/EVR', 'quote_token': 'EVR', 'last_price': '3', 'path': reverse('shared_market', args=['tin-evr']),
        })

    @override_settings(EVRLIGHT_RELAYS=['wss://relay.invalid'])
    def test_bitcoin_offers_of_other_apps_are_listed_too(self):
        SharedOffer.objects.create(
            network_mode='testnet', author='a' * 64, offer_id='far', asset_name='SILVER', event_at=timezone.now(),
            content={
                # 1,000.5 sats each.
                'asset_min_amount': 2, 'asset_max_amount': 4, 'rate_asset_per_btc': 1e8 / 1000.5, 'evr_bundle_amount': 0,
                'rate_evr_per_btc': 1, 'fee': 0, 'fee_type': 'absolute',
            },
        )
        data = self.api_get('companion_api_bitcoin_offers').json()
        self.assertEqual((data['total'], data['offers']), (1, [{
            'asset': 'SILVER', 'price_sats': 1001, 'min_quantity': 2, 'max_quantity': 4,
            'seller': 'someone on another site', 'note': '', 'path': reverse('lightning_shared_offer', args=['far']),
        }]))

    def test_markets_list_only_active_pairs_on_the_network(self):
        TradingPair.objects.create(base_token='GOLD', quote_token='EVR', last_price=Decimal('0.25'))
        TradingPair.objects.create(base_token='OLD', quote_token='EVR', is_active=False)
        TradingPair.objects.create(base_token='MAIN', quote_token='EVR', network_mode='mainnet')
        data = self.api_get('companion_api_markets').json()
        self.assertEqual([market['pair'] for market in data['markets']], ['GOLD/EVR'])
        self.assertEqual(data['markets'][0]['last_price'], '0.25')

    def listing(self, asset_name, **extra):
        return LightningListing.objects.create(**{
            'seller': self.other, 'asset_name': asset_name, 'price_sats': 2500, 'max_quantity': 5,
            'offer_id': f'offer-{asset_name}', 'refund_key': 'secret-refund', 'nostr_key': 'secret-nostr', **extra,
        })

    def test_bitcoin_offers_list_active_listings_newest_first(self):
        self.listing('GOLD')
        newest = self.listing('ART#1', max_quantity=1, note='One of a kind')
        self.listing('OLD', status=LightningListing.STATUS_ENDED)

        response = self.api_get('companion_api_bitcoin_offers')
        data = response.json()
        self.assertEqual((data['total'], [offer['asset'] for offer in data['offers']]), (2, ['ART#1', 'GOLD']))
        self.assertEqual(data['offers'][0], {
            'asset': 'ART#1', 'price_sats': 2500, 'min_quantity': 1, 'max_quantity': 1, 'seller': 'bob',
            'note': 'One of a kind', 'path': reverse('lightning_offer', args=[newest.token]),
        })
        self.assertNotIn('secret', response.content.decode())

        # An offer for real bitcoin shows once the site is on the main network, without those for test bitcoin.
        self.listing('REAL', network_mode='mainnet')
        self.assertEqual(self.api_get('companion_api_bitcoin_offers').json()['total'], 2)
        set_site_network('mainnet')
        mainnet = self.api_get('companion_api_bitcoin_offers', network='mainnet').json()
        self.assertEqual([offer['asset'] for offer in mainnet['offers']], ['REAL'])
        self.assertEqual(self.api_get('companion_api_bitcoin_offers', key='nope').status_code, 401)

    def test_bitcoin_offers_are_limited(self):
        for number in range(12):
            self.listing(f'ITEM{number}')
        data = self.api_get('companion_api_bitcoin_offers').json()
        self.assertEqual((data['total'], len(data['offers'])), (12, 10))
