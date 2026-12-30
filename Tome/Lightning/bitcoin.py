"""Bitcoin in a person's own wallet: test bitcoin on testnet, and real bitcoin on mainnet.

The address comes from the same recovery words as the Evrmore wallet, on the standard path for
Bitcoin or its test networks (BIP84). The site's Lightning node watches it. Transactions are made and
signed here, so the node never has the key, and it only passes them on.
"""
import hashlib
import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from base58 import b58decode_check
from coincurve import PrivateKey
from django.core.cache import cache
from hdwallet import HDWallet
from hdwallet.crypto import hash160
from hdwallet.cryptocurrencies import Bitcoin
from hdwallet.derivations import CHANGES, BIP84Derivation
from hdwallet.hds import BIP84HD
from hdwallet.libs.bech32 import CHARSET, bech32_hrp_expand, bech32_polymod, convertbits
from hdwallet.mnemonics import BIP39Mnemonic

from Tome.rpc_client import get_current_network_mode
from Wallet.rpc import _compact_size
from Wallet.wallet import Wallet

from . import lnd
from .errors import LightningError
from .models import BitcoinAddress

logger = logging.getLogger(__name__)

# Every Bitcoin test network uses coin type 1 and the same first bytes in old addresses.
COIN_TYPE, TEST_COIN_TYPE = 0, 1
VERSIONS, TEST_VERSIONS = (0, 5), (111, 196)
BECH32, BECH32M = 1, 0x2bc830a3
SIGHASH_ALL = 1
# Sats per virtual byte. Test networks are rarely busy, and a node without a source guesses far too much there.
TEST_FEE_RATE = 2
# On mainnet the node says what it takes to be in a block within about an hour. Never less than the lowest
# that is passed on for certain, and above the highest we rather wait than let someone pay it unawares.
FEE_BLOCKS = 6
LOWEST_FEE_RATE, HIGHEST_FEE_RATE = 2, 200
# Virtual bytes of the usual payment: one coin in, the payment and the change out.
USUAL_SIZE = 141
# The network does not pass on outputs smaller than this. The limit differs a little per kind of address.
DUST = 546
MAX_INPUTS = 200
MAX_HISTORY = 25
WATCH_AGAIN_SECONDS = 3600
FAUCETS = {
    'signet': (
        'https://faucet.coinbin.org', 'https://signet257.bublina.eu.org', 'https://signetfaucet.com',
    ),
    'testnet4': ('https://mempool.space/testnet4/faucet', 'https://coinfaucet.eu/en/btc-testnet4/'),
    'testnet': ('https://coinfaucet.eu/en/btc-testnet/',),
}
EXPLORERS = {'mainnet': 'https://mempool.space/tx/', **{name: f'https://mempool.space/{name}/tx/' for name in FAUCETS}}


class PaymentUncertain(LightningError):
    """The node did not say whether it passed the transaction on."""


# ---------- Address and key ----------

def _hrp(network):
    return {'mainnet': 'bc', 'regtest': 'bcrt'}.get(network, 'tb')


def derive(user, network):
    """The address on a Bitcoin network and its secret key, from the words of the person's wallet."""
    is_real = network in lnd.REAL_NETWORKS
    if not is_real and network not in lnd.TEST_NETWORKS:
        raise LightningError('This Bitcoin network is not known.')
    stored = getattr(user, 'user_wallet', None)
    if stored is None:
        raise LightningError('Create a wallet first.')
    account = HDWallet(
        Bitcoin, hd=BIP84HD, network=network if is_real or network == 'regtest' else 'testnet',
        passphrase=stored.passphrase,
    ).from_mnemonic(BIP39Mnemonic(Wallet(stored.entropy).get_mnemonic())).from_derivation(
        BIP84Derivation(coin_type=COIN_TYPE if is_real else TEST_COIN_TYPE, account=0, change=CHANGES.EXTERNAL_CHAIN, address=0),
    )
    if not account.address().startswith(_hrp(network) + '1'):
        raise LightningError('The address could not be made.')
    return account.address(), PrivateKey(bytes.fromhex(account.private_key()))


def output_script(address, network):
    """The output script of an address. Refuses anything that is not on this kind of network."""
    is_real = network in lnd.REAL_NETWORKS
    script = _segwit_script(address, _hrp(network)) or _old_script(address, VERSIONS if is_real else TEST_VERSIONS)
    if not script:
        raise LightningError(f'That is not a Bitcoin {"" if is_real else "test "}address. On this network they '
                             f'usually start with {_hrp(network)}1.')
    return script


def _segwit_script(address, hrp):
    if address not in (address.lower(), address.upper()) or len(address) > 90:
        return None
    start, _, rest = address.lower().rpartition('1')
    if start != hrp or len(rest) < 7 or not set(rest) <= set(CHARSET):
        return None
    values = [CHARSET.index(letter) for letter in rest]
    version, program = values[0], convertbits(values[1:-6], 5, 8, False)
    checksum = bech32_polymod(bech32_hrp_expand(hrp) + values)
    if program is None or version > 16 or checksum != (BECH32M if version else BECH32):
        return None
    if not 2 <= len(program) <= 40 or (version == 0 and len(program) not in (20, 32)):
        return None
    return bytes([0x50 + version if version else 0, len(program)]) + bytes(program)


