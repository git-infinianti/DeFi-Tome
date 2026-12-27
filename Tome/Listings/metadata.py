from copy import deepcopy

from Media.asset_metadata import build_asset_metadata, extract_ipfs_cid, read_asset_metadata
from Wallet.asset_names import normalize_asset_name

UNIQUE_METADATA_SCHEMA = 'defitome.unique-asset-metadata'
UNIQUE_METADATA_VERSION = 1


def extract_cid_from_uri(value):
    """Extract the CID from an ipfs:// or IPFS gateway URL when present."""
    return extract_ipfs_cid(value)


def normalize_unique_asset_metadata(asset_name, metadata_payload, source_cid=''):
    """Normalize NFT metadata from any source to the Evrmore spec plus DeFi Tome fields."""
    payload = metadata_payload if isinstance(metadata_payload, dict) else {}
    fields = read_asset_metadata(payload, asset_name).fields
    attributes = payload.get('attributes')

    normalized = {
        **fields,
        'schema': UNIQUE_METADATA_SCHEMA,
        'version': UNIQUE_METADATA_VERSION,
        'asset_name': str(asset_name),
        'source_ipfs_cid': str(source_cid or '').strip(),
        'name': fields.get('name') or str(asset_name),
        'description': fields.get('description', ''),
        'image': fields.get('image_url', ''),
        'external_url': fields.get('website_url', ''),
        'attributes': deepcopy(attributes) if isinstance(attributes, list) else [],
        'raw': deepcopy(payload),
    }
    return normalized, UNIQUE_METADATA_VERSION


def validate_unique_asset_metadata(asset_name, metadata_payload, source_cid=''):
    """Accept metadata from any Evrmore app unless it describes a different asset.

    Every field in the Evrmore spec is optional, so missing or malformed fields do
    not block a listing. A symbol or asset name that contradicts the asset does.
    """
    if not isinstance(metadata_payload, dict):
        raise ValueError('Unique asset metadata must be a JSON object.')

    expected_asset_name = normalize_asset_name(asset_name)
    names = [metadata_payload.get('symbol')]
    if metadata_payload.get('schema') == UNIQUE_METADATA_SCHEMA:
        if str(metadata_payload.get('version')) != str(UNIQUE_METADATA_VERSION):
            raise ValueError('Unique asset metadata version is not supported.')
        names.append(metadata_payload.get('asset_name'))

    for name in names:
        if name and normalize_asset_name(name) != expected_asset_name:
            raise ValueError('Unique asset metadata does not match the selected asset.')

    return normalize_unique_asset_metadata(expected_asset_name, metadata_payload, source_cid=source_cid)


def build_unique_metadata_payload(root_name, asset_tag, name, description, image, extra_fields=None):
    """Build the metadata document for a newly minted unique asset."""
    root = str(root_name).strip().upper()
    tag = str(asset_tag).strip()
    asset_name = f'{root}#{tag}'
    fields = build_asset_metadata(asset_name, {
        'type': 'NFT',
        **{key: value for key, value in (extra_fields or {}).items() if value not in (None, '')},
        'name': str(name or '').strip() or asset_name,
        'description': description,
        'image_url': image,
    })
    payload = {
        **fields,
        'schema': UNIQUE_METADATA_SCHEMA,
        'version': UNIQUE_METADATA_VERSION,
        'asset_name': asset_name,
        'attributes': [
            {'trait_type': 'root_asset', 'value': root},
            {'trait_type': 'asset_tag', 'value': tag},
        ],
    }
    if 'image_url' in fields:
        # Wallets that follow the common NFT convention look for "image".
        payload['image'] = fields['image_url']
    return payload, UNIQUE_METADATA_VERSION
