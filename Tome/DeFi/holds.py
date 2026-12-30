"""What people put up for sale waits at an address of the site, not in their wallet.

Every offer has an address of its own, made from the site's wallet words and never used for anything
else. So whatever is there belongs to the person who made the offer. Some EVR goes along. It pays the
network fees of what happens to the offer later, and the rest goes back when the offer is over.

Whether an offer still needs its item is always worked out from the offer itself. However an offer
ends, the background worker notices and sends everything back. Nothing has to remember to do it.
"""
import logging
from datetime import timedelta
from decimal import Decimal

from django.core.cache import cache
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from Practice.actions import perform, refresh_actions
from Practice.chain import (
    EVR,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    NodeUnavailable,
    Party,
    PracticeError,
    balance,
    call,
    new_vault,
    spendable_outputs,
    to_amount,
    user_addresses,
    user_party,
    vault_party,
)
from Practice.models import ChainAction
from Tome.rpc_client import get_current_network_mode, using_network_mode
from Wallet.rpc import _spendable_evr_utxos

from .models import OfferHold, SwapOffer

logger = logging.getLogger(__name__)

HELD_EVR = Decimal('1')
# Kept in the wallet for the fees of putting something up for sale.
FEE_ALLOWANCE = Decimal('0.1')
# Less than this may not even pay for its own way back.
SMALL_CHANGE = Decimal('0.05')
# An offer that was never finished, because the site stopped while making it.
UNFINISHED = timedelta(minutes=10)
# How long to wait for a payment to the address that is not in a block yet.
ARRIVAL_PATIENCE = timedelta(minutes=30)
# How long to look for things that arrive after everything went back.
WATCH_CLOSED = timedelta(days=3)
TRY_AGAIN_SECONDS, LOOK_AGAIN_SECONDS = 45, 1800
LIVE_OFFERS = ('pending', 'settling', 'accepted')


# ---------- Putting something up ----------

def check(user, asset, quantity):
    """Refuse early when the wallet lacks what an offer needs. Raises PracticeError.

    What open market orders have promised stays in the wallet for them.
    """
    from Listings.models import BalanceLock
    addresses = user_addresses(user)

    def free(coin):
        promised = BalanceLock.get_total_locked(user, coin, network_mode=get_current_network_mode())
        return max(Decimal(0), balance(addresses, coin) - (promised or 0))

    held = free(asset)
    if held < quantity:
        raise PracticeError(
            f'You have {held.normalize():f} {asset} ready to offer. What your market orders need is not counted. If it '
            'just arrived or was just offered, wait for the next block, about a minute.'
        )
    evr, needed = free(EVR), HELD_EVR + FEE_ALLOWANCE
    if evr < needed:
        raise PracticeError(
            f'You need {needed} EVR for this and have {evr.normalize():f} EVR. {HELD_EVR} EVR is held with your offer '
            'to pay its network fees, and what is left comes back to you.'
        )


def new_hold(user, asset, quantity, wanted=''):
    """An address for one offer. Nothing moves before deposit()."""
    with transaction.atomic():
        # In one transaction, so that two offers at once can't get the same address.
        return OfferHold.objects.create(
            user=user, vault=new_vault(), asset_name=asset, quantity=quantity, evr=HELD_EVR,
            wanted_asset='' if wanted == EVR else wanted,
        )


def deposit(hold):
    """Move the item and its EVR from the wallet to the offer's address. Raises PracticeError if nothing was sent."""
    with using_network_mode(hold.network_mode):
        def record(action):
            _change(hold, OfferHold.OPENING, open_action=action)

        try:
            owner = user_party(hold.user)
            build = AtomicTransaction(owner)
            build.move(owner, hold.vault.address, hold.asset_name, hold.quantity)
            build.move(owner, hold.vault.address, EVR, hold.evr)
            action = perform(
                hold.user, 'offer_deposit', f'Put {hold.quantity.normalize():f} {hold.asset_name} up for sale', build,
                details={'hold': hold.pk}, record=record,
            )
        except PracticeError as exc:
            _change(hold, OfferHold.OPENING, status=OfferHold.CLOSED, closed_at=timezone.now(), error=str(exc)[:255])
            raise
        if action.status == ChainAction.STATUS_SENT:
            # step() may have been faster.
            OfferHold.objects.filter(pk=hold.pk, status=OfferHold.OPENING).update(status=OfferHold.OPEN)
        hold.refresh_from_db()


def _change(hold, known, **changes):
    """Change a hold only while it is still as we knew it."""
    if not OfferHold.objects.filter(
        pk=hold.pk, status=known, return_action=hold.return_action_id,
    ).update(**changes):
        raise PracticeError('This offer has changed in the meantime.')
    for name, value in changes.items():
        setattr(hold, name, value)


