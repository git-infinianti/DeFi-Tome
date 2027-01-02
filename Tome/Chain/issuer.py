"""The main asset of the site (MainAsset), that the Counting House and the new coins of games belong to.

Shares, receipts, loan tickets, certificates and price channels are all issued under one
main asset, so anyone can see where they come from. The site's wallet holds its owner token.
"""
import re
import secrets
from dataclasses import replace

from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Tome.rpc_client import get_current_network_mode

from . import asset_guide
from .actions import perform, undo_for
from .chain import (
    ISSUE_COSTS,
    AtomicTransaction,
    ChainError,
    NodeUnavailable,
    balance,
    call,
    new_vault,
    to_sats,
    user_addresses,
    user_party,
    vault_party,
)
from .models import ChainAction, MainAsset

# Leaves room for names such as ROOT#LOAN-1A2B3C4D within Evrmore's 31 characters.
ROOT_NAME = re.compile(r'[A-Z][A-Z0-9_]{2,15}')
METADATA_VERSION = 1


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


def existing_setup_cost():
    """The protocol burn for reissuing one unit, not an additional site fee."""
    return ISSUE_COSTS['reissue'][1] // to_sats(1)


def root_metadata(name):
    """Both new and reissued roots carry exactly the same Counting House metadata."""
    return publish_metadata(name, name='DeFi Tome Counting House', type='Tokens', description=(
        'Main asset of the Counting House of DeFi Tome. Pool shares, lending receipts, loan tickets, '
        'savings certificates and price channels are issued under it.'
    ), kind='main', use='Everything that the quib games make is made under this name, so anyone can check where it comes from.')


def adopt_existing(user, root_name):
    """Use a reissuable root, with the same metadata as a new root.

    One atomic reissue changes the metadata, issues one unit just like new-root setup,
    moves the control token into the site's vault, and pays the chain burn plus network fee.
    The same setup confirmation and rollback apply.
    """
    if not user.is_staff:
        raise ChainError('Only a site admin can set up the Counting House.')
    name = _setup_name(root_name)
    player = user_party(user)
    token = f'{name}!'
    # Recheck spendable ownership at submission, using only addresses we can sign for.
    # A cached list or an ordinary balance is never enough.
    if not all(player.keys.values()) or balance(player.addresses, token) != 1:
        raise ChainError(f'Your admin wallet must hold the spendable {token} control token on this network. Nothing was sent.')
    data = call('getassetdata', name)
    if not isinstance(data, dict) or data.get('name') != name:
        raise ChainError(f'{name} is not an existing main asset on this network.')
    if not _reissuable(data):
        raise ChainError(f'{name} is not reissuable, so its metadata cannot be updated. Choose a reissuable main asset.')
    treasury = new_vault()
    cid = root_metadata(name)
    build = AtomicTransaction(player)
    # Reissue returns the owner token to owner.change. Here that is the issuer vault,
    # while the separately defined player still receives their own EVR change.
    build.reissue_asset(name, treasury.address, 1, owner=replace(player, change=treasury.address),
                        metadata_cid=cid, reissuable=True)

    def record(action):
        MainAsset.objects.create(root_name=name, treasury=treasury, action=action)
    perform(user, 'setup', f'Set up the Counting House by reissuing {name}', build,
            details={'root_name': name, 'previous_metadata': data.get('ipfs_hash') or '', 'metadata': cid}, record=record)
    return get_issuer()


def set_up(user, root_name):
    """Choose the main asset and issue it, paid by user. Returns the MainAsset."""
    name = _setup_name(root_name)
    if call('getassetdata', name):
        raise ChainError(f'{name} is already taken on this network. Choose another name.')
    treasury = new_vault()
    cid = root_metadata(name)
    build = AtomicTransaction(user_party(user))
    build.issue_asset('main', name, treasury.address, quantity=1, metadata_cid=cid, reissuable=True)

    def record(action):
        MainAsset.objects.create(root_name=name, treasury=treasury, action=action)
    perform(user, 'setup', f'Set up the Counting House as {name}', build, record=record)
    return get_issuer()


@undo_for('setup')
def _undo_set_up(action):
    MainAsset.objects.filter(action=action).delete()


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
