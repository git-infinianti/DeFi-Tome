import json
import uuid
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from Companion.models import DiscordLink
from User.testing import confirm_password_recently
from Wallet.asset_tracking import classify_asset_type
from Wallet.models import TrackedAsset, TrackedAssetHolding, UserWallet, WalletAddress
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from . import reader, services
from .models import Announcement, AnnouncementFollow, ReadPosition

CID = 'QmYwAPJzv5CZsnA625s3Xf2nemtYgPpHdWEz79ojWnPbdG'
TXID = 'ab' * 32
KEY = 'companion-test-key'


class AnnouncementTestCase(TestCase):
    def setUp(self):
        cache.clear()
        self.creator = User.objects.create_user('creator', password='safe-password-123')
        self.holder = User.objects.create_user('holder', password='safe-password-123')
        wallet = UserWallet.objects.create(user=self.creator, name='w', entropy='e', passphrase='')
        for index in (0, 1):
            WalletAddress.objects.create(
                wallet=wallet, network_mode='testnet', account=0, index=index,
                address=f'address-{index}', wif=f'wif-{index}',
            )
        self.hold(self.creator, 'GOLD!')
        self.hold(self.holder, 'GOLD#1')

        self.rpc = patch.object(services, 'RPC').start()
        self.rpc.listassetbalancesbyaddress.side_effect = (
            lambda address: {'GOLD!': 1} if address == 'address-1' else {}
        )
        self.rpc.getrawtransaction.side_effect = Exception('offline')
        self.upload = patch.object(
            services.KuboAPIUploader, 'upload_bytes', return_value=SimpleNamespace(cid=CID),
        ).start()
        self.transfer = patch.object(
            services, 'create_raw_asset_transfer_transaction', return_value={'raw_tx': 'raw'},
        ).start()
        self.sign = patch.object(services, 'sign_raw_transaction', return_value='signed').start()
        patch.object(services, 'signed_transaction_id', return_value=TXID).start()
        self.submit = patch.object(services, 'submit_signed_transaction', return_value=TXID).start()
        self.asset_data = patch(
            'Explorer.chain.rpc_call', return_value={'amount': 1, 'units': 0, 'reissuable': 0},
        ).start()
        patch('Tome.rpc_client.get_current_network_mode', return_value='testnet').start()
        self.addCleanup(patch.stopall)

    def hold(self, user, symbol):
        asset, _created = TrackedAsset.objects.get_or_create(
            symbol=symbol, network_mode='testnet', defaults={'asset_type': classify_asset_type(symbol)},
        )
        TrackedAssetHolding.objects.create(asset=asset, user=user, quantity=Decimal('1'))

    def announce(self, asset='GOLD', title='News', **values):
        values.setdefault('status', Announcement.STATUS_SENT)
        return Announcement.objects.create(
            author=self.creator, network_mode='testnet', asset_name=asset,
            title=title, body='Hello', txid=TXID, **values,
        )

    def form(self, **values):
        return {
            'post_id': str(uuid.uuid4()), 'asset': 'GOLD', 'title': 'New release',
            'message': 'Out on Friday.', 'link': '', 'understood': 'on', **values,
        }

    def post(self, user=None, confirmed=True, **values):
        self.client.force_login(user or self.creator)
        if confirmed:
            confirm_password_recently(self.client)
        return self.client.post(reverse('announcement_create'), self.form(**values), follow=True)


class NameTests(TestCase):
    def test_every_asset_kind_maps_to_its_owner(self):
        for name, expected in {
            'GOLD': 'GOLD', 'GOLD!': 'GOLD', 'GOLD#a': 'GOLD', 'GOLD~News': 'GOLD', '$GOLD': 'GOLD',
            'GOLD/COIN': 'GOLD/COIN', 'GOLD/COIN#1': 'GOLD/COIN', '#KYC': '', '#KYC/#US': '', 'EVR': '', '': '',
        }.items():
            with self.subTest(name=name):
                self.assertEqual(services.announcing_asset(name), expected)


