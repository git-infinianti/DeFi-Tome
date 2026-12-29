"""Pages around the games: play and shop, how a game's coin works, proofs, and running games.

The game itself runs in a frame on the play page and talks to Quibloom.api.
"""
import json
from datetime import datetime, timezone
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Q
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_POST

from Listings.dec_views import _can_manage_dec_admin
from Practice.actions import refresh_actions
from Practice.chain import EVR, NodeUnavailable, PracticeError
from Practice.issuer import get_issuer
from Practice.models import ChainAction, LendingMarket, TokenPool
from Practice.page import announce, attempt, practice_view
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import coin, game, proof as proofs, rules
from .forms import NEW, GameForm, described, held_coins, most_per_day
from .models import Garden, Payout

PAYOUTS_SHOWN = 5
CHECK_KEPT_SECONDS = 24 * 60 * 60


def _games():
    return Garden.objects.select_related('pot', 'open_action', 'created_by')


def _game(garden_id):
    """A game for players. One that never came to be is not there."""
    return get_object_or_404(_games().exclude(status=Garden.STATUS_FAILED), pk=garden_id)


def _open_actions(user):
    return ChainAction.objects.filter(user=user, status__in=ChainAction.OPEN_STATUSES)


def _settle(garden):
    """Open a new game when its transaction is in a block, whoever is looking."""
    if garden.status == Garden.STATUS_SETTING_UP:
        refresh_actions(garden.created_by)
        coin.refresh_garden(garden)


def _field(item):
    return f'qty_{item}'


def _amount(garden, amount):
    return f'{shown_amount(amount)} {garden.coin_name}'


# ---------- Playing ----------

def _shelf(keeper):
    """Every item in the shop, with how many more fit in this player's bag."""
    return [
        {
            'id': item, 'field': _field(item), 'name': name, 'text': text,
            'price': proofs.plain(keeper.garden.price(item)),
            'have': int(keeper.bag.get(item, 0)), 'room': game.bag_room(keeper, item), 'most': rules.most(item),
        }
        for item, (name, text) in rules.ITEMS.items()
    ]


@login_required
@require_GET
@never_cache
def play(request, garden_id):
    """The page never asks the network anything, so the game opens even when the node is off."""
    garden = _game(garden_id)
    keeper = game.keeper_for(garden, request.user)
    earned = game.earned(keeper)
    return render(request, 'quibloom/play.html', {
        'garden': garden,
        'rules': garden.rules,
        'good_care': rules.GOOD_CARE,
        'earned': proofs.plain(earned),
        'can_collect': _is_ready(garden) and earned and earned >= garden.rules['min_collect'],
        'min_collect': proofs.plain(garden.rules['min_collect']),
        'shelf': _shelf(keeper),
        'payouts': keeper.payouts.exclude(action__status=ChainAction.STATUS_FAILED)
                                 .select_related('action')[:PAYOUTS_SHOWN],
        'open_actions': _open_actions(request.user),
        'can_manage': _can_manage_dec_admin(request.user),
    })


def _is_ready(garden):
    """Whether the fund is on the network. Coins can also be collected from a paused game."""
    return garden.status in (Garden.STATUS_OPEN, Garden.STATUS_PAUSED)


@login_required
@require_GET
@never_cache
@xframe_options_sameorigin
def frame(request, garden_id):
    garden = _game(garden_id)
    return render(request, 'quibloom/frame.html', {
        'state_url': reverse('quibloom_state', args=[garden.pk]),
        'act_url': reverse('quibloom_act', args=[garden.pk]),
    })


@login_required
@require_GET
@never_cache
@practice_view
def wallet(request, garden_id):
    """What the network says about this player's coins. Also hands out items that were just paid for."""
    garden = _game(garden_id)
    _settle(garden)
    answer = {'ready': _is_ready(garden), 'amount': None, 'problem': ''}
    try:
        if answer['ready']:
            coin.deliver_paid(garden, request.user)
            answer['amount'] = proofs.plain(coin.wallet_amount(garden, request.user))
    except PracticeError as exc:
        answer['problem'] = str(exc)
    keeper = game.keeper_for(garden, request.user)
    return JsonResponse({
        **answer,
        'earned': proofs.plain(game.earned(keeper)),
        'bag': {item['id']: {'have': item['have'], 'room': item['room']} for item in _shelf(keeper)},
        'waiting': _open_actions(request.user).count(),
    })


def _try(request, function, *args):
    """Like attempt, for functions that can also be refused by the game."""
    try:
        return attempt(request, function, *args)
    except game.GameError as exc:
        messages.error(request, str(exc))
        return None


