from django.shortcuts import render, redirect, get_object_or_404
from django.http import JsonResponse
from django.contrib.auth.decorators import login_required
from django.contrib import messages
import base64
from dataclasses import dataclass
import logging
from decimal import Decimal, InvalidOperation, ROUND_DOWN
import mimetypes
from django.db import IntegrityError, transaction
from django.db.models import DecimalField, Exists, F, OuterRef, Q, Sum
from django.db.models import ExpressionWrapper
from io import BytesIO
from django.utils import timezone
from django.utils.text import get_valid_filename
from django.urls import reverse
from django.views.decorators.http import require_POST
from urllib.parse import urlencode
from Exchange import fees as company_fees
from . import shared_markets
from .models import (
    Listing, ListingItem, TradingPair, LimitOrder,
    MarketFavorite, MarketOrder, StopLossOrder, OrderExecution, BalanceLock,
    SharedMarketTrade, SharedOrder, UniqueAssetMintRequest,
)
from Wallet.models import TrackedAssetHolding, WalletAddress
from Wallet.wallet import Wallet
from Lightning import market as bitcoin_market, relays
from Lightning.holdings import can_be_sold
from User.password_check import password_required
from Wallet.addresses import store_wallet_address
from Wallet.asset_display import short_name
from Wallet.asset_names import normalize_asset_name
from Wallet.asset_tracking import classify_asset_type, sync_tracked_assets
from Wallet.holder_rules import HolderRefused, check_receiver, is_members_only
from Wallet.models import TrackedAsset
from Wallet.asset_units import amount_quantum_for_units, get_asset_units, normalize_amount_for_asset
from Wallet.rpc import (
    BroadcastUncertain,
    InsufficientSpendableBalance,
    create_and_send_atomic_asset_asset_swap_transaction,
    create_and_send_atomic_asset_evr_swap_transaction,
    create_and_send_issue_unique_transaction,
)
from Tome.rpc_client import RPC, get_current_network_mode
from Settings.access import FEATURE_MARKET_MANAGEMENT, user_has_feature_access
from Media.kubo_api import KuboAPIUploader
from Media.asset_metadata import SPEC_FIELDS, read_asset_metadata
from Media.models import IPFSUpload
from Tome.qr import build_qr_data_uri
from DeFi.message_channels import (
    ATOMIC_SWAP_REQUIRED_STAGES,
    get_active_atomic_swap_policy,
    record_atomic_swap_stage_event,
    record_market_stage_event,
)
from .fills import (
    UnverifiedSettlement,
    begin_fill,
    mark_fill_uncertain,
    release_fill,
    settle_fill,
    sync_order_balance_lock as _sync_order_balance_lock,
)
from .metadata import (
    build_unique_metadata_payload,
    extract_cid_from_uri,
    normalize_unique_asset_metadata,
    validate_unique_asset_metadata,
)


logger = logging.getLogger(__name__)


def _redirect_to_order_book(pair_id=None):
    if not pair_id:
        return redirect('markets')
    pair_slug = TradingPair.objects.filter(pk=pair_id).values_list('pair_slug', flat=True).first()
    if not pair_slug:
        return redirect('markets')
    return redirect('dex_orderbook', pair_slug=pair_slug)
import json
import os
import uuid
MARKET_QUOTE_TOKEN = 'EVR'
MARKETABLE_ASSET_TYPES = {
    TrackedAsset.ASSET_TYPE_MAIN,
    TrackedAsset.ASSET_TYPE_SUB,
    TrackedAsset.ASSET_TYPE_RESTRICTED,
}
# Spec fields the mint form sets itself instead of asking for them under "More details".
MINT_FORM_MANAGED_FIELDS = {'symbol', 'name', 'description', 'description_mime', 'image_url', 'icon'}
UNIQUE_ASSET_TYPES = {TrackedAsset.ASSET_TYPE_UNIQUE}
ADMIN_ASSET_TYPES = {TrackedAsset.ASSET_TYPE_ADMIN}
SETTLEMENT_ASSET_TYPES = {
    TrackedAsset.ASSET_TYPE_MAIN,
    TrackedAsset.ASSET_TYPE_SUB,
}


def _is_unique_asset(symbol):
    return classify_asset_type(str(symbol or '').strip()) in UNIQUE_ASSET_TYPES


def _is_admin_asset(symbol):
    return classify_asset_type(str(symbol or '').strip()) in ADMIN_ASSET_TYPES


def _get_asset_ipfs_cid(asset_data):
    if not isinstance(asset_data, dict):
        return ''
    for key in ('ipfs_hash', 'ipfshash', 'ipfs'):
        value = str(asset_data.get(key) or '').strip()
        if value:
            return value
    return ''


def _get_nft_image_uri_template(user):
    user_wallet = getattr(user, 'user_wallet', None)
    wallet_preferences = getattr(user_wallet, 'preferences', None) if user_wallet else None
    template = getattr(wallet_preferences, 'nft_image_uri_template', '') if wallet_preferences else ''
    return template or 'ipfs://{cid}/{filename}'


def _build_nft_image_uri(user, cid, original_filename):
    template = _get_nft_image_uri_template(user)
    safe_filename = get_valid_filename(os.path.basename(str(original_filename or 'asset').strip() or 'asset'))
    return template.replace('{cid}', str(cid)).replace('{filename}', safe_filename)


def _upload_qr_image_to_ipfs(qr_payload, file_name='qrcode.svg'):
    data_uri = build_qr_data_uri(qr_payload)
    if not data_uri:
        return None

    prefix = 'data:image/svg+xml;base64,'
    if not data_uri.startswith(prefix):
        return None

    svg_bytes = base64.b64decode(data_uri[len(prefix):])
    return KuboAPIUploader().upload_fileobj(
        BytesIO(svg_bytes),
        file_name=file_name,
        pin=True,
        cid_version=0,
        show_in_files=True,
    )


def _mint_detail_fields(post_data):
    """Describe the optional metadata inputs of the mint form with their submitted values."""
    return [
        {'key': key, 'label': label, 'value': post_data.get(f'mint_meta_{key}', '').strip()}
        for key, label in SPEC_FIELDS.items()
        if key not in MINT_FORM_MANAGED_FIELDS
    ]


def _read_mint_details(request):
    """Collect the optional spec fields submitted with the mint form."""
    details = {item['key']: item['value'] for item in _mint_detail_fields(request.POST) if item['value']}
    if 'forsale' in details:
        details['forsale'] = details['forsale'] == 'true'
    icon_file = request.FILES.get('mint_icon_file')
    if icon_file:
        details['icon'] = base64.b64encode(icon_file.read()).decode('ascii')
    return details


def _is_image_filename(filename):
    mime_type, _ = mimetypes.guess_type(str(filename or ''))
    return bool(mime_type and mime_type.startswith('image/'))


def _is_uploaded_image(uploaded_file):
    if not uploaded_file:
        return False
    content_type = str(getattr(uploaded_file, 'content_type', '') or '')
    if content_type.startswith('image/'):
        return True
    return _is_image_filename(getattr(uploaded_file, 'name', ''))


def _get_settlement_token_options(network_mode):
    tracked = TrackedAsset.objects.filter(
        network_mode=network_mode,
        asset_type__in=SETTLEMENT_ASSET_TYPES,
    ).order_by('symbol')
    symbols = []
    seen = {'EVR'}
    for asset in tracked:
        symbol = str(asset.symbol or '').strip().upper()
        if not symbol or symbol in seen:
            continue
        seen.add(symbol)
        symbols.append(symbol)
    return ['EVR', *symbols]


def _step_string_for_units(units):
    normalized_units = max(0, min(8, int(units or 0)))
    if normalized_units == 0:
        return '1'
    return f"0.{'0' * (normalized_units - 1)}1"


def _refresh_recent_mint_request_statuses(user, network_mode, max_items=25):
    requests = list(
        UniqueAssetMintRequest.objects.filter(
            creator=user,
            network_mode=network_mode,
            status__in=(
                UniqueAssetMintRequest.STATUS_PENDING,
                UniqueAssetMintRequest.STATUS_BROADCAST,
            ),
        ).exclude(mint_txid='').order_by('-created_at')[:max_items]
    )

    now = timezone.now()
    for mint_request in requests:
        try:
            tx_data = RPC.gettransaction(mint_request.mint_txid)
            confirmations = int((tx_data or {}).get('confirmations', 0))
            mint_request.confirmation_depth = max(0, confirmations)
            mint_request.last_checked_at = now
            mint_request.status = (
                UniqueAssetMintRequest.STATUS_CONFIRMED
                if confirmations > 0
                else UniqueAssetMintRequest.STATUS_BROADCAST
            )
            mint_request.error_message = ''
            mint_request.save(update_fields=['confirmation_depth', 'last_checked_at', 'status', 'error_message', 'updated_at'])
        except Exception as exc:
            mint_request.last_checked_at = now
            mint_request.error_message = str(exc)
            mint_request.save(update_fields=['last_checked_at', 'error_message', 'updated_at'])


def _is_marketable_token_asset(symbol):
    return classify_asset_type(str(symbol or '').strip()) in MARKETABLE_ASSET_TYPES


def _market_instrument_type(symbol):
    if classify_asset_type(str(symbol or '').strip()) == TrackedAsset.ASSET_TYPE_RESTRICTED:
        return TradingPair.INSTRUMENT_SECURITY_CAPABLE
    return TradingPair.INSTRUMENT_TOKEN


def _marketable_asset_balances(asset_balances):
    return {
        symbol: balance
        for symbol, balance in asset_balances.items()
        if symbol != MARKET_QUOTE_TOKEN and _is_marketable_token_asset(symbol)
    }


def _get_user_token_balance(user, token_symbol):
    """Return the live chain balance, defaulting to zero when unavailable."""
    balance, _error = _fetch_user_token_balance(user, token_symbol)
    return balance


def _fetch_user_token_balance(user, token_symbol):
    """Return a live chain balance and an explicit refresh error."""
    address = _get_user_primary_address(user)
    if not address:
        return Decimal('0'), 'no_wallet_address'

    try:
        if token_symbol == 'EVR':
            balance_info = RPC.getaddressbalance(address)
            if isinstance(balance_info, dict) and 'balance' in balance_info:
                return Decimal(str(balance_info['balance'])) * Decimal('0.00000001'), ''
            return Decimal('0'), 'invalid_evr_balance_response'

        balances = RPC.listassetbalancesbyaddress(address) or {}
        if not isinstance(balances, dict):
            return Decimal('0'), 'invalid_asset_balance_response'
        return Decimal(str(balances.get(normalize_asset_name(token_symbol), 0))), ''
    except Exception as exc:
        return Decimal('0'), str(exc)


def _get_user_available_token_balance(user, token_symbol, live_balance=None):
    if live_balance is None:
        live_balance = _get_user_token_balance(user, token_symbol)
    reserved_balance = Decimal(str(BalanceLock.get_total_locked(
        user, token_symbol, network_mode=get_current_network_mode(),
    )))
    return max(Decimal('0'), live_balance - reserved_balance)


def _get_stored_user_token_balance(user, token_symbol, network_mode):
    normalized_symbol = normalize_asset_name(token_symbol)
    if normalized_symbol == MARKET_QUOTE_TOKEN:
        wallet = getattr(user, 'user_wallet', None)
        if wallet is None:
            return Decimal('0')
        field_name = f'evr_liquidity_{network_mode}'
        return Decimal(str(getattr(wallet, field_name, 0) or 0))

    quantity = TrackedAssetHolding.objects.filter(
        user=user,
        asset__symbol=normalized_symbol,
        asset__network_mode=network_mode,
    ).values_list('quantity', flat=True).first()
    return Decimal(str(quantity or 0))


