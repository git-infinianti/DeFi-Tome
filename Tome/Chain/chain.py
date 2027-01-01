"""Atomic Evrmore transactions for the whole site: the Counting House of Quib Frontier, the games, clubs and gifts.

Evrmore has no smart contracts. It has assets, and transactions that several people can
fund at once and that happen completely or not at all. Everything at the Counting House is
one such transaction: coins go one way, and a pool share, a loan ticket or another coin
comes back in the same step.

Works with Evrmore 1.1 and with the 2.0 testnet build, whose assets can carry a toll.

Everything happens on the network that is active (Tome.rpc_client). Requests use the one the
site is on, and records remember theirs in network_mode.
"""
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, Decimal, InvalidOperation

from Tome.rpc_client import (
    RPC,
    BroadcastBlockedError,
    get_current_network_mode,
)
from Settings import coin_supply
from Wallet.asset_names import normalize_asset_name
from Wallet.holder_rules import HolderRefused, check_transfer
from Wallet.models import WalletAddress, WalletProfile
from Wallet.rpc import (
    MAX_TOLL,
    MIN_TOLL,
    _estimate_signed_tx_size_bytes,
    _new_asset_script,
    _resolve_burn_address,
    _resolve_fee_satoshis,
    create_raw_transaction,
    freeze_all_script,
    holder_rule_script,
    sign_raw_transaction,
    signed_transaction_id,
    tag_script,
    toll_for,
    tolls_work,
)

from .models import ChainAction, OutsidePerson

EVR = 'EVR'
SATOSHIS = 100_000_000
DUST = 546
# Mined coins cannot be spent for this many blocks.
COINBASE_MATURITY = 100
MAX_INPUTS_PER_COIN = 100
# Amounts travel to the node as JSON numbers, which are exact up to 2^53.
MAX_EXACT = 2 ** 53

ISSUE_COSTS = {
    'main': ('issue_asset', 500 * SATOSHIS),
    'sub': ('issue_sub_asset', 100 * SATOSHIS),
    'channel': ('issue_msg_channel_asset', 100 * SATOSHIS),
    'unique': ('issue_unique_asset', 5 * SATOSHIS),
    'reissue': ('reissue_or_remint_asset', 100 * SATOSHIS),
    'qualifier': ('issue_qualifier_asset', 1000 * SATOSHIS),
    'sub_qualifier': ('issue_sub_qualifier_asset', 100 * SATOSHIS),
    'restricted': ('issue_restricted_asset', 1500 * SATOSHIS),
    'reissue_restricted': ('reissue_or_remint_asset', 100 * SATOSHIS),
}
# Evrmore 2.0 wants exactly this for a change that makes no more coins, once its rules are active.
CHANGE_COST = 1 * SATOSHIS
REISSUES = ('reissue', 'reissue_restricted')
# What Evrmore destroys for each badge that is put on an address. Taking one away only costs the network fee.
TAG_COST = 10_000_000
# Evrmore has no limit of its own, and this keeps a transaction small.
MAX_TAGS = 50


class ChainError(Exception):
    """Something did not happen. The message is safe to show, and nothing was sent."""


class NodeUnavailable(ChainError):
    """The Evrmore node did not answer."""


# ---------- Amounts ----------

def to_sats(amount):
    return int((Decimal(str(amount)) * SATOSHIS).to_integral_value(rounding=ROUND_DOWN))


def to_amount(sats):
    return (Decimal(int(sats)) / SATOSHIS).quantize(Decimal('0.00000001'))


def parse_amount(value, coin, label='Amount'):
    """Read an amount someone typed. It must fit the coin's decimal places."""
    try:
        amount = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ChainError(f'{label} must be a number.') from exc
    if not amount.is_finite() or amount <= 0:
        raise ChainError(f'{label} must be more than zero.')
    if amount > 21_000_000_000:
        raise ChainError(f'{label} is larger than any Evrmore coin supply.')
    if round_down(amount, coin) != amount:
        places = coin_units(coin)
        raise ChainError(
            f'{coin} only comes in whole numbers.' if places == 0
            else f'{coin} has at most {places} decimal places.'
        )
    return amount


def round_down(amount, coin):
    """The most of a coin that can be sent without going over amount."""
    return Decimal(amount).quantize(Decimal(1).scaleb(-coin_units(coin)), rounding=ROUND_DOWN)


