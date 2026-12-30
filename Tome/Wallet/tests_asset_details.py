import json
from unittest.mock import patch

import httpx
import requests
from django.contrib.auth.models import User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import OperationalError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from Media.asset_metadata import SPEC_FIELDS
from Media.kubo_api import KuboUploadResult
from Media.models import IPFSUpload
from Media.test_asset_metadata import SPEC_EXAMPLE
from Settings.networks import set_site_network
from User.testing import confirm_password_recently
from Wallet.asset_details import AssetDetailsForm
from Wallet.models import AssetCreationRequest, TrackedAsset, UserWallet
from Wallet.rpc import BroadcastUncertain

CID = 'QmcvyefkqQX3PpjpY5L8B2yMd47XrVwAipr6cxUt2zvYU8'
UPLOAD = 'Media.kubo_api.KuboAPIUploader.upload_fileobj'


def details(values):
    return {f'details-{key}': value for key, value in values.items()}


class AssetDetailsFormTests(SimpleTestCase):
    def test_every_field_of_the_spec_can_be_filled_in(self):
        example = {key: value for key, value in SPEC_EXAMPLE.items() if key != 'symbol'}
        typed = {**example, 'contact_address': example['contact_address'].replace('|', '\r\n')}
        form = AssetDetailsForm(details(typed))
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.metadata(), example)
        shown = [field.name for section in form.sections() for field in section['fields']]
        self.assertEqual(sorted([*shown, 'symbol']), sorted(SPEC_FIELDS))

    def test_mistakes_are_reported_on_their_field(self):
        form = AssetDetailsForm(details({'website_url': 'example', 'icon': 'x', 'contact_email': 'me'}))
        self.assertFalse(form.is_valid())
        self.assertEqual(set(form.errors), {'website_url', 'icon', 'contact_email'})
        self.assertEqual(form.errors['website_url'], ['This must be an http, https or ipfs URL.'])

    def test_text_format_alone_is_not_a_detail(self):
        form = AssetDetailsForm(details({'description_mime': 'text/plain; charset=UTF-8'}))
        self.assertTrue(form.is_valid())
        self.assertEqual(form.metadata(), {})


