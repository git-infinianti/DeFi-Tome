"""Pages for buying and selling with bitcoin over Lightning. Always on the test network."""
import re
from datetime import timedelta
from functools import wraps
from urllib.parse import urlencode

from django.conf import settings
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.views import redirect_to_login
from django.core.cache import cache
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST

from Practice.chain import PracticeError, explain
from Tome.qr import build_qr_data_uri
from Tome.rpc_client import BroadcastBlockedError, using_network_mode
from User.password_check import password_recently_confirmed, password_required
from Wallet.asset_names import normalize_asset_name
from Wallet.rpc import BroadcastUncertain, InsufficientSpendableBalance, TransactionRejected

from . import buyer, earnings, lnd, offers, relays, seller
from .errors import LightningError
from .forms import MAX_SATS, NodeForm, QuantityForm, SellForm
from .holdings import NETWORK, can_be_sold, held_assets
from .models import LightningListing, LightningNode, LightningPurchase, LightningSale, SharedOffer

PAGE_SIZE = 60
MAX_UNPAID_PURCHASES = 3
# Other apps repeat their offers. One that has gone quiet can't be bought any more.
SHARED_OFFER_LIFETIME = timedelta(minutes=15)
OFFER_ID = re.compile(r'[A-Za-z0-9_-]{1,64}')
REFUSALS = (
    LightningError, PracticeError, BroadcastBlockedError, BroadcastUncertain, InsufficientSpendableBalance,
    TransactionRejected,
)


def lightning_view(view):
    """Run a view on the test network, whatever network the visitor has selected."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        with using_network_mode(NETWORK):
            return view(request, *args, **kwargs)
    return wrapped


def reason(exc):
    return str(exc) if isinstance(exc, LightningError) else explain(exc)


def attempt(request, function, *args, **kwargs):
    """Run something that may be refused, and say why. Returns whether it worked, and the result."""
    try:
        return True, function(*args, **kwargs)
    except REFUSALS as exc:
        messages.error(request, reason(exc))
        return False, None


# ---------- What is for sale ----------

def units_left(listing):
    """How many are left to sell, or None when the network can't say right now."""
    if not listing.is_active:
        return 0
    try:
        return max(0, seller.sellable(listing))
    except REFUSALS:
        return None