@login_required
@require_POST
@practice_view
def collect(request, garden_id):
    garden = _game(garden_id)
    payout = _try(request, coin.collect, garden, request.user)
    if payout:
        announce(request, payout.action, f'{_amount(garden, payout.amount)} is on the way to your wallet, with its proof of game.')
    return redirect('quibloom', garden.pk)


def _chosen(request):
    """The items and amounts someone picked in the shop."""
    items = {}
    for item, (name, _text) in rules.ITEMS.items():
        typed = request.POST.get(_field(item), '').strip()
        if not typed:
            continue
        if not typed.isdecimal() or len(typed) > 3 or int(typed) > rules.most(item):
            raise PracticeError(f'{name}: choose a number from 0 to {rules.most(item)}.')
        if int(typed):
            items[item] = int(typed)
    if not items:
        raise PracticeError('Choose something from the shop first.')
    return items


def _basket(request):
    """One line for the password prompt: what is about to be bought, and for how much."""
    garden = _game(request.resolver_match.kwargs['garden_id'])
    try:
        items = _chosen(request)
    except PracticeError:
        return ''
    names = ', '.join(f'{count} × {rules.ITEMS[item][0]}' for item, count in items.items())
    return f'{names}. Total: {_amount(garden, sum(garden.price(item) * count for item, count in items.items()))}.'


@login_required
@require_POST
@password_required('buy this for your pet', recent_ok=True, summarize=_basket)
@practice_view
def buy(request, garden_id):
    garden = _game(garden_id)
    order = _try(request, lambda: coin.buy(garden, request.user, _chosen(request)))
    if order:
        announce(request, order.action, f'You paid {_amount(garden, order.total)}.' + (
            ' Your new things are in your bag.' if order.delivered_at
            else ' Your new things go in your bag once the payment is through.'
        ))
    return redirect('quibloom', garden.pk)


# ---------- For everyone to read ----------

def _places(garden):
    """Where the coin can be used outside the game. Only places that exist."""
    return {
        'pool': TokenPool.objects.filter(
            Q(coin_a=garden.coin) | Q(coin_b=garden.coin), open_action__status=ChainAction.STATUS_CONFIRMED,
        ).first(),
        'market': LendingMarket.objects.filter(
            coin=garden.coin, is_open=True, open_action__status=ChainAction.STATUS_CONFIRMED,
        ).first(),
    }


@require_GET
@practice_view
def coin_page(request, garden_id):
    garden = _game(garden_id)
    context = {
        'garden': garden, 'rules': garden.rules, 'is_evr': garden.coin == EVR, 'is_ready': _is_ready(garden),
        **_places(garden),
    }
    if context['is_ready']:
        try:
            context['stats'] = coin.garden_stats(garden)
        except PracticeError:
            context['no_numbers'] = True
    return render(request, 'quibloom/coin.html', context)


def _entry_line(entry):
    """What one entry of a proof was for, in words."""
    data = entry['data']
    if entry['kind'] == 'round':
        left_out = data['score'] - data['counted']
        text = f'Caught {data["score"]} light{"" if data["score"] == 1 else "s"} in a round'
        return 'Play', f'{text}, {left_out} over the daily limit' if left_out else text
    if entry['kind'] == 'care':
        start, end = (
            datetime.fromtimestamp(moment, timezone.utc) for moment in (data['pet']['last_time'], data['until'])
        )
        return 'Care', f'{start:%b %d, %H:%M} to {end:%b %d, %H:%M} UTC'
    return 'Growing up', f'A baby became a {data["form"]} after good care'


@require_GET
def proof(request, payout_id):
    """Play a payout's proof again and show what came out. It names no player."""
    payout = get_object_or_404(Payout.objects.select_related('action', 'keeper__garden'), pk=payout_id)
    # The proof never changes, and playing a long one again takes a moment.
    is_right, findings = cache.get_or_set(
        f'quibloom-proof-{payout.pk}-{payout.proof_cid}', lambda: proofs.check_proof(payout.proof), CHECK_KEPT_SECONDS,
    )
    return render(request, 'quibloom/proof.html', {
        'payout': payout,
        'garden': payout.keeper.garden,
        'is_right': is_right,
        'findings': findings,
        'lines': [(*_entry_line(entry), entry['amount']) for entry in payout.proof['entries']] if is_right else [],
        'document': json.dumps(payout.proof, indent=1, sort_keys=True),
    })


# ---------- Running games ----------

