import base64
import json
import struct
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from API.channel_console_lib import build_console_metadata, validate_console_metadata
from Listings.dec_service import _build_reward_metadata
from Listings.models import NFT
from Listings.metadata import build_unique_metadata_payload, validate_unique_asset_metadata
from Media.asset_metadata import SPEC_FIELDS, build_asset_metadata, extract_ipfs_cid, read_asset_metadata
from User.testing import confirm_password_recently
from Wallet.asset_creation import check_attached_metadata


def png(width=32, height=32):
    header = b'\x89PNG\r\n\x1a\n' + struct.pack('>I', 13) + b'IHDR' + struct.pack('>II', width, height)
    return base64.b64encode(header + b'\x08\x06\x00\x00\x00').decode('ascii')


# The example from .github/docs/ASSET_METADATA_SPEC.md with its placeholders filled in.
SPEC_EXAMPLE = {
    'contract_url': 'https://yoursite.com/more-info-about-the-coin.pdf',
    'contract_hash': 'ab' * 32,
    'contract_signature': 'H1signature=',
    'contract_address': 'R9x4u22ru3zm5v8suWiXNji4ENWSG7eYkx',
    'symbol': 'LEMONADE',
    'name': 'Lemonade Gift',
    'issuer': 'Lemonade Stands, Inc.',
    'description': 'This coin is worth one lemonade.',
    'description_mime': 'text/x-markdown; charset=UTF-8',
    'keywords': 'Lemonade, Lemonade Stand, Gift, Cold Drink',
    'type': 'Points',
    'website_url': 'https://lemonadestands.com/redemption_instructions',
    'icon': png(),
    'image_url': 'https://yoursite.com/coin-image.jpg',
    'contact_name': 'Joe Schmoe',
    'contact_email': 'joe_schmoe@example.com',
    'contact_address': 'Lemonade HQ|1234 Nowhere Street|Billings, MT  83982',
    'contact_phone': '207-388-3838',
    'forsale': True,
    'forsale_price': '5000 EVR',
    'domain': 'bitactivate.com',
    'restricted': 'rule144',
}


class AssetMetadataSpecTests(SimpleTestCase):
    def test_every_field_of_the_spec_example_is_recognized(self):
        metadata = read_asset_metadata(SPEC_EXAMPLE, 'LEMONADE')
        self.assertEqual(set(SPEC_FIELDS), set(SPEC_EXAMPLE))
        self.assertEqual(metadata.fields, SPEC_EXAMPLE)
        self.assertEqual(metadata.problems, ())
        self.assertEqual(metadata.extra, {})

    def test_every_field_is_optional_and_additional_fields_are_kept(self):
        self.assertEqual(read_asset_metadata({}).fields, {})
        metadata = read_asset_metadata({'color': 'blue'})
        self.assertEqual((metadata.extra, metadata.problems), ({'color': 'blue'}, ()))

    def test_invalid_fields_are_skipped_without_losing_the_rest(self):
        invalid = {
            'contract_hash': 'abc',
            'contract_address': 'not an address',
            'symbol': 'OTHER',
            'description_mime': 'markdown',
            'icon': png(64, 64),
            'website_url': 'javascript:alert(1)',
            'image_url': '/coin.png',
            'contract_url': 42,
            'contact_email': 'nobody',
            'forsale': 'true',
            'forsale_price': '5000',
            'domain': 'https://bitactivate.com',
        }
        metadata = read_asset_metadata({**SPEC_EXAMPLE, **invalid}, 'LEMONADE')
        self.assertEqual(len(metadata.problems), len(invalid))
        self.assertEqual(set(metadata.fields), set(SPEC_EXAMPLE) - set(invalid))

    def test_spec_prices_are_accepted(self):
        for price in ('10000 EVR', '0.3 BTC', '50000 USD'):
            self.assertEqual(read_asset_metadata({'forsale_price': price}).problems, ())

    def test_common_nft_names_are_read_as_spec_fields(self):
        metadata = read_asset_metadata({'image': 'ipfs://QmImage/a.png', 'external_url': 'https://example.com'})
        self.assertEqual(metadata.fields, {'image_url': 'ipfs://QmImage/a.png', 'website_url': 'https://example.com'})
        self.assertEqual(metadata.image_cid, 'QmImage')

    def test_cid_extraction(self):
        self.assertEqual(extract_ipfs_cid('https://ipfs.io/ipfs/QmImage/a.png'), 'QmImage')
        self.assertEqual(extract_ipfs_cid('ipfs://ipfs/QmImage'), 'QmImage')
        self.assertEqual(extract_ipfs_cid('https://example.com/a.png'), '')
        self.assertEqual(extract_ipfs_cid('ipfs://../a.png'), '')

    def test_building_refuses_invalid_and_unknown_fields(self):
        self.assertEqual(build_asset_metadata('LEMONADE', SPEC_EXAMPLE), SPEC_EXAMPLE)
        with self.assertRaisesMessage(ValueError, 'forsale_price must be a price'):
            build_asset_metadata('LEMONADE', {'forsale_price': 'cheap'})
        with self.assertRaisesMessage(ValueError, 'Unknown asset metadata fields: colour.'):
            build_asset_metadata('LEMONADE', {'colour': 'blue'})