def _get_stored_asset_units(token_symbol, network_mode, default_units=8):
    normalized_symbol = normalize_asset_name(token_symbol)
    if normalized_symbol == MARKET_QUOTE_TOKEN:
        return 8
    units = TrackedAsset.objects.filter(
        symbol=normalized_symbol,
        network_mode=network_mode,
    ).values_list('units', flat=True).first()
    if units is None:
        return default_units
    return max(0, min(8, int(units)))


def _get_verified_available_token_balance(user, token_symbol):
    live_balance, balance_error = _fetch_user_token_balance(user, token_symbol)
    if balance_error:
        raise ValueError(f'Unable to verify live {token_symbol} balance: {balance_error}')
    return _get_user_available_token_balance(
        user,
        token_symbol,
        live_balance=live_balance,
    )


def _check_can_receive(user, trading_pair, side):
    """Refuse an order for a members-only coin that could never reach this person. Raises HolderRefused, a ValueError."""
    wanted = trading_pair.base_token if side == 'buy' else trading_pair.quote_token
    if is_members_only(wanted):
        check_receiver(wanted, _get_user_primary_address(user))


def _create_reserved_limit_order(user, trading_pair, side, price, quantity):
    _check_can_receive(user, trading_pair, side)
    asset_symbol = trading_pair.quote_token if side == 'buy' else trading_pair.base_token
    required_amount = price * quantity if side == 'buy' else quantity
    with transaction.atomic():
        user._meta.model.objects.select_for_update().get(pk=user.pk)
        available_balance = _get_verified_available_token_balance(user, asset_symbol)
        if available_balance < required_amount:
            raise ValueError(
                f'Insufficient {asset_symbol} balance. '
                f'Required: {required_amount:.8f}, Available: {available_balance:.8f}'
            )
        order = LimitOrder.objects.create(
            user=user,
            trading_pair=trading_pair,
            side=side,
            price=price,
            quantity=quantity,
            status='pending',
        )
        _sync_order_balance_lock(order)
    return order


def _market_buy_capacity(
    user,
    trading_pair,
    sell_orders=None,
    quote_available=None,
    base_units=None,
):
    if quote_available is None:
        quote_available = _get_user_available_token_balance(user, trading_pair.quote_token)
    remaining_quote = quote_available
    capacity = Decimal('0')
    orders = sell_orders if sell_orders is not None else LimitOrder.objects.filter(
        trading_pair=trading_pair,
        side='sell',
        status__in=['pending', 'partial'],
    ).exclude(user=user).order_by('price', 'created_at')

    fee_rate = company_fees.rate(trading_pair)
    for order in orders:
        if remaining_quote <= 0 or order.price <= 0:
            break
        affordable_quantity = remaining_quote / (order.price * (1 + fee_rate))
        fill_quantity = min(order.matchable_quantity, affordable_quantity)
        capacity += fill_quantity
        remaining_quote -= fill_quantity * order.price * (1 + fee_rate)
        if fill_quantity < order.matchable_quantity:
            break

    if base_units is None:
        base_units = get_asset_units(
            trading_pair.base_token,
            trading_pair.network_mode,
        )
    return capacity.quantize(amount_quantum_for_units(base_units), rounding=ROUND_DOWN)


def _get_user_primary_address(user):
    """Get the user's primary wallet address for RPC balance checks."""
    user_wallet = getattr(user, 'user_wallet', None)
    if not user_wallet:
        return None

    address_record = WalletAddress.objects.filter(
        wallet=user_wallet,
        network_mode=get_current_network_mode(),
        is_change=False
    ).order_by('account', 'index').first()

    if address_record:
        return address_record.address

    # Fallback to deriving address from wallet entropy/passphrase
    try:
        return store_wallet_address(user_wallet, get_current_network_mode()).address
    except Exception:
        return None


def _derive_user_wif_for_address(user, address):
    """Derive the WIF for a user's address from stored entropy/passphrase."""
    user_wallet = getattr(user, 'user_wallet', None)
    if not user_wallet:
        raise Exception('No wallet found for user.')

    wallet_instance = Wallet(
        user_wallet.entropy,
        user_wallet.passphrase,
        network_mode=get_current_network_mode(),
    )
    return wallet_instance.get_wif_for_address(address)


def _settle_market_fill(trading_pair, buyer, seller, quantity, price, **company_fee):
    """Broadcast one raw atomic settlement and return its chain txid.

    company_fee: cut_address, cut_evr and seller_pays_cut, when the coin has a company (Exchange.fees).
    """
    if buyer.pk == seller.pk:
        raise ValueError('Users cannot execute against their own market orders.')

    buyer_address = _get_user_primary_address(buyer)
    seller_address = _get_user_primary_address(seller)
    if not buyer_address or not seller_address:
        raise ValueError('Both market participants must have a primary wallet address.')

    buyer_wif = _derive_user_wif_for_address(buyer, buyer_address)
    seller_wif = _derive_user_wif_for_address(seller, seller_address)
    normalized_quantity = normalize_amount_for_asset(
        quantity,
        trading_pair.base_token,
        trading_pair.network_mode,
        field_label='Fill quantity',
        strict=True,
    )
    quote_quantity = normalize_amount_for_asset(
        normalized_quantity * Decimal(str(price)),
        trading_pair.quote_token,
        trading_pair.network_mode,
        field_label='Fill total',
        strict=True,
    )

    if trading_pair.quote_token == MARKET_QUOTE_TOKEN:
        result = create_and_send_atomic_asset_evr_swap_transaction(
            seller_address=seller_address,
            buyer_address=buyer_address,
            asset_name=trading_pair.base_token,
            asset_quantity=normalized_quantity,
            payment_evr=quote_quantity,
            wif_keys=[seller_wif, buyer_wif],
            **company_fee,
        )
    else:
        result = create_and_send_atomic_asset_asset_swap_transaction(
            seller_address=seller_address,
            buyer_address=buyer_address,
            seller_asset_name=trading_pair.base_token,
            seller_asset_quantity=normalized_quantity,
            buyer_asset_name=trading_pair.quote_token,
            buyer_asset_quantity=quote_quantity,
            wif_keys=[seller_wif, buyer_wif],
        )

    txid = str(result.get('txid') or '').strip()
    if len(txid) != 64:
        # The broadcast call returned, so the transaction may already be on the network.
        raise UnverifiedSettlement('Market settlement did not return a valid transaction id.', txid=txid)
    return txid


def _get_user_asset_balances(user):
    """Return a dict of asset balances for the user's primary address."""
    address = _get_user_primary_address(user)
    if not address:
        return {}, 'no_wallet'

    try:
        balances = RPC.listassetbalancesbyaddress(address)
    except Exception as e:
        return {}, f'rpc_error: {str(e)}'

    if not isinstance(balances, dict):
        return {}, 'invalid_response'

    asset_balances = {}
    for symbol, amount in balances.items():
        if not symbol or not isinstance(symbol, str):
            continue
        try:
            amount_decimal = Decimal(str(amount))
        except (ValueError, InvalidOperation):
            continue
        if amount_decimal > 0:
            asset_balances[normalize_asset_name(symbol)] = amount_decimal

    sync_tracked_assets(user, asset_balances)
    return asset_balances, None


def _shown_pair(base, quote):
    """A market in a notice. The spaces keep it from being read as one sub asset (see the shorten filter)."""
    return f'{short_name(base)} / {short_name(quote)}'


def _format_asset_amount(amount):
    """Format Decimal amounts by trimming trailing zeros or flooring to int if whole."""
    amount_str = format(amount, 'f')
    if '.' in amount_str:
        amount_str = amount_str.rstrip('0').rstrip('.')
    return amount_str or '0'


def _create_initial_sell_orders(trading_pair, address, num_orders=100, target_total_price=Decimal('5000')):
    """
    Create initial sell orders for a trading pair with progressive pricing.
    Fetches asset balance from address and divides it across num_orders sell orders.
    Prices start low and increase progressively so total revenue equals target_total_price.
    
    Args:
        trading_pair: TradingPair to create orders for
        address: RPC address to fetch balances from
        num_orders: Number of sell orders to create (default 100)
        target_total_price: Total EVR revenue needed from all orders (default 5,000 for 10x return on 500 EVR creation cost)
    """
    try:
        balances = RPC.listassetbalancesbyaddress(address)
    except Exception as e:
        print(f"RPC error: {e}")
        return 0

    if not isinstance(balances, dict):
        print(f"Balances not a dict: {type(balances)}")
        return 0

    asset_balance = balances.get(trading_pair.base_token)
    if asset_balance is None:
        print(f"Asset {trading_pair.base_token} not found in balances: {balances}")
        return 0

    try:
        total_quantity = Decimal(str(asset_balance))
    except (ValueError, InvalidOperation) as e:
        print(f"Decimal conversion error: {e}")
        return 0

    if total_quantity <= 0:
        print(f"Total quantity <= 0: {total_quantity}")
        return 0

    quantity_per_order = total_quantity / num_orders
    price_per_token = target_total_price / total_quantity
    
    # Create progressive pricing: start at 20% below average, end at 20% above
    # This creates a fair price curve where early orders are cheaper, later orders more expensive
    start_price = price_per_token * Decimal('0.8')  # 80% of average
    end_price = price_per_token * Decimal('1.2')    # 120% of average
    price_increment = (end_price - start_price) / (num_orders - 1) if num_orders > 1 else Decimal('0')
    
    print(f"Creating {num_orders} sell orders for {trading_pair.base_token}/{trading_pair.quote_token}")
    print(f"Total quantity: {total_quantity}, quantity per order: {quantity_per_order}")
    print(f"Target total revenue: {target_total_price} EVR")
    print(f"Price per token: {price_per_token} EVR")
    print(f"Price range: {start_price} EVR (start) to {end_price} EVR (end)")

    from django.contrib.auth.models import User
    
    # Get or create system user
    system_user, created = User.objects.get_or_create(
        username='system',
        defaults={'email': 'system@defitome.local', 'is_active': True}
    )
    
    if not system_user:
        print("Could not create or get system user")
        return 0

    created_count = 0
    try:
        for i in range(num_orders):
            # Calculate price for this order (linear progression)
            order_price = start_price + (price_increment * i)
            
            LimitOrder.objects.create(
                user=system_user,
                trading_pair=trading_pair,
                side='sell',
                price=order_price,
                quantity=quantity_per_order,
                filled_quantity=Decimal('0'),
                status='pending'
            )
            created_count += 1
        
        print(f"Successfully created {created_count} sell orders")
        print(f"First order price: {start_price} EVR, Last order price: {end_price} EVR")
    except Exception as e:
        print(f"Error creating sell orders: {e}")
        return created_count

    return created_count


def _sync_markets_from_address(address):
    """Create EVR markets for assets held at an address, skipping sub-asset issuers."""
    try:
        balances = RPC.listassetbalancesbyaddress(address)
    except Exception:
        return 0

    if not isinstance(balances, dict):
        return 0

    created = 0
    for asset_symbol in balances.keys():
        if not asset_symbol or not isinstance(asset_symbol, str):
            continue
        if asset_symbol.endswith('!'):
            continue
        if asset_symbol == MARKET_QUOTE_TOKEN:
            continue
        if len(asset_symbol) > 10:
            continue

        pair_exists = TradingPair.objects.filter(
            base_token=asset_symbol,
            quote_token=MARKET_QUOTE_TOKEN,
        ).exists()
        if pair_exists:
            continue

        trading_pair = TradingPair.objects.create(
            base_token=asset_symbol,
            quote_token=MARKET_QUOTE_TOKEN,
            instrument_type=_market_instrument_type(asset_symbol),
            created_by=None,
            is_active=True,
        )
        
        # Create initial sell orders for synced markets
        _create_initial_sell_orders(trading_pair, address)
        
        created += 1

    return created