# ---------- While it is held ----------

def held(hold, coin):
    """How much of a coin an offer can use now."""
    return balance(hold.vault.address, coin)


def fee_key(hold):
    """The address and key that pay for recording something about an offer: its own EVR, or else its owner."""
    with using_network_mode(hold.network_mode):
        # Recording can't spend a deposit that is not in a block yet.
        ready = sum(int(coin['satoshis']) for coin in _spendable_evr_utxos(hold.vault.address))
        if hold.status == OfferHold.OPEN and to_amount(ready) >= SMALL_CHANGE:
            return hold.vault.address, hold.vault.wif
        owner = user_party(hold.user)
        return next(iter(owner.keys.items()))


def build_swap(offer, buyer_address, buyer_wif, amount, price):
    """The whole swap in one transaction, signed but not sent.

    The item goes to the buyer, the price straight to the seller's wallet, and the EVR that was held
    goes back to the seller. The buyer pays the network fee.
    """
    vault, home = _vault(offer.hold), user_party(offer.initiator).change
    buyer = Party(keys={buyer_address: buyer_wif}, change=buyer_address)
    build = AtomicTransaction(buyer)
    build.move(vault, buyer_address, offer.offer_token, amount)
    left = _spendable(offer.hold, EVR)
    if left:
        build.move(vault, home, EVR, left)
    build.move(buyer, home, offer.request_token, price)
    return build.build()


def _vault(hold, change=None):
    party = vault_party(hold.vault)
    return Party(keys=party.keys, change=change or party.change, spend_all=True)


def _spendable(hold, coin):
    """What one transaction can take from the address. Anyone could have left many tiny amounts there."""
    return to_amount(sum(
        output.sats for output in spendable_outputs([hold.vault.address], coin)[:MAX_INPUTS_PER_COIN]
    ))


# ---------- Sending back what is left ----------

def step(hold):
    """Move one hold along, as far as it can go now. Safe to run at any time. Raises PracticeError."""
    with using_network_mode(hold.network_mode):
        hold.refresh_from_db()
        if hold.status == OfferHold.OPENING:
            _while_opening(hold)
        if hold.status == OfferHold.OPEN:
            _while_open(hold)
        if hold.status == OfferHold.CLOSING:
            _while_closing(hold)


def try_step(hold):
    """step() for a page or the worker. What does not work now is tried again later."""
    if hold is None:
        return
    try:
        step(hold)
    except PracticeError as exc:
        logger.info('Offer hold %s has to wait: %s', hold.pk, exc)
        OfferHold.objects.filter(pk=hold.pk).update(error=str(exc)[:255])
    except Exception:
        logger.exception('Offer hold %s failed.', hold.pk)


def _end_offer(hold, reason):
    """Take down an offer whose item never arrived."""
    SwapOffer.objects.filter(hold=hold, status='pending').update(
        status='cancelled', settlement_error=reason, updated_at=timezone.now(),
    )
    from Lightning.models import LightningListing
    LightningListing.objects.filter(hold=hold, status=LightningListing.STATUS_ACTIVE).update(
        status=LightningListing.STATUS_ENDED, ended_reason=reason, updated_at=timezone.now(),
    )


def _while_opening(hold):
    if hold.open_action is None:
        if hold.created_at < timezone.now() - UNFINISHED:
            _change(hold, OfferHold.OPENING, status=OfferHold.CLOSED, closed_at=timezone.now())
            _end_offer(hold, 'The item was never moved, so the offer was taken down.')
        return
    refresh_actions(hold.user)
    hold.open_action.refresh_from_db()
    if hold.open_action.status in (ChainAction.STATUS_SENT, ChainAction.STATUS_CONFIRMED):
        _change(hold, OfferHold.OPENING, status=OfferHold.OPEN)
    elif hold.open_action.status == ChainAction.STATUS_FAILED:
        _never_arrived(hold)


def _never_arrived(hold):
    _end_offer(hold, 'The network did not accept the item, so the offer was taken down.')
    _change(hold, hold.status, status=OfferHold.CLOSING, closing_at=timezone.now())


def _not_needed():
    """Holds whose offer is over, or gone."""
    from Lightning.models import LightningListing, LightningSale
    return OfferHold.objects.here().filter(status=OfferHold.OPEN).exclude(
        swap_offer__status__in=LIVE_OFFERS,
    ).exclude(listing__status=LightningListing.STATUS_ACTIVE).exclude(
        # A sale that is under way still finishes first.
        listing__in=LightningSale.objects.filter(status__in=LightningSale.OPEN_STATUSES).values('listing'),
    )


