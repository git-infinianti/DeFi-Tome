"""The lock on the Evrmore side of a Lightning trade.

The asset waits on an address that only opens in two ways: the buyer shows the secret that
the payment reveals, or the seller takes it back after a set block. Transactions are made
with the node's raw transaction calls, read back byte by byte, and only then signed here.
"""
import hashlib
import re
import struct
from contextlib import contextmanager
from dataclasses import dataclass
from decimal import Decimal

from base58 import b58decode_check
from coincurve import PrivateKey, PublicKey
from django.core.cache import cache
from hdwallet import HDWallet
from hdwallet.crypto import hash160
from hdwallet.cryptocurrencies import Evrmore
from hdwallet.derivations import CHANGES, BIP44Derivation
from hdwallet.entropies import BIP39Entropy
from hdwallet.libs.base58 import check_encode

from Practice.chain import DUST, SATOSHIS, AtomicTransaction, PracticeError, call, coin_data
from Practice.chain import balance, to_amount, to_sats, user_party, vault_party
from Tome.rpc_client import NETWORK_MAINNET, RPC, BroadcastBlockedError, get_current_network_mode
from Wallet.asset_names import normalize_asset_name
from Wallet.rpc import (
    LOCKTIME_SEQUENCE,
    MAX_SEQUENCE,
    _compact_size,
    _push_script_data,
    _resolve_fee_satoshis,
    create_raw_transaction,
    submit_signed_transaction,
)

from .errors import LightningError

SIGHASH_ALL = 1
# From 500,000,000 up, Evrmore reads a timelock as a date instead of a block.
# Up to 16 it is written another way in a script, and no real chain is that short.
MIN_TIMELOCK, MAX_TIMELOCK = 17, 499_999_999
MAX_QUANTITY = 21_000_000_000
# What sending something to the lock costs at most.
FEE_ALLOWANCE = Decimal('0.2')
NO_PREIMAGE = '00' * 32
# Blocks on top of a transaction on the lock before anything that cannot be undone follows from it. Whoever can
# undo those blocks could otherwise end up with both the item and the payment, so a larger payment waits longer:
# (up to sats, blocks).
CONFIRMATIONS = ((100_000, 3), (1_000_000, 10))
MOST_CONFIRMATIONS = 30

_NAME = re.compile(r'[A-Z0-9._]{3,}(/[A-Z0-9._]+)*(#[-A-Za-z0-9@$%&*()\[\]{}_.?:]+)?')
_LOCK = re.compile(
    rb'\x82\x01\x20\x88\xa8\x20(.{32})\x87\x63\x21(.{33})\x67([\x01-\x04].{1,4})\xb1\x75\x21(.{33})\x68\xac', re.DOTALL,
)


@contextmanager
def _network():
    """Pass on the Practice code's explanations as our own. The network is the one in use."""
    try:
        yield
    except PracticeError as exc:
        raise LightningError(str(exc)) from exc


def _versions():
    """The first byte of ordinary addresses and of lock addresses, on the network in use."""
    network = Evrmore.NETWORKS.MAINNET if get_current_network_mode() == NETWORK_MAINNET else Evrmore.NETWORKS.TESTNET
    return network.PUBLIC_KEY_ADDRESS_PREFIX, network.SCRIPT_ADDRESS_PREFIX


def _ask(method, *args, absent):
    """Call the node. None means that it said, in the words of absent, that there is no such thing."""
    try:
        return getattr(RPC, method)(*args)
    except Exception as exc:
        if absent in str(exc).lower():
            return None
        raise LightningError(
            f'The Evrmore network did not answer ({method}). Try again in a moment.'
        ) from exc


def _bytes(value, size, label):
    if not isinstance(value, str) or not re.fullmatch(f'[0-9a-fA-F]{{{2 * size}}}', value):
        raise LightningError(f'The {label} is not valid.')
    return bytes.fromhex(value)