def _old_script(address, versions):
    try:
        decoded = b58decode_check(address)
    except ValueError:
        return None
    if len(decoded) != 21:
        return None
    if decoded[0] == versions[0]:
        return b'\x76\xa9\x14' + decoded[1:] + b'\x88\xac'
    if decoded[0] == versions[1]:
        return b'\xa9\x14' + decoded[1:] + b'\x87'
    return None


# ---------- What is there ----------

def is_available():
    """Whether the site has a Lightning node for the bitcoin of the network in use."""
    return bool(lnd.site_setting('URL') and lnd.site_setting('WALLET_MACAROON'))


def _node():
    node = lnd.wallet_node()
    if node is None:
        raise LightningError('Bitcoin is not switched on for this site yet.')
    info = node.info()
    lnd.check_network(info)
    return node, info


def _watched(user, node, network):
    """The person's address and key. The node follows the address before anyone gets to see it."""
    address, key = derive(user, network)
    network_mode = get_current_network_mode()
    seen = f'bitcoin-watched-{node.host}-{node.port}-{address}'
    if not cache.get(seen):
        # Asked again now and then, because a node restored from its words forgets it.
        node.watch(key.public_key.format())
        BitcoinAddress.objects.update_or_create(user=user, network_mode=network_mode, defaults={'address': address})
        cache.set(seen, True, WATCH_AGAIN_SECONDS)
    return address, key


@dataclass(frozen=True)
class Overview:
    address: str
    network: str
    is_synced: bool
    ready_sats: int       # can be sent now
    coming_sats: int      # waits for a block


def overview(user):
    node, info = _node()
    address, _key = _watched(user, node, info.network)
    coins = node.coins(address)
    ready = sum(coin.sats for coin in coins if coin.confirmations)
    total = sum(coin.sats for coin in coins)
    BitcoinAddress.objects.filter(user=user, address=address).exclude(sats=total).update(sats=total)
    return Overview(address, info.network, info.synced, ready, total - ready)


def history(user):
    """The newest payments in and out. Sats are negative when sent, and then include the fee."""
    node, info = _node()
    address, _key = _watched(user, node, info.network)
    received, rows = {}, []
    try:
        transactions = node.transactions()
        for item in transactions:
            for output in item['output_details']:
                if output['address'] == address:
                    received[f'{item["tx_hash"]}:{int(output["output_index"])}'] = int(output['amount'])
        for item in transactions:
            change = sum(received.get(f'{item["tx_hash"]}:{int(output["output_index"])}', 0)
                         for output in item['output_details'])
            spent = sum(received.get(source['outpoint'], 0) for source in item['previous_outpoints'])
            if change or spent:
                rows.append({
                    'txid': item['tx_hash'], 'sats': change - spent, 'shown': abs(change - spent),
                    'confirmations': int(item['num_confirmations']),
                    'at': datetime.fromtimestamp(int(item['time_stamp']), tz=UTC),
                })
    except (KeyError, TypeError, ValueError, OverflowError, OSError) as exc:
        raise lnd.LndUnavailable('The Lightning node sent an answer that cannot be used.') from exc
    rows.sort(key=lambda row: (row['confirmations'], -row['at'].timestamp()))
    return rows[:MAX_HISTORY]


# ---------- Sending ----------

def fee_rate(node, network):
    """What a payment costs right now, in sats per virtual byte."""
    if network not in lnd.REAL_NETWORKS:
        return TEST_FEE_RATE
    rate = max(node.fee_rate(FEE_BLOCKS), LOWEST_FEE_RATE)
    if rate > HIGHEST_FEE_RATE:
        raise LightningError(
            f'Bitcoin network fees are unusually high right now ({rate} sats per byte), so nothing is sent. '
            'Try again later.'
        )
    return rate


def current_fee_rate():
    node, info = _node()
    return fee_rate(node, info.network)


def _fee(rate, inputs, *scripts):
    # A signed input counts for 68 virtual bytes, and the rest of the transaction for 11.
    return rate * (11 + 68 * inputs + sum(9 + len(script) for script in scripts))


def node_funds(user):
    """For staff: what the site's node has for opening channels, and its room to receive, or None."""
    return _node()[0].funds() if user.is_staff else None


def _choose(coins, sats, target, home, rate):
    """Coins that pay for sats and the fee, and the change. All coins when sats is None."""
    coins = sorted(coins, key=lambda coin: -coin.sats)[:MAX_INPUTS]
    total = 0
    if sats is None:
        total, fee = sum(coin.sats for coin in coins), _fee(rate, len(coins), target)
        if total - fee < DUST:
            raise LightningError('There is not enough bitcoin here to pay the network fee.')
        return coins, total - fee, 0
    for count, coin in enumerate(coins, 1):
        total += coin.sats
        change = total - sats - _fee(rate, count, target, home)
        if change >= DUST:
            return coins[:count], sats, change
        if total >= sats + _fee(rate, count, target):
            # Too little for an output of its own, so it goes to the fee.
            return coins[:count], sats, 0
    available = max(0, total - _fee(rate, len(coins), target)) if coins else 0
    raise LightningError(f'With the network fee, you can send up to {available:,} sats right now.')


