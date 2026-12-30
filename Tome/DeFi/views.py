from django.shortcuts import render, redirect, get_object_or_404
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.db import transaction
from django.db.models import Q, Sum
from django.urls import reverse
from django.utils import timezone
from decimal import Decimal, InvalidOperation
from . import holds, shared_swaps
from .models import OfferHold, P2PSwapTransaction, SharedSwap, SharedSwapTrade, SwapFundingLock, SwapOffer
from Lightning import earnings, market as bitcoin_market, relays
from User.password_check import password_required
from Wallet.addresses import store_wallet_address
from Wallet.asset_names import normalize_asset_name
from Wallet.asset_tracking import classify_asset_type
from Wallet.models import TrackedAsset, WalletAddress
from Wallet.wallet import Wallet
from Wallet.asset_units import normalize_amount_for_asset
from Wallet.rpc import (
    create_raw_atomic_asset_asset_swap_transaction,
    create_raw_atomic_asset_evr_swap_transaction,
    BroadcastUncertain,
    require_evr_with_fees,
    sign_raw_transaction,
    signed_transaction_id,
    submit_signed_transaction,
)
from Tome.rpc_client import RPC, get_current_network_mode
from .cleanup import purge_expired_swap_offers
from .settlement_recovery import complete_swap_settlement, release_swap_settlement
from .message_channels import ATOMIC_SWAP_REQUIRED_STAGES, get_active_atomic_swap_policy, record_atomic_swap_stage_event
import logging


logger = logging.getLogger(__name__)

# Create your views here.


def _get_user_primary_address(user):
    """Return the first external wallet address for a user."""
    user_wallet = getattr(user, 'user_wallet', None)
    if not user_wallet:
        return None

    address_record = WalletAddress.objects.filter(
        wallet=user_wallet,
        network_mode=get_current_network_mode(),
        is_change=False,
    ).order_by('account', 'index').first()
    if address_record:
        return address_record.address

    try:
        return store_wallet_address(user_wallet, get_current_network_mode()).address
    except Exception:
        return None


def _derive_user_wif_for_address(user, address):
    """Derive the WIF needed to sign a transaction from a user's wallet."""
    user_wallet = getattr(user, 'user_wallet', None)
    if not user_wallet:
        raise Exception('No wallet found for user.')
    return Wallet(
        user_wallet.entropy,
        user_wallet.passphrase,
        network_mode=get_current_network_mode(),
    ).get_wif_for_address(address)


def _to_decimal_amount(value):
    try:
        return Decimal(str(value or 0))
    except (ValueError, InvalidOperation):
        return Decimal('0')


def _normalize_swap_amount_for_asset(symbol, amount, network_mode):
    return normalize_amount_for_asset(
        amount,
        symbol,
        network_mode,
        field_label='Settlement amount',
    )


def _get_onchain_token_balance(user, token_symbol):
    address = _get_user_primary_address(user)
    if not address:
        return Decimal('0')

    normalized = normalize_asset_name(token_symbol)
    try:
        if normalized == 'EVR':
            balance_data = RPC.getaddressbalance({'addresses': [address]})
            satoshis = int((balance_data or {}).get('balance', 0))
            return Decimal(satoshis) * Decimal('1e-8')

        balances = RPC.listassetbalancesbyaddress(address)
        if not isinstance(balances, dict):
            return Decimal('0')
        return _to_decimal_amount(balances.get(normalized, 0))
    except Exception:
        return Decimal('0')


def _get_locked_token_amount(user, token_symbol, network_mode, exclude_offer_id=None):
    queryset = SwapFundingLock.objects.filter(
        user=user,
        token_symbol=normalize_asset_name(token_symbol),
        status='locked',
        swap_offer__network_mode=network_mode,
    )
    if exclude_offer_id is not None:
        queryset = queryset.exclude(swap_offer_id=exclude_offer_id)

    aggregate_value = queryset.aggregate(total=Sum('amount'))['total']
    return _to_decimal_amount(aggregate_value)


def _get_available_token_amount(user, token_symbol, network_mode, exclude_offer_id=None):
    onchain = _get_onchain_token_balance(user, token_symbol)
    locked = _get_locked_token_amount(user, token_symbol, network_mode, exclude_offer_id=exclude_offer_id)
    available = onchain - locked
    if available < 0:
        return Decimal('0')
    return available


def _require_swap_fees(buyer, token_symbol, amount):
    """Refuse a swap whose network fees the buyer can't cover, before anything is published."""
    price_evr = amount if token_symbol.upper() == 'EVR' else 0
    # The agreement, the swap itself and its result are three transactions.
    require_evr_with_fees(_get_user_primary_address(buyer), price_evr, transactions=3)