def _sha256d(data):
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


# ---------- Keys and the lock ----------

def _private_key(privkey_hex):
    try:
        return PrivateKey(_bytes(privkey_hex, 32, 'key'))
    except ValueError as exc:
        raise LightningError('The key is not valid.') from exc


def new_key():
    """A new secret key and its public key, as hex. Each comes from a wallet that is used for nothing else."""
    account = HDWallet(Evrmore, network=get_current_network_mode()).from_entropy(
        BIP39Entropy(BIP39Entropy.generate(256)),
    ).from_derivation(BIP44Derivation(Evrmore.COIN_TYPE, 0, CHANGES.EXTERNAL_CHAIN, 0))
    return account.private_key(), account.public_key()


def public_key(privkey_hex):
    return _private_key(privkey_hex).public_key.format().hex()


def _public_bytes(pubkey_hex, label):
    key = _bytes(pubkey_hex, 33, label)
    try:
        PublicKey(key)
    except ValueError as exc:
        raise LightningError(f'The {label} is not valid.') from exc
    return key


def lock_script(payment_hash_hex, buyer_pubkey_hex, refund_pubkey_hex, timelock):
    """The rule for opening the lock, exactly as other EvrLight apps write it."""
    payment_hash = _bytes(payment_hash_hex, 32, 'payment hash')
    buyer = _public_bytes(buyer_pubkey_hex, "buyer's key")
    refund = _public_bytes(refund_pubkey_hex, "seller's key")
    if type(timelock) is not int or not MIN_TIMELOCK <= timelock <= MAX_TIMELOCK:
        raise LightningError('The block to wait for is not valid.')
    number = timelock.to_bytes(timelock.bit_length() // 8 + 1, 'little')
    return b''.join((
        b'\x82\x01\x20\x88',                                    # SIZE 32 EQUALVERIFY
        b'\xa8\x20', payment_hash, b'\x87',                     # SHA256 hash EQUAL
        b'\x63\x21', buyer,                                     # IF buyer
        b'\x67', _push_script_data(number), b'\xb1\x75',        # ELSE timelock CHECKLOCKTIMEVERIFY DROP
        b'\x21', refund, b'\x68\xac',                           # refund ENDIF CHECKSIG
    ))


@dataclass(frozen=True)
class Lock:
    payment_hash: bytes
    buyer: str
    refund: str
    timelock: int


def _read_lock(script):
    """The parts of a lock script. It must be exactly what lock_script makes of them."""
    match = _LOCK.fullmatch(script)
    if match:
        payment_hash, buyer, number, refund = match.groups()
        lock = Lock(payment_hash, buyer.hex(), refund.hex(), int.from_bytes(number[1:], 'little'))
        if lock_script(payment_hash.hex(), lock.buyer, lock.refund, lock.timelock) == script:
            return lock
    raise LightningError('The lock on this trade is not valid.')


def lock_address(script):
    address = check_encode(bytes([_versions()[1]]) + hash160(script))
    return address.decode() if isinstance(address, bytes) else address


def is_lock_address(address):
    try:
        return bool(_address_script(address, is_lock=True))
    except LightningError:
        return False


def _address_script(address, is_lock=False):
    """The output script of an ordinary address, or of a lock, on the network in use."""
    version = _versions()[is_lock]
    try:
        decoded = b58decode_check(str(address))
    except ValueError:
        decoded = b''
    if len(decoded) != 21 or decoded[0] != version:
        raise LightningError('That is not an Evrmore address that can be used on this network.')
    if is_lock:
        return b'\xa9\x14' + decoded[1:] + b'\x87'
    return b'\x76\xa9\x14' + decoded[1:] + b'\x88\xac'


# ---------- Reading transactions ----------

@dataclass
class Transaction:
    version: bytes
    inputs: list        # (txid, index, script, sequence)
    outputs: list       # (sats, script)
    locktime: int

    @classmethod
    def parse(cls, raw_hex):
        try:
            return cls._parse(bytes.fromhex(raw_hex))
        except (ValueError, TypeError, IndexError, struct.error) as exc:
            raise LightningError('The Evrmore node sent a transaction that cannot be read.') from exc

    @classmethod
    def _parse(cls, data):
        at = 0

        def take(size):
            nonlocal at
            if at + size > len(data):
                raise ValueError('The transaction ends too early.')
            at += size
            return data[at - size:at]

        def number(size):
            return int.from_bytes(take(size), 'little')

        def count():
            first = number(1)
            return first if first < 253 else number({253: 2, 254: 4, 255: 8}[first])

        version = take(4)
        witness = data[4] == 0 and data[5] == 1
        if witness:
            take(2)
        inputs = [(take(32)[::-1].hex(), number(4), take(count()), number(4)) for _ in range(count())]
        outputs = [(number(8), take(count())) for _ in range(count())]
        if witness:
            for _ in inputs:
                for _item in range(count()):
                    take(count())
        locktime = number(4)
        if at != len(data):
            raise ValueError('The transaction has bytes left over.')
        return cls(version, inputs, outputs, locktime)

    def serialize(self):
        parts = [self.version, _compact_size(len(self.inputs))]
        for txid, index, script, sequence in self.inputs:
            parts += [bytes.fromhex(txid)[::-1], struct.pack('<I', index), _compact_size(len(script)), script,
                      struct.pack('<I', sequence)]
        parts.append(_compact_size(len(self.outputs)))
        for sats, script in self.outputs:
            parts += [struct.pack('<Q', sats), _compact_size(len(script)), script]
        return b''.join(parts) + struct.pack('<I', self.locktime)

    @property
    def txid(self):
        return _sha256d(self.serialize())[::-1].hex()

    def signature_hash(self, position, script):
        """What a signature on one input covers: all inputs and all outputs."""
        inputs = [
            (txid, index, script if number == position else b'', sequence)
            for number, (txid, index, _script, sequence) in enumerate(self.inputs)
        ]
        plain = Transaction(self.version, inputs, self.outputs, self.locktime)
        return _sha256d(plain.serialize() + struct.pack('<I', SIGHASH_ALL))


def _asset_scripts(address_script, asset, sats):
    """An output holding this much of an asset: as Evrmore writes it, and as evrmorejs does."""
    name = asset.encode('ascii')
    data = b'evrt' + _compact_size(len(name)) + name + struct.pack('<q', sats)
    return [address_script + b'\xc0' + _push_script_data(start + data) + b'\x75' for start in (b'', b'\x13')]


def _pushes(script):
    """The values a script of nothing but values puts down."""
    items, at = [], 0
    while at < len(script):
        size, at = script[at], at + 1
        if size > 0x4e:
            return []
        if size >= 0x4c:
            width = 1 << (size - 0x4c)
            size, at = int.from_bytes(script[at:at + width], 'little'), at + width
        items.append(script[at:at + size])
        at += size
    return items if at == len(script) else []


def _read_transaction(txid):
    """A transaction and its confirmations, or (None, None) when the node does not know it."""
    data = _ask('getrawtransaction', txid, True, absent='no such mempool or blockchain transaction')
    if data is None:
        return None, None
    transaction = Transaction.parse(data['hex'])
    if transaction.txid != txid:
        raise LightningError('The Evrmore node sent a different transaction than the one asked for.')
    return transaction, max(0, int(data.get('confirmations') or 0))


# ---------- What the network knows ----------

def height():
    with _network():
        return int(call('getblockcount'))


def confirmations_needed(sats):
    """How many blocks a trade of this size waits for."""
    return next((blocks for limit, blocks in CONFIRMATIONS if sats <= limit), MOST_CONFIRMATIONS)


def confirmations(txid):
    """Confirmations, 0 while waiting for a block, None when the node does not know the transaction."""
    with _network():
        return _read_transaction(txid)[1]


def check_asset_name(name, shared=False):
    """The asset's name as the network writes it. Special assets are refused."""
    name = normalize_asset_name(name)
    limit = 31 if '#' in name else 30
    if name == 'EVR' or len(name) > limit or not _NAME.fullmatch(name):
        raise LightningError('This asset cannot be sold here. Choose an ordinary asset or a one-of-a-kind item.')
    if shared and '/' in name:
        raise LightningError('Other EvrLight apps cannot show assets with a / in the name. Sell it on this site only.')
    return name


def asset_units(name):
    """The asset's decimal places. Refuses assets that charge a toll, because the lock cannot pay it."""
    return asset_facts(name)[0]


def asset_facts(name):
    """The asset's decimal places, and how many of it exist."""
    name = check_asset_name(name)
    with _network():
        data = coin_data(name)
        if to_sats(data.get('toll_amount') or 0) > 0:
            raise LightningError(f'{name} charges a toll each time it moves, so it cannot be sold for bitcoin here.')
        return int(data.get('units') or 0), Decimal(str(data.get('amount') or 0))


@dataclass(frozen=True)
class Funding:
    """The transaction that put the asset and its EVR on the lock."""

    txid: str
    asset_index: int
    evr_index: int
    evr_sats: int
    confirmations: int


def _asset_sats(quantity):
    if type(quantity) is not int or not 0 < quantity <= MAX_QUANTITY:
        raise LightningError('The amount must be a whole number, 1 or more.')
    return quantity * SATOSHIS


def _match_funding(transaction, address, asset, sats, evr_sats, confirmed=0):
    script = _address_script(address, is_lock=True)
    wanted = _asset_scripts(script, asset, sats)
    assets = [index for index, output in enumerate(transaction.outputs) if output[1] in wanted]
    coins = [
        (output[0], index) for index, output in enumerate(transaction.outputs)
        if output[1] == script and output[0] >= evr_sats
    ]
    if not assets or not coins:
        return None
    value, index = max(coins)
    return Funding(transaction.txid, assets[0], index, value, confirmed)


def find_funding(lock_address, asset, quantity, evr):
    """The transaction holding exactly this much of the asset, and at least this much EVR, on the lock.

    Both must be in one transaction. It is found even after it was collected or taken back.
    """
    asset, sats, evr_sats = check_asset_name(asset), _asset_sats(quantity), to_sats(evr)
    _address_script(lock_address, is_lock=True)
    with _network():
        mined = call('getaddressdeltas', {'addresses': [lock_address], 'assetName': asset}) or []
        pending = call('getaddressmempool', {'addresses': [lock_address]}, True) or []
        txids = [item['txid'] for item in sorted(mined, key=lambda item: int(item['height']))
                 if int(item['satoshis']) == sats]
        # Evrmore 1.1 reports a new asset output that waits for a block with a negative amount.
        txids += [item['txid'] for item in pending
                  if item.get('assetName') == asset and abs(int(item['satoshis'])) == sats
                  and not str(item.get('prevtxid') or '').strip('0')]
        for txid in dict.fromkeys(txids):
            transaction, confirmed = _read_transaction(txid)
            found = transaction and _match_funding(transaction, lock_address, asset, sats, evr_sats, confirmed)
            if found:
                return found
    return None


def read_funding(txid, lock_address, asset, quantity, evr):
    """What this one transaction put on the lock, or None. Others may have put something there too."""
    asset, sats, evr_sats = check_asset_name(asset), _asset_sats(quantity), to_sats(evr)
    with _network():
        transaction, confirmed = _read_transaction(txid)
        return transaction and _match_funding(transaction, lock_address, asset, sats, evr_sats, confirmed)


@dataclass(frozen=True)
class Spend:
    """The transaction that opened the lock. Only the buyer's shows the preimage."""

    txid: str
    confirmations: int
    preimage_hex: str | None


def find_spend(funding):
    """How the lock was opened, or None while both the asset and its EVR are still on it."""
    spends = []
    with _network():
        for index in (funding.asset_index, funding.evr_index):
            spent = _ask('getspentinfo', {'txid': funding.txid, 'index': index}, absent='unable to get spent info')
            if spent:
                spends.append(_read_spend(funding.txid, index, spent['txid']))
            elif not call('gettxout', funding.txid, index, True) and _read_transaction(funding.txid)[0]:
                # Never report an opened lock as closed: the seller would miss the payment.
                raise LightningError(
                    'The Evrmore node cannot say who opened the lock. It must run with spentindex=1.'
                )
    return next((spend for spend in spends if spend.preimage_hex), spends[0] if spends else None)


def check_spent_index(addresses, asset):
    """Refuse to sell while the node keeps no list of who spent what: the seller could not get paid.

    Tried on the coin that paid for the transaction in which the asset arrived.
    """
    key = f'lightning-spent-index-{get_current_network_mode()}'
    if not addresses or cache.get(key):
        return
    with _network():
        held = call('getaddressutxos', {'addresses': addresses, 'assetName': asset}) or []
        transaction = _read_transaction(held[0]['txid'])[0] if held else None
        if transaction is None:
            return
        txid, index = transaction.inputs[0][:2]
        if not _ask('getspentinfo', {'txid': txid, 'index': index}, absent='unable to get spent info'):
            raise LightningError(
                'Selling for bitcoin needs one more setting on the Evrmore node: spentindex=1 in evrmore.conf, '
                'and one start with -reindex.'
            )
    cache.set(key, True, 3600)


def _read_spend(txid, index, spender):
    transaction, confirmed = _read_transaction(spender)
    scripts = [item[2] for item in transaction.inputs if item[:2] == (txid, index)] if transaction else []
    if len(scripts) != 1:
        raise LightningError('The Evrmore node gave conflicting answers. Try again in a moment.')
    pushed = _pushes(scripts[0])
    lock = _read_lock(pushed[-1] if pushed else b'')
    preimage = next((
        item.hex() for item in pushed if len(item) == 32 and hashlib.sha256(item).digest() == lock.payment_hash
    ), None)
    return Spend(spender, confirmed, preimage)


# ---------- Making transactions ----------

@contextmanager
def _building():
    with _network():
        try:
            yield
        except (LightningError, PracticeError, BroadcastBlockedError):
            raise
        except Exception as exc:
            raise LightningError('The transaction could not be made, so nothing was sent. Try again soon.') from exc


def build_funding(user, lock_address, asset, quantity, evr, hold=None):
    """Put an asset and some EVR on the lock, signed but not sent.

    They come from the person's wallet, or from where their offer is held. When the EVR held there
    does not last for this, the wallet adds the rest.
    """
    asset, sats, evr_sats = check_asset_name(asset), _asset_sats(quantity), to_sats(evr)
    _address_script(lock_address, is_lock=True)
    with _building():
        if hold is None:
            source = payer = user_party(user)
            from_source = Decimal(evr)
        else:
            source = payer = vault_party(hold.vault)
            ready, from_source = balance(hold.vault.address, 'EVR'), Decimal(evr)
            if ready < from_source + FEE_ALLOWANCE:
                payer, from_source = user_party(user), min(ready, from_source)
        build = AtomicTransaction(payer)
        build.move(source, lock_address, asset, quantity)
        for party, amount in ((source, from_source), (payer, Decimal(evr) - from_source)):
            if amount:
                build.move(party, lock_address, 'EVR', amount)
        result = build.build()
        transaction = Transaction.parse(result['signed'])
        if transaction.txid != result['txid'] or not _match_funding(transaction, lock_address, asset, sats, evr_sats):
            raise LightningError('The transaction did not match the trade, so it was not sent.')
        return result


def build_collect(funding, asset, quantity, script, lock_privkey, preimage_hex, destination, evr_to=None):
    """The buyer's transaction: everything on the lock goes to destination, and the secret is shown.

    evr_to gets the EVR instead, if given.
    """
    lock = _read_lock(script)
    if hashlib.sha256(_bytes(preimage_hex, 32, 'payment secret')).digest() != lock.payment_hash:
        raise LightningError('That secret does not open this lock.')
    if public_key(lock_privkey) != lock.buyer:
        raise LightningError('That key does not open this lock.')
    return _open_lock(funding, asset, quantity, script, lock_privkey, preimage_hex, destination, evr_to=evr_to)


def build_refund(funding, asset, quantity, script, refund_privkey, timelock, destination):
    """The seller's transaction to take everything back. The network accepts it from block timelock on."""
    lock = _read_lock(script)
    if public_key(refund_privkey) != lock.refund or timelock != lock.timelock:
        raise LightningError('That key does not open this lock.')
    return _open_lock(funding, asset, quantity, script, refund_privkey, NO_PREIMAGE, destination, timelock)


def _open_lock(funding, asset, quantity, script, privkey, preimage, destination, locktime=0, evr_to=None):
    asset, sats = check_asset_name(asset), _asset_sats(quantity)
    target, evr_to = _address_script(destination), evr_to or destination
    evr_target = _address_script(evr_to)
    asset_scripts = _asset_scripts(target, asset, sats)
    sequence = LOCKTIME_SEQUENCE if locktime else MAX_SEQUENCE
    # The EVR first: Evrmore 1.1 refuses some payments that begin with an asset at a lock, see AtomicTransaction.build().
    sources = [(funding.txid, index, b'', sequence) for index in (funding.evr_index, funding.asset_index)]
    # A signature is at most 73 bytes, after which come the preimage and the script.
    unlock_size = 74 + 33 + len(_push_script_data(script))
    size = 10 + len(sources) * (41 + 2 + unlock_size) + sum(9 + len(item) for item in (evr_target, asset_scripts[1]))
    with _building():
        # The asset is worth more than its EVR, so high fees may use up the EVR but never stop this.
        fee = min(_resolve_fee_satoshis(None, 2, 2, tx_size_bytes=size), funding.evr_sats - DUST)
        if fee <= 0:
            raise LightningError('There is not enough EVR on the lock to pay the network fee.')
        evr_sats = funding.evr_sats - fee
        raw = create_raw_transaction(
            [{'txid': txid, 'vout': index, 'sequence': sequence} for txid, index, *_rest in sources],
            [{evr_to: f'{to_amount(evr_sats):f}'}, {destination: {'transfer': {asset: quantity}}}],
        )
        transaction = Transaction.parse(raw)
        coin, *others = transaction.outputs
        if (
            transaction.inputs != sources or transaction.locktime or coin != (evr_sats, evr_target)
            or len(others) != 1 or others[0][0] != 0 or others[0][1] not in asset_scripts
        ):
            raise LightningError('The transaction did not match the trade, so it was not signed.')
        # Set here because Evrmore 1.1 refuses the way create_raw_transaction passes a locktime.
        transaction.locktime = locktime
        transaction.inputs = [
            (txid, index, _unlock(transaction, position, script, privkey, preimage), sequence)
            for position, (txid, index, *_rest) in enumerate(sources)
        ]
        return {'signed': transaction.serialize().hex(), 'txid': transaction.txid}


def _unlock(transaction, position, script, privkey, preimage):
    signature = _private_key(privkey).sign(transaction.signature_hash(position, script), hasher=None)
    return b''.join(
        _push_script_data(item) for item in (signature + bytes([SIGHASH_ALL]), bytes.fromhex(preimage), script)
    )


def submit(signed):
    """Send a signed transaction. Raises what Wallet.rpc.submit_signed_transaction raises."""
    return submit_signed_transaction(signed)
