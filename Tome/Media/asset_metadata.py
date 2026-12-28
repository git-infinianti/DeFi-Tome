"""The Evrmore asset metadata specification: every field, how to check it, how to show it.

Every field in the specification is optional and unknown fields are allowed, so
reading is lenient (a bad field is skipped and reported) while writing is strict
(``build_asset_metadata`` refuses to produce a field that breaks the spec).
See ``.github/docs/ASSET_METADATA_SPEC.md``.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlsplit

import httpx
from django.core.cache import cache

from Wallet.asset_names import normalize_asset_name

from .kubo_api import KuboAPIUploader, PublicIPFSGatewayResolver, StorageUnavailable


# Field name -> label shown to people, in the order the fields are displayed.
SPEC_FIELDS = {
    'name': 'Name',
    'symbol': 'Symbol',
    'issuer': 'Issuer',
    'description': 'Description',
    'description_mime': 'Description format',
    'type': 'Type',
    'keywords': 'Keywords',
    'website_url': 'Website',
    'image_url': 'Image',
    'icon': 'Icon',
    'domain': 'Domain',
    'contract_url': 'Contract document',
    'contract_hash': 'Contract SHA256 hash',
    'contract_signature': 'Contract signature',
    'contract_address': 'Contract signing address',
    'contact_name': 'Contact name',
    'contact_email': 'Contact email',
    'contact_address': 'Contact address',
    'contact_phone': 'Contact phone',
    'forsale': 'Ownership for sale',
    'forsale_price': 'Ownership price',
    'restricted': 'Restriction',
}

URL_FIELDS = frozenset({'website_url', 'image_url', 'contract_url'})
PLAIN_TEXT_MIME = 'text/plain; charset=UTF-8'
ICON_SIZE = 32

# Names used by common NFT metadata, read as the matching spec field.
_FIELD_ALIASES = {'image_url': 'image', 'website_url': 'external_url'}

_SHA256_RE = re.compile(r'[0-9a-fA-F]{64}')
_ADDRESS_RE = re.compile(r'[1-9A-HJ-NP-Za-km-z]{25,36}')
_EMAIL_RE = re.compile(r'[^@\s<>]+@[^@\s<>]+\.[^@\s<>]+')
_PRICE_RE = re.compile(r'\d+(\.\d+)? \S+')
_DOMAIN_RE = re.compile(r'([a-zA-Z0-9]([a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z][a-zA-Z0-9-]{1,62}')
_MIME_RE = re.compile(r'[\w.+-]+/[\w.+-]+(\s*;\s*[\w-]+=("[^"]*"|[\w.+-]+))*')
_IPFS_CID_RE = re.compile(r'(?:^ipfs://(?:ipfs/)?|^https?://[^/]+/ipfs/)([A-Za-z0-9]{1,100})(?=[/?#]|$)')

_PATTERNS = {
    'contract_hash': (_SHA256_RE, 'must be a SHA256 hash written as 64 hex characters'),
    'contract_address': (_ADDRESS_RE, 'must be an Evrmore address'),
    'contact_email': (_EMAIL_RE, 'must be an email address'),
    'forsale_price': (_PRICE_RE, 'must be a price, a space and a currency, such as "5000 EVR"'),
    'domain': (_DOMAIN_RE, 'must be a root domain such as example.com'),
    'description_mime': (_MIME_RE, 'must be a MIME type such as text/plain'),
}


@dataclass(frozen=True)
class AssetMetadata:
    """Metadata as recognized by the app: valid fields, other fields and problems found."""

    fields: dict[str, Any]
    extra: dict[str, Any] = field(default_factory=dict)
    problems: tuple[str, ...] = ()

    @property
    def rows(self) -> list[dict[str, Any]]:
        """Describe the recognized fields for a template, in display order."""
        rows = []
        for key, label in SPEC_FIELDS.items():
            if key not in self.fields or key == 'icon':
                continue
            value = self.fields[key]
            row = {'key': key, 'label': label, 'value': value, 'href': ''}
            if key in URL_FIELDS:
                row['href'] = _browser_url(value)
            elif key == 'contact_email':
                row['href'] = f'mailto:{value}'
            elif key == 'contact_address':
                row['value'] = '\n'.join(line.strip() for line in value.split('|'))
            elif key == 'forsale':
                row['value'] = 'Yes' if value else 'No'
            rows.append(row)
        return rows

    @property
    def icon_data_uri(self) -> str:
        icon = self.fields.get('icon')
        return f'data:image/png;base64,{icon}' if icon else ''

    @property
    def image_cid(self) -> str:
        return extract_ipfs_cid(self.fields.get('image_url'))


def extract_ipfs_cid(value) -> str:
    """Return the CID in an ``ipfs://`` or ``https://gateway/ipfs/`` URL, or ``''``."""
    match = _IPFS_CID_RE.match(str(value or '').strip())
    return match.group(1) if match else ''


def _browser_url(value: str) -> str:
    if value.lower().startswith('ipfs://'):
        path = value[len('ipfs://'):]
        return f'https://ipfs.io/ipfs/{path.removeprefix("ipfs/")}'
    return value