@login_required
@password_required(
    'trade or create items',
    recent_ok=True,
    when=lambda request: request.POST.get('action') != 'refresh_mint_statuses',
)
def create_listing(request):
    """Create unique-asset-only atomic swap offers with chain-backed metadata."""
    from DeFi import holds, shared_swaps
    from DeFi.models import SwapOffer
    from django.utils import timezone
    from datetime import timedelta
    from django.contrib.auth.models import User
    from .models import NFT

    asset_balances, balance_error = _get_user_asset_balances(request.user)
    unique_asset_balances = {
        symbol: balance
        for symbol, balance in asset_balances.items()
        if _is_unique_asset(symbol)
    }
    admin_asset_balances = {
        symbol: balance
        for symbol, balance in asset_balances.items()
        if _is_admin_asset(symbol)
    }

    asset_options = [
        {
            'symbol': symbol,
            'balance_display': _format_asset_amount(balance),
            'balance_value': _format_asset_amount(balance),
            'is_nft': True,
        }
        for symbol, balance in sorted(unique_asset_balances.items(), key=lambda item: item[0])
    ]
    admin_asset_options = sorted(admin_asset_balances.keys())
    media_uploads = IPFSUpload.objects.filter(
        user=request.user,
    ).exclude(ipfs_hash='').order_by('-created_at')[:100]
    media_upload_options = [
        upload for upload in media_uploads
        if _is_image_filename(upload.display_filename)
    ]
    current_network = get_current_network_mode()
    active_channel_policy = get_active_atomic_swap_policy(
        current_network,
        required_stages=ATOMIC_SWAP_REQUIRED_STAGES,
    )
    settlement_token_options = _get_settlement_token_options(current_network)
    all_users = User.objects.exclude(id=request.user.id).filter(is_active=True).order_by('username')

    if balance_error == 'no_wallet':
        messages.error(request, 'No wallet found. Please create a wallet before creating an atomic swap.')
    elif balance_error and balance_error.startswith('rpc_error'):
        messages.error(request, 'Unable to fetch asset balances from RPC. Please try again.')
    elif balance_error == 'invalid_response':
        messages.error(request, 'Unexpected RPC response while fetching asset balances.')

    def _render(extra_context=None):
        nft_image_uri_template = _get_nft_image_uri_template(request.user)
        recent_mint_requests = UniqueAssetMintRequest.objects.filter(
            creator=request.user,
            network_mode=current_network,
        ).order_by('-created_at')[:10]
        context = {
            'asset_options': asset_options,
            'admin_asset_options': admin_asset_options,
            'settlement_token_options': settlement_token_options,
            'asset_balances': asset_balances,
            'all_users': all_users,
            'preferred_token': 'EVR',
            'network_mode': current_network,
            'nft_image_uri_template': nft_image_uri_template,
            'recent_mint_requests': recent_mint_requests,
            'media_upload_options': media_upload_options,
            'mint_detail_fields': _mint_detail_fields(request.POST),
            'is_sharing': relays.is_configured() and shared_swaps.can_send(current_network),
        }
        if extra_context:
            context.update(extra_context)
        return render(request, 'listings/create_listing.html', context)

    if request.method == 'POST' and request.POST.get('action') == 'refresh_mint_statuses':
        _refresh_recent_mint_request_statuses(request.user, current_network)
        messages.info(request, 'Mint status refresh completed.')
        return redirect('create_listing')

    if request.method == 'POST' and request.POST.get('action') == 'mint_unique_asset':
        mint_admin_asset = request.POST.get('mint_admin_asset', '').strip().upper()
        mint_asset_tag = request.POST.get('mint_asset_tag', '').strip()
        mint_name = request.POST.get('mint_name', '').strip()
        mint_description = request.POST.get('mint_description', '').strip()
        mint_image_file = request.FILES.get('mint_image_file')
        mint_existing_upload_id = request.POST.get('mint_existing_upload_id', '').strip()
        mint_image_uri = ''
        mint_image_cid = ''
        mint_image_name = ''
        selected_media_upload = None

        if mint_image_file and mint_existing_upload_id:
            messages.error(request, 'Choose either a new image upload or an existing media image, not both.')
            return _render({
                'mint_admin_asset': mint_admin_asset,
                'mint_asset_tag': mint_asset_tag,
                'mint_name': mint_name,
                'mint_description': mint_description,
                'mint_existing_upload_id': mint_existing_upload_id,
            })

        if mint_image_file and not _is_uploaded_image(mint_image_file):
            messages.error(request, 'Metadata image must be an image file.')
            return _render({
                'mint_admin_asset': mint_admin_asset,
                'mint_asset_tag': mint_asset_tag,
                'mint_name': mint_name,
                'mint_description': mint_description,
                'mint_existing_upload_id': mint_existing_upload_id,
            })

        if not mint_admin_asset or mint_admin_asset not in admin_asset_balances:
            messages.error(request, 'Choose a control token from your wallet first.')
            return _render({'mint_asset_tag': mint_asset_tag, 'mint_name': mint_name, 'mint_description': mint_description})

        if not mint_asset_tag:
            messages.error(request, 'Unique asset tag is required.')
            return _render({'mint_admin_asset': mint_admin_asset, 'mint_asset_tag': mint_asset_tag, 'mint_name': mint_name, 'mint_description': mint_description})

        if '#' in mint_asset_tag or any(char.isspace() for char in mint_asset_tag):
            messages.error(request, 'Unique asset tag must not contain # or whitespace.')
            return _render({'mint_admin_asset': mint_admin_asset, 'mint_asset_tag': mint_asset_tag, 'mint_name': mint_name, 'mint_description': mint_description})

        if mint_existing_upload_id:
            selected_media_upload = IPFSUpload.objects.filter(
                user=request.user,
                pk=mint_existing_upload_id,
            ).exclude(ipfs_hash='').first()
            if not selected_media_upload:
                messages.error(request, 'Select a valid uploaded media file for metadata image.')
                return _render({
                    'mint_admin_asset': mint_admin_asset,
                    'mint_asset_tag': mint_asset_tag,
                    'mint_name': mint_name,
                    'mint_description': mint_description,
                    'mint_existing_upload_id': mint_existing_upload_id,
                })
            if not _is_image_filename(selected_media_upload.display_filename):
                messages.error(request, 'Selected media must be an image file for metadata v1.')
                return _render({
                    'mint_admin_asset': mint_admin_asset,
                    'mint_asset_tag': mint_asset_tag,
                    'mint_name': mint_name,
                    'mint_description': mint_description,
                    'mint_existing_upload_id': mint_existing_upload_id,
                })

        root_name = mint_admin_asset[:-1]
        if not root_name:
            messages.error(request, 'That control token is not valid.')
            return _render({'mint_admin_asset': mint_admin_asset, 'mint_asset_tag': mint_asset_tag, 'mint_name': mint_name, 'mint_description': mint_description})

        unique_asset_name = f'{root_name}#{mint_asset_tag}'
        if UniqueAssetMintRequest.objects.filter(
            network_mode=current_network,
            unique_asset_name=unique_asset_name,
        ).exclude(status=UniqueAssetMintRequest.STATUS_FAILED).exists():
            messages.error(request, f'A mint record for {unique_asset_name} already exists on this network.')
            return _render({'mint_admin_asset': mint_admin_asset, 'mint_asset_tag': mint_asset_tag, 'mint_name': mint_name, 'mint_description': mint_description})

        try:
            mint_details = _read_mint_details(request)
            # Check the typed fields before anything is uploaded or broadcast.
            build_unique_metadata_payload(
                root_name, mint_asset_tag, mint_name, mint_description, '', mint_details,
            )
            if mint_image_file:
                image_upload = KuboAPIUploader().upload_fileobj(
                    mint_image_file,
                    file_name=mint_image_file.name,
                    pin=True,
                    cid_version=0,
                    show_in_files=True,
                )
                mint_image_cid = image_upload.cid
                mint_image_name = image_upload.name
                mint_image_uri = _build_nft_image_uri(request.user, image_upload.cid, image_upload.name)
                IPFSUpload.objects.create(
                    user=request.user,
                    original_filename=image_upload.name,
                    ipfs_hash=image_upload.cid,
                )
            elif selected_media_upload:
                mint_image_cid = selected_media_upload.ipfs_hash
                mint_image_name = selected_media_upload.display_filename
                mint_image_uri = _build_nft_image_uri(
                    request.user,
                    selected_media_upload.ipfs_hash,
                    selected_media_upload.display_filename,
                )
            else:
                qr_upload = _upload_qr_image_to_ipfs(unique_asset_name, file_name=f'{unique_asset_name}.svg')
                if qr_upload:
                    mint_image_cid = qr_upload.cid
                    mint_image_name = qr_upload.name
                    mint_image_uri = _build_nft_image_uri(request.user, qr_upload.cid, qr_upload.name)

            normalized_metadata, metadata_version = build_unique_metadata_payload(
                root_name=root_name,
                asset_tag=mint_asset_tag,
                name=mint_name,
                description=mint_description,
                image=mint_image_uri,
                extra_fields=mint_details,
            )
            metadata_bytes = json.dumps(
                normalized_metadata,
                separators=(',', ':'),
                sort_keys=True,
            ).encode('utf-8')
            upload_result = KuboAPIUploader().upload_bytes(
                metadata_bytes,
                file_name=f'{root_name}_{mint_asset_tag}_metadata.json',
                pin=True,
                cid_version=0,
                show_in_files=True,
            )

            mint_record, _created = UniqueAssetMintRequest.objects.update_or_create(
                network_mode=current_network,
                unique_asset_name=unique_asset_name,
                defaults={
                    'creator': request.user,
                    'admin_asset_symbol': mint_admin_asset,
                    'root_name': root_name,
                    'asset_tag': mint_asset_tag,
                    'metadata_ipfs_cid': upload_result.cid,
                    'metadata_version': metadata_version,
                    'metadata_json': normalized_metadata,
                    'mint_txid': '',
                    'status': UniqueAssetMintRequest.STATUS_PENDING,
                    'confirmation_depth': 0,
                    'last_checked_at': None,
                    'error_message': '',
                },
            )

            issuer_address = _get_user_primary_address(request.user)
            if not issuer_address:
                raise Exception('No primary wallet address found for minting.')
            issuer_wif = _derive_user_wif_for_address(request.user, issuer_address)

            issuance_result = create_and_send_issue_unique_transaction(
                from_address=issuer_address,
                issuer_address=issuer_address,
                root_name=root_name,
                asset_tags=[mint_asset_tag],
                ipfs_hashes=[upload_result.cid],
                wif_keys=[issuer_wif],
            )
            txid = issuance_result.get('txid') if isinstance(issuance_result, dict) else issuance_result
            txid = str(txid or '').strip()
            if not txid:
                raise Exception('Unique asset broadcast did not return a transaction ID.')
            mint_record.status = UniqueAssetMintRequest.STATUS_BROADCAST
            mint_record.mint_txid = txid
            mint_record.confirmation_depth = 0
            mint_record.last_checked_at = timezone.now()
            mint_record.save(update_fields=['status', 'mint_txid', 'confirmation_depth', 'last_checked_at', 'updated_at'])

            messages.success(
                request,
                f'Unique asset mint broadcast for {unique_asset_name}. TXID: {txid}. Wait for confirmation, then create the swap.',
            )
            return redirect('create_listing')
        except Exception as exc:
            failed_record = UniqueAssetMintRequest.objects.filter(
                creator=request.user,
                network_mode=current_network,
                unique_asset_name=unique_asset_name,
            ).order_by('-created_at').first()
            if failed_record:
                failed_record.status = UniqueAssetMintRequest.STATUS_FAILED
                failed_record.error_message = str(exc)
                failed_record.save(update_fields=['status', 'error_message', 'updated_at'])
            messages.error(request, f'Unable to mint unique asset: {str(exc)}')
            return _render({
                'mint_admin_asset': mint_admin_asset,
                'mint_asset_tag': mint_asset_tag,
                'mint_name': mint_name,
                'mint_description': mint_description,
                'mint_existing_upload_id': mint_existing_upload_id,
            })

    if request.method == 'POST':
        price = request.POST.get('price', '').strip()
        token_offered = normalize_asset_name(request.POST.get('token_offered'))
        preferred_token = request.POST.get('preferred_token', 'EVR').strip().upper()
        counterparty_username = request.POST.get('counterparty', '').strip()
        # Empty = it stands until it is taken down.
        expiry_days = request.POST.get('expiry_days', '').strip()
        if request.POST.get('ends') == 'never':
            expiry_days = ''

        if active_channel_policy is None:
            messages.error(request, 'Atomic swaps require a verified active messaging channel for the full swap lifecycle.')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        if not token_offered or not _is_unique_asset(token_offered):
            messages.error(request, 'Atomic swap offers only support unique assets, which have a # in their name.')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        if preferred_token not in settlement_token_options:
            messages.error(request, 'Settlement asset must be EVR or a tracked main/sub asset on this network.')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        if not price:
            messages.error(request, 'Settlement amount is required.')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        selected_balance = unique_asset_balances.get(token_offered)
        if selected_balance is None or selected_balance < Decimal('1'):
            messages.error(request, 'Selected unique asset is not available in your wallet.')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        try:
            price_decimal = Decimal(price)
            expiry_days_int = int(expiry_days) if expiry_days else None
            if request.POST.get('ends') == 'days' and expiry_days_int is None:
                raise ValueError('Enter after how many days the offer ends.')
            if price_decimal <= 0:
                raise ValueError('Price must be greater than zero.')
            if expiry_days_int is not None and not 1 <= expiry_days_int <= 365:
                raise ValueError('Expiry must be between 1 and 365 days.')
            price_decimal = normalize_amount_for_asset(
                price_decimal,
                preferred_token,
                current_network,
                field_label='Settlement amount',
                strict=True,
            )
        except (InvalidOperation, ValueError) as exc:
            messages.error(request, f'Invalid numeric input: {str(exc)}')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        counterparty = None
        if counterparty_username:
            try:
                counterparty = User.objects.get(username=counterparty_username)
                if counterparty == request.user:
                    raise ValueError('Cannot create an atomic swap with yourself.')
            except User.DoesNotExist:
                messages.error(request, f'User {counterparty_username} not found.')
                return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})
            except ValueError as exc:
                messages.error(request, str(exc))
                return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        try:
            asset_data = RPC.getassetdata(token_offered)
            if not isinstance(asset_data, dict) or not asset_data:
                raise Exception('The Evrmore node could not find this asset.')
            metadata_cid = _get_asset_ipfs_cid(asset_data)
            if metadata_cid:
                metadata_payload = KuboAPIUploader().download_json(metadata_cid)
            elif asset_data.get('txid') or asset_data.get('txid_hash'):
                raise Exception('The asset points to a transaction instead of a details file.')
            else:
                # Details are optional on Evrmore. The asset name stands in for the title.
                metadata_payload = {}
            normalized_metadata, metadata_version = validate_unique_asset_metadata(
                token_offered,
                metadata_payload,
                source_cid=metadata_cid,
            )
            image_cid = extract_cid_from_uri(normalized_metadata.get('image', ''))
            title = normalized_metadata['name'][:ListingItem._meta.get_field('title').max_length]
            description = str(normalized_metadata.get('description') or '').strip()
        except Exception as exc:
            messages.error(request, f'Unable to load unique asset metadata from chain/IPFS: {str(exc)}')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

        try:
            holds.check(request.user, token_offered, Decimal('1'))
            with transaction.atomic():
                # Lock the seller so that two requests can't offer the same item at once.
                User.objects.select_for_update().get(pk=request.user.pk)
                if SwapOffer.objects.filter(
                    Q(status__in=['settling', 'accepted'])
                    | Q(status='pending', expires_at__gt=timezone.now()) | Q(status='pending', expires_at=None),
                    initiator=request.user,
                    network_mode=current_network,
                    offer_token=token_offered,
                ).exists():
                    raise ValueError('You are already offering this item. Remove that offer first.')
                item = ListingItem.objects.create(
                    title=title,
                    description=description,
                    quantity=Decimal('1'),
                    individual_price=price_decimal,
                    total_price=price_decimal,
                    is_nft=True,
                    nft_image_ipfs_cid=image_cid or None,
                )
                listing = Listing.objects.create(
                    item=item,
                    seller=request.user,
                    price=price_decimal,
                    quantity_available=Decimal('1'),
                    network_mode=get_current_network_mode(),
                    token_offered=token_offered,
                    preferred_token=preferred_token,
                )
                NFT.objects.create(
                    listing_item=item,
                    owner=request.user,
                    creator=request.user,
                    image_ipfs_cid=image_cid,
                    metadata_ipfs_cid=metadata_cid,
                    metadata_version=metadata_version,
                    metadata_json=normalized_metadata,
                    token_id=token_offered,
                    is_listed=True,
                )

                expires_at = timezone.now() + timedelta(days=expiry_days_int) if expiry_days_int else None
                swap_offer = SwapOffer.objects.create(
                    initiator=request.user,
                    counterparty=counterparty,
                    listing=listing,
                    offer_token=token_offered,
                    offer_amount=Decimal('1'),
                    request_token=preferred_token,
                    request_amount=price_decimal,
                    network_mode=current_network,
                    expires_at=expires_at,
                    hold=holds.new_hold(request.user, token_offered, Decimal('1'), wanted=preferred_token),
                    escrow_id=f'atomic-swap-{uuid.uuid4()}',
                )
                channel_message = record_atomic_swap_stage_event(
                    swap_offer,
                    stage='offer_created',
                    actor_user=request.user,
                    details={'source': 'listing_create_flow'},
                )
                if channel_message.status != 'broadcasted':
                    raise ValueError(
                        channel_message.error_message
                        or 'The atomic swap messaging channel could not publish offer_created.'
                    )

            try:
                holds.deposit(swap_offer.hold)
            except Exception as exc:
                # Nothing was sent, so nobody could take this offer.
                SwapOffer.objects.filter(pk=swap_offer.pk, status='pending').update(
                    status='cancelled', settlement_error=str(exc), updated_at=timezone.now(),
                )
                record_atomic_swap_stage_event(
                    swap_offer, stage='swap_cancelled',
                    actor_user=request.user, details={'reason': 'item_not_moved'},
                )
                raise
            ends = f'ends in {expiry_days_int} days' if expiry_days_int else 'stands until you take it down'
            messages.success(
                request, f'{token_offered} is on offer, and this {ends}. The site holds it with '
                f'{holds.HELD_EVR} EVR for network fees, and what is left comes back to you.',
            )
            return redirect('available_swap_offers')
        except Exception as exc:
            messages.error(request, f'Error creating atomic swap: {str(exc)}')
            return _render({'price': price, 'token_offered': token_offered, 'counterparty': counterparty_username, 'expiry_days': expiry_days, 'preferred_token': preferred_token})

    return _render({'token_offered': normalize_asset_name(request.GET.get('asset'))})