class PublishTests(AnnouncementTestCase):
    def test_owner_token_goes_back_to_the_address_that_holds_it(self):
        response = self.post(link='https://example.com/more')
        self.assertContains(response, 'Your announcement is published.')
        self.assertContains(response, 'Out on Friday.')
        self.assertEqual(self.transfer.call_args.kwargs, {
            'from_address': 'address-1', 'to_address': 'address-1', 'asset_name': 'GOLD!',
            'asset_quantity': 1, 'message': CID, 'chain_unconfirmed': True,
        })
        self.sign.assert_called_once_with('raw', wif_keys=['wif-1'])
        saved = Announcement.objects.get()
        self.assertEqual((saved.status, saved.txid, saved.payload_cid), ('sent', TXID, CID))

    def test_public_file_does_not_name_the_account(self):
        self.post(link='https://example.com/more')
        payload = json.loads(self.upload.call_args.args[0])
        self.assertEqual(
            {key: payload[key] for key in ('schema', 'version', 'network', 'asset', 'title', 'message', 'link')},
            {
                'schema': 'defitome.announcement', 'version': 1, 'network': 'testnet', 'asset': 'GOLD',
                'title': 'New release', 'message': 'Out on Friday.', 'link': 'https://example.com/more',
            },
        )
        self.assertNotIn('creator', json.dumps(payload))
        self.assertEqual(self.upload.call_args.kwargs['cid_version'], 0)

    def test_same_form_twice_publishes_once(self):
        post_id = str(uuid.uuid4())
        self.post(post_id=post_id)
        self.assertContains(self.post(post_id=post_id), 'not sent twice')
        self.assertEqual(self.submit.call_count, 1)

    def test_password_is_needed(self):
        response = self.post(confirmed=False)
        self.assertTemplateUsed(response, 'site/confirm_password.html')
        self.assertContains(response, 'New release')
        self.submit.assert_not_called()

    def test_someone_without_the_owner_token_cannot_post(self):
        self.assertContains(self.post(self.holder), 'You do not control any coin or item yet')
        # Stored balances can be out of date, so the chain has the last word.
        self.hold(self.creator, 'SILVER!')
        self.assertContains(self.post(asset='SILVER'), 'does not hold SILVER!')
        self.submit.assert_not_called()

    def test_form_needs_consent_and_a_safe_link(self):
        self.assertContains(self.post(understood=''), 'This field is required')
        for link in ('http://example.com', 'javascript:alert(1)'):
            self.post(link=link)
        self.assertFalse(Announcement.objects.exists())

    def test_failures_keep_the_text_and_allow_another_try(self):
        post_id = str(uuid.uuid4())
        for target, error, expected in (
            (self.upload, OSError('refused'), 'file storage (IPFS)'),
            (self.transfer, Exception('Insufficient EVR for fees. Needed: 1'), 'not enough EVR'),
            (self.submit, TransactionRejected('no'), 'did not accept'),
        ):
            with self.subTest(expected=expected):
                target.side_effect = error
                response = self.post(post_id=post_id)
                target.side_effect = None
                self.assertContains(response, expected)
                self.assertContains(response, 'Out on Friday.')
                self.assertNotContains(response, post_id)
                post_id = str(uuid.uuid4())
        self.assertEqual(set(Announcement.objects.values_list('status', flat=True)), {'failed'})
        self.client.logout()
        self.assertContains(self.client.get('/explorer/asset/GOLD/'), 'No updates yet')

    @override_settings(CHAIN_BROADCAST_PAUSED=True)
    def test_paused_broadcasts_are_explained(self):
        self.assertContains(self.post(), 'paused by the operator')
        self.upload.assert_not_called()

    def test_unknown_outcome_is_settled_by_a_later_check(self):
        self.submit.side_effect = BroadcastUncertain('timeout', TXID)
        response = self.post()
        self.assertContains(response, 'has not said yet')
        self.assertNotContains(response, 'Out on Friday.')
        cache.clear()
        self.rpc.getrawtransaction.side_effect = None
        self.rpc.getrawtransaction.return_value = {'txid': TXID, 'confirmations': 2}
        page = self.client.get('/explorer/asset/GOLD/')
        self.assertContains(page, 'Out on Friday.')
        self.assertContains(page, 'On the blockchain')


class ChannelTests(AnnouncementTestCase):
    def test_someone_with_a_channel_posts_for_the_creator(self):
        wallet = UserWallet.objects.create(user=self.holder, name='w', entropy='e', passphrase='')
        WalletAddress.objects.create(wallet=wallet, network_mode='testnet', account=0, index=0, address='helper', wif='helper-key')
        self.hold(self.holder, 'GOLD~NEWS')
        self.rpc.listassetbalancesbyaddress.side_effect = lambda address: {'GOLD~NEWS': 1} if address == 'helper' else {}
        self.assertContains(self.post(self.holder, asset='GOLD~NEWS'), 'is published')
        self.assertEqual(self.transfer.call_args.kwargs['asset_name'], 'GOLD~NEWS')
        self.assertEqual(json.loads(self.upload.call_args.args[0])['channel'], 'GOLD~NEWS')
        made = Announcement.objects.get()
        self.assertEqual((made.asset_name, made.channel), ('GOLD', 'GOLD~NEWS'))
        # The channel doesn't let them speak as the owner.
        self.assertNotContains(self.post(self.holder, asset='GOLD'), 'is published')


