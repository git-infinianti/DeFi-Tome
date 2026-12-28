"""Read Lightning invoices (BOLT 11), so that a buyer never pays one that does not match the trade."""
import hashlib
import re
from dataclasses import dataclass

from coincurve import PublicKey

from .errors import LightningError

CHARSET = 'qpzry9x8gf2tvdw0s3jn54khce6mua7l'
MAX_LENGTH = 7089
DEFAULT_EXPIRY = 3600
DEFAULT_FINAL_CLTV = 18
# Longer than any real invoice waits, and still a date that computers can hold.
MAX_NUMBER = 2 ** 31
# The network's letters, then an amount in bitcoin with an optional milli, micro, nano or pico.
_PREFIX = re.compile(r'ln(bcrt|tbs|bc|tb|sb)(?:([1-9][0-9]{0,17})([munp]?))?')
# Thousandths of a satoshi in one bitcoin, and in its parts. Pico is a tenth of one, handled apart.
_MSATS = {'': 10 ** 11, 'm': 10 ** 8, 'u': 10 ** 5, 'n': 10 ** 2}
_SIGNATURE_WORDS = 104
_TIME_WORDS = 7


@dataclass(frozen=True)
class Invoice:
    network_prefix: str     # bc (real bitcoin), tb (testnet), tbs (signet), bcrt (regtest) or sb (simnet)
    sats: int | None        # None when the payer chooses the amount
    payment_hash: str
    created_at: int
    expiry_seconds: int
    payee: str
    min_final_cltv: int


def _checksum(values):
    check = 1
    for value in values:
        top = check >> 25
        check = (check & 0x1ffffff) << 5 ^ value
        for bit, factor in enumerate((0x3b6a57b2, 0x26508e6d, 0x1ea119fa, 0x3d4233dd, 0x2a1462b3)):
            if top >> bit & 1:
                check ^= factor
    return check


def _bytes(words, pad=False):
    """Turn 5-bit words into bytes. The spare bits must be zero, unless pad keeps them."""
    bits, size = _number(words), 5 * len(words)
    spare = size % 8
    if pad and spare:
        bits, size = bits << 8 - spare, size + 8 - spare
    elif bits & (1 << spare) - 1:
        raise ValueError('The spare bits are not zero.')
    else:
        bits, size = bits >> spare, size - spare
    return bits.to_bytes(size // 8, 'big')


def _number(words):
    number = 0
    for word in words:
        number = number << 5 | word
    return number


def _sats(amount, unit):
    if amount is None:
        return None
    msats, rest = divmod(int(amount), 10) if unit == 'p' else (int(amount) * _MSATS[unit], 0)
    if rest or msats % 1000:
        raise LightningError('This invoice asks for a part of a satoshi, which cannot be used here.')
    return msats // 1000


def _fields(words):
    """The invoice's tagged fields. One of them twice could mean two things, so it is refused."""
    fields, at = {}, 0
    while at < len(words):
        if at + 3 > len(words):
            raise ValueError('A field is cut short.')
        tag, size = CHARSET[words[at]], _number(words[at + 1:at + 3])
        value, at = words[at + 3:at + 3 + size], at + 3 + size
        if len(value) != size:
            raise ValueError('A field is cut short.')
        # Readers must skip these when they have another length.
        if tag in 'pn' and size != {'p': 52, 'n': 53}[tag]:
            continue
        if tag in 'pnxc' and tag in fields:
            raise ValueError('A field is there twice.')
        fields[tag] = value
    return fields


def decode(text):
    """What an invoice says. The checksum and the seller's signature must both be right."""
    text = str(text or '').strip()
    if text.lower().startswith('lightning:'):
        text = text[10:]
    if not text.isascii() or text != text.lower() and text != text.upper():
        raise LightningError('This is not a valid Lightning invoice.')
    prefix, separator, data = text.lower().rpartition('1')
    match = _PREFIX.fullmatch(prefix)
    if not separator or not match or len(text) > MAX_LENGTH or set(data) - set(CHARSET):
        raise LightningError('This is not a valid Lightning invoice.')
    words = [CHARSET.index(letter) for letter in data]
    expanded = [ord(letter) >> 5 for letter in prefix] + [0] + [ord(letter) & 31 for letter in prefix]
    if len(words) < 6 + _SIGNATURE_WORDS + _TIME_WORDS or _checksum(expanded + words) != 1:
        raise LightningError('This Lightning invoice is incomplete or has a typing mistake.')
    words = words[:-6]
    signed, signature = words[:-_SIGNATURE_WORDS], _bytes(words[-_SIGNATURE_WORDS:])
    sats = _sats(match[2], match[3])
    try:
        digest = hashlib.sha256(prefix.encode() + _bytes(signed, pad=True)).digest()
        payee = PublicKey.from_signature_and_message(signature, digest, hasher=None).format().hex()
        fields = _fields(signed[_TIME_WORDS:])
        if 'n' in fields and _bytes(fields['n']).hex() != payee:
            raise ValueError('Someone else signed the invoice.')
        payment_hash = _bytes(fields['p']).hex()
        expiry, final_cltv = _number(fields.get('x', ())), _number(fields.get('c', ()))
        if max(expiry, final_cltv) > MAX_NUMBER:
            raise ValueError('A number is too large.')
    except Exception as exc:    # coincurve raises plain exceptions for a bad signature

        raise LightningError('This Lightning invoice is not signed correctly or misses a part.') from exc
    return Invoice(
        network_prefix=match[1],
        sats=sats,
        payment_hash=payment_hash,
        created_at=_number(signed[:_TIME_WORDS]),
        expiry_seconds=expiry if 'x' in fields else DEFAULT_EXPIRY,
        payee=payee,
        min_final_cltv=final_cltv if 'c' in fields else DEFAULT_FINAL_CLTV,
    )
