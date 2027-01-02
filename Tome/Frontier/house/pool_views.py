"""Pages for token pools: open one, swap, put coins in or take them out, collect fees."""
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.shortcuts import redirect
from django.urls import reverse

from Listings.templatetags.market_tags import market_symbol
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required
from User.templatetags.site_tags import amount as show_amount
from Wallet.models import TrackedAsset
from Wallet.asset_names import normalize_asset_name

from . import pools, valuation
from Settings.evr_price import for_request as evr_market_for_request, display_amount
from Chain import service_fees
from Chain.chain import EVR, ChainError, balance, parse_amount, user_addresses
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_page, chain_view

# Shares have 8 decimal places, like EVR.
SHARES = 'Shares'


def _is_confirm(request):
    return request.POST.get('step') == 'confirm'


def _coins(amount, coin):
    return f'{show_amount(amount)} {market_symbol(coin)}'


def _pool_url(name, request):
    pool = request.POST.get('pool', '')
    return reverse(name) + (f'?{urlencode({"pool": pool})}' if pool.removeprefix('x').isdigit() else '')


def _choose(request, states, needs_coins=False):
    """The pool asked for if it can be used, or the first usable one if none was asked for."""
    wanted = request.POST.get('pool') or request.GET.get('pool')
    usable = [state for state in states if state.is_ready and (state.has_coins or not needs_coins)]
    if wanted:
        usable = [state for state in usable if state.pool.ref == wanted]
    return usable[0] if usable else None


def _balances(user, state):
    """What the person can spend of both coins in the pool."""
    addresses = user_addresses(user)
    return {
        'have_a': balance(addresses, state.pool.coin_a),
        'have_b': balance(addresses, state.pool.coin_b),
    }


def coins_held(user):
    """Coins to offer as choices, from the last time the wallet was looked up."""
    return TrackedAsset.objects.filter(
        network_mode=get_current_network_mode(), asset_type__in=(TrackedAsset.ASSET_TYPE_MAIN, TrackedAsset.ASSET_TYPE_SUB),
        holdings__user=user, holdings__quantity__gt=0,
    ).exclude(symbol=EVR).values_list('symbol', flat=True).distinct()


@login_required
@password_required('open a token pool', recent_ok=True, summarize=service_fees.confirmation)
@chain_view
def open_pool(request):
    if request.method == 'POST':
        form = request.POST
        pool = attempt(request, pools.open_pool, request.user, form.get('first'), form.get('second'), form.get('fee'), fee_quote=form.get('root_service_fee', ''))
        if pool:
            announce(
                request, ChainAction.objects.get(pk=pool.open_action_id),
                f'Your pool for {pool.coin_a} and {pool.coin_b} is being opened.',
            )
            return redirect(f'{reverse("liquidity")}?{urlencode({"pool": pool.pk})}')
    return chain_page(request, 'frontier/house/open_pool.html', lambda: {
        'form': request.POST,
        'service_fee': service_fees.quote(),
        'coins': coins_held(request.user),
        'default_fee': pools.DEFAULT_FEE, 'min_fee': pools.MIN_FEE, 'max_fee': pools.MAX_FEE,
    })


# ---------- Swap ----------

def _confirm_swap(request):
    form = request.POST
    pool = pools.get_pool(form.get('pool'))
    if form.get('coin') not in (pool.coin_a, pool.coin_b):
        raise ChainError('Choose one of the two coins in this pool.')
    other = pool.coin_b if form['coin'] == pool.coin_a else pool.coin_a
    return pools.swap(
        request.user, pool, form['coin'], parse_amount(form.get('amount'), form['coin']),
        parse_amount(form.get('min_receive'), other, 'The least to receive'),
    )