@login_required
def settlement_token_step(request):
    """Return the smallest amount of one coin that a swap can ask for.

    The form asks for the chosen coin only. Looking up every tracked coin while
    building the page made it take one node request per coin.
    """
    current_network = get_current_network_mode()
    symbol = request.GET.get('symbol', '').strip().upper()
    if symbol not in _get_settlement_token_options(current_network):
        return JsonResponse({'error': 'Unknown settlement asset.'}, status=404)
    units = get_asset_units(symbol, network_mode=current_network)
    return JsonResponse({'step': _step_string_for_units(units)})


@login_required
def listing_detail(request, listing_id):
    """Display an atomic swap offer and its on-chain asset details."""
    listing = get_object_or_404(
        Listing.objects.select_related('item', 'seller'),
        id=listing_id,
        network_mode=get_current_network_mode(),
    )
    
    # Get NFT if this is an NFT listing
    nft = None
    if listing.item.is_nft:
        try:
            nft = listing.item.nft
        except:
            nft = None

    swap_offer = listing.swap_offers.open().filter(network_mode=get_current_network_mode()).first()
    
    context = {
        'listing': listing,
        'nft': nft,
        'nft_image_url': nft.get_ipfs_url() if nft else None,
        'swap_offer': swap_offer,
        'asset_metadata': (
            read_asset_metadata(nft.metadata_json.get('raw') or nft.metadata_json, nft.token_id)
            if nft and isinstance(nft.metadata_json, dict) else None
        ),
    }
    return render(request, 'listings/listing_detail.html', context)

# Order Book DEX Views
ORDER_BOOK_ROWS = 20


def _with_shared_orders(orders, shared_orders, side):
    """The first rows of one side of the order book, with orders on other sites sorted in by price."""
    rows = [
        {'price': order.price, 'quantity': order.remaining_quantity, 'user_id': order.user_id, 'shared': None}
        for order in orders
    ]
    # At the same price, an order on this site comes first: the sort keeps this order.
    rows += [
        {'price': order.price, 'quantity': order.quantity, 'user_id': None, 'shared': order}
        for order in shared_orders if order.side == side
    ]
    rows.sort(key=lambda row: row['price'], reverse=side == 'buy')
    return rows[:ORDER_BOOK_ROWS]


@login_required
def dex_orderbook(request, pair_slug):
    """Main DEX order book interface"""
    return _trading_page(request, get_object_or_404(
        TradingPair, pair_slug=pair_slug, is_active=True, network_mode=get_current_network_mode(),
    ))