def _number(value, size):
    return value.to_bytes(size, 'little')


def _sha256d(data):
    return hashlib.sha256(hashlib.sha256(data).digest()).digest()


def _signed(coins, outputs, key):
    """A transaction that spends coins on our own address, and its id."""
    public_key = key.public_key.format()
    spends = [bytes.fromhex(coin.txid)[::-1] + _number(coin.index, 4) for coin in coins]
    # Allows a higher fee later, if a wallet with the same words wants that.
    sequence = _number(0xfffffffd, 4)
    paid = b''.join(_number(sats, 8) + _compact_size(len(script)) + script for sats, script in outputs)
    version, locktime = _number(2, 4), _number(0, 4)
    code = b'\x19\x76\xa9\x14' + hash160(public_key) + b'\x88\xac'
    # BIP143: each signature covers all inputs and outputs, and the amount of its own input.
    before = version + _sha256d(b''.join(spends)) + _sha256d(sequence * len(spends))
    after = sequence + _sha256d(paid) + locktime + _number(SIGHASH_ALL, 4)
    witness = b''
    for coin, spend in zip(coins, spends):
        digest = _sha256d(before + spend + code + _number(coin.sats, 8) + after)
        signature = key.sign(digest, hasher=None) + bytes([SIGHASH_ALL])
        witness += b'\x02' + _compact_size(len(signature)) + signature + b'\x21' + public_key
    body = (
        _compact_size(len(spends)) + b''.join(spend + b'\x00' + sequence for spend in spends)
        + _compact_size(len(outputs)) + paid
    )
    return version + b'\x00\x01' + body + witness + locktime, _sha256d(version + body + locktime)[::-1].hex()


def read_transaction(raw):
    """The id and the outputs, as (sats, script), of a signed transaction with SegWit coins."""
    place = 6

    def take(size):
        nonlocal place
        part = raw[place:place + size]
        if len(part) != size:
            raise LightningError('The node made a transaction that cannot be read.')
        place += size
        return part

    def count():
        first = take(1)[0]
        return first if first < 253 else int.from_bytes(take(2 ** (first - 252)), 'little')

    if raw[4:6] != b'\x00\x01':
        raise LightningError('The node made a transaction that cannot be read.')
    for _input in range(count()):
        take(36)
        take(count() + 4)
    outputs = []
    for _output in range(count()):
        sats = int.from_bytes(take(8), 'little')
        outputs.append((sats, take(count())))
    return _sha256d(raw[:4] + raw[6:place] + raw[-4:])[::-1].hex(), outputs


def send(user, address, sats, agreed_rate=None):
    """Send bitcoin, or everything when sats is None. Returns the transaction id and the sats that arrive.

    agreed_rate: the fee rate they were shown. Nothing is sent when it has gone up since.
    """
    node, info = _node()
    return _send(user, node, info, address, sats, agreed_rate)


def send_to_node(user, sats, agreed_rate=None):
    """Move bitcoin to the site's Lightning node, which needs it to open channels."""
    if not user.is_staff:
        raise LightningError('Only staff accounts use the Lightning node of this site.')
    node, info = _node()
    return _send(user, node, info, node.deposit_address(), sats, agreed_rate)


def _send(user, node, info, address, sats, agreed_rate):
    lnd.check_sending()
    if not info.synced:
        raise LightningError('The node is still catching up with the Bitcoin network. Try again when it is done.')
    target = output_script(address, info.network)
    if sats is not None and sats < DUST:
        raise LightningError(f'Send at least {DUST} sats.')
    rate = fee_rate(node, info.network)
    if agreed_rate is not None and rate > agreed_rate:
        raise LightningError(f'The network fee has gone up to {rate} sats per byte. Look at it and try again.')
    own, key = _watched(user, node, info.network)
    if address.lower() == own.lower():
        raise LightningError('That is your own address.')
    home = output_script(own, info.network)
    ready = [coin for coin in node.coins(own) if coin.confirmations]
    coins, arrives, change = _choose(ready, sats, target, home, rate)
    raw, txid = _signed(coins, [(arrives, target), *([(change, home)] if change else [])], key)
    try:
        node.publish(raw)
    except lnd.LndRefused as exc:
        logger.warning('A bitcoin payment of user_id=%s was refused: %s', user.pk, exc.detail)
        raise LightningError('The Bitcoin network did not accept this payment, so nothing was sent.') from exc
    except lnd.LndUnavailable as exc:
        raise PaymentUncertain(
            f'We could not see whether this payment went out. Look at the history below before you try again. '
            f'Transaction ID: {txid}'
        ) from exc
    return txid, arrives