# ---------- Reading the network ----------

def call(method, *args):
    """Call the node, turning a connection problem into one clear message."""
    try:
        return getattr(RPC, method)(*args)
    except BroadcastBlockedError:
        raise
    except Exception as exc:
        raise NodeUnavailable(
            f'The Evrmore network did not answer ({method}). Check that your {get_current_network_mode()} node is running, then try again.'
        ) from exc


def coin_data(coin):
    """What the network knows about an asset. Raises ChainError when it does not exist."""
    if coin == EVR:
        return {'name': EVR, 'units': 8, 'amount': Decimal(21_000_000_000)}
    data = call('getassetdata', coin)
    if not isinstance(data, dict) or not data.get('name'):
        raise ChainError(f'{coin} does not exist on this network yet.')
    return data


def coin_units(coin):
    return int(coin_data(coin).get('units') or 0)


def normalize_coin(value):
    """A coin name someone typed. Only coins that come in amounts can be used here."""
    coin = normalize_asset_name(value)
    if not coin:
        raise ChainError('Choose a coin.')
    if coin != EVR and (coin[0] in '$#' or any(mark in coin for mark in '#~!')):
        raise ChainError('Use EVR or an ordinary coin here. One-of-a-kind items and special assets do not work.')
    coin_data(coin)
    return coin


@dataclass(frozen=True)
class Output:
    """A spendable output of one address."""

    txid: str
    index: int
    address: str
    coin: str
    sats: int
    height: int = 0


def spendable_outputs(addresses, coin):
    """Outputs that can be spent now, including those made since the last block.

    Unconfirmed outputs only count when one of our own transactions made them, because
    another person could still replace theirs.
    """
    addresses = list(addresses)
    if not addresses:
        return []
    request = {'addresses': addresses}
    if coin != EVR:
        request['assetName'] = coin
    confirmed = call('getaddressutxos', request) or []
    pending = call('getaddressmempool', {'addresses': addresses}, True) or []

    # A real prevtxid marks a spend. Evrmore reports new assets with a negative amount too.
    spends = [item for item in pending if str(item.get('prevtxid') or '').strip('0')]
    spent = {(item['prevtxid'], int(item['prevout'])) for item in spends}
    ours = {item['txid'] for item in spends}
    made = [item for item in pending if not str(item.get('prevtxid') or '').strip('0')]
    unknown = {item['txid'] for item in made} - ours
    if unknown:
        ours.update(ChainAction.objects.filter(txid__in=unknown).values_list('txid', flat=True))

    outputs = [
        Output(item['txid'], int(item['outputIndex']), item['address'], coin, int(item['satoshis']), int(item['height']))
        for item in confirmed
    ]
    outputs += [
        Output(item['txid'], int(item['index']), item['address'], coin, abs(int(item['satoshis'])))
        for item in made
        if item['txid'] in ours and (item.get('assetName') or EVR) == coin
    ]
    return sorted(
        (output for output in outputs if output.sats > 0 and (output.txid, output.index) not in spent),
        key=lambda output: (-output.sats, output.txid, output.index),
    )


def balance(addresses, coin):
    """How much of a coin these addresses can spend now."""
    if isinstance(addresses, str):
        addresses = [addresses]
    return to_amount(sum(output.sats for output in spendable_outputs(addresses, coin)))


def outstanding(asset, vault_address):
    """How much of a share or receipt coin is in people's hands.

    The whole supply is made at once and kept in the vault, so the rest is what was handed out.
    """
    supply = Decimal(str(coin_data(asset)['amount']))
    return supply - balance(vault_address, asset)


def confirmations(txid):
    """Confirmations of a transaction, or None when the node does not know it."""
    try:
        data = RPC.getrawtransaction(txid, True)
        return int(data.get('confirmations') or 0)
    except Exception:
        return None


# ---------- Taking part in a transaction ----------

@dataclass(frozen=True)
class Lock:
    """An address whose coins only move when several keys sign (P2SH). Not all of them have to be keys of this site."""

    script: str  # in hex
    needed: int

    @property
    def input_bytes(self):
        """What an input adds beyond that of an ordinary address: a signature is about 73 bytes, and the script itself comes along."""
        return 73 * self.needed + len(self.script) // 2 + 6 - 107