def _trading_page(request, selected_pair):
    """The page of a market. One that is only on other copies of DeFi Tome has a pair that isn't saved."""
    from DeFi import shared_swaps
    from DeFi.models import SwapOffer

    current_network = get_current_network_mode()

    trading_pairs = TradingPair.objects.filter(
        is_active=True,
        network_mode=current_network,
    ).order_by('base_token', 'quote_token')
    is_here = selected_pair.pk is not None
    local_names = {(pair.base_token, pair.quote_token) for pair in trading_pairs}
    other_pairs = [
        market for market in shared_markets.markets(current_network)
        if (market.base_token, market.quote_token) not in local_names
    ]

    # Get order book for selected pair
    buy_orders = []
    sell_orders = []
    recent_trades = []
    chart_trades = []
    base_live_balance = Decimal('0')
    quote_live_balance = Decimal('0')
    base_available_balance = Decimal('0')
    quote_available_balance = Decimal('0')
    market_buy_capacity = Decimal('0')
    base_balance_error = 'no_selected_pair'
    quote_balance_error = 'no_selected_pair'
    atomic_listings = SwapOffer.objects.open().filter(
        network_mode=current_network,
        listing__isnull=False,
    ).select_related('listing', 'listing__item', 'initiator').order_by('-created_at')[:10]
    
    if selected_pair:
        # Get active buy orders (sorted by price descending - highest first)
        buy_orders = [] if not is_here else LimitOrder.objects.filter(
            trading_pair=selected_pair,
            side='buy',
            status__in=['pending', 'partial']
        ).order_by('-price')[:ORDER_BOOK_ROWS]
        
        # Get active sell orders (sorted by price ascending - cheapest first)
        sell_orders = [] if not is_here else LimitOrder.objects.filter(
            trading_pair=selected_pair,
            side='sell',
            status__in=['pending', 'partial']
        ).order_by('price', 'created_at')[:ORDER_BOOK_ROWS]
        shared_orders = list(shared_markets.current_orders(
            current_network, selected_pair.base_token, selected_pair.quote_token,
        ))
        buy_orders = _with_shared_orders(buy_orders, shared_orders, 'buy')
        sell_orders = _with_shared_orders(sell_orders, shared_orders, 'sell')
        base_live_balance = _get_stored_user_token_balance(
            request.user,
            selected_pair.base_token,
            current_network,
        )
        quote_live_balance = _get_stored_user_token_balance(
            request.user,
            selected_pair.quote_token,
            current_network,
        )
        base_balance_error = 'stored_snapshot'
        quote_balance_error = 'stored_snapshot'
        base_available_balance = _get_user_available_token_balance(
            request.user,
            selected_pair.base_token,
            live_balance=base_live_balance,
        )
        quote_available_balance = _get_user_available_token_balance(
            request.user,
            selected_pair.quote_token,
            live_balance=quote_live_balance,
        )
        market_buy_capacity = _market_buy_capacity(
            request.user,
            selected_pair,
            quote_available=quote_available_balance,
            base_units=_get_stored_asset_units(
                selected_pair.base_token,
                selected_pair.network_mode,
            ),
        ) if is_here else _best_offer_capacity(selected_pair, shared_orders, quote_available_balance)

        # Get recent trades
        recent_trades = [] if not is_here else OrderExecution.objects.filter(
            trading_pair=selected_pair
        ).select_related('buyer', 'seller').annotate(
            total_cost=ExpressionWrapper(
                F('price') * F('quantity'),
                output_field=DecimalField(max_digits=20, decimal_places=8)
            )
        ).order_by('-created_at')[:20]
        chart_rows = [] if not is_here else list(OrderExecution.objects.filter(
            trading_pair=selected_pair,
        ).order_by('-created_at').values('created_at', 'price')[:5000])
        chart_trades = [
            {
                'time': int(row['created_at'].timestamp()),
                'price': str(row['price']),
            }
            for row in reversed(chart_rows)
        ]
    # Trades here never mix with those that other sites tell about, which nobody can check.
    has_shared_prices = False
    if not chart_trades:
        chart_trades = [
            {'time': at, 'price': price}
            for at, price in shared_markets.past_prices(current_network, selected_pair.base_token, selected_pair.quote_token)
        ]
        has_shared_prices = bool(chart_trades)
    
    context = {
        'trading_pairs': trading_pairs,
        'selected_pair': selected_pair,
        'is_here': is_here,
        'other_pairs': other_pairs,
        'can_name_price': is_here or _can_open_here(selected_pair),
        'has_shared_prices': has_shared_prices,
        'balances_url': reverse('market_pair_balances', args=[selected_pair.pk]) if is_here
        else reverse('shared_market_balances', args=[selected_pair.pair_slug]),
        'limit_url': reverse('place_limit_order') if is_here
        else reverse('shared_market_limit_order', args=[selected_pair.pair_slug]),
        'market_url': reverse('place_market_order') if is_here
        else reverse('shared_market_best_offer', args=[selected_pair.pair_slug]),
        'base_amount_step': format(
            amount_quantum_for_units(_get_stored_asset_units(
                selected_pair.base_token,
                selected_pair.network_mode,
            )),
            'f',
        ) if selected_pair else '0.00000001',
        'quote_amount_step': format(
            amount_quantum_for_units(_get_stored_asset_units(
                selected_pair.quote_token,
                selected_pair.network_mode,
            )),
            'f',
        ) if selected_pair else '0.00000001',
        'buy_orders': buy_orders,
        'sell_orders': sell_orders,
        'has_shared_orders': any(row['shared'] for row in [*buy_orders, *sell_orders]),
        'is_sharing': relays.is_configured() and shared_swaps.can_send(current_network),
        'recent_trades': recent_trades,
        'chart_trades': chart_trades,
        'atomic_listings': atomic_listings,
        'has_bitcoin': bitcoin_market.is_available() and can_be_sold(selected_pair.base_token),
        'bitcoin_offers': bitcoin_market.cheapest_first(
            bitcoin_market.for_sale(request.user, selected_pair.base_token, own=True),
        )[:20],
        'base_live_balance': _format_asset_amount(base_live_balance),
        'quote_live_balance': _format_asset_amount(quote_live_balance),
        'base_available_balance': _format_asset_amount(base_available_balance),
        'quote_available_balance': _format_asset_amount(quote_available_balance),
        'market_buy_capacity': _format_asset_amount(market_buy_capacity),
        'pair_balances_are_live': not base_balance_error and not quote_balance_error,
    }
    return render(request, 'listings/dex_orderbook.html', context)


@login_required
def market_pair_balances(request, pair_id):
    trading_pair = get_object_or_404(
        TradingPair,
        pk=pair_id,
        is_active=True,
        network_mode=get_current_network_mode(),
    )
    return _pair_balances(request, trading_pair)


def _pair_balances(request, trading_pair):
    base_units = get_asset_units(trading_pair.base_token, trading_pair.network_mode)
    quote_units = get_asset_units(trading_pair.quote_token, trading_pair.network_mode)
    base_live_balance, base_balance_error = _fetch_user_token_balance(
        request.user,
        trading_pair.base_token,
    )
    quote_live_balance, quote_balance_error = _fetch_user_token_balance(
        request.user,
        trading_pair.quote_token,
    )
    base_available_balance = _get_user_available_token_balance(
        request.user,
        trading_pair.base_token,
        live_balance=base_live_balance,
    )
    quote_available_balance = _get_user_available_token_balance(
        request.user,
        trading_pair.quote_token,
        live_balance=quote_live_balance,
    )
    return JsonResponse({
        'base_token': trading_pair.base_token,
        'quote_token': trading_pair.quote_token,
        'base_units': base_units,
        'quote_units': quote_units,
        'base_step': format(amount_quantum_for_units(base_units), 'f'),
        'quote_step': format(amount_quantum_for_units(quote_units), 'f'),
        'base_live_balance': _format_asset_amount(
            base_live_balance,
        ),
        'quote_live_balance': _format_asset_amount(
            quote_live_balance,
        ),
        'base_available_balance': _format_asset_amount(
            base_available_balance,
        ),
        'quote_available_balance': _format_asset_amount(
            quote_available_balance,
        ),
        'market_buy_capacity': _format_asset_amount(
            _market_buy_capacity(
                request.user,
                trading_pair,
                quote_available=quote_available_balance,
                base_units=base_units,
            ) if trading_pair.pk else _best_offer_capacity(trading_pair, shared_markets.current_orders(
                trading_pair.network_mode, trading_pair.base_token, trading_pair.quote_token,
            ), quote_available_balance, base_units),
        ),
        'balances_are_live': not base_balance_error and not quote_balance_error,
        'balance_error': base_balance_error or quote_balance_error,
    })

@login_required
@require_POST
@password_required('place this order', recent_ok=True)
def place_limit_order(request):
    """Place a limit order"""
    return _place_limit_order(request, request.POST.get('pair_id'))


def _place_limit_order(request, pair_id):
    if request.method == 'POST':
        side = request.POST.get('side', '').strip().lower()
        price = request.POST.get('price', '').strip()
        quantity = request.POST.get('quantity', '').strip()
        
        # Validate inputs
        if not all([pair_id, side, price, quantity]):
            messages.error(request, 'All fields are required.')
            return _redirect_to_order_book(pair_id)
        
        if side not in ['buy', 'sell']:
            messages.error(request, 'Invalid order side.')
            return _redirect_to_order_book(pair_id)
        
        try:
            trading_pair = TradingPair.objects.get(
                id=pair_id,
                is_active=True,
                network_mode=get_current_network_mode(),
            )
            price_decimal = normalize_amount_for_asset(
                price,
                trading_pair.quote_token,
                trading_pair.network_mode,
                field_label='Price',
                strict=True,
            )
            quantity_decimal = normalize_amount_for_asset(
                quantity,
                trading_pair.base_token,
                trading_pair.network_mode,
                field_label='Quantity',
                strict=True,
            )
            
            if side == 'buy':
                normalize_amount_for_asset(
                    price_decimal * quantity_decimal,
                    trading_pair.quote_token,
                    trading_pair.network_mode,
                    field_label='Order total',
                    strict=True,
                )

            order = _create_reserved_limit_order(
                request.user,
                trading_pair,
                side,
                price_decimal,
                quantity_decimal,
            )

            record_market_stage_event(
                trading_pair,
                stage='order_created',
                actor_user=request.user,
                order=order,
            )
            
            # Try to match the order
            settlement_problem = _match_order(order)
            
            messages.success(request, f'Limit {side} order placed successfully!')
            if settlement_problem:
                messages.warning(request, settlement_problem)
            
        except TradingPair.DoesNotExist:
            messages.error(request, 'Trading pair not found.')
        except ValueError as exc:
            messages.error(request, str(exc))
        except InvalidOperation:
            messages.error(request, 'Invalid price or quantity format.')
        except Exception:
            logger.exception('Placing a limit order failed.')
            messages.error(request, 'The order could not be placed. Try again, and tell the site staff if it keeps happening.')
        
        return _redirect_to_order_book(pair_id)
    
    return _redirect_to_order_book()

@login_required
@require_POST
@password_required('place this order', recent_ok=True)
def place_market_order(request):
    """Place a market order for instant execution"""
    if request.method == 'POST':
        pair_id = request.POST.get('pair_id')
        side = request.POST.get('side', '').strip().lower()
        quantity = request.POST.get('quantity', '').strip()
        
        # Validate inputs
        if not all([pair_id, side, quantity]):
            messages.error(request, 'All fields are required.')
            return _redirect_to_order_book(pair_id)
        
        if side not in ['buy', 'sell']:
            messages.error(request, 'Invalid order side.')
            return _redirect_to_order_book(pair_id)
        
        try:
            trading_pair = TradingPair.objects.get(
                id=pair_id,
                is_active=True,
                network_mode=get_current_network_mode(),
            )
            quantity_decimal = normalize_amount_for_asset(
                quantity,
                trading_pair.base_token,
                trading_pair.network_mode,
                field_label='Quantity',
                strict=True,
            )
            
            result = _execute_market_order(request.user, trading_pair, side, quantity_decimal)
            _check_stop_loss_triggers(trading_pair)

            if result.filled_quantity > 0 and result.remaining_quantity > 0:
                messages.warning(request, f'Market order partially executed: {result.filled_quantity}/{quantity_decimal} {trading_pair.base_token} @ avg price {result.average_price:.8f}')
            elif result.filled_quantity > 0:
                messages.success(request, f'Market {side} order executed successfully! {result.trades} trades at avg price {result.average_price:.8f}')
            if result.problem:
                messages.warning(request, result.problem)
            
        except TradingPair.DoesNotExist:
            messages.error(request, 'Trading pair not found.')
        except (MarketExecutionError, ValueError) as exc:
            messages.error(request, str(exc))
        except InvalidOperation:
            messages.error(request, 'Invalid quantity format.')
        except Exception:
            logger.exception('A market order failed.')
            messages.error(request, 'The market order could not be carried out. Try again, and tell the site staff if it keeps happening.')
        
        return _redirect_to_order_book(pair_id)
    
    return _redirect_to_order_book()

