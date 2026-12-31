"""Recovery words stay locked until the owner of a new account put in some EVR of their own.

It is for accounts that got in line for the EVR for new accounts. Someone who only wants to carry that off
has to put something in first. What counts is EVR from outside: from an address that this site has no key for.
So neither the gift itself, nor EVR from other accounts, offers or prizes here, opens the words.
"""
from decimal import Decimal
from functools import wraps

from django.shortcuts import render
from django.utils import timezone
from django.utils.cache import add_never_cache_headers

from Practice.chain import EVR, PracticeError, call, to_amount, to_sats, user_addresses
from Tome.rpc_client import NETWORK_MAINNET, get_current_network_mode
from Wallet.models import RetiredWalletAddress, WalletAddress

from .models import WelcomeGift, WelcomePool

NEEDED = Decimal(1)
# The largest payments are looked at first, so more of them would hardly ever change the answer.
MOST_PAYMENTS = 200


def are_locked(user):
    """What the site knows already, without asking the node."""
    return bool(user.is_authenticated and not user.is_staff
                and WelcomeGift.objects.filter(user=user, words_opened_at=None).exists())


def from_outside(user, needed=NEEDED):
    """How much EVR came from outside on the network in use, in blocks. Stops counting once it is what is needed."""
    network = get_current_network_mode()
    own = {*user_addresses(user), *RetiredWalletAddress.objects.filter(
        wallet__user=user, network_mode=network,
    ).values_list('address', flat=True)}
    if not own:
        return Decimal(0)
    received = {}
    for delta in call('getaddressdeltas', {'addresses': sorted(own)}) or []:
        if (delta.get('assetName') or EVR) == EVR:
            received[delta['txid']] = received.get(delta['txid'], 0) + int(delta['satoshis'])
    total = 0
    for txid, sats in sorted(received.items(), key=lambda item: -item[1])[:MOST_PAYMENTS]:
        if sats <= 0 or total >= to_sats(needed):
            break
        if not _is_ours(_senders(txid)):
            total += sats
    return to_amount(total)


def _senders(txid):
    """The addresses that paid for a transaction. None at all for newly mined EVR."""
    senders = set()
    for source in call('getrawtransaction', txid, True)['vin']:
        if source.get('coinbase'):
            continue
        address = source.get('address')
        if not address:
            # A node without spentindex, or an input that held an asset.
            spent = call('getrawtransaction', source['txid'], True)['vout'][source['vout']]
            address = (spent['scriptPubKey'].get('addresses') or [''])[0]
        senders.add(address)
    return senders


def _is_ours(addresses):
    return any(model.objects.filter(address__in=addresses).exists() for model in (WalletAddress, RetiredWalletAddress))


def look(user):
    """Open the words if enough has come in. Returns (whether they are locked, how much came from outside)."""
    if not are_locked(user):
        return False, None
    gift = user.welcome_gift
    if gift.network_mode == NETWORK_MAINNET != get_current_network_mode():
        # Test EVR is free, and must not open a wallet that got real EVR.
        raise PracticeError('This opens with real EVR, so it can only be checked while the site is on Mainnet.')
    amount = from_outside(user)
    if amount < NEEDED:
        return True, amount
    WelcomeGift.objects.filter(pk=gift.pk).update(words_opened_at=timezone.now())
    return False, amount


def opened_words_required(view):
    """Show what is missing instead of the view while the words are locked."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        amount, problem, is_locked = None, '', are_locked(request.user)
        if is_locked:
            try:
                is_locked, amount = look(request.user)
            except PracticeError as exc:
                problem = str(exc)
        if not is_locked:
            return view(request, *args, **kwargs)
        gift = request.user.welcome_gift
        response = render(request, 'welcome/words_locked.html', {
            'needed': NEEDED, 'amount': amount, 'problem': problem,
            'coin': WelcomePool(network_mode=gift.network_mode).coin,
        }, status=403)
        add_never_cache_headers(response)
        return response
    return wrapped
