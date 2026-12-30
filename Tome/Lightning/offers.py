"""The texts EvrLight apps exchange: an offer, a buyer's request, and the seller's reply.

Every EvrLight app must read them the same way and work out the same price, so the field
names and the arithmetic here follow the original buyer page exactly. Anything received
was written by a stranger and is checked before it is used.
"""
import json
import math
import re
import unicodedata

import coincurve

from Tome.rpc_client import get_current_network_mode

from . import chain, nostr
from .errors import LightningError

PROTOCOL_VERSION = 3
SATS_PER_BTC = 100_000_000
FEE_TYPE = 'absolute'
FEE_SATS = 1  # the original buyer page ignores an offer whose fee is 0

MIN_BUNDLE_EVR = 0.00003
MAX_BUNDLE_EVR = 1000
MAX_UNITS = 21_000_000_000
# A tenth of a bitcoin. A guard against mistakes, not a rule of EvrLight.
MAX_PRICE_SATS = 10_000_000
# Lock times from here on mean a date instead of a block number.
MAX_TIMELOCK = 499_999_999

MAX_OFFER_CHARS = 4096
MAX_REQUEST_CHARS = 2048
MAX_REPLY_CHARS = 8192
MAX_ERROR_CHARS = 200

OFFER_FIELDS = (
    'offer_id', 'pubkey', 'seller_pubkey', 'asset_name', 'asset_min_amount', 'asset_max_amount', 'fee_type',
    'fee', 'rate_asset_per_btc', 'evr_bundle_amount', 'rate_evr_per_btc', 'network', 'buyer_protocol_version',
)
NUMBER_FIELDS = (
    'asset_min_amount', 'asset_max_amount', 'fee', 'rate_asset_per_btc', 'evr_bundle_amount', 'rate_evr_per_btc',
)
REQUEST_FIELDS = ('offer_id', 'asset_amount', 'hash', 'script_address', 'pubkey', 'timelock')


def _js_number(value):
    """A number as JavaScript writes it: 2, not 2.0."""
    if isinstance(value, float) and value.is_integer() and abs(value) < 2 ** 53:
        return int(value)
    return value


def _read_object(text, limit, what):
    """The JSON object in a stranger's text."""
    if not isinstance(text, str) or len(text) > limit:
        raise LightningError(f'{what} is too long.')
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise LightningError(f'{what} could not be read.') from exc
    if not isinstance(data, dict):
        raise LightningError(f'{what} could not be read.')
    return data


def _is_whole(value):
    return type(value) is int


def _is_curve_key(value):
    """Whether this is a public key a lock can use: 33 bytes in hex, and a real point."""
    if not nostr.is_hex(value, 66):
        return False
    try:
        coincurve.PublicKey(bytes.fromhex(value))
    except ValueError:
        return False
    return True


def _check_common(data, what):
    if data.get('network') != get_current_network_mode():
        raise LightningError(f'{what} is for another network.')
    version = data.get('buyer_protocol_version')
    if not _is_whole(version) or version != PROTOCOL_VERSION:
        raise LightningError(f'{what} uses another version of EvrLight.')
    if not nostr.is_hex(data.get('offer_id'), 64):
        raise LightningError(f'{what} has no valid offer number.')
    if not _is_curve_key(data.get('pubkey')):
        raise LightningError(f'{what} has no valid key.')


# --- offers ----------------------------------------------------------------------------------

def offer_content(listing):
    """What a listing says to other apps. The buyer pays for the EVR that comes along: 1 sat."""
    bundle = float(listing.evr_bundle)
    return {
        'offer_id': listing.offer_id,
        'pubkey': chain.public_key(listing.refund_key),
        'seller_pubkey': nostr.public_key(listing.nostr_key),
        'asset_name': listing.asset_name,
        'asset_min_amount': listing.min_quantity,
        'asset_max_amount': listing.max_quantity,
        'fee_type': FEE_TYPE,
        'fee': FEE_SATS,
        'rate_asset_per_btc': _js_number(SATS_PER_BTC / listing.price_sats),
        'evr_bundle_amount': _js_number(bundle),
        'rate_evr_per_btc': _js_number(bundle * SATS_PER_BTC),
        'network': get_current_network_mode(),
        'buyer_protocol_version': PROTOCOL_VERSION,
    }