def _get_seller_amount(swap_offer, network_mode):
    """How many of the offered item can change hands now."""
    if swap_offer.hold:
        if swap_offer.hold.status != OfferHold.OPEN:
            return Decimal('0')
        return holds.held(swap_offer.hold, swap_offer.offer_token)
    return _get_available_token_amount(
        swap_offer.initiator, swap_offer.offer_token, network_mode, exclude_offer_id=swap_offer.id,
    )


def _release_offer_funding_locks(swap_offer):
    SwapFundingLock.objects.filter(
        swap_offer=swap_offer,
        status='locked',
    ).update(status='released', released_at=timezone.now())


@login_required
def create_swap_offer(request, listing_id=None):
    """
    DEPRECATED: Redirects to the unified atomic swap creation flow.
    This function is kept for backward compatibility with existing URLs and templates.
    """
    messages.info(request, 'Atomic swaps are now created through the unified Atomic Swaps interface.')
    return redirect('create_listing')

@login_required
@password_required('make this swap', recent_ok=True)
def accept_swap_offer(request, offer_id):
    """Accept and settle an atomic asset-for-EVR swap offer."""
    current_network = get_current_network_mode()
    swap_offer = get_object_or_404(SwapOffer, id=offer_id, network_mode=current_network)

    if request.method == 'POST':
        with transaction.atomic():
            swap_offer = SwapOffer.objects.select_for_update().select_related('initiator').get(
                id=offer_id,
                network_mode=current_network,
            )

            if swap_offer.status != 'pending':
                messages.error(request, 'This atomic swap is no longer available.')
                return redirect('available_swap_offers')

            if swap_offer.is_over:
                swap_offer.status = 'expired'
                swap_offer.save(update_fields=['status', 'updated_at'])
                record_atomic_swap_stage_event(
                    swap_offer,
                    stage='swap_expired',
                    actor_username=request.user.username,
                    actor_user=request.user,
                    # The visitor did nothing, so the EVR held with the offer pays, or the person who made it.
                    payer=swap_offer.hold or swap_offer.initiator,
                    details={'reason': 'offer_expired_before_acceptance'},
                )
                messages.error(request, 'This atomic swap has expired.')
                return redirect('available_swap_offers')

            if swap_offer.counterparty and swap_offer.counterparty != request.user:
                messages.error(request, 'This atomic swap is not available to you.')
                return redirect('available_swap_offers')

            if swap_offer.initiator == request.user:
                messages.error(request, 'You cannot accept your own atomic swap.')
                return redirect('available_swap_offers')

            if get_active_atomic_swap_policy(
                current_network,
                required_stages=ATOMIC_SWAP_REQUIRED_STAGES,
            ) is None:
                messages.error(request, 'Atomic swaps require a verified active messaging channel for settlement events.')
                return redirect('available_swap_offers')

            if (
                classify_asset_type(swap_offer.offer_token) != TrackedAsset.ASSET_TYPE_UNIQUE
                or swap_offer.offer_amount != Decimal('1')
            ):
                messages.error(request, 'Atomic swaps only support one unique asset (NFT) on the offered side.')
                return redirect('available_swap_offers')

            try:
                seller_available = _get_seller_amount(swap_offer, current_network)
            except Exception as exc:
                messages.error(request, str(exc))
                return redirect('available_swap_offers')
            if seller_available < swap_offer.offer_amount:
                messages.error(request, 'Swap initiator does not have enough unlocked asset balance for settlement.')
                return redirect('available_swap_offers')

            try:
                normalized_offer_amount = _normalize_swap_amount_for_asset(
                    swap_offer.offer_token,
                    swap_offer.offer_amount,
                    current_network,
                )
                normalized_request_amount = _normalize_swap_amount_for_asset(
                    swap_offer.request_token,
                    swap_offer.request_amount,
                    current_network,
                )
            except ValueError as exc:
                messages.error(request, str(exc))
                return redirect('available_swap_offers')

            buyer_available_settlement = _get_available_token_amount(
                request.user,
                swap_offer.request_token,
                current_network,
                exclude_offer_id=swap_offer.id,
            )
            if buyer_available_settlement < normalized_request_amount:
                messages.error(request, f'You do not have enough unlocked {swap_offer.request_token} balance for this swap.')
                return redirect('available_swap_offers')

            try:
                _require_swap_fees(request.user, swap_offer.request_token, normalized_request_amount)
            except Exception as exc:
                messages.error(request, str(exc))
                return redirect('available_swap_offers')

            original_counterparty_id = swap_offer.counterparty_id
            SwapFundingLock.objects.create(
                swap_offer=swap_offer,
                user=swap_offer.initiator,
                token_symbol=normalize_asset_name(swap_offer.offer_token),
                amount=normalized_offer_amount,
                status='locked',
            )
            SwapFundingLock.objects.create(
                swap_offer=swap_offer,
                user=request.user,
                token_symbol=normalize_asset_name(swap_offer.request_token),
                amount=normalized_request_amount,
                status='locked',
            )
            swap_offer.counterparty = request.user
            swap_offer.status = 'settling'
            swap_offer.settlement_error = ''
            swap_offer.settlement_started_at = timezone.now()
            swap_offer.settlement_temp_txid = ''
            swap_offer.settlement_signed_tx = ''
            swap_offer.settlement_offer_was_public = original_counterparty_id is None
            settlement_started_at = swap_offer.settlement_started_at
            swap_offer.save(update_fields=[
                'counterparty',
                'status',
                'settlement_signed_tx',
                'settlement_offer_was_public',
                'settlement_error',
                'settlement_started_at',
                'settlement_temp_txid',
                'updated_at',
            ])
            channel_message = record_atomic_swap_stage_event(
                swap_offer,
                stage='settlement_lock_created',
                actor_username=request.user.username,
                actor_user=request.user,
                details={
                    'seller_lock_amount': str(normalized_offer_amount),
                    'buyer_lock_amount': str(normalized_request_amount),
                },
            )
            if channel_message.status != 'broadcasted':
                swap_offer.status = 'pending'
                swap_offer.counterparty_id = original_counterparty_id
                swap_offer.settlement_error = (
                    channel_message.error_message
                    or 'The atomic swap messaging channel could not publish settlement_lock_created.'
                )
                swap_offer.settlement_started_at = None
                swap_offer.save(update_fields=[
                    'counterparty',
                    'status',
                    'settlement_error',
                    'settlement_started_at',
                    'updated_at',
                ])
                SwapFundingLock.objects.filter(swap_offer=swap_offer, status='locked').delete()
                messages.error(request, swap_offer.settlement_error)
                return redirect('available_swap_offers')

        try:
            seller_address = _get_user_primary_address(swap_offer.initiator)
            buyer_address = _get_user_primary_address(request.user)
            if not seller_address or not buyer_address:
                raise Exception('Both parties need a wallet address before settlement can begin.')

            seller_wif = None if swap_offer.hold else _derive_user_wif_for_address(swap_offer.initiator, seller_address)
            buyer_wif = _derive_user_wif_for_address(request.user, buyer_address)
            if swap_offer.hold:
                tx_data = None
                signed_tx = holds.build_swap(
                    swap_offer, buyer_address, buyer_wif, normalized_offer_amount, normalized_request_amount,
                )['signed']
            elif swap_offer.request_token.upper() == 'EVR':
                tx_data = create_raw_atomic_asset_evr_swap_transaction(
                    seller_address=seller_address,
                    buyer_address=buyer_address,
                    asset_name=swap_offer.offer_token,
                    asset_quantity=normalized_offer_amount,
                    payment_evr=normalized_request_amount,
                )
            else:
                tx_data = create_raw_atomic_asset_asset_swap_transaction(
                    seller_address=seller_address,
                    buyer_address=buyer_address,
                    seller_asset_name=swap_offer.offer_token,
                    seller_asset_quantity=normalized_offer_amount,
                    buyer_asset_name=swap_offer.request_token,
                    buyer_asset_quantity=normalized_request_amount,
                )
            if tx_data:
                signed_tx = sign_raw_transaction(tx_data['raw_tx'], wif_keys=[seller_wif, buyer_wif])
            signed_txid = signed_transaction_id(signed_tx)
        except Exception as exc:
            released_offer = release_swap_settlement(
                offer_id,
                error=str(exc),
                started_at=settlement_started_at,
            )
            if released_offer is not None:
                record_atomic_swap_stage_event(
                    released_offer,
                    stage='settlement_build_failed',
                    actor_username=request.user.username,
                    actor_user=request.user,
                    details={'error': str(exc)},
                )
            messages.error(request, f'Unable to build the atomic swap transaction: {str(exc)}')
            return redirect('available_swap_offers')

        # Persist exactly what will be sent before sending it. Whatever happens
        # next, the settlement can then be found on chain or safely re-sent.
        with transaction.atomic():
            settling_offer = SwapOffer.objects.select_for_update().get(
                id=offer_id,
                network_mode=current_network,
            )
            still_ours = (
                settling_offer.status == 'settling'
                and settling_offer.counterparty_id == request.user.id
                and settling_offer.settlement_started_at == settlement_started_at
                and not settling_offer.settlement_signed_tx
            )
            if still_ours:
                settling_offer.settlement_temp_txid = signed_txid
                settling_offer.settlement_signed_tx = signed_tx
                settling_offer.save(update_fields=[
                    'settlement_temp_txid',
                    'settlement_signed_tx',
                    'updated_at',
                ])
        if not still_ours:
            messages.error(request, 'This atomic swap changed before settlement, so nothing was sent.')
            return redirect('available_swap_offers')

        try:
            txid = submit_signed_transaction(signed_tx)
        except BroadcastUncertain as exc:
            with transaction.atomic():
                uncertain_offer = SwapOffer.objects.select_for_update().get(
                    id=offer_id,
                    network_mode=current_network,
                )
                is_uncertain = uncertain_offer.status == 'settling'
                if is_uncertain:
                    uncertain_offer.settlement_error = (
                        f'Broadcast outcome requires reconciliation before retrying: {str(exc)}'
                    )
                    uncertain_offer.save(update_fields=['settlement_error', 'updated_at'])
            if is_uncertain:
                record_atomic_swap_stage_event(
                    uncertain_offer,
                    stage='settlement_pending_reconciliation',
                    actor_username=request.user.username,
                    actor_user=request.user,
                    txid=signed_txid,
                    details={'error': str(exc)},
                )
            messages.error(request, 'The atomic swap broadcast needs reconciliation before it can be retried.')
            return redirect('available_swap_offers')
        except Exception as exc:
            # Nothing reached the network, so the offer can be retried.
            released_offer = release_swap_settlement(
                offer_id,
                error=str(exc),
                started_at=settlement_started_at,
            )
            if released_offer is not None:
                record_atomic_swap_stage_event(
                    released_offer,
                    stage='settlement_build_failed',
                    actor_username=request.user.username,
                    actor_user=request.user,
                    details={'error': str(exc)},
                )
            messages.error(request, f'The network did not accept the atomic swap: {str(exc)}')
            return redirect('available_swap_offers')

        settled_offer = complete_swap_settlement(offer_id, txid)
        if settled_offer is not None:
            try:
                record_atomic_swap_stage_event(
                    settled_offer,
                    stage='settlement_broadcasted',
                    actor_username=request.user.username,
                    actor_user=request.user,
                    txid=txid,
                    details={'status': 'completed'},
                )
            except Exception:
                logger.exception('Unable to record settlement event for swap offer %s', offer_id)

        messages.success(
            request,
            f'Atomic swap broadcast successfully. Transaction ID: {txid}',
        )
        return redirect('my_swap_history')
    
    context = {
        'swap_offer': swap_offer,
    }
    return render(request, 'defi/accept_swap_offer.html', context)