def _is_supported_url(value: str) -> bool:
    if any(character.isspace() for character in value):
        return False
    try:
        parts = urlsplit(value)
    except ValueError:
        return False
    return parts.scheme.lower() in {'http', 'https', 'ipfs'} and bool(parts.netloc)


def _is_icon(value: str) -> bool:
    """Check for a base64 encoded PNG whose header declares 32x32 pixels."""
    try:
        image = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        return False
    return (
        len(image) >= 24
        and image.startswith(b'\x89PNG\r\n\x1a\n')
        and image[12:16] == b'IHDR'
        and int.from_bytes(image[16:20], 'big') == ICON_SIZE
        and int.from_bytes(image[20:24], 'big') == ICON_SIZE
    )


def _field_problem(key: str, value: Any, asset_name: str) -> str:
    """Explain how a value breaks the spec, or return ``''`` when it is valid."""
    if key == 'forsale':
        return '' if isinstance(value, bool) else 'must be true or false'
    if not isinstance(value, str):
        return 'must be text'
    if key == 'symbol' and asset_name and normalize_asset_name(value) != normalize_asset_name(asset_name):
        return f'does not match the issued asset {asset_name}'
    if key in URL_FIELDS and not _is_supported_url(value):
        return 'must be an http, https or ipfs URL'
    if key == 'icon' and not _is_icon(value):
        return 'must be a base64 encoded 32x32 PNG image'
    pattern, message = _PATTERNS.get(key, (None, ''))
    if pattern and not pattern.fullmatch(value):
        return message
    return ''


def _is_empty(value: Any) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def read_asset_metadata(payload: Any, asset_name: str = '') -> AssetMetadata:
    """Recognize the spec fields in metadata from any source without rejecting it."""
    if not isinstance(payload, Mapping):
        raise ValueError('Asset metadata must be a JSON object.')

    expected_name = str(asset_name or '').strip()
    fields: dict[str, Any] = {}
    problems: list[str] = []
    used_keys = set(SPEC_FIELDS)
    for key in SPEC_FIELDS:
        value = payload.get(key)
        source_key = key
        alias = _FIELD_ALIASES.get(key)
        if _is_empty(value) and alias and not _is_empty(payload.get(alias)):
            value, source_key = payload[alias], alias
            used_keys.add(alias)
        if _is_empty(value):
            continue
        if isinstance(value, str):
            value = value.strip()
        problem = _field_problem(key, value, expected_name)
        if problem:
            problems.append(f'{source_key} {problem}.')
        else:
            fields[key] = value

    extra = {key: value for key, value in payload.items() if key not in used_keys}
    return AssetMetadata(fields=fields, extra=extra, problems=tuple(problems))


def build_asset_metadata(asset_name: str, values: Mapping[str, Any]) -> dict[str, Any]:
    """Build the spec fields for a new asset, raising ``ValueError`` on any invalid value."""
    unknown = sorted(set(values) - set(SPEC_FIELDS))
    if unknown:
        raise ValueError(f'Unknown asset metadata fields: {", ".join(unknown)}.')

    normalized_name = str(asset_name or '').strip()
    metadata = read_asset_metadata({'symbol': normalized_name, **values}, normalized_name)
    if metadata.problems:
        raise ValueError(f'Asset metadata is invalid: {" ".join(metadata.problems)}')

    fields = dict(metadata.fields)
    if 'description' in fields:
        fields.setdefault('description_mime', PLAIN_TEXT_MIME)
    return fields


def store_asset_metadata(metadata: Mapping[str, Any], *, only_hash: bool = False) -> str:
    """Store metadata from ``build_asset_metadata`` on the IPFS node and return its CID.

    only_hash: work out the CID without storing anything. The same metadata always
        gets the same CID. Raises ``StorageUnavailable`` when the node cannot be used.
    """
    content = json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8')
    try:
        # Evrmore only accepts version 0 CIDs, which start with Qm.
        return KuboAPIUploader().upload_bytes(
            content,
            file_name=f'{metadata.get("symbol", "asset").replace("/", "_")} details.json',
            cid_version=0,
            only_hash=only_hash,
            show_in_files=True,
        ).cid
    except (httpx.HTTPError, httpx.InvalidURL, ValueError) as exc:
        raise StorageUnavailable(
            'The details could not be stored, because file storage (IPFS) is not available. '
            'Nothing was published. Try again later, or create it without details.'
        ) from exc


def fetch_metadata_json(cid: str) -> dict:
    """Load metadata JSON from the local node, then public gateways. Raises ``ValueError``."""
    normalized_cid = str(cid or '').strip()
    cache_key = 'asset-metadata:' + hashlib.sha256(normalized_cid.encode('utf-8')).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        if 'error' in cached:
            raise ValueError(cached['error'])
        return cached['payload']

    for resolver in (KuboAPIUploader, PublicIPFSGatewayResolver):
        try:
            payload = resolver(timeout=8.0).download_json(normalized_cid)
        except Exception:
            continue
        # Content behind a CID never changes, so it can be kept for a long time.
        cache.set(cache_key, {'payload': payload}, timeout=86400)
        return payload

    error = 'The metadata file could not be loaded from IPFS, or is not a JSON object.'
    cache.set(cache_key, {'error': error}, timeout=60)
    raise ValueError(error)