@login_required
@require_POST
@password_required('place this order', recent_ok=True)
def place_stop_loss_order(request):
    """Place a stop-loss order"""
    if request.method == 'POST':
        pair_id = request.POST.get('pair_id')
        side = request.POST.get('side', '').strip().lower()
        trigger_price = request.POST.get('trigger_price', '').strip()
        quantity = request.POST.get('quantity', '').strip()
        
        # Validate inputs
        if not all([pair_id, side, trigger_price, quantity]):
            messages.error(request, 'All fields are required.')
            return _redirect_to_order_book(pair_id)
        
        if side not in ['buy', 'sell']:
            messages.error(request, 'Invalid order side.')
            return _redirect_to_order_book(pair_id)
        
        try:
            trading_pair = TradingPair.objects.get(
                id=pair_id,
                is_active=True,
                network_mode=get_current_network_mode(),
            )
            trigger_price_decimal = normalize_amount_for_asset(
                trigger_price,
                trading_pair.quote_token,
                trading_pair.network_mode,
                field_label='Trigger price',
                strict=True,
            )
            quantity_decimal = normalize_amount_for_asset(
                quantity,
                trading_pair.base_token,
                trading_pair.network_mode,
                field_label='Quantity',
                strict=True,
            )
            
            # Create stop-loss order
            StopLossOrder.objects.create(
                user=request.user,
                trading_pair=trading_pair,
                side=side,
                trigger_price=trigger_price_decimal,
                quantity=quantity_decimal,
                status='pending'
            )
            
            messages.success(request, f'Stop-loss {side} order placed successfully at trigger price {trigger_price_decimal}!')
            
        except TradingPair.DoesNotExist:
            messages.error(request, 'Trading pair not found.')
        except ValueError as exc:
            messages.error(request, str(exc))
        except InvalidOperation:
            messages.error(request, 'Invalid price or quantity format.')
        except Exception:
            logger.exception('Placing a stop-loss order failed.')
            messages.error(request, 'The stop-loss order could not be placed. Try again, and tell the site staff if it keeps happening.')
        
        return _redirect_to_order_book(pair_id)
    
    return _redirect_to_order_book()

@login_required
@require_POST
def cancel_order(request, order_id):
    """Cancel a limit order"""
    if request.method == 'POST':
        try:
            with transaction.atomic():
                order = LimitOrder.objects.select_for_update().get(id=order_id, user=request.user)
                
                if order.status not in ['pending', 'partial']:
                    messages.error(request, 'Only pending or partially filled orders can be cancelled.')
                    return redirect('my_orders')
                
                order.status = 'cancelled'
                order.save(update_fields=['status', 'updated_at'])
                _sync_order_balance_lock(order)
            
            messages.success(request, 'Order cancelled successfully!')
            
        except LimitOrder.DoesNotExist:
            messages.error(request, 'Order not found.')
        except Exception:
            logger.exception('Cancelling order %s failed.', order_id)
            messages.error(request, 'The order could not be cancelled. Try again, and tell the site staff if it keeps happening.')
        
        return redirect('my_orders')
    
    return redirect('my_orders')

@login_required
@require_POST
def cancel_stop_loss(request, order_id):
    """Cancel a stop-loss order"""
    if request.method == 'POST':
        try:
            with transaction.atomic():
                order = StopLossOrder.objects.select_for_update().get(id=order_id, user=request.user)
                
                if order.status not in ['pending', 'triggered']:
                    messages.error(request, 'Only pending stop-loss orders can be cancelled.')
                    return redirect('my_orders')
                
                order.status = 'cancelled'
                order.save(update_fields=['status'])
            
            messages.success(request, 'Stop-loss order cancelled successfully!')
            
        except StopLossOrder.DoesNotExist:
            messages.error(request, 'Stop-loss order not found.')
        except Exception:
            logger.exception('Cancelling stop-loss order %s failed.', order_id)
            messages.error(request, 'The stop-loss order could not be cancelled. Try again, and tell the site staff if it keeps happening.')
        
        return redirect('my_orders')
    
    return redirect('my_orders')

@login_required
def my_orders(request):
    """Display user's active and historical orders"""
    current_network = get_current_network_mode()

    # Get user's limit orders
    limit_orders = LimitOrder.objects.filter(
        user=request.user,
        trading_pair__network_mode=current_network,
    ).select_related('trading_pair').order_by('-created_at')
    
    # Get user's market orders
    market_orders = MarketOrder.objects.filter(
        user=request.user,
        trading_pair__network_mode=current_network,
    ).select_related('trading_pair').order_by('-created_at')
    
    # Get user's stop-loss orders
    stop_loss_orders = StopLossOrder.objects.filter(
        user=request.user,
        trading_pair__network_mode=current_network,
    ).select_related('trading_pair').order_by('-created_at')
    
    # Get user's trade history
    trade_history = OrderExecution.objects.filter(
        Q(buyer=request.user) | Q(seller=request.user),
        trading_pair__network_mode=current_network,
    ).select_related('trading_pair', 'buyer', 'seller').order_by('-created_at')[:50]
    
    context = {
        'limit_orders': limit_orders,
        'market_orders': market_orders,
        'stop_loss_orders': stop_loss_orders,
        'trade_history': trade_history,
        'shared_trades': SharedMarketTrade.objects.filter(
            user=request.user, network_mode=current_network,
        ).order_by('-created_at')[:50],
    }
    return render(request, 'listings/my_orders.html', context)


def _local_market(network_mode, base_token, quote_token):
    return TradingPair.objects.filter(
        network_mode=network_mode, base_token=base_token, quote_token=quote_token, is_active=True,
    ).first()


def _market_url(network_mode, base_token, quote_token):
    """Where people here see a market: its order book if this site has it, otherwise the page for other sites' orders."""
    market = _local_market(network_mode, base_token, quote_token)
    if market:
        return reverse('dex_orderbook', args=[market.pair_slug])
    return reverse('shared_market', args=[TradingPair.build_pair_slug(base_token, quote_token)])


def _pair_elsewhere(network_mode, slug):
    """A market that other copies of DeFi Tome have, as a pair that isn't saved here, or None."""
    market = next((market for market in shared_markets.markets(network_mode) if market.slug == slug), None)
    return market and TradingPair(
        base_token=market.base_token, quote_token=market.quote_token, network_mode=network_mode, pair_slug=market.slug,
    )


def _can_open_here(pair):
    """Whether an order can be the first one of this market here. Not if an admin closed it, or it exists the other way round."""
    return _is_marketable_token_asset(pair.base_token) and (
        pair.quote_token == MARKET_QUOTE_TOKEN or _is_marketable_token_asset(pair.quote_token)
    ) and not TradingPair.objects.filter(
        network_mode=pair.network_mode, pair_key=TradingPair.build_pair_key(pair.base_token, pair.quote_token),
    ).exists()


def _best_offer_capacity(pair, orders, quote_available, base_units=None):
    """How much one trade with the cheapest seller on another site can buy."""
    cheapest = min((order for order in orders if order.side == 'sell'), key=lambda order: order.price, default=None)
    if cheapest is None:
        return Decimal('0')
    if base_units is None:
        base_units = _get_stored_asset_units(pair.base_token, pair.network_mode)
    return min(cheapest.quantity, quote_available / cheapest.price).quantize(
        amount_quantum_for_units(base_units), rounding=ROUND_DOWN,
    )


def _gone_elsewhere(request):
    messages.info(request, 'Nobody on another site is trading this coin right now.')
    return redirect('markets')


@login_required
def shared_market(request, slug):
    """A market that only exists on other copies of DeFi Tome. It looks and works like one on this site."""
    pair = _pair_elsewhere(get_current_network_mode(), slug)
    if pair is None:
        return _gone_elsewhere(request)
    local = _local_market(pair.network_mode, pair.base_token, pair.quote_token)
    if local:
        return redirect('dex_orderbook', pair_slug=local.pair_slug)
    return _trading_page(request, pair)


@login_required
def shared_market_balances(request, slug):
    pair = _pair_elsewhere(get_current_network_mode(), slug)
    if pair is None:
        return JsonResponse({'error': 'This market is gone.'}, status=404)
    return _pair_balances(request, pair)


@login_required
@require_POST
@password_required('place this order', recent_ok=True)
def shared_market_limit_order(request, slug):
    """An order at one's own price in a market from another site. It opens the market here, and other sites see the order."""
    pair = _pair_elsewhere(get_current_network_mode(), slug)
    if pair is None:
        return _gone_elsewhere(request)
    local = _local_market(pair.network_mode, pair.base_token, pair.quote_token)
    if local:
        return _place_limit_order(request, local.pk)
    if not _can_open_here(pair):
        messages.error(request, 'This site has closed this market, so you can only pick one of the orders shown.')
        return redirect('shared_market', slug=slug)
    try:
        with transaction.atomic():
            pair.created_by = request.user
            pair.save()
    except IntegrityError:  # somebody else was faster
        messages.info(request, 'This market has just opened here. Please place your order again.')
        return redirect('shared_market', slug=slug)
    response = _place_limit_order(request, pair.pk)
    # Without an order there is no reason to have it here.
    empty, _ = TradingPair.objects.filter(pk=pair.pk, limit_orders=None, market_orders=None, stop_loss_orders=None).delete()
    return redirect('shared_market', slug=slug) if empty else response


@login_required
@require_POST
def shared_market_best_offer(request, slug):
    """Go to the best order on another site. Nothing is agreed before the person has seen the whole trade."""
    pair = _pair_elsewhere(get_current_network_mode(), slug)
    if pair is None:
        return _gone_elsewhere(request)
    is_buying = request.POST.get('side') != 'sell'
    orders = [
        order for order in shared_markets.current_orders(pair.network_mode, pair.base_token, pair.quote_token)
        if order.side == ('sell' if is_buying else 'buy')
    ]
    if not orders:
        messages.info(request, 'Nobody is selling right now.' if is_buying else 'Nobody is buying right now.')
        return redirect('shared_market', slug=slug)
    best = (min if is_buying else max)(orders, key=lambda order: order.price)
    return redirect(f'{reverse("take_shared_order", args=[best.pk])}?{urlencode({"quantity": request.POST.get("quantity", "")})}')


def _shared_order_terms(order):
    """What the person saw. The other site could change its order between the page and the click."""
    return f'{order.side} {order.base_token} {order.quote_token} {order.price:.8f}'


def _shared_order_quantity(order, raw_quantity):
    try:
        quantity = normalize_amount_for_asset(
            raw_quantity, order.base_token, order.network_mode, field_label='amount', strict=True,
        )
    except InvalidOperation:
        raise ValueError('Invalid amount specified.')
    if quantity > order.quantity:
        raise ValueError(f'Only {_format_asset_amount(order.quantity)} {order.base_token} of this order is still open.')
    return quantity


