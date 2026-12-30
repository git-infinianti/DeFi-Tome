"""Signed notes and private messages in the Nostr format, which EvrLight apps use to find each other.

Only the formats live here. Nothing in this module talks to the network.
"""
import base64
import binascii
import hashlib
import hmac
import json
import re
import secrets
import time

import coincurve
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms
from cryptography.hazmat.primitives.kdf.hkdf import HKDFExpand

from .errors import LightningError

# The same on both networks: each offer names its network. No other EvrLight app has kinds for mainnet yet.
KIND_OFFER = 10042
KIND_STATUS = 30042
KIND_MESSAGE = 4044

EVENT_FIELDS = ('id', 'pubkey', 'created_at', 'kind', 'tags', 'content', 'sig')
MAX_KIND = 65535
MAX_CREATED_AT = 253402300799  # the end of the year 9999, the last moment Python can show

ENCRYPTION_VERSION = 2
MAX_PLAINTEXT_BYTES = 65535
MIN_PAYLOAD_CHARS = 132
MAX_PAYLOAD_CHARS = 87472


def new_key():
    return coincurve.PrivateKey().to_hex()


def public_key(priv):
    """The public half of a key, in the short form Nostr uses."""
    return coincurve.PublicKeyXOnly.from_secret(bytes.fromhex(priv)).format().hex()


# --- events ----------------------------------------------------------------------------------

def _event_id(event):
    fields = [0, event['pubkey'], event['created_at'], event['kind'], event['tags'], event['content']]
    # The same text JavaScript's JSON.stringify makes.
    text = json.dumps(fields, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def make_event(priv, kind, content, tags=(), created_at=None):
    """A signed event, ready to send to a relay."""
    event = {
        'pubkey': public_key(priv),
        'created_at': int(time.time() if created_at is None else created_at),
        'kind': kind,
        'tags': [[str(value) for value in tag] for tag in tags],
        'content': content,
    }
    event['id'] = _event_id(event)
    event['sig'] = coincurve.PrivateKey.from_hex(priv).sign_schnorr(bytes.fromhex(event['id'])).hex()
    return event


def is_hex(value, length):
    """Whether a value is exactly this many lower case hex characters."""
    return isinstance(value, str) and len(value) == length and re.fullmatch('[0-9a-f]+', value) is not None


def _is_whole(value, highest):
    return type(value) is int and 0 <= value <= highest


def verify_event(event):
    """Whether an event from a stranger is well formed and signed by the key it names."""
    if not isinstance(event, dict) or not all(field in event for field in EVENT_FIELDS):
        return False
    if not (is_hex(event['id'], 64) and is_hex(event['pubkey'], 64) and is_hex(event['sig'], 128)):
        return False
    if not (_is_whole(event['created_at'], MAX_CREATED_AT) and _is_whole(event['kind'], MAX_KIND)):
        return False
    tags = event['tags']
    if not isinstance(event['content'], str) or not isinstance(tags, list):
        return False
    if not all(isinstance(tag, list) and all(isinstance(value, str) for value in tag) for tag in tags):
        return False
    try:
        if _event_id(event) != event['id']:
            return False
        key = coincurve.PublicKeyXOnly(bytes.fromhex(event['pubkey']))
        return bool(key.verify(bytes.fromhex(event['sig']), bytes.fromhex(event['id'])))
    except ValueError:  # a key that is not on the curve, or text that is not valid Unicode
        return False


# --- private messages (NIP-44 version 2) --------------------------------------------------------

def conversation_key(priv, pub):
    """The secret two people share. Both get the same one, each from their own private key."""
    try:
        mine = ec.derive_private_key(int(priv, 16), ec.SECP256K1())
        theirs = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), bytes.fromhex('02' + pub))
    except ValueError as exc:
        raise LightningError('That message key is not valid.') from exc
    # The plain x coordinate. Most libraries hash it, and NIP-44 does not.
    shared = mine.exchange(ec.ECDH(), theirs)
    return hmac.digest(b'nip44-v2', shared, 'sha256')


def _message_keys(shared_key, nonce):
    keys = HKDFExpand(algorithm=hashes.SHA256(), length=76, info=nonce).derive(shared_key)
    return keys[:32], keys[32:44], keys[44:]


def _chacha20(key, nonce, data):
    # cryptography wants the block counter, which starts at 0, in front of the nonce.
    return Cipher(algorithms.ChaCha20(key, bytes(4) + nonce), mode=None).encryptor().update(data)


def _padded_length(length):
    """Messages are filled up to a few set sizes, so their length says little."""
    if length <= 32:
        return 32
    power = 1 << (length - 1).bit_length()
    chunk = 32 if power <= 256 else power // 8
    return chunk * ((length - 1) // chunk + 1)


def encrypt(priv, pub, text, nonce=None):
    """Encrypt text so that only the owner of `pub` can read it. `nonce` is for tests only."""
    data = text.encode('utf-8')
    if not 1 <= len(data) <= MAX_PLAINTEXT_BYTES:
        raise LightningError('That message is empty or too long to send.')
    nonce = nonce or secrets.token_bytes(32)
    cipher_key, cipher_nonce, mac_key = _message_keys(conversation_key(priv, pub), nonce)
    padded = len(data).to_bytes(2, 'big') + data.ljust(_padded_length(len(data)), b'\0')
    ciphertext = _chacha20(cipher_key, cipher_nonce, padded)
    payload = bytes([ENCRYPTION_VERSION]) + nonce + ciphertext + hmac.digest(mac_key, nonce + ciphertext, 'sha256')
    return base64.b64encode(payload).decode('ascii')


def decrypt(priv, pub, payload):
    """Read a message from the owner of `pub`. Raises LightningError if it was altered or is not for us."""
    unreadable = LightningError('That message could not be read.')
    if not isinstance(payload, str) or not MIN_PAYLOAD_CHARS <= len(payload) <= MAX_PAYLOAD_CHARS:
        raise unreadable
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise unreadable from exc
    if len(raw) < 99 or raw[0] != ENCRYPTION_VERSION:
        raise unreadable
    nonce, ciphertext, mac = raw[1:33], raw[33:-32], raw[-32:]
    cipher_key, cipher_nonce, mac_key = _message_keys(conversation_key(priv, pub), nonce)
    if not hmac.compare_digest(mac, hmac.digest(mac_key, nonce + ciphertext, 'sha256')):
        raise unreadable
    padded = _chacha20(cipher_key, cipher_nonce, ciphertext)
    length = int.from_bytes(padded[:2], 'big')
    if not length or len(padded) != 2 + _padded_length(length):
        raise unreadable
    try:
        return padded[2:2 + length].decode('utf-8')
    except UnicodeDecodeError as exc:
        raise unreadable from exc