def admins_only(view):
    """As for the other games of the casino."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not _can_manage_dec_admin(request.user):
            messages.error(request, 'Only admins can manage Quibloom games.')
            return redirect('dec_poker_lobby')
        return view(request, *args, **kwargs)
    return login_required(wrapped)


def _stats(gardens):
    """Pairs of a game and its numbers from the network, which are None when they can't be read."""
    pairs, is_down = [], False
    for garden in gardens:
        stats = None
        if _is_ready(garden) and not is_down:
            try:
                stats = coin.garden_stats(garden)
            except NodeUnavailable:
                # Asking for the next game would only wait as long again.
                is_down = True
            except PracticeError:
                pass
        pairs.append((garden, stats))
    return pairs, is_down


@admins_only
@require_GET
@practice_view
def manage(request):
    gardens = list(_games().exclude(status=Garden.STATUS_FAILED))
    for garden in gardens:
        _settle(garden)
    pairs, is_down = _stats(gardens)
    return render(request, 'quibloom/manage.html', {
        'games': pairs, 'is_down': is_down, 'open_actions': _open_actions(request.user),
    })


STEPS = {
    'deposit': (lambda request, garden: coin.deposit(request.user, garden, request.POST.get('amount')),
                'You added to the reward fund.'),
    'fees': (lambda request, garden: coin.fund_fees(request.user, garden, request.POST.get('amount')),
             'You added EVR for network fees.'),
}


def _sends_coins(request):
    return request.POST.get('step') in STEPS


@admins_only
@password_required('add coins to this game', recent_ok=True, when=_sends_coins)
@practice_view
def manage_garden(request, garden_id):
    garden = _game(garden_id)
    if request.method == 'POST':
        step = request.POST.get('step')
        if step in STEPS:
            send, text = STEPS[step]
            action = attempt(request, send, request, garden)
            if action:
                announce(request, action, text)
        elif step in ('pause', 'open'):
            attempt(request, _pause, request, garden, step == 'pause')
        return redirect('quibloom_manage_garden', garden.pk)
    _settle(garden)
    [(_garden, stats)], is_down = _stats([garden])
    return render(request, 'quibloom/manage_garden.html', {
        'garden': garden, 'stats': stats, 'is_down': is_down, 'is_evr': garden.coin == EVR,
        'is_ready': _is_ready(garden), 'groups': described(garden.rules, garden.coin_name),
        'most_per_day': most_per_day(garden.rules), 'open_actions': _open_actions(request.user),
    })


def _pause(request, garden, paused):
    coin.set_paused(garden, paused)
    messages.success(
        request, 'The game is paused. Pets wait as they are, and players can still collect.' if paused
        else 'The game is open. The pets go on from where they were.',
    )


@admins_only
@password_required('open this game', recent_ok=True, when=lambda request: request.POST.get('step') == 'confirm')
@practice_view
def create(request):
    """Fill in, check, then confirm. Nothing is sent before the last step, and nothing typed gets lost."""
    try:
        held, problem = held_coins(request.user), ''
    except PracticeError as exc:
        held, problem = [], str(exc)
    typed = request.POST if request.method == 'POST' else None
    if problem and typed:
        # Nothing can be checked without the node, so only keep what was typed.
        form = GameForm(initial={name: typed.get(name, '') for name in GameForm.names()}, user=request.user, held=held)
    else:
        form = GameForm(typed, user=request.user, held=held)
    step = request.POST.get('step')
    context = {'form': form, 'problem': problem, 'issuer': get_issuer(), 'open_actions': _open_actions(request.user)}
    if step in ('check', 'confirm') and not problem and form.is_valid():
        if step == 'check':
            return render(request, 'quibloom/create.html', {**context, 'quote': _quote(form)})
        garden = attempt(request, form.create)
        if garden:
            announce(request, garden.open_action, f'{garden.title} is being set up.')
            return redirect('quibloom_manage_garden', garden.pk)
    return render(request, 'quibloom/create.html', context)


def _quote(form):
    """What the admin agrees to."""
    is_new, name = form.cleaned_data['coin_choice'] == NEW, form.coin_label()
    fund = f'{shown_amount(form.fund)} {name}'
    most = most_per_day(form.values)
    return {
        'title': form.cleaned_data['title'],
        'cost': '100 test EVR, plus a small network fee' if is_new else f'{fund}, plus a small network fee in EVR',
        'coin': f'{form.coin}, a new coin' if is_new else form.coin,
        'fund': fund,
        'most': f'{shown_amount(most)} {name}',
        'lasts': f'{int(form.fund / most):,}' if most else '',
        'groups': described(form.values, name),
        'button': 'Open the game for 100 test EVR' if is_new else f'Open the game with {fund}',
    }