def _expire():
    SwapOffer.objects.filter(
        hold__in=OfferHold.objects.here().filter(status=OfferHold.OPEN), status='pending', expires_at__lte=timezone.now(),
    ).update(status='expired', updated_at=timezone.now())


def _while_open(hold):
    if hold.open_action and hold.open_action.status == ChainAction.STATUS_FAILED:
        _never_arrived(hold)
        return
    _expire()
    if _not_needed().filter(pk=hold.pk).exists():
        _change(hold, OfferHold.OPEN, status=OfferHold.CLOSING, closing_at=timezone.now())


def _while_closing(hold):
    if any(
        action and action.status in ChainAction.OPEN_STATUSES for action in (hold.open_action, hold.return_action)
    ):
        refresh_actions(hold.user)
        for action in (hold.open_action, hold.return_action):
            if action:
                action.refresh_from_db()
    if hold.open_action and hold.open_action.status == ChainAction.STATUS_SENDING:
        return  # nobody knows yet whether it arrived
    if hold.return_action and hold.return_action.status in ChainAction.OPEN_STATUSES:
        return
    assets = {
        name: amount for name in dict.fromkeys((hold.asset_name, hold.wanted_asset)) if name
        for amount in [_spendable(hold, name)] if amount
    }
    evr = _spendable(hold, EVR)
    if (assets or evr) and _send_back(hold, assets, evr):
        return
    if _is_expecting(hold):
        return
    _change(hold, OfferHold.CLOSING, status=OfferHold.CLOSED, closed_at=timezone.now(), error='')


def _is_expecting(hold):
    """Whether something for the address is still waiting for a block, such as EVR left over from a sale."""
    return hold.closing_at > timezone.now() - ARRIVAL_PATIENCE and bool(
        call('getaddressmempool', {'addresses': [hold.vault.address]}, True)
    )


def _send_back(hold, assets, evr):
    """Send everything on the address to its owner's wallet. False when what is left can't pay its own way."""
    owner = user_party(hold.user)
    # All its EVR is spent, and what the fee leaves over is change, which goes home.
    vault = _vault(hold, change=owner.change)

    def send(payer):
        build = AtomicTransaction(payer)
        for name, amount in assets.items():
            build.move(vault, owner.change, name, amount)
        named = ' and '.join(assets) or 'the rest of the EVR'
        return perform(
            hold.user, 'offer_return', f'Got {named} back from an offer', build, details={'hold': hold.pk},
            record=lambda action: _change(hold, OfferHold.CLOSING, return_action=action, error=''),
        )

    try:
        send(vault)
    except NodeUnavailable:
        raise
    except PracticeError:
        if not assets:
            if evr >= SMALL_CHANGE:
                raise
            return False
        # The EVR that was held is used up. People always pay their own fees, so the wallet pays this one.
        send(owner)
    return True


# ---------- One round of the background worker ----------

def work():
    """Look after every hold of the network in use."""
    _expire()
    # Left behind when a swap was interrupted and its item turned out never to have arrived.
    SwapOffer.objects.filter(
        hold__in=OfferHold.objects.here().filter(status__in=(OfferHold.CLOSING, OfferHold.CLOSED)), status='pending',
    ).update(status='cancelled', updated_at=timezone.now())
    waiting = OfferHold.objects.here().filter(
        Q(status__in=(OfferHold.OPENING, OfferHold.CLOSING)) | Q(pk__in=_not_needed().values('pk'))
        | Q(status=OfferHold.OPEN, open_action__status=ChainAction.STATUS_FAILED)
    )
    for hold in waiting.order_by('id'):
        if cache.add(f'offer-hold-{hold.pk}', 1, TRY_AGAIN_SECONDS):
            try_step(hold)
    for hold in OfferHold.objects.here().filter(
        status=OfferHold.CLOSED, closed_at__gte=timezone.now() - WATCH_CLOSED,
    ).order_by('id'):
        if cache.add(f'offer-hold-late-{hold.pk}', 1, LOOK_AGAIN_SECONDS):
            _look_for_late(hold)


def _look_for_late(hold):
    """An item can come back from a sale long after the offer ended."""
    try:
        late = held(hold, EVR) >= SMALL_CHANGE or any(
            held(hold, name) for name in (hold.asset_name, hold.wanted_asset) if name
        )
    except PracticeError as exc:
        logger.info('Offer hold %s could not be looked at: %s', hold.pk, exc)
        return
    if late:
        OfferHold.objects.filter(pk=hold.pk, status=OfferHold.CLOSED).update(
            status=OfferHold.CLOSING, closing_at=timezone.now(),
        )