class CreatedMetadataTests(SimpleTestCase):
    def assert_follows_spec(self, payload, asset_name):
        metadata = read_asset_metadata(json.loads(json.dumps(payload)), asset_name)
        self.assertEqual(metadata.problems, ())
        self.assertEqual(metadata.fields['symbol'], asset_name)
        self.assertIn('name', metadata.fields)
        return metadata

    def test_minted_nft_follows_the_spec_and_can_be_listed(self):
        payload, _version = build_unique_metadata_payload(
            'ART', '001', 'Piece', 'A painting', 'ipfs://QmImage/a.png', {'issuer': 'Studio', 'forsale': False},
        )
        metadata = self.assert_follows_spec(payload, 'ART#001')
        self.assertEqual(metadata.fields['image_url'], 'ipfs://QmImage/a.png')
        self.assertEqual(metadata.fields['issuer'], 'Studio')
        self.assertIs(metadata.fields['forsale'], False)

        normalized, _version = validate_unique_asset_metadata('ART#001', payload, source_cid='QmMeta')
        self.assertEqual(normalized['image'], 'ipfs://QmImage/a.png')
        self.assertEqual(normalized['raw'], payload)

    def test_reward_token_follows_the_spec(self):
        payload = _build_reward_metadata('Friday Poker', 'FRIDAY', 'testnet')
        self.assert_follows_spec(payload, 'FRIDAY')
        self.assertEqual(payload['schema'], 'defitome.dec-reward-token')

    def test_channel_asset_follows_the_spec(self):
        payload = build_console_metadata('ROOT~OPS', 'root_ops', 'ROOT~OPS', {
            'description': 'Operations', 'website_url': 'https://example.com',
        })
        metadata = self.assert_follows_spec(payload, 'ROOT~OPS')
        self.assertEqual(metadata.fields['website_url'], 'https://example.com')
        validate_console_metadata('ROOT~OPS', payload)

    def test_metadata_from_other_apps_can_be_listed_unless_it_names_another_asset(self):
        normalized, _version = validate_unique_asset_metadata('ART#001', {'name': 'Piece', 'image_url': 'ipfs://QmImage'})
        self.assertEqual((normalized['name'], normalized['image']), ('Piece', 'ipfs://QmImage'))
        self.assertEqual(validate_unique_asset_metadata('ART#001', {})[0]['name'], 'ART#001')
        with self.assertRaisesMessage(ValueError, 'does not match the selected asset'):
            validate_unique_asset_metadata('ART#001', {'symbol': 'ART#002'})

    @patch('Wallet.asset_creation.fetch_metadata_json')
    def test_asset_wizard_checks_the_attached_file(self, mock_fetch):
        self.assertEqual(check_attached_metadata('LEMONADE', ''), '')
        mock_fetch.return_value = SPEC_EXAMPLE
        self.assertEqual(check_attached_metadata('LEMONADE', 'QmMeta'), '')
        with self.assertRaisesMessage(ValueError, 'symbol does not match the issued asset LIMEADE'):
            check_attached_metadata('LIMEADE', 'QmMeta')
        mock_fetch.side_effect = ValueError('Unreachable.')
        self.assertIn('was not checked', check_attached_metadata('LEMONADE', 'QmMeta'))


class AssetMetadataDisplayTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @patch('Media.asset_metadata.PublicIPFSGatewayResolver.download_json')
    @patch('Media.asset_metadata.KuboAPIUploader.download_json', side_effect=ValueError('offline'))
    @patch('Explorer.views._rpc_call', return_value={
        'name': 'LEMONADE', 'amount': 100, 'units': 0, 'reissuable': 1, 'ipfs_hash': 'QmMeta',
    })
    def test_explorer_shows_every_field(self, _mock_rpc, _mock_kubo, mock_gateway):
        mock_gateway.return_value = {**SPEC_EXAMPLE, 'issuer': '<script>x</script>'}
        url = reverse('explorer_asset_detail', args=['LEMONADE'])
        response = self.client.get(url)
        self.client.get(url)

        self.assertEqual(mock_gateway.call_count, 1)
        for key, value in SPEC_EXAMPLE.items():
            if key in {'issuer', 'forsale', 'contact_address'}:
                continue
            self.assertContains(response, value)
        self.assertContains(response, '1234 Nowhere Street\nBillings')
        self.assertContains(response, '&lt;script&gt;x&lt;/script&gt;')
        self.assertNotContains(response, '<script>x</script>')
        self.assertContains(response, 'including the contract signature')

    @patch('Explorer.views._rpc_call', return_value=None)
    def test_unknown_unique_asset_is_reported(self, mock_rpc):
        response = self.client.get(reverse('explorer_asset_detail', args=['ART/SUB#001']))
        self.assertContains(response, 'No asset named ART/SUB#001', status_code=404)
        mock_rpc.assert_called_once_with('getassetdata', 'ART/SUB#001')

    @patch('Explorer.views._rpc_call', return_value={'name': 'LEMONADE'})
    def test_explorer_search_finds_assets(self, _mock_rpc):
        response = self.client.get(reverse('explorer'), {'search': 'LEMONADE'})
        self.assertRedirects(response, reverse('explorer_asset_detail', args=['LEMONADE']), fetch_redirect_response=False)

    @patch('API.views.fetch_metadata_json', return_value=SPEC_EXAMPLE)
    @patch('API.views.evrmore_rpc.get_asset_data', return_value={'ipfs_hash': 'QmMeta'})
    def test_api_returns_recognized_fields(self, _mock_asset, _mock_fetch):
        response = self.client.get(reverse('asset_detail', args=['LEMONADE']))
        self.assertEqual(response.json()['metadata']['fields'], SPEC_EXAMPLE)


class ThirdPartyListingTests(TestCase):
    @patch('DeFi.holds.deposit', new=lambda hold: None)
    @patch('DeFi.holds.new_hold', new=lambda *args, **options: None)
    @patch('DeFi.holds.check', new=lambda *args: None)
    @patch('Listings.views.record_atomic_swap_stage_event')
    @patch('Listings.views.get_active_atomic_swap_policy')
    @patch('Listings.views.KuboAPIUploader.download_json', return_value={
        **SPEC_EXAMPLE, 'symbol': 'ART#001', 'name': 'Piece', 'image_url': 'https://ipfs.io/ipfs/QmImage/a.png',
    })
    @patch('Listings.views.RPC.getassetdata', return_value={'ipfs_hash': 'QmMeta'})
    @patch('Listings.views._get_user_asset_balances', return_value=({'ART#001': Decimal('1')}, None))
    def test_nft_made_elsewhere_can_be_listed_and_shows_its_details(
        self, _mock_balances, _mock_asset, _mock_download, _mock_policy, mock_event,
    ):
        mock_event.return_value.status = 'broadcasted'
        self.client.force_login(User.objects.create_user('seller'))
        confirm_password_recently(self.client)
        self.client.post(reverse('create_listing'), {'price': '2', 'token_offered': 'ART#001', 'expiry_days': '7'})

        nft = NFT.objects.get(token_id='ART#001')
        self.assertEqual(nft.image_ipfs_cid, 'QmImage')
        listing = nft.listing_item.listings.get()
        response = self.client.get(reverse('listing_detail', args=[listing.pk]))
        for value in ('Piece', 'Lemonade Stands, Inc.', '5000 EVR', 'rule144', 'joe_schmoe@example.com'):
            self.assertContains(response, value)