@dataclass(frozen=True)
class Party:
    """Someone whose coins a transaction spends."""

    # Address -> key. The key is None for a person from another copy of the site, who signs there.
    keys: dict = field(repr=False)
    change: str
    # A vault spends everything it has of a coin. Two transactions priced on the same
    # vault balance then always spend the same outputs, so the network accepts only one.
    spend_all: bool = False
    # For an address that needs several signatures: how it is locked. The keys are those that this site has of it.
    lock: Lock | None = None
    # Outputs that are promised to something else, as (txid, index).
    busy: frozenset = frozenset()
    # Outputs to spend before any others, in the same form.
    first: frozenset = frozenset()

    @property
    def addresses(self):
        return list(self.keys)


def _outside_addresses(user):
    """Where the coins of someone from another copy of the site are."""
    return OutsidePerson.objects.filter(
        user=user, network_mode=get_current_network_mode(),
    ).values_list('addresses', flat=True).first() or []


def user_party(user):
    """All addresses of a person's wallet on the active network. Change goes to the main one."""
    wallet = getattr(user, 'user_wallet', None)
    if wallet is None:
        if outside := _outside_addresses(user):
            return Party(keys=dict.fromkeys(outside), change=outside[0])
        raise ChainError('Create a wallet first.')
    network = get_current_network_mode()
    from Listings.dec_service import _primary_address_and_wif
    primary, wif = _primary_address_and_wif(user, network)
    main = WalletProfile.objects.filter(
        wallet=wallet, network_mode=network, is_main=True,
    ).values_list('address__address', flat=True).first()
    keys = {primary: wif}
    for record in WalletAddress.objects.filter(wallet=wallet, network_mode=network):
        if record.wif:
            keys[record.address] = record.wif
    return Party(keys=keys, change=main if main in keys else primary)


def user_addresses(user):
    """The addresses to look at for what a person holds. Never creates a wallet."""
    wallet = getattr(user, 'user_wallet', None)
    if wallet is None:
        return _outside_addresses(user)
    return list(WalletAddress.objects.filter(
        wallet=wallet, network_mode=get_current_network_mode(),
    ).values_list('address', flat=True))


def held_coins(user):
    """The coins in someone's wallet now: (name, amount), EVR first. No owner tokens or one-of-a-kind items."""
    addresses = user_addresses(user)
    if not addresses:
        return []
    held = {
        entry['assetName']: to_amount(entry['balance'])
        for entry in call('getaddressbalance', {'addresses': addresses}, True)
        if entry['balance'] > 0 and not any(mark in entry['assetName'] for mark in '!#~$')
    }
    return sorted(held.items(), key=lambda item: (item[0] != EVR, item[0]))


def vault_party(record):
    if record.network_mode != get_current_network_mode():
        # Real and test coins never meet in one transaction.
        raise ChainError(f'This belongs to {record.network_mode}, and the site is on another network now.')
    return Party(keys={record.address: record.wif}, change=record.address, spend_all=True)


def new_vault():
    """A fresh address of the site's own wallet."""
    from Listings.dec_service import (
        _ensure_external_address,
        _ensure_system_user,
        _ensure_wallet,
        _next_external_index,
    )
    wallet = _ensure_wallet(_ensure_system_user())
    network = get_current_network_mode()
    return _ensure_external_address(wallet, network, _next_external_index(wallet, network))