@login_required
@password_required('place this order', recent_ok=True, when=lambda request: 'update' not in request.POST)
def take_shared_order(request, order_id):
    """Look at an open order on another copy of DeFi Tome, and fill all or part of it."""
    from DeFi import shared_swaps

    network_mode = get_current_network_mode()
    order = get_object_or_404(SharedOrder, pk=order_id, network_mode=network_mode)
    quantity = order.quantity
    if request.method == 'POST':
        try:
            quantity = _shared_order_quantity(order, request.POST.get('quantity', ''))
            if 'update' not in request.POST:  # that button only works out the totals again
                if request.POST.get('terms') != _shared_order_terms(order):
                    raise ValueError('This order has changed since you opened it. Nothing was sent. Please check it again.')
                shared_markets.take(request.user, order, quantity)
                messages.success(request, 'Your half of the trade is signed and on its way to the other site.')
                return redirect('my_orders')
        except (ValueError, shared_swaps.SharedSwapError) as exc:
            messages.error(request, str(exc))
    elif request.GET.get('quantity'):
        # From the trading page, where people name an amount before they see how much this order has.
        try:
            wanted = normalize_amount_for_asset(
                request.GET['quantity'], order.base_token, network_mode, field_label='amount', strict=True,
            )
            if wanted > quantity:
                messages.info(request, f'The best offer is for {_format_asset_amount(quantity)} {order.base_token}. For more, take the next one afterwards.')
            quantity = min(wanted, quantity)
        except (ValueError, InvalidOperation) as exc:
            messages.error(request, str(exc) if isinstance(exc, ValueError) else 'Invalid amount specified.')
    return render(request, 'listings/shared_order.html', {
        'order': order,
        'terms': _shared_order_terms(order),
        'quantity': quantity,
        'quantity_value': _format_asset_amount(quantity),
        'quantity_max': _format_asset_amount(order.quantity),
        'quantity_step': format(
            amount_quantum_for_units(_get_stored_asset_units(order.base_token, network_mode)), 'f',
        ),
        'price_value': _format_asset_amount(order.price),
        'total': order.price * quantity,
        'market_url': _market_url(network_mode, order.base_token, order.quote_token),
        'is_open': shared_markets.current_orders(
            network_mode, order.base_token, order.quote_token,
        ).filter(pk=order.pk).exists(),
        'can_take': shared_swaps.can_send(network_mode),
    })


@login_required
@require_POST
@password_required('withdraw this trade', recent_ok=True)
def withdraw_shared_trade(request, trade_id):
    """Make sure that a trade the other site didn't finish can't be finished later."""
    from DeFi import shared_swaps

    trade = get_object_or_404(
        SharedMarketTrade, pk=trade_id, user=request.user, network_mode=get_current_network_mode(),
    )
    if not trade.can_withdraw:
        messages.info(request, 'This trade can no longer be withdrawn.')
        return redirect('my_orders')
    try:
        shared_markets.withdraw(request.user, trade)
    except shared_swaps.SharedSwapError as exc:
        messages.error(request, str(exc))
    else:
        messages.success(request, (
            'The trade is withdrawn. Your coins are on their way back to your own wallet.'
            if trade.status == SharedMarketTrade.STATUS_WITHDRAWN
            else 'This trade could no longer happen, so there was nothing to withdraw. Nothing was paid.'
        ))
    return redirect('my_orders')

FILL_SETTLED = 'settled'
FILL_SKIPPED = 'skipped'
FILL_FAILED = 'failed'
FILL_UNCERTAIN = 'uncertain'


class MarketExecutionError(Exception):
    """A market execution could not start or filled nothing."""


class MarketBalanceError(MarketExecutionError):
    """The user does not hold enough unreserved balance for the execution."""


@dataclass
class MarketExecution:
    filled_quantity: Decimal
    remaining_quantity: Decimal
    average_price: Decimal
    trades: int
    market_order: MarketOrder = None
    problem: str = ''


def _opposite_orders(trading_pair, side, user, limit_price=None):
    """Open orders a user can match, in price-time priority."""
    orders = LimitOrder.objects.filter(
        trading_pair=trading_pair,
        side='sell' if side == 'buy' else 'buy',
        status__in=['pending', 'partial'],
    ).exclude(user=user)
    if limit_price is not None:
        orders = orders.filter(
            **{'price__lte' if side == 'buy' else 'price__gte': limit_price}
        )
    return orders.order_by('price' if side == 'buy' else '-price', 'created_at')


def _execute_fill(trading_pair, *, side, taker, maker_order, quantity, taker_order=None, stop_loss_order=None):
    """
    Settle one fill against a resting order.

    The fill is reserved and committed before the broadcast and finalized in its own
    transaction afterwards, so later fills can never undo it. Must run outside any
    surrounding transaction. Returns (outcome, settlement, detail).
    """
    maker = maker_order.user
    settlement = begin_fill(
        trading_pair=trading_pair,
        buyer=taker if side == 'buy' else maker,
        seller=maker if side == 'buy' else taker,
        price=maker_order.price,
        quantity=quantity,
        buyer_order=taker_order if side == 'buy' else maker_order,
        seller_order=maker_order if side == 'buy' else taker_order,
        stop_loss_order=stop_loss_order,
    )
    if settlement is None:
        return FILL_SKIPPED, None, ''
    fee, company_fee = company_fees.due(trading_pair, quantity * settlement.price), {}
    if fee:
        company_fees.record(settlement, fee)
        company_fee = {'cut_address': fee.address, 'cut_evr': fee.evr, 'seller_pays_cut': side == 'sell'}

    try:
        txid = _settle_market_fill(
            trading_pair,
            buyer=settlement.buyer,
            seller=settlement.seller,
            quantity=quantity,
            price=settlement.price,
            **company_fee,
        )
    except (InsufficientSpendableBalance, HolderRefused) as exc:
        # The taker was checked before. Someone whose coin is frozen must not block the orders behind theirs.
        logger.info(
            'Deferred fill for pair=%s maker_order=%s: %s',
            trading_pair.pk, maker_order.pk, exc,
        )
        release_fill(settlement, str(exc))
        return FILL_SKIPPED, settlement, str(exc)
    except (BroadcastUncertain, UnverifiedSettlement) as exc:
        txid = str(getattr(exc, 'txid', '') or '')
        logger.error('Fill settlement=%s has an unknown outcome txid=%s: %s', settlement.pk, txid, exc)
        mark_fill_uncertain(settlement, txid, str(exc))
        return FILL_UNCERTAIN, settlement, str(exc)
    except Exception as exc:
        logger.warning('Fill settlement=%s failed: %s', settlement.pk, exc)
        release_fill(settlement, str(exc))
        return FILL_FAILED, settlement, str(exc)

    try:
        settle_fill(settlement, txid)
    except Exception:
        # The held row survives; reconcile_market_fills completes it with this txid.
        logger.critical('Fill settlement=%s broadcast as txid=%s but was not recorded.', settlement.pk, txid)
        raise
    return FILL_SETTLED, settlement, ''


def _fill_problem(outcome, detail):
    if outcome == FILL_UNCERTAIN:
        return 'A trade was sent but is not confirmed yet. That quantity is on hold until the network confirms it.'
    return f'Matching stopped because a trade could not be settled: {detail}'


def _match_order(order):
    """
    Match a limit order against the book in price-time priority.

    Each fill is committed on its own. A failed or uncertain fill stops matching but
    leaves the order and its earlier fills in place. Stop-loss orders reached by the
    resulting price are then executed.

    Returns a message describing why matching stopped early, or an empty string.
    """
    problem = ''
    trading_pair = order.trading_pair
    for opposite in list(_opposite_orders(trading_pair, order.side, order.user, limit_price=order.price)):
        order.refresh_from_db()
        opposite.refresh_from_db()
        fill_quantity = min(order.matchable_quantity, opposite.matchable_quantity)
        if order.matchable_quantity <= 0 or order.status not in {'pending', 'partial'}:
            break
        if fill_quantity <= 0:
            continue

        outcome, _settlement, detail = _execute_fill(
            trading_pair,
            side=order.side,
            taker=order.user,
            maker_order=opposite,
            quantity=fill_quantity,
            taker_order=order,
        )
        if outcome in {FILL_FAILED, FILL_UNCERTAIN}:
            problem = _fill_problem(outcome, detail)
            break

    order.refresh_from_db()
    _check_stop_loss_triggers(trading_pair)
    return problem


def _execute_market_order(user, trading_pair, side, quantity, stop_loss_order=None):
    """Execute immediately against the book for a market or triggered stop-loss order."""
    _check_can_receive(user, trading_pair, side)
    opposite_orders = [
        order for order in _opposite_orders(trading_pair, side, user)
        if order.matchable_quantity > 0
    ]
    if not opposite_orders:
        raise MarketExecutionError('No orders available for immediate execution.')

    if side == 'buy':
        asset_symbol = trading_pair.quote_token
        required = Decimal('0')
        unmatched = quantity
        for opposite in opposite_orders:
            fill_quantity = min(unmatched, opposite.matchable_quantity)
            required += fill_quantity * opposite.price + company_fees.on_top(trading_pair, fill_quantity * opposite.price)
            unmatched -= fill_quantity
            if unmatched <= 0:
                break
    else:
        asset_symbol = trading_pair.base_token
        required = quantity
    available = _get_verified_available_token_balance(user, asset_symbol)
    if available < required:
        raise MarketBalanceError(
            f'Insufficient {asset_symbol} balance. Required: {required:.8f}, Available: {available:.8f}'
        )

    remaining = quantity
    total_cost = Decimal('0')
    settlements = []
    problem = ''
    for opposite in opposite_orders:
        if remaining <= 0:
            break
        opposite.refresh_from_db()
        fill_quantity = min(remaining, opposite.matchable_quantity)
        if fill_quantity <= 0 or opposite.status not in {'pending', 'partial'}:
            continue

        outcome, settlement, detail = _execute_fill(
            trading_pair,
            side=side,
            taker=user,
            maker_order=opposite,
            quantity=fill_quantity,
            stop_loss_order=stop_loss_order,
        )
        if outcome == FILL_SETTLED:
            settlements.append(settlement)
            total_cost += fill_quantity * settlement.price
            remaining -= fill_quantity
        elif outcome in {FILL_FAILED, FILL_UNCERTAIN}:
            problem = _fill_problem(outcome, detail)
            break

    filled = quantity - remaining
    if filled <= 0:
        raise MarketExecutionError(
            problem or 'Matching orders are awaiting spendable on-chain funds or change confirmation.'
        )

    average_price = total_cost / filled
    with transaction.atomic():
        market_order = MarketOrder.objects.create(
            user=user,
            trading_pair=trading_pair,
            side=side,
            quantity=filled,
            executed_price=average_price,
            status='executed',
            tx_hash=settlements[-1].txid,
        )
        BalanceLock.objects.filter(
            settlements__in=[settlement.pk for settlement in settlements],
        ).update(market_order=market_order)
    return MarketExecution(
        filled_quantity=filled,
        remaining_quantity=remaining,
        average_price=average_price,
        trades=len(settlements),
        market_order=market_order,
        problem=problem,
    )