class AssetWizardDetailsTests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user('maker', password='testpass')
        self.client.force_login(self.user)
        confirm_password_recently(self.client)
        self.url = reverse('asset_creation_wizard')
        UserWallet.objects.create(user=self.user, name='Main', entropy='00' * 16)
        self.stored = []
        self.broadcast = self.start('Wallet.asset_creation.broadcast_signed_transaction', return_value='sent-txid')
        self.create_raw = self.start(
            'Wallet.asset_creation.create_raw_asset_operation_transaction', return_value={'raw_tx': 'raw'},
        )
        self.upload = self.start(UPLOAD, side_effect=self.store)
        for target, value in (
            ('Wallet.views._active_network_mode', 'testnet'),
            ('Wallet.views._get_user_primary_address', 'source-address'),
            ('Wallet.views._derive_user_wif_for_address', 'source-wif'),
            ('Wallet.views.storage_is_ready', True),
            ('Wallet.asset_creation.get_current_network_mode', 'testnet'),
            ('Wallet.asset_creation._resolve_burn_address', 'burn-address'),
            ('Wallet.asset_creation.sign_raw_transaction', 'signed'),
            ('Wallet.asset_creation.test_mempool_accept_signed_transaction', {'txid': 'candidate'}),
        ):
            self.start(target, return_value=value)

    def start(self, target, **options):
        patcher = patch(target, **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def store(self, file_obj, *, only_hash=False, **options):
        if not only_hash:
            self.stored.append(json.loads(file_obj.read()))
        return KuboUploadResult(name='metadata.json', cid=CID, size=1)

    def submit(self, execution_mode, **fields):
        return self.client.post(self.url, {
            'asset_kind': 'main', 'asset_name': 'LEMONADE', 'quantity': '5', 'units': '0',
            'details_mode': 'write', 'execution_mode': execution_mode, **fields,
        })

    def test_details_are_stored_and_attached_when_the_asset_is_published(self):
        response = self.submit('broadcast', **details({'name': 'Lemonade Gift', 'forsale': 'on'}))
        self.assertRedirects(response, self.url)
        self.assertEqual(self.stored, [{'symbol': 'LEMONADE', 'name': 'Lemonade Gift', 'forsale': True}])
        issue = self.create_raw.call_args.kwargs['operation_payload']['issue']
        self.assertEqual((issue['has_ipfs'], issue['ipfs_hash']), (1, CID))
        self.assertEqual(TrackedAsset.objects.get(symbol='LEMONADE').ipfs_hash, CID)
        self.assertContains(self.client.get(self.url), '<code>' + CID + '</code>')

    def test_a_check_stores_nothing_and_keeps_what_was_typed(self):
        response = self.submit('preflight', **details({'name': 'Lemonade Gift'}))
        self.assertContains(response, 'value="Lemonade Gift"')
        self.assertEqual(self.stored, [])
        self.broadcast.assert_not_called()

    def test_nothing_is_published_when_storage_is_unreachable(self):
        def fail_to_store(file_obj, *, only_hash=False, **options):
            if only_hash:
                return self.store(file_obj, only_hash=True)
            raise httpx.ConnectError('refused')

        for failure in (httpx.ConnectError('refused'), fail_to_store):
            with self.subTest(failure=failure):
                self.upload.side_effect = failure
                response = self.submit('broadcast', **details({'name': 'Lemonade Gift'}))
                self.assertContains(response, 'Nothing was published. Try again later')
                self.assertContains(response, 'value="Lemonade Gift"')
        self.broadcast.assert_not_called()
        self.assertFalse(TrackedAsset.objects.exists())

    def test_an_asset_without_details_has_to_be_chosen(self):
        self.assertContains(self.submit('broadcast'), 'Fill in at least one detail')
        self.assertContains(self.submit('broadcast', details_mode='file'), 'Enter the address (CID)')
        self.assertFalse(AssetCreationRequest.objects.exists())
        self.assertRedirects(self.submit('broadcast', details_mode='none'), self.url)
        self.assertEqual(self.create_raw.call_args.kwargs['operation_payload']['issue']['has_ipfs'], 0)
        self.upload.assert_not_called()

    def test_a_file_address_that_evrmore_would_not_accept_is_refused(self):
        for bad in (f'R{CID[1:]}', CID[:-1], 'bafybeigdyrzt5sfp7udm7hu76uh7y26nf3efuylqabf3oclgtqy55fbzdi', '<b>'):
            for kind, name in (('main', 'LEMONADE'), ('unique', 'LEMONADE#one')):
                with self.subTest(bad=bad, kind=kind):
                    response = self.submit(
                        'broadcast', details_mode='file', ipfs_hash=bad, asset_kind=kind, asset_name=name,
                    )
                    self.assertContains(response, 'The file address (CID) is not valid')
        self.create_raw.assert_not_called()

    def test_page_says_when_storage_is_not_running(self):
        self.assertNotContains(self.client.get(self.url), 'IPFS Desktop')
        with patch('Wallet.views.storage_is_ready', return_value=False):
            self.assertContains(self.client.get(self.url), 'You can go on without them')
            self.user.is_staff = True
            self.user.save()
            self.assertContains(self.client.get(self.url), 'IPFS Desktop')

    def test_page_says_what_is_missing_before_anything_is_filled_in(self):
        visitor = User.objects.create_user('visitor', password='testpass')
        self.client.force_login(visitor)
        self.assertContains(self.client.get(self.url), 'You need a wallet first')
        self.client.force_login(self.user)
        with patch('Wallet.views.RPC.getaddressbalance', return_value={'balance': 1250000000}):
            page = self.client.get(self.url)
        self.assertContains(page, 'your wallet has 12.5')
        self.assertNotContains(page, 'You need a wallet first')
        with patch('Wallet.views.RPC.getaddressbalance', side_effect=requests.ConnectionError('http://node')):
            self.assertContains(self.client.get(self.url), 'node is not answering')
        set_site_network('mainnet')
        page = self.client.get(self.url)
        self.assertContains(page, 'id="asset-form"')
        self.assertNotContains(page, 'test EVR')

    def test_failures_are_explained_without_server_details(self):
        node_error = "Failed to create raw transaction: {'code': -8, 'message': %r}"
        for failure, explanation in (
            (requests.ConnectionError("host='192.168.0.9'"), 'The Evrmore node could not be reached'),
            (Exception(node_error % "asset_name 'LEMONADE' has already been used"), 'The name LEMONADE is already taken'),
            (Exception(node_error % 'Something new'), 'The network said: Something new'),
            (Exception('Insufficient EVR balance for operation. Needed: 5'), 'You need 500 EVR plus a small network fee'),
        ):
            with self.subTest(explanation=explanation):
                self.create_raw.side_effect = failure
                response = self.submit('broadcast', details_mode='none')
                self.assertContains(response, explanation)
                self.assertNotContains(response, '192.168')
        self.create_raw.side_effect = Exception('Authorization asset input not found: LEMONADE!')
        response = self.submit('broadcast', details_mode='none', asset_kind='sub', asset_name='LEMONADE/ONE')
        self.assertContains(response, 'Your wallet does not hold LEMONADE!')
        self.broadcast.assert_not_called()

    def test_a_sent_asset_is_never_reported_as_not_created(self):
        with patch('Wallet.asset_creation.TrackedAsset.objects.update_or_create', side_effect=OperationalError('locked')):
            response = self.submit('broadcast', details_mode='none')
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        self.assertEqual(AssetCreationRequest.objects.get().broadcast_txid, 'sent-txid')

    def test_an_unconfirmed_send_says_what_to_check(self):
        self.broadcast.side_effect = BroadcastUncertain("host='192.168.0.9'", txid='maybe-sent')
        response = self.submit('broadcast', details_mode='none')
        self.assertRedirects(response, self.url, fetch_redirect_response=False)
        page = self.client.get(self.url)
        self.assertContains(page, 'Check transaction maybe-sent before trying again')
        self.assertNotContains(page, '192.168')

    def test_image_upload_returns_its_address(self):
        url = reverse('media_upload_image')
        self.upload.side_effect = None
        self.upload.return_value = KuboUploadResult(name='a.png', cid='QmImage', size=1)
        image = SimpleUploadedFile('a.png', b'\x89PNG\r\n\x1a\nrest')
        self.assertEqual(self.client.post(url, {'file': image}).json(), {'url': 'ipfs://QmImage'})
        self.assertEqual(IPFSUpload.objects.get().ipfs_hash, 'QmImage')

        page = SimpleUploadedFile('a.png', b'<svg onload=alert(1)>')
        self.assertEqual(self.client.post(url, {'file': page}).status_code, 400)
        self.upload.side_effect = httpx.ConnectError('refused')
        image.seek(0)
        self.assertEqual(self.client.post(url, {'file': image}).status_code, 503)