class ReaderTests(AnnouncementTestCase):
    """What other copies published, read from the network."""

    def setUp(self):
        super().setUp()
        self.file = {'schema': services.PAYLOAD_SCHEMA, 'version': 1, 'network': 'testnet', 'asset': 'GOLD', 'title': 'From afar', 'message': 'Hi'}
        self.message = CID
        self.moves = [(50, TXID, -1), (50, TXID, 1)]
        self.node = patch.object(reader, 'RPC').start()
        self.node.getblockcount.return_value = 100
        self.node.listassets.return_value = ['GOLD~NEWS']
        self.node.listaddressesbyasset.side_effect = lambda token: {'far': 1} if token == 'GOLD~NEWS' else {}
        self.node.getaddressdeltas.side_effect = lambda asked: [
            {'height': height, 'txid': txid, 'satoshis': sats} for height, txid, sats in self.moves if asked['start'] <= height <= asked['end']
        ]
        self.node.getrawtransaction.side_effect = lambda txid, _verbose: {'blocktime': self.at, 'vout': [
            {'scriptPubKey': {'type': 'pubkeyhash', 'addresses': ['far']}},
            {'scriptPubKey': {'addresses': ['far'], 'asset': {'name': 'GOLD~NEWS', 'amount': 1, 'message': self.message}}},
        ]}
        self.at = int(timezone.now().timestamp()) - 3600
        self.fetch = patch.object(reader, 'fetch_metadata_json', side_effect=lambda _cid: self.file).start()

    def read(self):
        cache.clear()
        reader.read_all()
        return list(Announcement.objects.values_list('title', flat=True))

    def test_news_from_elsewhere_shows_here_once(self):
        self.assertEqual(self.read(), ['From afar'])
        self.assertEqual(self.read(), ['From afar'])
        made = Announcement.objects.get()
        self.assertEqual((made.channel, made.is_from_elsewhere, made.author), ('GOLD~NEWS', True, None))
        self.assertEqual(int(made.created_at.timestamp()), self.at)
        self.client.force_login(self.holder)
        self.assertContains(self.client.get(reverse('announcements')), 'From afar')
        self.assertEqual(ReadPosition.objects.get(token='GOLD~NEWS').height, 100)

    def test_own_news_is_not_read_again(self):
        self.announce(title='Ours')
        self.assertEqual(self.read(), ['Ours'])

    def test_only_assets_of_people_here_are_read(self):
        TrackedAssetHolding.objects.all().delete()
        self.assertEqual(self.read(), [])
        self.node.getblockcount.assert_not_called()

    def test_a_channel_that_was_given_away_is_not_a_message(self):
        self.moves = [(50, TXID, 1)]
        self.assertEqual(self.read(), [])

    def test_other_files_are_left_alone(self):
        good = self.file
        for wrong in (
            {'asset': 'SILVER'}, {'network': 'mainnet'}, {'schema': 'x'}, {'title': ''}, {'title': 7}, {'message': 'x' * 2001}, {'message': None},
        ):
            ReadPosition.objects.all().delete()
            self.file = {**good, **wrong}
            self.assertEqual(self.read(), [], wrong)

    def test_unsafe_links_are_dropped(self):
        self.file['link'] = 'javascript:alert(1)'
        self.read()
        self.assertEqual(Announcement.objects.get().link, '')

    def test_a_file_that_is_missing_is_tried_again_for_a_day(self):
        self.fetch.side_effect = ValueError
        self.assertEqual(self.read(), [])
        self.assertEqual(ReadPosition.objects.get(token='GOLD~NEWS').height, 49)
        self.at -= 2 * 24 * 3600
        self.assertEqual(self.read(), [])
        self.assertEqual(ReadPosition.objects.get(token='GOLD~NEWS').height, 100)


