"""Caravans: coins and goods of a town on their way to people on other copies of DeFi Tome.

A town only takes its own coin and goods. It has no price for those of another one, and anybody can make an asset, so
taking strange goods for its own coins would let people empty it. So a caravan sells what it carries: it leaves the town like every
shipment, with a statement, and goes on offer from the wallet of the player in the market that all copies share
(Listings/shared_markets.py). Whoever takes it, here or elsewhere, pays the network fee, and both sides trade in one step.
Coins of a town elsewhere that uses the same coin need no trade: they come along in a guest wallet.
"""
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from DeFi import shared_swaps
from Lightning import relays
from Listings import shared_markets, views as market
from Listings.models import LimitOrder, TradingPair
from Lucky.guests import guest_of
from Practice.chain import EVR, PracticeError, to_amount
from Practice.page import announce, attempt, practice_view
from Quibloom.network import evr_name
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import views, wharf
from .api import _land
from .models import COIN, UNITS, Settler, Shipment
from .templatetags.frontier_tags import towns_elsewhere

OPEN_ORDERS = ('pending', 'partial')


def _best_price(land, asset):
    """The lowest price in EVR at which somebody sells this now, here or on another copy, or None."""
    here = LimitOrder.objects.filter(
        trading_pair__network_mode=land.network_mode, trading_pair__base_token=asset, trading_pair__quote_token=EVR, trading_pair__is_active=True,
        side='sell', status__in=OPEN_ORDERS,
    ).values_list('price', flat=True)
    elsewhere = shared_markets.current_orders(land.network_mode, asset, EVR).filter(side='sell').values_list('price', flat=True)
    return min([*here, *elsewhere], default=None)


def _in_wallet(user, asset):
    """How much can go on offer: in a block, and not in another offer already. None when the node does not answer."""
    try:
        return market._get_verified_available_token_balance(user, asset)
    except ValueError:
        return None


def _short(number):
    return '' if number is None else f'{Decimal(number).normalize():f}'


@login_required
@require_GET
@never_cache
@practice_view
def page(request, land_id):
    land = _land(land_id)
    views._catch_up(land, request.user)
    settler = Settler.objects.filter(land=land, user=request.user).first()
    is_guest = guest_of(request.user) is not None
    shipments = wharf.on_the_way(land, settler)[0] if settler else ()
    leaving = [one for one in shipments if one.kind == Shipment.OUT]
    # What the player typed when they loaded it, for the second step.
    typed = {name: request.GET.get(name, '')[:30] for name in ('unit', 'amount', 'price')}
    wares = []
    for one in views._wares(land, settler, None):
        if one['unit'] not in UNITS:
            continue  # EVR is money, and nothing to offer for EVR
        is_typed = one['unit'] == typed['unit']
        wares.append({
            **one, 'price': typed['price'] if is_typed else _short(_best_price(land, one['ware'].asset)),
            'wallet': None if is_guest else _in_wallet(request.user, one['ware'].asset), 'amount': typed['amount'] if is_typed else '',
        })
    for one in wares:
        one['most'] = _short(one['wallet'])
    coin = land.wares[COIN].asset
    return render(request, 'frontier/caravan.html', {
        'land': land, 'wares': wares, 'waiting': [views._payment(one, land) for one in leaving], 'is_leaving': bool(leaving), 'is_guest': is_guest,
        'same_coin': [] if is_guest else [one for one in towns_elsewhere() if one.coin == coin and one.takes_guests],
        'offers': LimitOrder.objects.filter(
            user=request.user, trading_pair__network_mode=land.network_mode, trading_pair__base_token__in=[one.asset for one in land.wares.values()],
            trading_pair__quote_token=EVR, side='sell', status__in=OPEN_ORDERS,
        ).select_related('trading_pair'),
        'is_shared': relays.is_configured() and shared_swaps.can_send(land.network_mode),
    })


def _loading(request):
    land, what = views._about(request)
    return f'{what} from {land.title} to your wallet. You pay a small network fee in {evr_name(land.network_mode)}. Nothing is offered to anybody yet.'


@login_required
@require_POST
@password_required('load your caravan', recent_ok=True, summarize=_loading)
def load(request, land_id):
    """The first step: out of the town, like every shipment."""
    land = _land(land_id)
    done = attempt(request, wharf.take, land, request.user, request.POST.get('unit'), request.POST.get('amount'))
    where = reverse('frontier_caravan', args=[land.pk])
    if not done:
        return redirect(where)
    announce(request, done.action, f'{shown_amount(to_amount(done.sats))} {land.wares[done.unit].name} is on its way out of town.')
    typed = {'unit': done.unit, 'amount': _short(to_amount(done.sats)), 'price': request.POST.get('price', '')[:30]}
    return redirect(f'{where}?{urlencode(typed)}')


def _offering(request):
    land, what = views._about(request)
    price = request.POST.get('price', '').strip()[:30]
    return f'{what} for {price} {evr_name(land.network_mode)} each. It stays in your wallet until somebody buys it, or until you take the offer back.'


@login_required
@require_POST
@password_required('offer this for sale', recent_ok=True, summarize=_offering)
def offer(request, land_id):
    """The second step: for sale at the player's own price, on this copy and on all others."""
    land = _land(land_id)

    def pair_of():
        if guest_of(request.user):
            raise PracticeError('You are a guest here. Send it home first, and offer it on your own site.')
        ware = wharf._ware(land, request.POST.get('unit'))
        if ware.unit not in UNITS:
            raise PracticeError('EVR is what others pay with. Choose the coin or a good.')
        return _market(land, ware.asset, request.user)
    found = attempt(request, pair_of)
    if found:
        pair, is_new = found
        request.POST = request.POST.copy()
        request.POST['side'], request.POST['quantity'] = 'sell', request.POST.get('amount', '')
        market._place_limit_order(request, pair.pk)
        # Without an order there is no reason to have a new market.
        if is_new:
            TradingPair.objects.filter(pk=pair.pk, limit_orders=None, market_orders=None, stop_loss_orders=None).delete()
    return redirect('frontier_caravan', land.pk)


def _market(land, asset, user):
    """(the market of a coin or good for EVR, whether it is new). The first offer opens it, unless an admin closed it."""
    found = market._local_market(land.network_mode, asset, EVR)
    if found:
        return found, False
    pair = TradingPair(base_token=asset, quote_token=EVR, network_mode=land.network_mode, created_by=user)
    if not market._can_open_here(pair):
        raise PracticeError('This site has closed the market for this, so it can\'t be offered here.')
    try:
        with transaction.atomic():
            pair.save()
    except IntegrityError as exc:  # somebody else was faster
        raise PracticeError('This market has just opened. Please try again.') from exc
    return pair, True