def _next_triggered_stop_loss(trading_pair, attempted):
    """Return the next stop-loss order that is due at the latest traded price."""
    orders = StopLossOrder.objects.filter(trading_pair=trading_pair).exclude(pk__in=attempted)
    due = Q(status='triggered')
    # People on other sites can pick any order, however far from the market. That says little about the price.
    latest = OrderExecution.objects.filter(
        trading_pair=trading_pair, buyer__isnull=False, seller__isnull=False,
    ).order_by('-created_at', '-id').first()
    if latest is not None:
        due |= Q(status='pending', side='sell', trigger_price__gte=latest.price)
        due |= Q(status='pending', side='buy', trigger_price__lte=latest.price)
    return orders.filter(due).order_by('created_at', 'id').first()


def _check_stop_loss_triggers(trading_pair):
    """
    Execute stop-loss orders reached by the latest traded price.

    - Sell stop-loss: triggers when the price drops to or below its trigger price
    - Buy stop-loss: triggers when the price rises to or above its trigger price

    Executions move the price and can trigger further orders, so due orders are
    re-read after each one. Every order is tried at most once per call, which bounds
    the loop. An order the book cannot fill stays 'triggered' and is retried the next
    time the market is matched; one the user can no longer fund becomes 'failed'.
    """
    attempted = set()
    while True:
        stop_order = _next_triggered_stop_loss(trading_pair, attempted)
        if stop_order is None:
            return
        attempted.add(stop_order.pk)

        if stop_order.status == 'pending':
            claimed = StopLossOrder.objects.filter(pk=stop_order.pk, status='pending').update(
                status='triggered',
                triggered_at=timezone.now(),
            )
            if not claimed:
                continue

        quantity = stop_order.executable_quantity
        if quantity <= 0:
            continue

        status = 'triggered'
        try:
            error = _execute_market_order(
                stop_order.user,
                trading_pair,
                stop_order.side,
                quantity,
                stop_loss_order=stop_order,
            ).problem
        except MarketBalanceError as exc:
            status, error = 'failed', str(exc)
        except Exception as exc:
            logger.warning('Stop-loss order=%s was not executed: %s', stop_order.pk, exc)
            error = str(exc)
        # settle_fill owns the executed status, so only touch orders still waiting.
        StopLossOrder.objects.filter(pk=stop_order.pk, status='triggered').update(
            status=status,
            last_error=error,
        )


# Markets Views
@login_required
def markets_view(request):
    """Display all trading pairs/markets like SafeTrade interface"""
    current_network = get_current_network_mode()
    can_manage_markets = user_has_feature_access(request.user, FEATURE_MARKET_MANAGEMENT)

    # Get filter from query params
    filter_token = request.GET.get('filter', 'ALL').upper()
    
    # Get all active trading pairs
    markets = TradingPair.objects.filter(network_mode=current_network).select_related('created_by')
    if not can_manage_markets:
        markets = markets.filter(is_active=True)
    else:
        markets = markets.annotate(
            has_limit_orders=Exists(LimitOrder.objects.filter(trading_pair=OuterRef('pk'))),
            has_market_orders=Exists(MarketOrder.objects.filter(trading_pair=OuterRef('pk'))),
            has_stop_orders=Exists(StopLossOrder.objects.filter(trading_pair=OuterRef('pk'))),
            has_executions=Exists(OrderExecution.objects.filter(trading_pair=OuterRef('pk'))),
        )
    favorite_market_ids = set(MarketFavorite.objects.filter(
        user=request.user,
        trading_pair__network_mode=current_network,
    ).values_list('trading_pair_id', flat=True))
    
    # Update 24h stats for all markets (in production, this should be a background task)
    for market in markets:
        market.get_24h_stats()
    
    # Apply filter
    if filter_token == 'FAVORITES':
        markets = markets.filter(pk__in=favorite_market_ids)
    elif filter_token != 'ALL':
        markets = markets.filter(Q(base_token=filter_token) | Q(quote_token=filter_token))
    
    # Get unique quote tokens for filter buttons
    all_markets = TradingPair.objects.filter(network_mode=current_network)
    if not can_manage_markets:
        all_markets = all_markets.filter(is_active=True)
    quote_tokens = set()
    for market in all_markets:
        quote_tokens.add(market.quote_token)
        quote_tokens.add(market.base_token)
    quote_tokens = sorted(list(quote_tokens))

    # Markets on other copies of DeFi Tome
    local_markets = {
        (market.base_token, market.quote_token): market for market in all_markets if market.is_active
    }
    other_markets = []
    for market in shared_markets.markets(current_network):
        local = local_markets.get((market.base_token, market.quote_token))
        if filter_token == 'FAVORITES':
            is_wanted = local is not None and local.pk in favorite_market_ids
        else:
            is_wanted = filter_token in ('ALL', market.base_token, market.quote_token)
        if is_wanted:
            other_markets.append({
                'market': market,
                'order_count': market.sell_count + market.buy_count,
                'url': reverse('dex_orderbook', args=[local.pair_slug]) if local
                else reverse('shared_market', args=[market.slug]),
            })
    
    context = {
        'markets': markets.order_by('-volume_24h'),
        'filter_token': filter_token,
        'quote_tokens': quote_tokens,
        'can_manage_markets': can_manage_markets,
        'current_network': current_network,
        'favorite_market_ids': favorite_market_ids,
        'bitcoin_coins': bitcoin_market.coins(request.user),
        'other_markets': other_markets,
    }
    return render(request, 'listings/markets.html', context)


@login_required
@require_POST
def toggle_market_favorite(request, market_id):
    market = get_object_or_404(
        TradingPair,
        pk=market_id,
        is_active=True,
        network_mode=get_current_network_mode(),
    )
    favorite, created = MarketFavorite.objects.get_or_create(
        user=request.user,
        trading_pair=market,
    )
    if not created:
        favorite.delete()
    return _redirect_to_markets(request.POST.get('filter'))


def _redirect_to_markets(filter_token=None):
    url = reverse('markets')
    normalized_filter = str(filter_token or '').strip().upper()
    if normalized_filter and normalized_filter != 'ALL':
        url = f"{url}?{urlencode({'filter': normalized_filter})}"
    return redirect(url)

@login_required
def create_market(request):
    """Allow users to create new trading pairs/markets"""
    if not user_has_feature_access(request.user, FEATURE_MARKET_MANAGEMENT):
        messages.error(request, 'You are not authorized to create or manage markets.')
        return redirect('markets')

    current_network = get_current_network_mode()

    # Fetch user's available assets (excluding EVR)
    user_assets, error = _get_user_asset_balances(request.user)
    marketable_assets = _marketable_asset_balances(user_assets)
    available_base_tokens = sorted(marketable_assets.keys())
    # Quote tokens: EVR plus any other marketable token assets the user has.
    available_quote_tokens = ['EVR'] + sorted(marketable_assets.keys())
    
    if request.method == 'POST':
        base_token = request.POST.get('base_token', '').strip().upper()
        quote_token = request.POST.get('quote_token', '').strip().upper()
        
        # Validate inputs
        if not base_token or not quote_token:
            messages.error(request, 'Both base token and quote token are required.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })

        if not _is_marketable_token_asset(base_token):
            messages.error(request, 'Only token assets can be used as a market base asset. Unique and admin assets are not allowed.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })

        if quote_token != MARKET_QUOTE_TOKEN and not _is_marketable_token_asset(quote_token):
            messages.error(request, 'Quote assets must be EVR or a token asset. Unique and admin assets are not allowed.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })

        if base_token not in available_base_tokens:
            messages.error(request, f'{base_token} is not available in your live wallet balance.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })

        if quote_token not in available_quote_tokens:
            messages.error(request, f'{quote_token} is not available in your live wallet balance.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })
        
        # Validate base token is not EVR
        if base_token == 'EVR':
            messages.error(request, 'Base token cannot be EVR. EVR is reserved as the quote token.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })
        
        # Validate they're not the same
        if base_token == quote_token:
            messages.error(request, 'Base token and quote token must be different.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })
        
        # Check if pair already exists
        if TradingPair.objects.filter(
            base_token=base_token,
            quote_token=quote_token,
            network_mode=current_network,
        ).exists():
            messages.error(request, f'Trading pair {_shown_pair(base_token, quote_token)} already exists.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })
        
        # Check if reverse pair exists
        if TradingPair.objects.filter(
            base_token=quote_token,
            quote_token=base_token,
            network_mode=current_network,
        ).exists():
            messages.error(request, f'Redundant market rejected. {_shown_pair(quote_token, base_token)} already exists on this network.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })
        
        # Create the trading pair
        try:
            with transaction.atomic():
                trading_pair = TradingPair.objects.create(
                    base_token=base_token,
                    quote_token=quote_token,
                    network_mode=current_network,
                    instrument_type=_market_instrument_type(base_token),
                    created_by=request.user,
                    is_active=True
                )
        except IntegrityError:
            messages.error(request, f'Trading pair {_shown_pair(base_token, quote_token)} already exists in either orientation.')
            return render(request, 'listings/create_market.html', {
                'base_token': base_token,
                'quote_token': quote_token,
                'available_base_tokens': available_base_tokens,
                'available_quote_tokens': available_quote_tokens,
                'user_assets': user_assets,
                'current_network': current_network,
            })
        record_market_stage_event(
            trading_pair,
            stage='market_created',
            actor_user=request.user,
        )
        
        messages.success(request, f'Market {_shown_pair(base_token, quote_token)} created successfully!')
        return redirect('markets')
    
    return render(request, 'listings/create_market.html', {
        'available_base_tokens': available_base_tokens,
        'available_quote_tokens': available_quote_tokens,
        'user_assets': user_assets,
        'current_network': current_network,
    })


@login_required
@require_POST
def toggle_market_status(request, market_id):
    """Allow authorized users to pause/resume a market on the active network."""
    if not user_has_feature_access(request.user, FEATURE_MARKET_MANAGEMENT):
        messages.error(request, 'You are not authorized to modify markets.')
        return redirect('markets')

    market = get_object_or_404(
        TradingPair,
        id=market_id,
        network_mode=get_current_network_mode(),
    )
    market.is_active = not market.is_active
    market.save(update_fields=['is_active'])

    state = 'active' if market.is_active else 'paused'
    messages.success(request, f'Market {_shown_pair(market.base_token, market.quote_token)} is now {state}.')
    return redirect('markets')


@login_required
def legacy_dex_orderbook(request):
    pair_id = request.GET.get('pair')
    if pair_id:
        pair = TradingPair.objects.filter(
            pk=pair_id,
            is_active=True,
            network_mode=get_current_network_mode(),
        ).first()
        if pair:
            return redirect('dex_orderbook', pair_slug=pair.pair_slug, permanent=True)
    return redirect('markets', permanent=True)


@login_required
@require_POST
def reverse_market_pair(request, market_id):
    if not user_has_feature_access(request.user, FEATURE_MARKET_MANAGEMENT):
        messages.error(request, 'You are not authorized to modify markets.')
        return redirect('markets')

    market = get_object_or_404(
        TradingPair,
        id=market_id,
        network_mode=get_current_network_mode(),
    )
    has_history = (
        LimitOrder.objects.filter(trading_pair=market).exists()
        or MarketOrder.objects.filter(trading_pair=market).exists()
        or StopLossOrder.objects.filter(trading_pair=market).exists()
        or OrderExecution.objects.filter(trading_pair=market).exists()
    )
    if has_history:
        messages.error(
            request,
            'Pair orientation cannot change after orders or trades exist because prices and quantities would be inverted.',
        )
        return redirect('markets')

    market.base_token, market.quote_token = market.quote_token, market.base_token
    market.save()
    messages.success(request, f'Market orientation changed to {_shown_pair(market.base_token, market.quote_token)}.')
    return redirect('markets')