def _preview_swap(request, state):
    coin = request.POST.get('coin')
    if coin not in (state.pool.coin_a, state.pool.coin_b):
        raise ChainError('Choose one of the two coins in this pool.')
    quote = pools.quote_swap(state, coin, parse_amount(request.POST.get('amount'), coin))
    return {
        'elsewhere': state.pool.elsewhere, 'title': 'Check your swap', 'assets': (quote.coin_in, quote.coin_out),
        'warning': ('This swap has high price impact. A smaller swap or deeper pool may get you a better rate.'
                    if quote.impact > 5 else 'This swap exceeds the 2% depth target. Review the actual amount received.'
                    if quote.impact > 2 else ''),
        'rows': [
            ('You give', _coins(quote.amount, quote.coin_in)),
            ('You get about', _coins(quote.receive, quote.coin_out)),
            ('At least', _coins(quote.min_receive, quote.coin_out)),
            (f'Pool fee ({state.pool.fee_percent}%), already counted', _coins(quote.fee, quote.coin_in)),
            ('Worse than the price now, because of the size', f'{quote.impact}%'),
        ],
        'action': reverse('swap'),
        'fields': {
            'pool': state.pool.ref, 'coin': quote.coin_in, 'amount': quote.amount, 'min_receive': quote.min_receive,
        },
        'button': 'Swap now',
    }


@login_required
@password_required('make this swap', recent_ok=True, when=_is_confirm)
@chain_view
def swap(request):
    if request.method == 'POST' and _is_confirm(request):
        action = attempt(request, _confirm_swap, request)
        if action:
            announce(request, action, f'{action.summary}.')
        return redirect(_pool_url('swap', request))

    def load():
        states = pools.list_pools()
        give = normalize_asset_name(request.GET.get('give'))
        receive = normalize_asset_name(request.GET.get('receive'))
        direct = request.method == 'GET' and bool(give and receive and give != receive and not request.GET.get('pool'))
        matched = [state for state in states if {state.pool.coin_a, state.pool.coin_b} == {give, receive}] if direct else states
        selected = _choose(request, matched, needs_coins=True)
        context = {'pools': states, 'selected': selected,
                   'form': {'coin': give} if direct else request.POST,
                   'direct_pair': direct, 'give': give, 'receive': receive,
                   'direct_matches': matched if direct else []}
        if selected:
            if request.method == 'POST':
                context['quote'] = attempt(request, _preview_swap, request, selected)
            context.update(_balances(request.user, selected))
        return context
    return chain_page(request, 'frontier/house/swap.html', load)


# ---------- Putting coins in and taking them out ----------

def _optional_amount(form, name, coin):
    value = form.get(name, '').strip()
    return parse_amount(value, coin, f'The amount of {coin}') if value else None


def _limits(form, pool):
    """The least of both coins to accept. Zero is never what someone agreed to."""
    return (
        parse_amount(form.get('min_a'), pool.coin_a, f'The least {pool.coin_a}'),
        parse_amount(form.get('min_b'), pool.coin_b, f'The least {pool.coin_b}'),
    )


def _confirm_liquidity(request):
    form = request.POST
    pool = pools.get_pool(form.get('pool'))
    if form.get('action') == 'remove':
        return pools.remove(request.user, pool, parse_amount(form.get('shares'), EVR, SHARES), *_limits(form, pool))
    return pools.deposit(
        request.user, pool, _optional_amount(form, 'amount_a', pool.coin_a),
        _optional_amount(form, 'amount_b', pool.coin_b), parse_amount(form.get('min_shares'), EVR, SHARES),
    )


def _preview_liquidity(request, state):
    preview = _preview_remove if request.POST.get('action') == 'remove' else _preview_deposit
    return {'action': reverse('liquidity'), 'elsewhere': state.pool.elsewhere, 'assets': (state.pool.coin_a, state.pool.coin_b), **preview(request.POST, state)}


def _preview_deposit(form, state):
    pool = state.pool
    quote = pools.quote_deposit(
        state, _optional_amount(form, 'amount_a', pool.coin_a), _optional_amount(form, 'amount_b', pool.coin_b),
    )
    rows = [
        ('You put in', f'{_coins(quote.amount_a, pool.coin_a)} and {_coins(quote.amount_b, pool.coin_b)}'),
        ('You get', f'{show_amount(quote.shares)} shares'),
    ]
    if quote.is_first:
        price = quote.amount_a / quote.amount_b
        rows.append(('Starting price you set', f'1 {market_symbol(pool.coin_b)} = {_coins(price, pool.coin_a)}'))
    else:
        percent = quote.shares / (state.shares_out + quote.shares) * 100
        rows += [
            ('Your part of the pool from these shares', f'{percent:.2f}%'),
            ('If the price moves first, at most',
             f'{_coins(quote.max_a, pool.coin_a)} and {_coins(quote.max_b, pool.coin_b)}'),
            ('And at least', f'{show_amount(quote.min_shares)} shares'),
        ]
    return {
        'title': 'Check your deposit', 'rows': rows, 'button': 'Put coins in',
        'fields': {
            'pool': pool.ref, 'action': 'add', 'amount_a': quote.max_a, 'amount_b': quote.max_b,
            'min_shares': quote.min_shares,
        },
    }