class ReadingTests(AnnouncementTestCase):
    def test_asset_pages_show_only_their_own_news(self):
        self.announce(title='Gold news')
        self.announce(asset='SILVER', title='Silver news')
        self.announce(title='Hidden news', is_hidden=True)
        self.announce(title='Failed news', status='failed')
        page = self.client.get(reverse('explorer_asset_detail', args=['GOLD#1']))
        self.assertContains(page, 'Gold news')
        self.assertContains(page, 'Sign in to follow')
        for title in ('Silver news', 'Hidden news', 'Failed news'):
            self.assertNotContains(page, title)

    def test_news_survives_an_unreachable_node(self):
        self.announce(title='Gold news')
        self.asset_data.side_effect = Exception('offline')
        self.assertContains(self.client.get('/explorer/asset/GOLD/'), 'Gold news', status_code=503)

    def test_text_is_escaped(self):
        self.announce(title='<script>x</script>')
        self.assertNotContains(self.client.get('/explorer/asset/GOLD/'), '<script>x')

    def test_feed_shows_what_is_owned_or_followed(self):
        for asset in ('GOLD', 'SILVER', 'IRON'):
            self.announce(asset=asset, title=f'{asset} news')
        self.client.force_login(self.holder)
        self.client.post(reverse('announcement_follow'), {'asset': 'SILVER#7', 'action': 'follow'})
        page = self.client.get(reverse('announcements'))
        self.assertContains(page, 'GOLD news')
        self.assertContains(page, 'SILVER news')
        self.assertNotContains(page, 'IRON news')

    def test_wallet_links_to_posting_and_the_asset_page(self):
        self.client.force_login(self.creator)
        page = self.client.get(reverse('portfolio'))
        self.assertContains(page, '/announcements/new/?asset=GOLD%21')
        self.assertContains(page, reverse('explorer_asset_detail', args=['GOLD!']))
        self.assertContains(
            self.client.get('/announcements/new/?asset=GOLD%21'), '<option value="GOLD" selected>',
        )


@override_settings(COMPANION_BOT_KEY=KEY)
class DiscordTests(AnnouncementTestCase):
    def setUp(self):
        super().setUp()
        DiscordLink.objects.create(user=self.holder, discord_user_id='12345')
        self.headers = {'X-Companion-Key': KEY}

    def get(self, name, **params):
        return self.client.get(reverse(name), {'network': 'testnet', **params}, headers=self.headers).json()

    def waiting(self):
        return [
            (item['discord_user_id'], item['announcement']['title'])
            for item in self.get('companion_api_deliveries')['deliveries']
        ]

    def delivered(self, announcement_id):
        return self.client.post(
            reverse('companion_api_delivered'),
            json.dumps({'discord_user_id': '12345', 'announcement_id': announcement_id}),
            content_type='application/json', headers=self.headers,
        )

    def test_only_followers_get_messages_and_each_only_once(self):
        self.announce(title='Before following')
        self.assertEqual(self.waiting(), [])
        services.follow(self.holder, 'testnet', 'GOLD')
        self.assertEqual(self.waiting(), [])
        first, _second = self.announce(title='First'), self.announce(title='Second')
        self.assertEqual(self.waiting(), [('12345', 'First'), ('12345', 'Second')])
        self.assertEqual(self.delivered(first.pk).status_code, 200)
        self.assertEqual(self.waiting(), [('12345', 'Second')])
        services.unfollow(self.holder, 'testnet', 'GOLD')
        self.assertEqual(self.waiting(), [])

    def test_hidden_old_and_unsent_news_is_not_delivered(self):
        services.follow(self.holder, 'testnet', 'GOLD')
        self.announce(is_hidden=True)
        self.announce(status='sending')
        old = self.announce()
        Announcement.objects.filter(pk=old.pk).update(created_at=timezone.now() - timedelta(days=8))
        self.assertEqual(self.waiting(), [])

    def test_news_lists_owned_items_with_a_link(self):
        self.announce(title='Gold news')
        answer = self.get('companion_api_announcements', discord_user_id='12345')
        self.assertEqual(answer['total'], 1)
        self.assertEqual(answer['announcements'][0]['path'], '/explorer/asset/GOLD/')
        self.assertEqual(self.get('companion_api_announcements', discord_user_id='9')['code'], 'not_linked')

    def test_bad_requests_and_missing_key(self):
        self.assertEqual(self.delivered('x').status_code, 400)
        self.headers = {}
        self.assertEqual(self.get('companion_api_deliveries')['code'], 'bad_key')
        self.assertEqual(self.delivered(1).status_code, 401)
        self.assertFalse(AnnouncementFollow.objects.exists())
