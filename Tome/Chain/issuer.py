"""The main asset of the site (MainAsset), that the Counting House and the new coins of games belong to.

Shares, receipts, loan tickets, certificates and price channels are all issued under one
main asset, so anyone can see where they come from. The site's wallet holds its owner token.
"""
import re
import secrets
from dataclasses import replace
from decimal import Decimal

from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Tome.rpc_client import get_current_network_mode
from Wallet.rpc import tolls_work

from . import asset_guide, ledger
from .actions import perform, undo_for
from .chain import (
    CHANGE_COST,
    ISSUE_COSTS,
    AtomicTransaction,
    ChainError,
    NodeUnavailable,
    balance,
    call,
    coin_data,
    new_vault,
    parse_amount,
    to_sats,
    user_addresses,
    user_party,
    vault_party,
)
from .models import ChainAction, MainAsset

# Leaves room for names such as ROOT#LOAN-1A2B3C4D within Evrmore's 31 characters.
ROOT_NAME = re.compile(r'[A-Z][A-Z0-9_]{2,15}')
METADATA_VERSION = 1
MAX_ROOT_SUPPLY = 21_000_000_000
DEFAULT_ROOT_SUPPLY = 1_000_000


def get_issuer():
    return MainAsset.objects.here().select_related('treasury', 'action').first()


def require_issuer():
    """The issuer, once its main asset is on the network."""
    issuer = get_issuer()
    if issuer is None:
        raise ChainError('The Counting House is not set up yet. A site admin has to choose its name first.')
    if issuer.action and issuer.action.status != ChainAction.STATUS_CONFIRMED:
        raise ChainError('The Counting House is being set up. Try again after the next block, in about a minute.')
    return issuer


def treasury_party(issuer=None):
    """The holder of the owner token, which is needed to issue anything under the main asset."""
    return vault_party((issuer or require_issuer()).treasury)


def _valid_root(name):
    return bool(ROOT_NAME.fullmatch(name) and not name.endswith('_') and '__' not in name)


def _setup_name(root_name):
    name = str(root_name or '').strip().upper()
    if not _valid_root(name):
        raise ChainError('Use 3 to 16 letters, numbers and single underscores, starting with a letter.')
    if get_issuer():
        raise ChainError('The Counting House is already set up.')
    return name


def _reissuable(data):
    return bool(int(data.get('reissuable') or 0))


def owned_roots(user):
    """Return (eligible, fixed) main assets with control tokens in the admin's wallet.

    Read the active chain, not cached portfolio balances. An ordinary balance of ROOT
    is not ownership of ROOT!, and a sub-asset is not a main asset.
    """
    addresses = user_addresses(user)
    if not addresses:
        return [], []
    entries = call('getaddressbalance', {'addresses': addresses}, True) or []
    if not isinstance(entries, list):
        raise NodeUnavailable('The Evrmore node did not return your asset balances. Try again later.')
    candidates = sorted({
        entry['assetName'][:-1] for entry in entries
        if entry['assetName'].endswith('!') and _valid_root(entry['assetName'][:-1])
        and entry['balance'] == to_sats(1)
    })
    eligible, fixed = [], []
    for name in candidates:
        data = call('getassetdata', name)
        if isinstance(data, dict) and data.get('name') == name:
            (eligible if _reissuable(data) else fixed).append(name)
    return eligible, fixed


def existing_setup_cost(quantity=1):
    """The network burn; metadata-only changes are cheaper on activated Evrmore 2.0."""
    raw = str(quantity).strip()
    metadata_only = bool(re.fullmatch(r'0+', raw))
    return (CHANGE_COST if metadata_only and tolls_work() else ISSUE_COSTS['reissue'][1]) // to_sats(1)


def root_metadata(name):
    """Both new and reissued roots carry the same Counting House metadata."""
    return publish_metadata(name, name='DeFi Tome Counting House', type='Tokens', description=(
        'Main asset and currency of the DeFi Tome Counting House. Pool shares, lending receipts, loan tickets, '
        'savings certificates and price channels are issued under it.'
    ), kind='main', use=(
        'The ordinary asset can be traded, held, and used for Counting House services. '
        'Its separate control token lets the site issue assets under this name. Evrmore network costs are still paid in EVR.'
    ))


def _whole_quantity(value, *, label='Number of units', allow_zero=False):
    raw = str(value if value is not None else '').strip()
    least = 0 if allow_zero else 1
    if not re.fullmatch(r'[0-9]{1,11}', raw) or not least <= int(raw) <= MAX_ROOT_SUPPLY:
        raise ChainError(f'{label} must be a whole number from {least} to {MAX_ROOT_SUPPLY:,}.')
    return int(raw)