def quantity_range(listing, left):
    """The smallest and largest number someone can buy now, or None when it can't be bought."""
    largest = min(listing.max_quantity, MAX_SATS // max(listing.price_sats, 1))
    if left is not None:
        largest = min(largest, left)
    return (listing.min_quantity, largest) if listing.is_active and largest >= listing.min_quantity else None


def shared_card(shared):
    """What the pages need from an offer made in another app, or None when it makes no sense."""
    try:
        content = shared.content
        smallest, largest = int(content['asset_min_amount']), int(content['asset_max_amount'])
        return {
            'offer': shared,
            'smallest': smallest,
            'largest': largest,
            'evr': content['evr_bundle_amount'],
            'sats': offers.price_sats(content, smallest),
        }
    except (LightningError, ArithmeticError, KeyError, TypeError, ValueError):
        return None


def current_shared_offers():
    """Offers from other apps that can be bought now, without the ones this site put there itself."""
    return SharedOffer.objects.filter(
        is_open=True, event_at__gte=timezone.now() - SHARED_OFFER_LIFETIME,
    ).exclude(offer_id__in=LightningListing.objects.values('offer_id')).exclude(
        offer_id__in=LightningSale.objects.values('offer_id'),
    )


@lightning_view
def home(request):
    listings, left = [], 0
    for listing in LightningListing.objects.filter(
        status=LightningListing.STATUS_ACTIVE,
    ).select_related('seller')[:PAGE_SIZE]:
        # When the network does not answer once, don't wait for it again at every item.
        left = units_left(listing) if left is not None else None
        limits = quantity_range(listing, left)
        if limits:
            listings.append({'listing': listing, 'smallest': limits[0], 'largest': limits[1]})
    has_relays = relays.is_configured()
    shared = []
    if has_relays:
        shared = [
            card for card in map(shared_card, current_shared_offers()[:PAGE_SIZE])
            if card and OFFER_ID.fullmatch(card['offer'].offer_id)
        ]
    return render(request, 'lightning/home.html', {
        'listings': listings, 'has_relays': has_relays, 'shared_offers': shared,
    })


# ---------- One offer ----------

def _offer_page(request, limits, total, form=None, **context):
    """An offer that anyone can open, signed in or not."""
    if limits and form is None:
        typed = request.GET.get('quantity', '')
        initial = int(typed) if typed.isascii() and typed.isdecimal() and len(typed) < 12 else 0
        initial = initial if limits[0] <= initial <= limits[1] else limits[0]
        form = QuantityForm(smallest=limits[0], largest=limits[1], initial={'quantity': initial})
        try:
            context['total'] = total(initial)
        except LightningError:
            context['total'] = None
    return render(request, 'lightning/offer.html', {
        **context,
        'form': form if limits else None,
        'smallest': limits and limits[0],
        'largest': limits and limits[1],
        'page_url': request.build_absolute_uri(request.path),
        'has_wallet': request.user.is_authenticated and getattr(request.user, 'user_wallet', None) is not None,
    })


def _total_answer(request, limits, total):
    """The price for a number of items, worked out the same way as the payment request will be."""
    if not limits:
        return JsonResponse({'error': 'This is not for sale any more.'}, status=409)
    form = QuantityForm(request.GET, smallest=limits[0], largest=limits[1])
    if not form.is_valid():
        return JsonResponse({'error': form.errors['quantity'][0]}, status=400)
    try:
        return JsonResponse({'sats': total(form.cleaned_data['quantity'])})
    except LightningError as exc:
        return JsonResponse({'error': str(exc)}, status=400)


def _unpaid_purchases(user):
    return LightningPurchase.objects.filter(
        buyer=user, status__in=(LightningPurchase.ASKING, LightningPurchase.WAITING),
    ).filter(Q(sale=None) | Q(sale__status=LightningSale.WAITING)).count()


def _buy(request, limits, total, buy, **context):
    """Start a purchase, then show its payment page."""
    if getattr(request.user, 'user_wallet', None) is None:
        messages.info(request, 'Create your wallet first. What you buy is delivered there.')
        return redirect('portfolio')
    if not limits:
        messages.error(request, 'This is not for sale any more.')
        return redirect(request.path)
    form = QuantityForm(request.POST, smallest=limits[0], largest=limits[1])
    if not form.is_valid():
        return _offer_page(request, limits, total, form=form, **context)

    # Pressing Buy twice must not get around the limit.
    lock = f'lightning-buy-{request.user.pk}'
    if not cache.add(lock, 1, 60):
        messages.warning(request, 'Your last purchase is still being prepared. Look under My sales and purchases.')
        return redirect('lightning_mine')
    try:
        if _unpaid_purchases(request.user) >= MAX_UNPAID_PURCHASES:
            messages.error(
                request, f'You have {MAX_UNPAID_PURCHASES} purchases waiting for payment. Pay or cancel one first.',
            )
            return redirect('lightning_mine')
        worked, started = attempt(request, buy, form.cleaned_data['quantity'])
    finally:
        cache.delete(lock)
    return redirect('lightning_purchase', token=started.token) if worked else redirect(request.path)


def _show_or_buy(request, limits, total, buy, **context):
    if request.method != 'POST':
        return _offer_page(request, limits, total, **context)
    if not request.user.is_authenticated:
        back = {'quantity': request.POST.get('quantity', '')}
        return redirect_to_login(f'{request.path}?{urlencode(back)}')
    return _buy(request, limits, total, buy, **context)


def _listing_total(listing):
    return lambda quantity: seller.price(listing, quantity)


@lightning_view
def offer(request, token):
    listing = get_object_or_404(LightningListing.objects.select_related('seller'), token=token)
    is_seller = request.user == listing.seller
    if is_seller and request.method == 'POST':
        messages.error(request, 'This is your own listing, so you cannot buy it.')
        return redirect(request.path)
    left = units_left(listing)
    context = {
        'listing': listing,
        'asset_name': listing.asset_name,
        'price_sats': listing.price_sats,
        'evr': listing.evr_bundle,
        'left': left,
        'is_seller': is_seller,
        'total_url': reverse('lightning_offer_total', args=[listing.token]),
    }
    if is_seller:
        context['share_qr'] = build_qr_data_uri(request.build_absolute_uri(request.path))
    return _show_or_buy(
        request, quantity_range(listing, left), _listing_total(listing),
        lambda quantity: buyer.buy_listing(request.user, listing, quantity), **context,
    )


@lightning_view
def offer_total(request, token):
    listing = get_object_or_404(LightningListing, token=token)
    # The number left is checked when buying. Asking the network for it at every key press is too slow.
    return _total_answer(request, quantity_range(listing, None), _listing_total(listing))


def _open_shared_offer(offer_id):
    """An offer from another app, with its details when it can still be bought."""
    shared = get_object_or_404(SharedOffer, offer_id=offer_id)
    card = shared_card(shared) if current_shared_offers().filter(pk=shared.pk).exists() else None
    limits = (card['smallest'], card['largest']) if card and relays.is_configured() else None
    return shared, card, limits, lambda quantity: offers.price_sats(shared.content, quantity)


@lightning_view
def shared_offer(request, offer_id):
    shared, card, limits, total = _open_shared_offer(offer_id)
    return _show_or_buy(
        request, limits, total, lambda quantity: buyer.buy_shared(request.user, shared, quantity),
        shared=shared, asset_name=shared.asset_name, evr=card and card['evr'], smallest_sats=card and card['sats'],
        total_url=reverse('lightning_shared_offer_total', args=[shared.offer_id]),
    )


@lightning_view
def shared_offer_total(request, offer_id):
    _shared, _card, limits, total = _open_shared_offer(offer_id)
    return _total_answer(request, limits, total)


# ---------- Paying ----------

STEPS = ('Payment request', 'You pay', 'Item locked for you', 'Delivered')


def purchase_state(record):
    """Where a purchase stands, in words. step is the one going on now, counted from 1."""
    status = record.status
    is_paid = bool(record.sale and record.sale.status in (
        LightningSale.SENDING, LightningSale.LOCKED, LightningSale.SETTLING, LightningSale.COMPLETED,
    ))
    has_run_out = bool(record.invoice_expires_at and record.invoice_expires_at <= timezone.now())
    state = {'step': 0, 'show_invoice': False, 'can_cancel': False, 'tone': 'working'}
    if status == LightningPurchase.ASKING:
        state.update(
            step=1, can_cancel=True, title='Asking the seller for a payment request',
            text='This takes a few seconds when the seller is online. You have not paid anything yet.',
        )
    elif status == LightningPurchase.WAITING and is_paid:
        state.update(
            step=3, title='Payment received',
            text='The item is now being locked for you on Evrmore. Your payment only goes through when you get it.',
        )
    elif status == LightningPurchase.WAITING and has_run_out:
        state.update(
            step=2, can_cancel=True, title='This payment request has run out',
            text='Please do not pay it any more. If you already paid, leave this page open: either the item arrives, '
                 'or the payment goes back to you by itself.',
        )
    elif status == LightningPurchase.WAITING:
        state.update(
            step=2, can_cancel=True, show_invoice=bool(record.invoice), title='Scan to pay',
            text='Point your Lightning wallet at this code and confirm. This page moves on by itself.',
        )
    elif status == LightningPurchase.LOCKED:
        state.update(
            step=3, title='The item is locked for you',
            text='Nobody else can take it now. It moves to your wallet after the next block, usually in about a minute.',
        )
    elif status == LightningPurchase.COLLECTING:
        state.update(
            step=4, title='On its way to your wallet', text='The network is confirming it. This takes about a minute.',
        )
    elif status == LightningPurchase.COMPLETED:
        state.update(step=5, tone='done', title='It is yours', text='The item is in your wallet.')
    elif status == LightningPurchase.EXPIRED:
        state.update(
            tone='ended', title='This purchase was not completed',
            text='No item was delivered. If you paid, the payment goes back to your Lightning wallet by itself. '
                 'That can take a few hours.',
        )
    else:
        state.update(
            tone='ended', title='This purchase did not start', text='You have not paid anything, and nothing is owed.',
        )
    state['steps'] = [
        {'label': label, 'state': 'done' if number < state['step'] else 'now' if number == state['step'] else 'next'}
        for number, label in enumerate(STEPS, 1)
    ]
    # The page only redraws when this changes, so a code being scanned stays put.
    state['version'] = '|'.join((
        status, str(state['step']), state['title'], str(state['show_invoice']), record.payment_hash,
        record.funding_txid, record.spend_txid, record.error,
    ))
    return state


def _purchase_context(record):
    state = purchase_state(record)
    if state['show_invoice']:
        # Upper case makes a smaller code, and Lightning wallets read both.
        state['invoice_qr'] = build_qr_data_uri('lightning:' + record.invoice.upper())
    return {'purchase': record, 'state': state}


def _own_purchase(request, token):
    return get_object_or_404(LightningPurchase.objects.select_related('sale__listing'), token=token, buyer=request.user)


@login_required
@never_cache
@lightning_view
def purchase(request, token):
    return render(request, 'lightning/purchase.html', _purchase_context(_own_purchase(request, token)))


@login_required
@never_cache
@require_POST
@lightning_view
def purchase_status(request, token):
    """Move a purchase on if possible, and say where it stands. The payment page asks every few seconds."""
    record = _own_purchase(request, token)
    problem = ''
    if record.is_open:
        try:
            buyer.step_purchase(record)
        except REFUSALS as exc:
            problem = reason(exc)
        record = _own_purchase(request, token)
    context = _purchase_context(record)
    return JsonResponse({
        'is_open': record.is_open,
        'can_cancel': context['state']['can_cancel'],
        'version': context['state']['version'],
        'problem': problem,
        'html': render_to_string('lightning/_purchase_state.html', context, request=request),
    })


@login_required
@require_POST
@lightning_view
def cancel_purchase(request, token):
    record = _own_purchase(request, token)
    if attempt(request, buyer.cancel, record)[0]:
        messages.success(request, 'The purchase is cancelled. Please do not pay the old payment request.')
    return redirect('lightning_purchase', token=record.token)


# ---------- Selling ----------

def _node_of(user):
    """The Lightning node this person sells through, and what is wrong with it if it can't be used."""
    try:
        return lnd.node_for(user), ''
    except LightningError as exc:
        return None, str(exc)


@login_required
@password_required('put this up for sale', recent_ok=True)
@lightning_view
def sell(request):
    node_client, node_problem = _node_of(request.user)
    is_held = earnings.is_held(request.user, node_client)
    context = {
        'has_node': node_client is not None, 'node_problem': node_problem, 'is_held': is_held,
        'only_staff_can_sell': bool(settings.LIGHTNING_LND_URL) and not lnd.can_pay_out(),
        'min_payout': earnings.MIN_PAYOUT, 'upkeep_percent': settings.LIGHTNING_UPKEEP_PERCENT,
    }
    if node_client is None:
        return render(request, 'lightning/sell.html', context)
    held, is_live = held_assets(request.user)
    can_share = relays.is_configured()
    asked_for = normalize_asset_name(request.POST.get('asset') or request.GET.get('asset'))
    form = SellForm(
        request.POST or None, held=held, can_share=can_share, initial={'asset': asked_for},
    )
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        worked, listing = attempt(
            request, seller.create_listing, request.user, data['asset'], data['price_sats'], data['min_quantity'],
            data['max_quantity'], note=data['note'], is_shared=data.get('is_shared', False),
        )
        if worked:
            messages.success(request, f'{listing.asset_name} is for sale. Share this page with anyone you like.')
            return redirect('lightning_offer', token=listing.token)
    return render(request, 'lightning/sell.html', {
        **context,
        'form': form,
        'held': held,
        'is_live': is_live,
        'can_share': can_share,
        # Someone who followed a link for one asset should learn why it isn't in the list.
        'missing_asset': asked_for if asked_for and asked_for not in held else '',
        'missing_is_special': bool(asked_for) and not can_be_sold(asked_for),
    })


@login_required
@require_POST
@password_required('end this listing', recent_ok=True)
@lightning_view
def end_listing(request, token):
    listing = get_object_or_404(LightningListing, token=token, seller=request.user)
    if listing.is_active and attempt(request, seller.end_listing, listing)[0]:
        messages.success(request, f'{listing.asset_name} is no longer for sale. A purchase in progress still finishes.')
    return redirect('lightning_mine')


@login_required
@lightning_view
def mine(request):
    listings, left = [], 0
    for listing in LightningListing.objects.filter(seller=request.user)[:PAGE_SIZE]:
        if listing.is_active:
            left = units_left(listing) if left is not None else None
        listings.append({
            'listing': listing,
            'left': left if listing.is_active else 0,
            'url': request.build_absolute_uri(reverse('lightning_offer', args=[listing.token])),
        })
    balance, payout_fee, payout_problem = earnings.balance(request.user), None, ''
    if balance >= earnings.MIN_PAYOUT:
        try:
            payout_fee = earnings.payout_fee(balance)
        except LightningError as exc:
            payout_problem = str(exc)
    return render(request, 'lightning/mine.html', {
        'listings': listings,
        'sales': LightningSale.objects.filter(listing__seller=request.user)[:PAGE_SIZE],
        'purchases': LightningPurchase.objects.filter(buyer=request.user)[:PAGE_SIZE],
        'balance': balance,
        'payout_fee': payout_fee,
        'payout_arrives': balance - (payout_fee or 0),
        'payout_problem': payout_problem,
        'payouts': request.user.bitcoin_payouts.all()[:PAGE_SIZE],
        'min_payout': earnings.MIN_PAYOUT,
        'has_own_node': LightningNode.objects.filter(user=request.user).exists(),
    })


@login_required
@require_POST
@password_required('move this bitcoin to your wallet', recent_ok=True)
@lightning_view
def payout(request):
    """Send what the site holds for this person to the bitcoin address in their own wallet."""
    fee = request.POST.get('fee', '')
    # The fee they saw. Without one, nothing was agreed.
    agreed = int(fee) if fee.isascii() and fee.isdecimal() and len(fee) < 9 else 0
    worked, sent = attempt(request, earnings.pay_out, request.user, agreed)
    if worked and sent.is_open:
        messages.info(request, 'We are still sending your bitcoin. You can leave this page, and it goes on by itself.')
    elif worked:
        messages.success(
            request, f'{sent.arrives:,} sats are on their way to your wallet. They arrive with the next Bitcoin block.',
        )
    return redirect('lightning_mine')


# ---------- A person's own Lightning node ----------

def _open_sales(user):
    return LightningSale.objects.filter(listing__seller=user, status__in=LightningSale.OPEN_STATUSES)


def _save_node(user, data):
    """Check that a node works before keeping its details. Returns what the node says about itself."""
    client = lnd.LndClient(data['url'], data['macaroon'], data['certificate'], allow_private=user.is_staff)
    info = lnd.check_node(client)
    # Payments for sales in progress are waiting on the old node. Only the same node knows them.
    for sale in _open_sales(user).exclude(invoice=''):
        if client.lookup(sale.payment_hash) is None:
            raise LightningError(
                'You have a sale in progress on another node. Wait until it is finished, then connect this one.'
            )
    LightningNode.objects.update_or_create(user=user, defaults={
        'url': data['url'], 'macaroon': data['macaroon'], 'certificate': data['certificate'],
        'name': (info.name or '')[:64],
    })
    return info


@sensitive_post_parameters('macaroon', 'certificate')
@login_required
@never_cache
@password_required('connect your Lightning node', recent_ok=True)
@lightning_view
def node(request):
    uses_site_node = bool(request.user.is_staff and settings.LIGHTNING_LND_URL)
    saved = LightningNode.objects.filter(user=request.user).first()
    form = NodeForm(request.POST or None, request.FILES or None, initial={'url': saved.url if saved else ''})
    if request.method == 'POST' and not uses_site_node and form.is_valid():
        worked, info = attempt(request, _save_node, request.user, form.cleaned_data)
        if worked:
            messages.success(
                request, f'Connected to {info.name or "your node"} on the Bitcoin test network ({info.network}).',
            )
            return redirect('lightning_node')
    info, problem = None, ''
    if request.method == 'GET' and (saved or uses_site_node):
        client, problem = _node_of(request.user)
        if client is not None:
            try:
                info = lnd.check_node(client)
            except LightningError as exc:
                problem = str(exc)
    return render(request, 'lightning/node.html', {
        'form': form,
        'node': saved,
        'info': info,
        'problem': problem,
        'uses_site_node': uses_site_node,
        'site_can_receive': lnd.can_pay_out(),
        'ask_password': not password_recently_confirmed(request),
    })


@login_required
@require_POST
@password_required('remove your Lightning node', recent_ok=True)
@lightning_view
def remove_node(request):
    if _open_sales(request.user).exists():
        messages.error(request, 'You have a sale in progress. You can remove the node when it is finished.')
    elif LightningListing.objects.filter(seller=request.user, status=LightningListing.STATUS_ACTIVE).exists():
        messages.error(request, 'You still have items for sale. End those listings first.')
    else:
        LightningNode.objects.filter(user=request.user).delete()
        messages.success(request, 'Your Lightning node is no longer connected.')
    return redirect('lightning_node')