def _payout_rows(quote, pool):
    return [
        ('You give back', f'{show_amount(quote.shares)} shares'),
        ('You get about', f'{_coins(quote.amount_a, pool.coin_a)} and {_coins(quote.amount_b, pool.coin_b)}'),
        ('At least', f'{_coins(quote.min_a, pool.coin_a)} and {_coins(quote.min_b, pool.coin_b)}'),
    ]


def _preview_remove(form, state):
    if form.get('everything'):
        if not state.user_shares:
            raise ChainError('You have no shares of this pool.')
        shares = state.user_shares
    else:
        shares = parse_amount(form.get('shares'), EVR, SHARES)
    if shares > state.user_shares:
        raise ChainError(f'You have {show_amount(state.user_shares)} shares of this pool.')
    quote = pools.quote_remove(state, shares)
    return {
        'title': 'Check what you take out', 'rows': _payout_rows(quote, state.pool), 'button': 'Take coins out',
        'fields': {
            'pool': state.pool.ref, 'action': 'remove', 'shares': quote.shares,
            'min_a': quote.min_a, 'min_b': quote.min_b,
        },
    }


@login_required
@password_required('change what you have in a pool', recent_ok=True, when=_is_confirm)
@chain_view
def liquidity(request):
    if request.method == 'POST' and _is_confirm(request):
        action = attempt(request, _confirm_liquidity, request)
        if action:
            announce(request, action, f'{action.summary}.')
        return redirect(_pool_url('liquidity', request))

    def load():
        states = pools.list_pools(request.user)
        selected = _choose(request, states)
        context = {
            'pools': states, 'selected': selected, 'form': request.POST,
            'positions': [state for state in states if state.user_shares],
        }
        if selected:
            if request.method == 'POST':
                context['quote'] = attempt(request, _preview_liquidity, request, selected)
            context.update(_balances(request.user, selected))
            if not selected.shares_out:
                pool = selected.pool
                estimates = valuation.estimates([pool.coin_a, pool.coin_b], get_current_network_mode(), evr_market_for_request(request))
                first, second = estimates.get(pool.coin_a), estimates.get(pool.coin_b)
                if first and second and first['rate'] > 0 and second['rate'] > 0:
                    context['seed_ratio'] = display_amount(first['rate'] / second['rate'])
                    context['seed_sources'] = f"{first['source']} / {second['source']}"
        return context
    return chain_page(request, 'frontier/house/liquidity.html', load)


# ---------- Fees ----------

def _confirm_claim(request):
    pool = pools.get_pool(request.POST.get('pool'))
    return pools.claim(request.user, pool, *_limits(request.POST, pool))


def _preview_claim(request, fees):
    chosen = next((item for item in fees if item.state.pool.ref == request.POST.get('pool')), None)
    if chosen is None or chosen.quote is None:
        raise ChainError('There are no fees to collect here yet, or too few to send.')
    pool, quote = chosen.state.pool, chosen.quote
    kept = chosen.state.user_shares - quote.shares
    return {
        'title': f'Collect fees from {market_symbol(pool.coin_a)} / {market_symbol(pool.coin_b)}',
        'elsewhere': pool.elsewhere, 'assets': (pool.coin_a, pool.coin_b),
        'rows': [*_payout_rows(quote, pool), ('You keep', f'{show_amount(kept)} shares')],
        'action': reverse('claim_fees'),
        'fields': {'pool': pool.ref, 'min_a': quote.min_a, 'min_b': quote.min_b},
        'button': 'Collect fees',
    }


@login_required
@password_required('collect your fees', recent_ok=True, when=_is_confirm)
@chain_view
def claim_fees(request):
    if request.method == 'POST' and _is_confirm(request):
        action = attempt(request, _confirm_claim, request)
        if action:
            announce(request, action, f'{action.summary}.')
        return redirect('claim_fees')

    def load():
        fees = pools.list_fees(request.user)
        context = {'fees': fees}
        if request.method == 'POST':
            context['quote'] = attempt(request, _preview_claim, request, fees)
        return context
    return chain_page(request, 'frontier/house/claim_fees.html', load)