class AtomicTransaction:
    """Several transfers, and at most one new asset, in one all-or-nothing transaction.

    It can also put badges on addresses, or freeze a members-only coin.

    payer pays the network fee, what it costs to issue an asset, and any tolls.
    """

    def __init__(self, payer):
        self.payer = payer
        self.moves = []
        self.issue = None
        # What it does to addresses or to a whole coin: (script, how the node reads that script).
        self.marks = []
        self.burned = {}
        self.fee = Decimal(0)

    def move(self, sender, to_address, coin, amount, message='', expires=0):
        """Send some of a coin. message is an IPFS hash, which Evrmore stores with the transfer."""
        sats = to_sats(amount)
        if sats <= 0:
            raise ChainError(f'The amount of {coin} is too small.')
        if message and coin == EVR:
            raise ValueError('Only asset transfers can carry a message.')
        self.moves.append((sender, to_address, coin, sats, message, int(expires)))

    def issue_asset(self, kind, name, to_address, *, quantity=1, units=0, metadata_cid='', owner=None,
                    reissuable=None, rule='', toll=0, toll_address=''):
        """Create an asset. owner holds the owner token of the asset it belongs to.

        reissuable: whether more of a main asset or a coin can be made later, and its metadata changed. None follows
        the site's setting for new coins (Settings/coin_supply.py), which is yes unless an admin made new coins fixed.
        Kinds that can never be reissuable (one-of-a-kind items, channels, badges) ignore it.
        rule: who can hold a members-only coin, for the kind 'restricted' (Wallet/holder_rules.py).
        toll: EVR that goes to toll_address each time one coin or item is sent. Only main and sub assets and
        one-of-a-kind items, and only when tolls_work(). Nobody can change it later.
        """
        if self.issue or self.marks:
            raise ValueError('Evrmore allows one kind of new asset per transaction.')
        if toll and (kind not in ('main', 'sub', 'unique') or not MIN_TOLL <= to_sats(toll) <= MAX_TOLL):
            raise ValueError('This asset can\'t have that toll.')
        if kind not in coin_supply.KINDS:
            reissuable = False
        elif reissuable is None:
            reissuable = coin_supply.new_coins_reissuable()
        self.issue = {
            'kind': kind, 'name': name, 'to': to_address, 'quantity': quantity, 'units': units, 'cid': metadata_cid,
            'reissuable': bool(reissuable), 'rule': rule, 'toll': Decimal(str(toll or 0)), 'toll_address': toll_address,
        }
        if kind == 'sub_qualifier':
            # Whoever holds the badge can make badges under it.
            self.move(owner, owner.change, name.partition('/')[0], 1)
        elif kind == 'restricted':
            self.move(owner, owner.change, f'{name[1:]}!', 1)
        elif kind not in ('main', 'qualifier'):
            token = f'{name.partition("/")[0].partition("#")[0].partition("~")[0]}!'
            self.move(owner, owner.change, token, 1)

    def reissue_asset(self, name, to_address, quantity, *, owner, metadata_cid='', reissuable=True, rule=''):
        """Make more of an asset, or none and only change what follows.

        rule: for a members-only coin, who can hold it from now on. Always needed, also when it stays the same.

        owner holds its owner token. metadata_cid replaces the metadata, and empty keeps it.
        reissuable: False means that nobody can ever make more again.
        """
        if self.issue or self.marks:
            raise ValueError('Evrmore allows one kind of new asset per transaction.')
        is_restricted = name.startswith('$')
        if is_restricted and not rule:
            raise ValueError('A members-only coin needs its rule again.')
        self.issue = {
            'kind': 'reissue_restricted' if is_restricted else 'reissue', 'rule': rule, 'name': name, 'to': to_address, 'quantity': quantity, 'cid': metadata_cid,
            'reissuable': bool(reissuable),
        }
        self.move(owner, owner.change, f'{name.lstrip("$")}!', 1)

    def tag(self, holder, badge, addresses, *, remove=False, message=''):
        """Put a badge (#NAME) on addresses, or take it away. holder has the badge itself, and keeps it.

        The network refuses to add one that is there already, or to take away one that is not.
        message: an IPFS hash that goes with the badge as it goes back to its holder, such as the proof of why it was given.
        """
        addresses = list(dict.fromkeys(addresses))
        if self.issue or self.marks:
            raise ValueError('Do one thing with badges at a time.')
        if not badge.startswith('#') or not 0 < len(addresses) <= MAX_TAGS:
            raise ChainError(f'Choose between 1 and {MAX_TAGS} addresses.')
        for address in addresses:
            self.marks.append((tag_script(address, badge, not remove), {
                'asset_name': badge, 'qualifier_type': 'removing qualifier' if remove else 'adding qualifier',
                'address': address,
            }))
        if not remove:
            self.burned = {'add_null_qualifier_tag': TAG_COST * len(addresses)}
        self.move(holder, holder.change, badge, 1, message=message)

    def freeze(self, owner, coin, addresses=None, *, end=False):
        """Freeze a members-only coin at some addresses, or everywhere when there are none. owner holds NAME!."""
        if self.issue or self.marks or not coin.startswith('$'):
            raise ValueError('Freeze one members-only coin at a time.')
        for address in dict.fromkeys(addresses or []):
            self.marks.append((tag_script(address, coin, not end), {
                'asset_name': coin, 'restricted_type': 'unfreezing address' if end else 'freezing address',
                'address': address,
            }))
        if not self.marks:
            self.marks.append((freeze_all_script(coin, not end), {
                'restricted_name': coin, 'restricted_type': 'unfreezing' if end else 'freezing',
                'address': 'all addresses',
            }))
        self.move(owner, owner.change, f'{coin[1:]}!', 1)

    # ---------- Building ----------

    def _collect(self):
        """Pick the outputs to spend for every coin except the payer's EVR."""
        needs = {}
        parties = {}
        for sender, _to, coin, sats, _message, _expires in self.moves:
            key = (id(sender), coin)
            parties[key] = sender
            needs[key] = needs.get(key, 0) + sats
        picked = {}
        for key, sats in needs.items():
            party, coin = parties[key], key[1]
            if party is self.payer and coin == EVR:
                continue
            picked[key] = (party, coin, sats, self._pick(party, coin, sats))
        return picked, needs.get((id(self.payer), EVR), 0)

    def _pick(self, party, coin, sats):
        chosen, total = [], 0
        outputs = spendable_outputs(party.addresses, coin)
        if party.first:
            outputs.sort(key=lambda output: (output.txid, output.index) not in party.first)
        for output in outputs:
            if (total >= sats and not party.spend_all) or len(chosen) >= MAX_INPUTS_PER_COIN:
                break
            if (output.txid, output.index) in party.busy or coin == EVR and self._is_immature(output):
                continue
            chosen.append(output)
            total += output.sats
        if total < sats:
            raise ChainError(self._shortage(party, coin, sats, total))
        return chosen

    def _shortage(self, party, coin, sats, total):
        needed, has = (f'{to_amount(value).normalize():f}' for value in (sats, total))
        if party is self.payer:
            return f'You need {needed} {coin} for this, including network costs, and have {has} {coin} ready to spend.'
        return f'There is not enough {coin} available right now: {needed} needed, {has} available.'

    def _is_immature(self, output):
        if not output.height:
            return False
        if not hasattr(self, '_height'):
            self._height = int(call('getblockcount'))
        if self._height - output.height + 1 >= COINBASE_MATURITY:
            return False
        source = call('getrawtransaction', output.txid, True)
        return bool(source['vin'] and source['vin'][0].get('coinbase'))

    def _tolls(self, transfers, inputs):
        """EVR due to toll addresses. Assets on Evrmore 1.1 never have a toll."""
        due = {}
        burn = None
        for coin in {coin for _address, coin, *_rest in transfers if coin != EVR and not coin.endswith('!')}:
            data = coin_data(coin)
            toll = to_sats(data.get('toll_amount') or 0)
            if toll <= 0:
                continue
            burn = burn or _resolve_burn_address('global_burn_address')
            for address, name, sats, *_rest in transfers:
                if name != coin or address == burn:
                    continue
                before = sum(item.sats for item in inputs if item.coin == coin and item.address == address)
                if sats > before:
                    target = data['toll_address']
                    due[target] = due.get(target, 0) + toll_for(sats - before, toll)
        return due

    def build(self):
        """Create and sign the transaction, and check that it does exactly what was asked.

        When someone from another copy takes part, it is not signed. Then 'raw' and the 'keys' to sign it with
        here come back instead of 'signed' and 'txid'. The same when coins at a Lock move: see sign_part().
        """
        locks = {address: sender.lock for sender, *_rest in self.moves if sender.lock for address in sender.keys}
        picked, payer_evr = self._collect()
        inputs, transfers = [], []
        for key, (party, coin, needed, outputs) in list(picked.items()):
            change = sum(output.sats for output in outputs) - needed
            if coin == EVR and 0 < change < DUST and not party.spend_all:
                # EVR change under dust can't go back. Take one more piece, so that what comes back is enough.
                try:
                    outputs = self._pick(party, coin, needed + DUST)
                except ChainError as exc:
                    raise ChainError(_too_little(party.change)) from exc
                picked[key] = (party, coin, needed, outputs)
                change = sum(output.sats for output in outputs) - needed
            inputs += outputs
            if change:
                # Back to the output it came from, so that no toll is due on change.
                target = party.change if party.spend_all or coin == EVR else outputs[-1].address
                transfers.append((target, coin, change, '', 0))
        for _sender, address, coin, sats, message, expires in self.moves:
            transfers.append((address, coin, sats, message, expires))

        self._check_dust(transfers, {party.change for party, *_rest in picked.values()})

        for address, sats in self._tolls(transfers, inputs).items():
            transfers.append((address, EVR, sats, '', 0))
            payer_evr += sats
        if self.issue:
            burn_key, cost = ISSUE_COSTS[self.issue['kind']]
            if self.issue['kind'] in REISSUES and not self.issue['quantity'] and tolls_work():
                cost = CHANGE_COST
            transfers.append((_resolve_burn_address(burn_key), EVR, cost, '', 0))
            payer_evr += cost
        for burn_key, cost in self.burned.items():
            transfers.append((_resolve_burn_address(burn_key), EVR, cost, '', 0))
            payer_evr += cost
        self._check_holders(inputs, transfers)

        fee = _resolve_fee_satoshis(None, len(inputs) + 1, len(transfers) + 2 + len(self.marks))
        for _attempt in range(6):
            funding = self._pick(self.payer, EVR, payer_evr + fee)
            change = sum(output.sats for output in funding) - payer_evr - fee
            final = [*transfers, (self.payer.change, EVR, change, '', 0)] if change >= DUST else transfers
            # Evrmore 1.1 reads a value that was never set when the first thing a payment spends is an asset at a Lock, and then refuses it
            # now and then ("bad-txns-nonstandard-inputs"). Behind an ordinary output of the payer it never does.
            spent = [*funding, *inputs] if locks else [*inputs, *funding]
            raw = create_raw_transaction(
                [{'txid': output.txid, 'vout': output.index} for output in spent], self._outputs(final),
            )
            needed = _resolve_fee_satoshis(
                None, len(spent), len(final), tx_size_bytes=_estimate_signed_tx_size_bytes(raw, len(spent))
                + sum(locks[output.address].input_bytes for output in spent if output.address in locks),
            )
            if needed <= fee:
                break
            fee = needed
        else:
            raise ChainError('The network fee could not be worked out. Try again in a moment.')

        self._verify(raw, spent, final)
        self.fee = to_amount(sum(o.sats for o in spent if o.coin == EVR) - sum(t[2] for t in final if t[1] == EVR))
        keys = {}
        for party in [self.payer, *(sender for sender, *_rest in self.moves)]:
            keys.update(party.keys)
        if None in self.payer.keys.values():
            # Whatever they say is theirs, they have to sign for. It is never signed here.
            keys.update(self.payer.keys)
        used = sorted({output.address for output in spent})
        if any(keys[address] is None or address in locks for address in used):
            return {'raw': raw, 'keys': [keys[address] for address in used if keys[address]], 'fee': self.fee}
        signed = sign_raw_transaction(raw, wif_keys=[keys[address] for address in used])
        return {'signed': signed, 'txid': signed_transaction_id(signed), 'fee': self.fee}

    @staticmethod
    def _check_dust(transfers, changes):
        """Evrmore refuses an EVR output under 546 satoshis, so no payout and no sender's change may be one.

        The payer's own change is not in transfers yet: under dust it becomes part of the network fee, which the payer pays anyway.
        """
        evr = {}
        for address, coin, sats, *_rest in transfers:
            if coin == EVR:
                evr[address] = evr.get(address, 0) + sats
        for address, sats in sorted(evr.items()):
            if 0 < sats < DUST:
                if address in changes:
                    raise ChainError(_too_little(address))
                raise ChainError(
                    f'This is too small: {to_amount(sats).normalize():f} EVR to one address is less than the network passes on '
                    f'({to_amount(DUST).normalize():f} EVR).'
                )

    def _check_holders(self, inputs, transfers):
        """Say in time who can't receive a members-only coin."""
        senders = {}
        for output in inputs:
            senders.setdefault(output.coin, output.address)
        try:
            for address, coin, *_rest in transfers:
                check_transfer(coin, senders.get(coin), address)
        except HolderRefused as exc:
            raise ChainError(str(exc)) from exc

    def _outputs(self, transfers):
        coins, assets = {}, []
        for address, coin, sats, message, expires in transfers:
            if coin == EVR:
                coins[address] = coins.get(address, 0) + sats
            elif message:
                assets.append({address: {'transferwithmessage': {
                    coin: sats / SATOSHIS, 'message': message, 'expire_time': expires,
                }}})
            else:
                assets += [{address: {'transfer': {coin: part}}} for part in _exact_parts(sats)]
        outputs = [{address: f'{to_amount(sats):f}'} for address, sats in coins.items()] + assets
        # The address only holds the place of the script.
        outputs += [{self.payer.change: {'_script': script}} for script, _meaning in self._all_marks()]
        if self.issue:
            if self.issue.get('toll'):
                self._add_owner_token(outputs)
            # Evrmore looks for the new asset in the last output.
            outputs.append({self.issue['to']: self._issue_payload()})
        return outputs

    def _all_marks(self):
        rule = self.issue and self.issue['rule']
        return [*self.marks, *([(holder_rule_script(rule), {'verifier_string': rule})] if rule else [])]

    def _add_owner_token(self, outputs):
        if self.issue['kind'] in ('main', 'sub'):
            outputs.append({self.issue['to']: {'_new_owner_token': self.issue['name']}})

    def _issue_payload(self):
        issue = self.issue
        if issue['kind'] in REISSUES:
            return {'_reissue_asset': {
                'asset_name': issue['name'], 'asset_quantity': issue['quantity'],
                'reissuable': issue['reissuable'], 'ipfs_hash': issue['cid'],
            }}
        payload = {
            'asset_name': issue['name'],
            'asset_quantity': issue['quantity'],
            'units': issue['units'],
            'reissuable': int(issue['reissuable']),
            'has_ipfs': int(bool(issue['cid'])),
        }
        if issue['cid']:
            payload['ipfs_hash'] = issue['cid']
        if issue['reissuable']:
            # Evrmore 2.0 asks about this apart. Evrmore 1.1 does not mind.
            payload['remintable'] = 1
        if issue['toll']:
            # The node's own commands can't do this, so the output is written here.
            payload |= {'toll_amount': issue['toll'], 'toll_address': issue['toll_address']}
        # Evrmore 2.0 refuses 'issue' for one-of-a-kind assets and channels ("remintable must be 0"),
        # and 'issue_unique' would hand the owner token to the buyer. For those two the output
        # is written here, in the format that both versions accept. So are badges and members-only coins.
        return {'issue' if issue['kind'] in ('main', 'sub') and not issue['toll'] else '_issue_new_asset': payload}

    def _verify(self, raw, spent, transfers):
        """Compare the node's reading of the transaction with what was asked, before signing."""
        decoded = call('decoderawtransaction', raw)
        marks = []
        wanted, found = {}, {}
        for address, coin, sats, *_rest in transfers:
            wanted[address, coin] = wanted.get((address, coin), 0) + sats
        if self.issue:
            issue = self.issue
            wanted[issue['to'], issue['name']] = to_sats(issue['quantity'])
            if issue['kind'] in ('main', 'sub'):
                wanted[issue['to'], f'{issue["name"]}!'] = SATOSHIS
        for output in decoded['vout']:
            script = output['scriptPubKey']
            if script['type'] == 'nullassetdata':
                # Evrmore 1.1 explains the ones about an address, and only names the type of the others.
                marks.append((script['hex'], script.get('asset_data')))
                continue
            address = (script.get('addresses') or [None])[0]
            asset = script.get('asset')
            if asset:
                coin, sats = asset['name'], to_sats(asset.get('amount', 1))
            else:
                coin, sats = EVR, to_sats(output['value'])
            found[address, coin] = found.get((address, coin), 0) + sats
            if asset and self.issue and coin == self.issue['name']:
                self._verify_issue(asset, script['hex'])
        sources = {(item['txid'], int(item['vout'])) for item in decoded['vin']}
        expected = {script.hex(): meaning for script, meaning in self._all_marks()}
        has_marks = sorted(script for script, _meaning in marks) == sorted(expected) and all(
            meaning in (None, expected[script]) for script, meaning in marks
        )
        if not has_marks or found != wanted or sources != {(output.txid, output.index) for output in spent}:
            raise ChainError('The transaction did not match what you asked for, so it was not signed.')

    def _verify_issue(self, asset, script):
        """Whether more can be made, and the metadata, where they can still change or just did."""
        issue = self.issue
        # The node does not say what the toll is before the asset exists, so the output itself is compared.
        if issue.get('toll') and script != _new_asset_script(issue['to'], self._issue_payload()['_issue_new_asset']).hex():
            raise ChainError('The transaction did not match what you asked for, so it was not signed.')
        if issue['kind'] not in REISSUES and not issue['reissuable']:
            return
        if (bool(asset.get('reissuable')), asset.get('ipfs_hash') or '') != (issue['reissuable'], issue['cid']):
            raise ChainError('The transaction did not match what you asked for, so it was not signed.')