@login_required
@password_required('make this swap', recent_ok=True)
def accept_shared_swap(request, shared_id):
    """Look at an offer from another copy of DeFi Tome, and take it."""
    shared = get_object_or_404(SharedSwap, pk=shared_id, network_mode=get_current_network_mode())
    if request.method == 'POST':
        try:
            shared_swaps.take(request.user, shared)
        except shared_swaps.SharedSwapError as exc:
            messages.error(request, str(exc))
            return redirect('accept_shared_swap', shared_id=shared.pk)
        messages.success(request, 'Your half of the swap is signed and on its way to the other site.')
        return redirect('my_swap_history')
    return render(request, 'defi/shared_swap.html', {
        'shared': shared,
        'is_open': shared_swaps.current(shared.network_mode).filter(pk=shared.pk).exists(),
        'can_take': shared_swaps.can_send(shared.network_mode),
    })


@login_required
def cancel_swap_offer(request, offer_id):
    """Allow the creator to manually remove a cancellable atomic swap."""
    swap_offer = get_object_or_404(
        SwapOffer,
        id=offer_id,
        initiator=request.user,
        network_mode=get_current_network_mode(),
    )

    removable_statuses = {'pending', 'settling', 'accepted'}
    if swap_offer.status not in removable_statuses:
        messages.error(request, 'This swap can no longer be removed.')
        return redirect('my_swap_offers')

    if request.method == 'POST':
        with transaction.atomic():
            swap_offer = SwapOffer.objects.select_for_update().get(
                id=offer_id,
                initiator=request.user,
                network_mode=get_current_network_mode(),
            )
            if swap_offer.status not in removable_statuses:
                messages.error(request, 'This swap can no longer be removed.')
                return redirect('my_swap_offers')

            if swap_offer.status == 'settling' and swap_offer.settlement_temp_txid:
                messages.error(
                    request,
                    'This swap has already been signed and may be on the network, '
                    'so it cannot be removed until its settlement is confirmed.',
                )
                return redirect('my_swap_offers')

            swap_offer.status = 'cancelled'
            swap_offer.settlement_error = (
                f'{swap_offer.settlement_error}\nCreator manually removed this swap.'
                if swap_offer.settlement_error else 'Creator manually removed this swap.'
            )
            swap_offer.save(update_fields=['status', 'settlement_error', 'updated_at'])
            _release_offer_funding_locks(swap_offer)
            record_atomic_swap_stage_event(
                swap_offer,
                stage='swap_cancelled',
                actor_username=request.user.username,
                actor_user=request.user,
                # The EVR held with the offer pays for this record.
                payer=swap_offer.hold or request.user,
                details={'reason': 'initiator_cancelled_swap'},
            )

        if swap_offer.hold:
            holds.try_step(swap_offer.hold)
            messages.success(
                request, f'The offer is down. {swap_offer.offer_token} and what is left of the EVR are on their way '
                'back to your wallet.',
            )
        else:
            messages.success(request, 'Atomic swap removed and all settlement locks released.')
        return redirect('my_swap_offers')
    
    context = {
        'swap_offer': swap_offer,
    }
    return render(request, 'defi/cancel_swap_offer.html', context)