def parse_offer(content_str):
    """Check an offer from another app and return its fields. Raises LightningError if any is wrong."""
    offer = _read_object(content_str, MAX_OFFER_CHARS, 'That offer')
    if set(offer) != set(OFFER_FIELDS):
        raise LightningError('That offer does not have the right details.')
    _check_common(offer, 'That offer')
    if not nostr.is_hex(offer['seller_pubkey'], 64):
        raise LightningError('That offer names no valid seller.')
    if chain.check_asset_name(offer['asset_name'], shared=True) != offer['asset_name']:
        raise LightningError('That offer does not spell its asset the way the network does.')
    for field in NUMBER_FIELDS:
        offer[field] = _read_number(offer[field])
    low, high = offer['asset_min_amount'], offer['asset_max_amount']
    if not 1 <= low <= high <= MAX_UNITS:
        raise LightningError('That offer has quantities that make no sense.')
    if offer['fee_type'] not in ('absolute', 'percentage'):
        raise LightningError('That offer has a fee this site does not know.')
    if offer['fee'] < 0 or (offer['fee_type'] == 'percentage' and offer['fee'] > 100):
        raise LightningError('That offer has a fee that makes no sense.')
    if offer['rate_asset_per_btc'] <= 0 or offer['rate_evr_per_btc'] <= 0:
        raise LightningError('That offer has a price that makes no sense.')
    if not MIN_BUNDLE_EVR <= offer['evr_bundle_amount'] <= MAX_BUNDLE_EVR:
        raise LightningError('That offer sends an amount of EVR that makes no sense.')
    return {field: offer[field] for field in OFFER_FIELDS}


def _read_number(value):
    if type(value) not in (int, float):
        raise LightningError('That offer has something that is not a number.')
    try:
        number = float(value)
    except OverflowError:
        number = math.inf
    if not math.isfinite(number):
        raise LightningError('That offer has a number that is too large.')
    return _js_number(number)


def price_sats(offer, quantity):
    """The whole price in sats, exactly as every other EvrLight app works it out.

    The order of the steps matters: other apps use the same decimal approximations, and an
    invoice that is one sat off is refused.
    """
    try:
        base = (
            float(quantity) / float(offer['rate_asset_per_btc']) * 1e8
            + float(offer['evr_bundle_amount']) / float(offer['rate_evr_per_btc']) * 1e8
        )
        fee = float(offer['fee'])
    except (ArithmeticError, TypeError, ValueError) as exc:
        raise LightningError('The price could not be worked out.') from exc
    total = base + fee if offer['fee_type'] == 'absolute' else base * ((100 + fee) / 100)
    if quantity <= 0 or not math.isfinite(total):
        raise LightningError('The price could not be worked out.')
    # JavaScript's toFixed(0): the nearest whole number, and a half goes up.
    sats = math.floor(total)
    if total - sats >= 0.5:
        sats += 1
    if sats < 1:
        raise LightningError('That comes to less than one sat. Choose a larger quantity.')
    if sats > MAX_PRICE_SATS:
        raise LightningError(f'That comes to more than {MAX_PRICE_SATS:,} sats, the most for one sale.')
    return sats


# --- the buyer's request and the seller's reply -------------------------------------------------

def request_message(purchase):
    """What a buyer sends to take an offer."""
    return json.dumps({
        'offer_id': purchase.offer_id,
        'asset_amount': purchase.quantity,
        'hash': purchase.payment_hash,
        'script_address': purchase.lock_address,
        'pubkey': purchase.buyer_pubkey,
        'timelock': purchase.timelock,
        'network': get_current_network_mode(),
        'buyer_protocol_version': PROTOCOL_VERSION,
    }, separators=(',', ':'))


def parse_request(text):
    """Check a buyer's request and return its fields.

    This checks the request by itself. Whether it fits the listing, and whether the address
    is really made from these details, is for the seller's side to check.
    """
    request = _read_object(text, MAX_REQUEST_CHARS, 'That request')
    _check_common(request, 'That request')
    amount = request.get('asset_amount')
    if type(amount) is float:
        amount = request['asset_amount'] = _js_number(amount)
    if not _is_whole(amount) or not 1 <= amount <= MAX_UNITS:
        raise LightningError('This seller only sells whole numbers of an asset.')
    if not nostr.is_hex(request.get('hash'), 64) or int(request['hash'], 16) == 0:
        raise LightningError('That request has no valid payment hash.')
    address = request.get('script_address')
    if not isinstance(address, str) or not chain.is_lock_address(address):
        raise LightningError('That request has no valid lock address.')
    if not _is_whole(request.get('timelock')) or not 1 <= request['timelock'] <= MAX_TIMELOCK:
        raise LightningError('That request has no valid time limit.')
    return {field: request[field] for field in REQUEST_FIELDS}


def parse_reply(text):
    """The seller's answer: ('invoice', the invoice) or ('error', the reason they refused).

    An invoice is only recognised here. Its amount and payment hash still have to be checked.
    """
    unknown = LightningError("The seller's answer could not be read.")
    if not isinstance(text, str) or len(text) > MAX_REPLY_CHARS:
        raise unknown
    text = text.strip()
    if re.fullmatch('ln[a-z0-9]+', text.lower()):
        return 'invoice', text.lower()
    reason = _read_object(text, MAX_REPLY_CHARS, "The seller's answer").get('error')
    if not isinstance(reason, str):
        raise unknown
    # No control characters, or marks that change how the rest of the page reads.
    reason = ''.join(char for char in reason if unicodedata.category(char)[0] != 'C')
    return 'error', reason[:MAX_ERROR_CHARS].strip() or 'The seller refused, without saying why.'
