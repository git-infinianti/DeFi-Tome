"""Derive and store wallet addresses without racing a wallet replacement."""

import hashlib

from base58 import b58decode_check
from coincurve import PrivateKey
from Crypto.Hash import RIPEMD160
from django.db import transaction
from django.db.models import F

from .models import UserWallet, WalletAddress
from .wallet import Wallet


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