def _check_room(data, quantity):
    if Decimal(str(data['amount'])) + quantity > MAX_ROOT_SUPPLY:
        raise ChainError(f'The total supply cannot exceed {MAX_ROOT_SUPPLY:,} units.')


def _staff_party(user):
    if not user.is_staff:
        raise ChainError('Only a site admin can manage the main asset.')
    payer = user_party(user)
    if not payer.keys or not all(payer.keys.values()):
        raise ChainError('Use your admin wallet on this site to manage the main asset.')
    return payer


def adopt_existing(user, root_name, quantity=0):
    """Use a reissuable root, with the same metadata as a new root.

    One atomic reissue changes the metadata, issues the chosen number of units,
    moves the control token into the site's vault, and pays the chain burn plus network fee.
    The same setup confirmation and rollback apply.
    """
    player = _staff_party(user)
    name = _setup_name(root_name)
    quantity = _whole_quantity(quantity, allow_zero=True)
    token = f'{name}!'
    # Recheck spendable ownership at submission, using only addresses we can sign for.
    # A cached list or an ordinary balance is never enough.
    if balance(player.addresses, token) != 1:
        raise ChainError(f'Your admin wallet must hold the spendable {token} control token on this network. Nothing was sent.')
    data = call('getassetdata', name)
    if not isinstance(data, dict) or data.get('name') != name:
        raise ChainError(f'{name} is not an existing main asset on this network.')
    if not _reissuable(data):
        raise ChainError(f'{name} is not reissuable, so its metadata cannot be updated. Choose a reissuable main asset.')
    _check_room(data, quantity)
    treasury = new_vault()
    cid = root_metadata(name)
    build = AtomicTransaction(player)
    # Reissue returns the owner token to owner.change. Here that is the issuer vault,
    # while the separately defined player still receives their own EVR change.
    build.reissue_asset(name, treasury.address, quantity, owner=replace(player, change=treasury.address),
                        metadata_cid=cid, reissuable=True)
    previous_supply = ledger.plain(data['amount'])
    facts = {'previous_supply': previous_supply, 'metadata_before': data.get('ipfs_hash') or '', 'metadata': cid}
    if quantity:
        entry = ledger.prepare(ledger.MINT, coin=name, amount=quantity, place='counting_house', by=ledger.ADMIN,
                               what=f'Reissued {quantity} {name} at Counting House setup', facts=facts)
    else:
        entry = ledger.prepare(ledger.RULE, coin=name, place='counting_house', by=ledger.ADMIN,
                               what=f'Adopted the existing {name} currency without making new units',
                               rule='main_asset', before='', after=name, facts=facts, required=True)

    def record(action):
        MainAsset.objects.create(root_name=name, treasury=treasury, action=action)
        entry.write(action)
    perform(user, 'setup', f'Set up the Counting House by reissuing {name}', build,
            details={'root_name': name, 'quantity': quantity, 'previous_supply': previous_supply,
                     'previous_metadata': data.get('ipfs_hash') or '', 'metadata': cid}, record=record)
    return get_issuer()


def set_up(user, root_name, quantity=1, units=0):
    """Choose the main asset and issue it, paid by user. Returns the MainAsset."""
    player = _staff_party(user)
    name = _setup_name(root_name)
    quantity = _whole_quantity(quantity, label='Initial supply')
    raw_units = str(units).strip()
    if not re.fullmatch(r'[0-8]', raw_units):
        raise ChainError('Choose from 0 to 8 decimal places.')
    if call('getassetdata', name):
        raise ChainError(f'{name} is already taken on this network. Choose another name.')
    treasury = new_vault()
    cid = root_metadata(name)
    build = AtomicTransaction(player)
    build.issue_asset('main', name, treasury.address, quantity=quantity, units=int(raw_units), metadata_cid=cid, reissuable=True)
    entry = ledger.prepare(ledger.MINT, coin=name, amount=quantity, place='counting_house', by=ledger.ADMIN,
                           what=f'Made the first {quantity} {name}', facts={'metadata': cid, 'supply_after': str(quantity)})

    def record(action):
        MainAsset.objects.create(root_name=name, treasury=treasury, action=action)
        entry.write(action)
    perform(user, 'setup', f'Set up the Counting House as {name}', build,
            details={'root_name': name, 'quantity': quantity, 'previous_supply': '0', 'metadata': cid}, record=record)
    return get_issuer()


@undo_for('setup')
def _undo_set_up(action):
    MainAsset.objects.filter(action=action).delete()