def _too_little(address):
    return (
        f'This would leave too little EVR at {address}: less than {to_amount(DUST).normalize():f} EVR, which the network does not '
        'accept. Use an amount that leaves more behind, or takes all of it.'
    )


def locked_inputs(raw, address, lock):
    """What the node has to know about the inputs of a transaction that come from an address with a lock."""
    found = []
    for item in call('decoderawtransaction', raw)['vin']:
        output = call('getrawtransaction', item['txid'], True)['vout'][int(item['vout'])]['scriptPubKey']
        if address in (output.get('addresses') or []):
            found.append({
                'txid': item['txid'], 'vout': int(item['vout']), 'scriptPubKey': output['hex'], 'redeemScript': lock.script, 'amount': 0,
            })
    return found


def sign_part(raw, keys, address, lock):
    """Sign what these keys can. Returns (hex, whether nothing is missing)."""
    signed = call('signrawtransaction', raw, locked_inputs(raw, address, lock), list(keys), 'ALL')
    return signed['hex'], bool(signed.get('complete'))


def _exact_parts(sats):
    """An asset amount as JSON numbers that keep every digit."""
    if sats < MAX_EXACT:
        return [sats // SATOSHIS if sats % SATOSHIS == 0 else sats / SATOSHIS]
    whole, rest = divmod(sats, SATOSHIS)
    return [whole, *([rest / SATOSHIS] if rest else [])]


# ---------- Explaining a refusal ----------

_REASONS = (
    ('asset-not-exist', 'That asset is not in a block yet. Wait for the next block (about a minute) and try again.'),
    ('too-long-mempool-chain', 'Too much has happened here since the last block. Wait about a minute and try again.'),
    ('mempool-conflict', 'Someone else was just ahead of you, so the numbers changed. Look again and retry.'),
    ('missing inputs', 'Someone else was just ahead of you, so the numbers changed. Look again and retry.'),
    ('missingorspent', 'Someone else was just ahead of you, so the numbers changed. Look again and retry.'),
    ('premature-spend', 'Mined coins can only be spent after 100 blocks.'),
    ('add-qualifier-when-already', 'One of these addresses has that badge already.'),
    ('removing-qualifier-when-not', 'One of these addresses does not have that badge.'),
    ('freeze-address-when-already', 'It is frozen at that address already.'),
    ('unfreeze-address-when-not', 'It is not frozen at that address.'),
    ('global-freeze-when-already', 'That coin is paused already.'),
    ('global-unfreeze-when-not', 'That coin is not paused.'),
    ('globally-restricted', 'The creator of that coin has paused it, so nobody can send it right now.'),
    ('from-frozen-address', 'The creator of that coin has frozen it at the address that would send it.'),
    ('failed-verification', 'The coin has to go to someone who passes its own rule. Give that person the badge first.'),
    ('non-issued-qualifier', 'One of the badges in that rule does not exist on this network yet.'),
    ('insufficient-toll', 'The toll on this asset changed. Try again in a moment.'),
)


def explain(exc):
    """A message for people about why a transaction was not sent."""
    if isinstance(exc, (ChainError, BroadcastBlockedError)):
        return str(exc)
    text = str(exc).lower()
    for reason, message in _REASONS:
        if reason in text:
            return message
    return 'The Evrmore network did not accept this, so nothing was sent. Try again in a moment.'