@login_required
def my_swap_offers(request):
    """Display a user's created atomic swaps."""
    purge_expired_swap_offers(network_mode=get_current_network_mode())
    offers = SwapOffer.objects.filter(
        initiator=request.user,
        network_mode=get_current_network_mode(),
    ).select_related('hold').order_by('-created_at')

    context = {
        'offers': offers,
        'returning': OfferHold.objects.here().filter(user=request.user, status=OfferHold.CLOSING),
        'is_sharing': relays.is_configured() and shared_swaps.can_send(get_current_network_mode()),
        'can_share_listings': relays.is_configured(),
        'bitcoin_listings': [
            {'listing': listing, 'url': request.build_absolute_uri(reverse('lightning_offer', args=[listing.token]))}
            for listing in bitcoin_market.own_listings(request.user)
        ],
    }
    return render(request, 'defi/my_swap_offers.html', context)

@login_required
def available_swap_offers(request):
    """Display atomic swaps available to the user."""
    current_network = get_current_network_mode()
    purge_expired_swap_offers(network_mode=current_network)

    # Show atomic swaps that are:
    # 1. Open: not taken, not over, and the item is where it should be
    # 2. Either no counterparty or counterparty is current user
    # 3. Not created by current user
    offers = SwapOffer.objects.open().filter(
        Q(network_mode=current_network),
        Q(counterparty__isnull=True) | Q(counterparty=request.user)
    ).exclude(
        initiator=request.user
    ).order_by('-created_at')
    
    pay = request.GET.get('pay')
    pay = pay if pay in ('coins', 'bitcoin') and bitcoin_market.is_available() else ''
    coin = normalize_asset_name(request.GET.get('coin'))
    if coin:
        offers = offers.filter(offer_token=coin)
    cards = [] if pay == 'coins' else bitcoin_market.for_sale(request.user, coin)

    context = {
        'offers': offers,
        'items': bitcoin_market.with_swaps(
            [] if pay == 'bitcoin' else offers, cards,
            [] if pay == 'bitcoin' else shared_swaps.current(current_network, coin)[:200],
        ),
        'pay': pay,
        'coin': coin,
    }
    return render(request, 'defi/available_swap_offers.html', context)

@login_required
def my_swap_history(request):
    """Display a user's completed atomic swap history."""
    swaps = P2PSwapTransaction.objects.filter(
        Q(initiator=request.user) | Q(counterparty=request.user),
        swap_offer__network_mode=get_current_network_mode(),
    ).order_by('-completed_at')
    
    trades = [{'swap': swap, 'at': swap.completed_at} for swap in swaps] + bitcoin_market.own_trades(request.user)
    trades += [{'shared': trade, 'at': trade.created_at} for trade in SharedSwapTrade.objects.filter(
        user=request.user, network_mode=get_current_network_mode(),
    )]
    context = {
        'swaps': swaps,
        'trades': sorted(trades, key=lambda trade: trade['at'], reverse=True),
        **(earnings.page_context(request.user) if bitcoin_market.is_available() else {}),
    }
    return render(request, 'defi/my_swap_history.html', context)