def root_state(issuer, user=None):
    """Live supply and spendable treasury balance, never a cached account credit."""
    data = coin_data(issuer.root_name)
    return {
        'supply': Decimal(str(data['amount'])),
        'reissuable': _reissuable(data),
        'units': int(data.get('units') or 0),
        'available': balance([issuer.treasury.address], issuer.root_name),
        'wallet_available': balance(user_addresses(user), issuer.root_name) if user else None,
        'control_held': holds([issuer.treasury.address], f'{issuer.root_name}!'),
    }


def _active_root(expected_root):
    issuer = require_issuer()
    if issuer.root_name != expected_root:
        raise ChainError('The main asset changed. Reload the page before continuing.')
    return issuer



def fund_root(user, expected_root, quantity):
    """Fund the site treasury from the admin's already-issued ordinary units."""
    player = _staff_party(user)
    issuer = _active_root(expected_root)
    amount = parse_amount(quantity, issuer.root_name, 'The amount')
    build = AtomicTransaction(player)
    build.move(player, issuer.treasury.address, issuer.root_name, amount)
    return perform(user, 'root_fund', f'Funded the treasury with {amount.normalize():f} {issuer.root_name}', build,
                   details={'root_name': issuer.root_name, 'quantity': f'{amount:f}', 'to': issuer.treasury.address})

def distribute_root(user, expected_root, quantity):
    """Move ordinary treasury units to the signed-in admin's wallet for circulation."""
    player = _staff_party(user)
    issuer = _active_root(expected_root)
    amount = parse_amount(quantity, issuer.root_name, 'The amount')
    treasury = treasury_party(issuer)
    build = AtomicTransaction(player)
    build.move(treasury, player.change, issuer.root_name, amount)
    return perform(user, 'root_distribute', f'Distributed {amount.normalize():f} {issuer.root_name} to the admin wallet', build,
                   details={'root_name': issuer.root_name, 'quantity': f'{amount:f}', 'to': player.change})


def mint_root(user, expected_root, quantity):
    """Reissue more ordinary units into the treasury; its control token stays there."""
    player = _staff_party(user)
    issuer = _active_root(expected_root)
    quantity = _whole_quantity(quantity)
    data = coin_data(issuer.root_name)
    if not _reissuable(data):
        raise ChainError('The main asset is not reissuable. No more units can be made.')
    _check_room(data, quantity)
    treasury = treasury_party(issuer)
    # The admin pays EVR; the treasury signs only the ordinary reissue authorization.
    # No personal wallet gets the control token and no existing funds are spent.
    if not holds(treasury.addresses, f'{issuer.root_name}!'):
        raise ChainError('The site treasury does not hold the main asset control token.')
    build = AtomicTransaction(player)
    build.reissue_asset(issuer.root_name, treasury.change, quantity, owner=treasury, reissuable=True)
    entry = ledger.prepare(ledger.MINT, coin=issuer.root_name, amount=quantity, place='counting_house', by=ledger.ADMIN,
                           what=f'Made {quantity} more {issuer.root_name} for the treasury',
                           facts={'supply_before': ledger.plain(data['amount']), 'metadata': data.get('ipfs_hash') or ''})
    return perform(user, 'root_mint', f'Reissued {quantity} {issuer.root_name} to the treasury', build,
                   details={'root_name': issuer.root_name, 'quantity': quantity}, record=entry.write)



def new_name(issuer, pattern):
    """An unused asset name such as ROOT#LOAN-1A2B3C4D, from a pattern such as '#LOAN-{}'."""
    for _attempt in range(5):
        name = issuer.root_name + pattern.format(secrets.token_hex(4).upper())
        if not call('getassetdata', name):
            return name
    raise ChainError('No free name was found. Try again.')


def publish_metadata(asset_name, *, name, description, type, kind, use, game=asset_guide.FRONTIER, terms=None):
    """Store what an asset stands for on IPFS, following the Evrmore metadata spec.

    kind and use: which kind of Evrmore asset it is and what it does here (asset_guide.finish).
    terms: the exact numbers, so the agreement can be read without this site.
    """
    metadata = build_asset_metadata(asset_name, {'name': name, 'description': description, 'type': type})
    if terms:
        metadata['practice'] = {'version': METADATA_VERSION, 'network': get_current_network_mode(), **terms}
    proof = 'The agreement is in "practice": its exact numbers, so it can be read and checked without this site.' if terms else ''
    metadata = asset_guide.finish(metadata, kind, use, game=game, proof=proof)
    try:
        return store_asset_metadata(metadata)
    except StorageUnavailable as exc:
        raise ChainError(str(exc)) from exc


def holds(addresses, asset):
    """Whether a one-of-a-kind asset is at one of these addresses."""
    return balance(addresses, asset) >= 1
