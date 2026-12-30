"""Derive and store wallet addresses without racing a wallet replacement."""

import hashlib
import logging

from base58 import b58decode_check
from coincurve import PrivateKey
from Crypto.Hash import RIPEMD160
from django.db import transaction
from django.db.models import F

from .models import UserWallet, WalletAddress
from .wallet import Wallet


logger = logging.getLogger(__name__)


class WalletReplaced(Exception):
    """The wallet got new keys after this copy of it was loaded."""


def store_wallet_address(user_wallet, network_mode, index=0, is_change=False):
    """Derive an address on account 0 and store it for the wallet it belongs to."""
    keys = Wallet(user_wallet.entropy, user_wallet.passphrase, network_mode=network_mode)
    if is_change:
        address, wif = keys.get_change_address(index=index), keys.get_change_wif(index=index)
    else:
        address, wif = keys.get_address(index=index), keys.get_wif(index=index)

    with transaction.atomic():
        # created_at changes on replacement. This no-op update both checks it and holds
        # the row, so an address from the old keys can never join the new wallet.
        still_current = UserWallet.objects.filter(
            pk=user_wallet.pk, created_at=user_wallet.created_at,
        ).update(name=F('name'))
        if not still_current:
            raise WalletReplaced('Your wallet was just replaced. Please try again.')
        record, _created = WalletAddress.objects.get_or_create(
            wallet=user_wallet,
            network_mode=network_mode,
            account=0,
            index=index,
            is_change=is_change,
            defaults={'address': address, 'wif': wif},
        )
    return record


def stored_addresses(user_ids, network_mode):
    """The public wallet address of each of these users, by user id. Users without a stored address are left out."""
    found = {}
    rows = WalletAddress.objects.filter(
        wallet__user__in=set(user_ids), network_mode=network_mode, is_change=False,
    ).order_by('account', 'index').values_list('wallet__user_id', 'address')
    for user_id, address in rows:
        found.setdefault(user_id, address)
    return found


def public_address(user, network_mode):
    """What public records call a user: their wallet address, never their username. '' without a wallet.

    It is the address that pays the network fee of a record, so naming it reveals nothing new.
    """
    user_wallet = getattr(user, 'user_wallet', None)
    if user_wallet is None:
        return ''
    stored = stored_addresses([user.pk], network_mode).get(user.pk)
    if stored:
        return stored
    try:
        return store_wallet_address(user_wallet, network_mode).address
    except Exception:
        # A missing name must not stop what is being recorded.
        logger.exception('No %s address could be made for user %s.', network_mode, user.pk)
        return ''


def key_matches_address(wif, address):
    """Whether a WIF key controls a standard (P2PKH) address."""
    try:
        payload = b58decode_check(str(wif))
        compressed = len(payload) == 34 and payload[-1] == 1
        public_key = PrivateKey(payload[1:33]).public_key.format(compressed=compressed)
        key_hash = RIPEMD160.new(hashlib.sha256(public_key).digest()).digest()
        return b58decode_check(str(address))[1:] == key_hash
    except ValueError:
        return False
