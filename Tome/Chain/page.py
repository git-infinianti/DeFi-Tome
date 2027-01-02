"""What every page about transactions shares (the Counting House, clubs, gifts): the network, error messages and the notice on top."""
from functools import wraps

from django.contrib import messages
from django.shortcuts import render

from Tome.rpc_client import get_current_network_mode
from Wallet.models import TrackedAsset

from . import elsewhere
from .actions import refresh_actions
from .chain import EVR, NodeUnavailable, ChainError, explain, held_coins
from .issuer import get_issuer
from .models import ChainAction, OutsideRequest
from Frontier.house.prices import suggested_coins


def chain_view(view):
    """Run a view after checking on the visitor's unfinished actions."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if request.method == 'GET' and request.user.is_authenticated:
            refresh_actions(request.user)
        return view(request, *args, **kwargs)
    return wrapped


def confirmed_house_currency(issuer):
    """Suggested currency for this Counting House once its issuer is ready."""
    if issuer and (issuer.action is None or issuer.action.status == ChainAction.STATUS_CONFIRMED):
        return issuer.root_name
    return ''


def chain_page(request, template, load):
    """Render a page whose numbers come from the network.

    load: returns the template context. When the node does not answer, the page is shown
    without it and says so, with node_problem set.
    """
    issuer = get_issuer()
    shared_coin = confirmed_house_currency(issuer)
    is_set_up = bool(shared_coin)
    has_others = elsewhere.exists()
    context = {
        'issuer': issuer,
        'shared_coin': shared_coin,
        'is_set_up': is_set_up,
        'has_others': has_others,
        # What other copies have can be used without anything here.
        'is_ready': is_set_up or has_others,
        'outside_requests': elsewhere.requests_to_show(request.user) if request.user.is_authenticated else (),
        'open_actions': (
            ChainAction.objects.here().filter(user=request.user, status__in=ChainAction.OPEN_STATUSES)
            if request.user.is_authenticated else ()
        ),
    }
    try:
        context.update(load())
    except NodeUnavailable as exc:
        context['node_problem'] = str(exc)
    return render(request, template, context)


def coin_choices(user, *, skip=(), chosen=''):
    """What a menu of coins offers: the ones in someone's wallet, then the others this site knows.

    skip: names to leave out. chosen: a name that has to be in the menu, even if it is not known.
    """
    held = dict(held_coins(user))
    known = TrackedAsset.objects.filter(
        network_mode=get_current_network_mode(), holdings__quantity__gt=0,
        asset_type__in=(TrackedAsset.ASSET_TYPE_MAIN, TrackedAsset.ASSET_TYPE_SUB),
    ).values_list('symbol', flat=True)
    issuer = get_issuer()
    shared_coin = confirmed_house_currency(issuer)
    # Suggest the Counting House's own coin even before it has a tracked holding or market.
    others = ({EVR, *known, *suggested_coins()} | ({shared_coin} if shared_coin else set())) - held.keys()

    def is_offered(coin):
        # Pool shares and lending receipts are made here, and stand for coins that are in the menu.
        is_receipt = issuer and coin.startswith((f'{issuer.root_name}/POOL_', f'{issuer.root_name}/LEND_'))
        return coin not in skip and not is_receipt

    mine = [(coin, amount) for coin, amount in held.items() if is_offered(coin)]
    # Keep the wallet order, but put the suggested currency first when held.
    mine.sort(key=lambda item: item[0] != shared_coin)
    others = sorted(filter(is_offered, others), key=lambda coin: (coin != shared_coin, coin != EVR, coin))
    if chosen and is_offered(chosen) and chosen not in held and chosen not in others:
        others.append(chosen)
    return {'mine': mine, 'others': others}


def attempt(request, function, *args, **kwargs):
    """Run something that may be refused, and tell the visitor why. Returns None if it was."""
    try:
        return function(*args, **kwargs)
    except Exception as exc:
        if not isinstance(exc, ChainError):
            # A programming error must not look like a refusal by the network.
            from Tome.rpc_client import BroadcastBlockedError
            if not isinstance(exc, BroadcastBlockedError):
                raise
        messages.error(request, explain(exc))
        return None


def announce(request, action, text):
    """Say that a transaction was sent, or that nobody knows yet."""
    if isinstance(action, OutsideRequest):
        messages.info(request, (
            f'We asked the other DeFi Tome site to do this: {action.summary}. It usually takes less than a minute. '
            'You can see below and in your history when it is done.'
        ))
        return
    if action.status == ChainAction.STATUS_SENDING:
        messages.warning(request, f'{text} The network has not answered yet, so check your history in a few minutes.')
    else:
        messages.success(request, f'{text} It is final after the next block, in about a minute.')
