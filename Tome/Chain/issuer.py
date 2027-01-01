"""The main asset of the site (MainAsset), that the Counting House and the new coins of games belong to.

Shares, receipts, loan tickets, certificates and price channels are all issued under one
main asset, so anyone can see where they come from. The site's wallet holds its owner token.
"""
import re
import secrets

from Media.asset_metadata import build_asset_metadata, store_asset_metadata
from Media.kubo_api import StorageUnavailable
from Tome.rpc_client import get_current_network_mode

from . import asset_guide
from .actions import perform, undo_for
from .chain import (
    AtomicTransaction,
    ChainError,
    balance,
    call,
    new_vault,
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


def set_up(user, root_name):
    """Choose the main asset and issue it, paid by user. Returns the MainAsset."""
    name = str(root_name or '').strip().upper()
    if not ROOT_NAME.fullmatch(name) or name.endswith('_') or '__' in name:
        raise ChainError('Use 3 to 16 letters, numbers and single underscores, starting with a letter.')
    if get_issuer():
        raise ChainError('The Counting House is already set up.')
    if call('getassetdata', name):
        raise ChainError(f'{name} is already taken on this network. Choose another name.')
    treasury = new_vault()
    cid = publish_metadata(name, name='DeFi Tome Counting House', type='Tokens', description=(
        'Main asset of the Counting House of DeFi Tome. Pool shares, lending receipts, loan tickets, '
        'savings certificates and price channels are issued under it.'
    ), kind='main', use='Everything that the quib games make is made under this name, so anyone can check where it comes from.')
    build = AtomicTransaction(user_party(user))
    build.issue_asset('main', name, treasury.address, quantity=1, metadata_cid=cid)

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
