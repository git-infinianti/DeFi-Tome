"""Pages around the games: play, quibs, how a game's coin works, proofs, and running games.

The game itself runs in a frame on the play page and talks to Quibloom.api.
"""
import copy
import json
import logging
import math
from datetime import datetime, timezone
from decimal import ROUND_UP, Decimal
from functools import wraps

import httpx

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.http import require_GET, require_POST

from Listings.dec_views import _can_manage_dec_admin
from Media.asset_metadata import read_asset_metadata
from Media.kubo_api import KuboAPIUploader, StorageUnavailable, storage_is_ready
from Frontier.house.models import LendingMarket, TokenPool
from Chain import ledger
from Chain.actions import refresh_actions
from Chain.chain import EVR, ISSUE_COSTS, NodeUnavailable, ChainError, parse_amount, to_amount
from Chain.issuer import get_issuer
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import art, coin, dividends, draw, fund, game, interest, options, proof as proofs, quibs, rewards, rule_changes, rules, upkeep, uptime
from . import trait_stats
from .care import BABY, DAY, EGG, GONE
from .forms import NEW, GameForm, described, held_coins, most_per_day
from .models import Garden, Payout, Quib, QuibMove
from .network import evr_name

logger = logging.getLogger(__name__)

PAYOUTS_SHOWN = 5
CHECK_KEPT_SECONDS = 24 * 60 * 60
QUIBS_ON_A_PAGE = 24
UPKEEP_NAMES = {'day': '1 day', 'week': '1 week', 'month': '30 days', 'year': '365 days'}
REISSUE_COST = to_amount(ISSUE_COSTS['reissue'][1])
# The form for a new game asks the node about each coin of an admin, up to so many.
COINS_LOOKED_UP = 30
QUIB_COST = to_amount(ISSUE_COSTS['unique'][1])
# How often the visits to a game look for quibs that left, and how many are looked at and burned at a time.
TIDY_SECONDS = 60
VISITED_AT_ONCE = 10
BURNED_AT_ONCE = 2
# Words for the draws of the pictures that show what each level can look like.
EXAMPLES = ('f', 'b', 'f', 'c', 'j')


def _games():
    return Garden.objects.here().select_related('pot', 'open_action', 'created_by')


def _game(garden_id):
    """A game for players. One that never came to be is not there."""
    return get_object_or_404(_games().exclude(status=Garden.STATUS_FAILED), pk=garden_id)


def _open_actions(user):
    return ChainAction.objects.here().filter(user=user, status__in=ChainAction.OPEN_STATUSES)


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
        'payouts': keeper.payouts.exclude(action__status=ChainAction.STATUS_FAILED)
                                 .select_related('action')[:PAYOUTS_SHOWN],
        'open_actions': _open_actions(request.user),
        'can_manage': _can_manage_dec_admin(request.user),
        **_card(keeper), **_upkeep_terms(garden),
        'upkeep': _upkeep(keeper), 'interest': _interest(keeper),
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
@chain_view
def wallet(request, garden_id):
    """What the network says about this player's coins and quibs. Also hands out what was just paid for."""
    garden = _game(garden_id)
    _settle(garden)
    answer = {'ready': _is_ready(garden), 'amount': None, 'problem': ''}
    movable, fees = [], None
    _notice_absent(garden)
    try:
        if answer['ready']:
            coin.deliver_paid(garden, request.user)
            quibs.settle(garden, request.user)
            answer['amount'] = proofs.plain(coin.wallet_amount(garden, request.user))
            _look_at_fund(garden)
            fees = _fees(garden, request.user)
            movable = quibs.movable(garden, request.user)
            _tidy(garden)
    except ChainError as exc:
        answer['problem'] = str(exc)
        # Nobody can pay for a quib now, so those that are due get more time.
        _now_and_then(garden, 'unpaid', lambda: quibs.leave_unpaid_quibs(garden, limit=VISITED_AT_ONCE))
    keeper = game.keeper_for(garden, request.user)
    context = {'garden': garden, **_card(keeper, movable, fees), 'upkeep': _upkeep(keeper), 'interest': _interest(keeper)}
    return JsonResponse({
        'card': render_to_string('quibloom/_card.html', context, request),
        'upkeep': render_to_string('quibloom/_upkeep.html', context, request),
        'interest': render_to_string('quibloom/_interest.html', context, request),
        'fees': fees and {name: proofs.plain(fees[name]) for name in ('collect', 'buy', 'upkeep', 'interest', 'wallet_evr')},
        **answer,
        'earned': proofs.plain(game.earned(keeper)),
        'waiting': _open_actions(request.user).count(),
    })


def _fees(garden, user):
    """What the network asks of a player for each thing, rounded up to be easy to read, and what they have."""
    fees = coin.fee_estimates(garden, user)
    return {
        name: fee if name == 'wallet_evr' else fee.quantize(Decimal('0.0001'), ROUND_UP) for name, fee in fees.items()
    }


def _now_and_then(garden, name, do):
    """Do something for everyone during a visit, because nothing on this site runs by the clock."""
    if not cache.add(f'quibloom-{name}-{garden.pk}', True, TIDY_SECONDS):
        return
    try:
        do()
    except Exception:
        # Whoever is looking has nothing to do with it, and a later visit tries again.
        logger.exception('Quibloom game %s could not be kept up to date (%s).', garden.pk, name)


def _notice_absent(garden):
    """Find quibs that left while their player was away. This does not ask the network anything."""
    if garden.status == Garden.STATUS_OPEN:
        _now_and_then(garden, 'absent', lambda: quibs.visit_absent(garden, limit=VISITED_AT_ONCE))


def _look_at_fund(garden):
    def look():
        try:
            interest.look_at_funds(garden)
        except ChainError as exc:
            logger.info('The fund of Quibloom game %s could not be read: %s', garden.pk, exc)
    _now_and_then(garden, 'fund', look)


def _tidy(garden):
    def tidy():
        quibs.settle(garden)
        quibs.leave_unpaid_quibs(garden, limit=VISITED_AT_ONCE)
        quibs.burn_departed(garden, limit=BURNED_AT_ONCE)
    _now_and_then(garden, 'tidy', tidy)
    _now_and_then(garden, 'dividends', lambda: dividends.pay_due(garden))


def _try(request, function, *args):
    """Like attempt, for functions that can also be refused by the game."""
    try:
        return attempt(request, function, *args)
    except game.GameError as exc:
        messages.error(request, str(exc))
        return None


@login_required
@require_POST
@chain_view
def collect(request, garden_id):
    garden = _game(garden_id)
    payout = _try(request, coin.collect, garden, request.user)
    if payout:
        announce(request, payout.action, f'{_amount(garden, payout.amount)} is on the way to your wallet, with its proof of game.')
    return redirect('quibloom', garden.pk)


@login_required
@require_POST
@chain_view
def collect_interest(request, garden_id):
    garden = _game(garden_id)
    payout = _try(request, coin.collect_interest, garden, request.user)
    if payout:
        announce(request, payout.action, f'{_both(garden, payout.evr, payout.coin)} of interest is on the way to your wallet.')
    return redirect(f'{reverse("quibloom", args=[garden.pk])}#quib-interest')


def _both(garden, evr, in_coin):
    """Amounts of EVR and of the coin, as far as there are any."""
    parts = (f'{shown_amount(evr)} {evr_name(garden.network_mode)}' if evr else '', _amount(garden, in_coin) if in_coin else '')
    return ' and '.join(filter(None, parts))


def _chosen(request):
    """The items and amounts someone picked in the bag."""
    items = {}
    for item, (name, _text) in rules.ITEMS.items():
        typed = request.POST.get(_field(item), '').strip()
        if not typed:
            continue
        if not typed.isdecimal() or len(typed) > 3 or int(typed) > rules.most(item):
            raise ChainError(f'{name}: choose a number from 0 to {rules.most(item)}.')
        if int(typed):
            items[item] = int(typed)
    if not items:
        raise ChainError('Choose something to buy first.')
    return items


def _basket(request):
    """One line for the password prompt: what is about to be bought, and for how much."""
    garden = _game(request.resolver_match.kwargs['garden_id'])
    try:
        items = _chosen(request)
    except ChainError:
        return ''
    names = ', '.join(f'{count} × {rules.ITEMS[item][0]}' for item, count in items.items())
    return f'{names}. Total: {_amount(garden, sum(garden.price(item) * count for item, count in items.items()))}.'


@login_required
@require_POST
@password_required('buy this for your pet', recent_ok=True, summarize=_basket)
@chain_view
def buy(request, garden_id):
    garden = _game(garden_id)
    order = _try(request, lambda: coin.buy(garden, request.user, _chosen(request)))
    if order:
        announce(request, order.action, f'You paid {_amount(garden, order.total)}.' + (
            ' Your new things are in your bag.' if order.delivered_at
            else ' Your new things go in your bag once the payment is through.'
        ))
    return redirect('quibloom', garden.pk)


# ---------- Quibs ----------

def _pet_of(quib):
    """The pet of a quib as it was seen last."""
    if quib.status == Quib.STATUS_PLAYING:
        return quib.keeper.pet
    if quib.status in (Quib.STATUS_OUT, Quib.STATUS_RETIRED) or quib.left_reason in (Quib.LEFT_REROLL, Quib.LEFT_RETIRED):
        return quib.pet
    if quib.status not in (Quib.STATUS_LEFT, Quib.STATUS_BURNED):
        return {}
    # Without care in its last moments, the care before that knows it.
    last = quib.left_entry or quib.keeper.proof_entries.filter(kind='care', data__quib=quib.asset).last()
    return last.data['pet'] if last else {'stage': BABY, 'form': quib.traits['kind']}


def _form_of(quib):
    """What a quib looks like now. Until it hatches that is an egg, and nothing else about it may be shown."""
    pet = _pet_of(quib)
    return 'egg' if pet.get('stage', EGG) == EGG else pet['form']


# In the database: the quibs of which everybody may see what they are.
HATCHED = (
    Q(status__in=(Quib.STATUS_LEFT, Quib.STATUS_BURNED))
    | Q(status=Quib.STATUS_PLAYING, keeper__pet__stage__gte=BABY)
    | Q(status=Quib.STATUS_OUT, pet__stage__gte=BABY)
    | Q(status=Quib.STATUS_RETIRED)
)


def _shown(quib):
    """A quib for a page."""
    form = _form_of(quib)
    is_egg = form == 'egg'
    return {
        'quib': quib, 'form': form, 'is_egg': is_egg,
        'name': 'An egg' if is_egg else art.title(quib.traits),
        'level': None if is_egg else quib.rarity,
        'rarity': '' if is_egg else rules.RARITIES[quib.rarity],
        'power': '' if is_egg else _power(quib, quib.garden.rules),
    }


def _bringing_in(garden, movable, fees, is_swap=False):
    """Quibs in a wallet that can come into a game, and what that takes. fees: from _fees, or None while unknown.

    is_swap: they take the place of the one that plays.
    """
    def row(quib):
        arrival = upkeep.on_arrival(quib, garden)
        needed = fees and fees['swap' if is_swap else 'bring_in'] + quibs.BURN_RESERVE + (
            arrival['price'] if arrival and upkeep.coin_of(garden) == EVR else 0)
        shown = _shown(quib)
        return {
            **shown, 'arrival': arrival and {**arrival, 'name': UPKEEP_NAMES[arrival['period']]},
            'comes_from': quib.garden.title if quib.garden_id != garden.pk else '',
            'power': '' if shown['is_egg'] else _power(quib, garden.rules),
            'needs': needed, 'can_come': not fees or fees['wallet_evr'] >= needed,
        }
    return {
        'movable': [row(one) for one in movable], 'fees': fees, 'reserve': quibs.BURN_RESERVE, 'is_swap': is_swap,
        'upkeep_coin': upkeep.coin_name(garden),
    }


def _power(quib, values):
    """What a quib earns in a game, to read, or '' where all earn the same."""
    return proofs.percent(rewards.power_of(quib, values)) if rewards.has_power(values) else ''


def _card(keeper, movable=(), fees=None):
    """What the play page says about a player's quib."""
    quib, needs_quib = game.current_quib(keeper), game.needs_quib(keeper)
    if needs_quib:
        # An offer is nothing to look at. Rather say what became of the last one.
        quib = keeper.quibs.filter(
            status__in=(Quib.STATUS_LEFT, Quib.STATUS_BURNED),
        ).order_by('-left_at').first() if keeper.pet['stage'] == GONE else None
    is_playing = bool(quib and not needs_quib)
    why_not_earning, rates = game.earning_now(keeper) if is_playing else ('', None)
    return {
        **_bringing_in(keeper.garden, movable, fees, is_swap=is_playing), 'needs_quib': needs_quib, 'shown': quib and _shown(quib),
        'quib_cost': QUIB_COST, 'burn_rule': game.burn_rule(keeper.garden),
        'why_not_earning': why_not_earning, 'rates': rates,
        'why_not': game.why_not_out(_as_of_now(keeper), quib) if is_playing else '',
        'can_reroll': is_playing and quib.status == Quib.STATUS_PLAYING and keeper.pet['stage'] != EGG,
    }


def _as_of_now(keeper):
    """The keeper as if they were seen just now, only to look at. A real visit is for the game, which tells what happened."""
    seen = copy.copy(keeper)
    if keeper.garden.status == Garden.STATUS_OPEN:
        seen.pet = {**keeper.pet, 'last_time': max(uptime.now(keeper.garden.network_mode).timestamp(), keeper.pet['last_time'])}
    return seen


def _moment(time):
    return datetime.fromtimestamp(time, timezone.utc)


def _offers(garden):
    return [
        {
            **offer, 'name': UPKEEP_NAMES[offer['period']], 'plain': proofs.plain(offer['price']),
            'coin_plain': proofs.plain(offer['coin_price']),
        }
        for offer in upkeep.offered(garden.rules)
    ]


def _upkeep_terms(garden):
    return {
        'upkeep_coin': upkeep.coin_name(garden), 'upkeep_in_evr': upkeep.is_in_evr(garden.rules),
        'upkeep_from_earned': upkeep.can_use_earned(garden), 'upkeep_to_fund': upkeep.goes_to_fund(garden),
        # Whether upkeep brings the coin of the game to the reward fund.
        'upkeep_in_coin': bool(upkeep.offered(garden.rules)) and (
            upkeep.goes_to_fund(garden) or any(offer['coin_price'] for offer in upkeep.offered(garden.rules))),
        'upkeep_in_both': any(offer['coin_price'] for offer in upkeep.offered(garden.rules)),
        'interest_rates': _interest_rates(garden),
    }


def _interest_rates(garden):
    """What quibs in a game earn on what was paid into them, or () where there is none."""
    if not interest.applies(garden) or not upkeep.offered(garden.rules):
        return ()
    values = interest.values_for(garden)
    has_coin = any(offer['coin_price'] for offer in upkeep.offered(values))
    return [
        {'days': days, 'evr': evr, 'coin': in_coin if has_coin else None}
        for (days, evr), (_days, in_coin) in zip(interest.rates(values, 'evr'), interest.rates(values, 'coin'))
    ]


def _interest(keeper):
    """What a player's quib earns as a deposit, and what they can collect. None when there is nothing to say."""
    garden, quib = keeper.garden, game.current_quib(keeper)
    if not interest.applies(garden):
        return None
    playing = quib if quib and quib.status == Quib.STATUS_PLAYING and keeper.pet['stage'] != EGG else None
    earned = {kind: to_amount(getattr(keeper, f'interest_{kind}')) for kind in interest.KINDS}
    if not playing and not any(earned.values()):
        return None
    found = {'earned': earned, 'can_collect': _is_ready(garden) and any(earned.values()), 'has_coin': bool(earned['coin'])}
    if playing:
        paid = interest.deposits(playing, garden)
        left = {'evr': garden.interest_evr_left, 'coin': garden.interest_coin_left}
        following = next((days for days in interest.STEPS if days * DAY > playing.cared_for), None)
        found.update(
            deposit={kind: to_amount(sats) for kind, sats in paid.items()},
            rate={kind: interest.rate_now(interest.values_for(garden), kind, playing.cared_for) for kind in interest.KINDS},
            days=int(playing.cared_for // DAY), following=following,
            has_coin=bool(paid['coin'] or earned['coin']),
            empty=[name for kind, name in (('evr', evr_name(garden.network_mode)), ('coin', garden.coin_name)) if paid[kind] and not left[kind]],
        )
    return found


def _upkeep(keeper):
    """How far a player's quib is paid, and what more time costs. None when there is nothing to pay."""
    quib = game.current_quib(keeper)
    if quib is None or quib.status != Quib.STATUS_PLAYING or quib.paid_until is None:
        return None
    pet = _as_of_now(keeper).pet
    paid = upkeep.status(quib, pet, pet['last_time'])
    left, offers = paid['paid_until'] - pet['last_time'], _offers(keeper.garden)
    # At first the shortest time is chosen, as often as it takes to be up to date.
    needed = math.ceil(paid['days_owed'] / offers[0]['days']) or 1
    return {
        **paid, 'until': _moment(paid['paid_until']), 'leaves': _moment(paid['leaves_at']),
        'is_soon': 0 < left < DAY, 'days_left': int(max(left, 0) // DAY),
        'coin': upkeep.coin_name(keeper.garden), 'is_evr': upkeep.coin_of(keeper.garden) == EVR,
        'can_use_earned': upkeep.can_use_earned(keeper.garden), 'to_fund': upkeep.goes_to_fund(keeper.garden),
        'offers': offers, 'count': min(needed, upkeep.MOST_AT_ONCE), 'most': upkeep.MOST_AT_ONCE,
    }


def _levels(garden, quib=None):
    """How rare each level is and what it earns, all in percent. quib: one on offer, whose level may be won already."""
    values = garden.rules
    chances = draw.chances_of(quib) if quib else draw.chances(values)
    catalogue_version = quib.catalogue_version if quib else art.CATALOGUE_VERSION
    return [
        {
            'level': level, 'name': name, 'chance': chances[level], 'looks': draw.count(level, version=catalogue_version),
            'low': rewards.span(values, level)[0], 'high': rewards.span(values, level)[1],
            'average': round(rewards.average(values, level)),
        }
        for level, name in enumerate(rules.RARITIES)
    ]


def _has_agreed(request):
    return bool(request.POST.get('agree'))


def _new_quib(request):
    garden = _game(request.resolver_match.kwargs['garden_id'])
    return f'A new quib in {garden.title}: {shown_amount(QUIB_COST)} {evr_name()}, {quibs.BURN_RESERVE} {evr_name()} set aside, and a small network fee.'


@login_required
@never_cache
@password_required('pay for a new quib', recent_ok=True, when=_has_agreed, summarize=_new_quib)
@chain_view
def new_quib(request, garden_id):
    """All that a player has to know before paying for a quib, and then paying for it."""
    garden = _game(garden_id)
    word = request.POST.get('word', '')
    has_forgotten = request.method == 'POST' and not _has_agreed(request)
    if request.method == 'POST' and not has_forgotten:
        quib = _try(request, quibs.adopt, garden, request.user, word)
        if quib:
            announce(request, quib.moves.last().action, 'You got a new quib. Hatch its egg to see who is inside.')
            return redirect('quibloom', garden.pk)
    quib = _try(request, quibs.offer, garden, request.user)
    if quib is None:
        return redirect('quibloom', garden.pk)
    cost, movable, fees, problem = None, [], None, ''
    try:
        cost = quibs.cost(garden, request.user)
        movable = quibs.movable(garden, request.user)
        fees = _fees(garden, request.user) if movable else None
    except ChainError as exc:
        problem = str(exc)
    return render(request, 'quibloom/new_quib.html', {
        **_new_quib_terms(garden, quib, cost), 'word': quib.word or word, 'has_forgotten': has_forgotten,
        'problem': problem, 'open_actions': _open_actions(request.user), **_bringing_in(garden, movable, fees),
    })


def _new_quib_terms(garden, quib, cost):
    """What can come out of an egg, and all that a player pays for it. cost: from quibs.cost, or None while unknown."""
    return {
        'garden': garden, 'offer': quib, 'cost': cost, 'quib_cost': QUIB_COST, 'reserve': quibs.BURN_RESERVE,
        'has_power': rewards.has_power(garden.rules), 'average_quib': round(rewards.average_quib(garden.rules)),
        'missing': cost and max(cost['total'] - cost['wallet'], 0),
        'levels': _levels(garden, quib), 'offers': _offers(garden), **_upkeep_terms(garden), 'rules': garden.rules, 'burn_rule': game.burn_rule(garden),
    }


def _burning(request):
    """One line for the password prompt: which quib is lost for good, and what is paid."""
    garden = _game(request.resolver_match.kwargs['garden_id'])
    quib = garden.quibs.filter(
        keeper__user=request.user, status=Quib.STATUS_PLAYING, asset=request.POST.get('asset', ''),
    ).first()
    if quib is None:
        return ''
    shown = _shown(quib)
    earns = f', earns {shown["power"]}' if shown['power'] else ''
    return (
        f'{shown["name"]} ({shown["rarity"].lower()}{earns}) is burned for good. You get a new quib for '
        f'{shown_amount(QUIB_COST)} {evr_name()} and a small network fee.'
    )


@login_required
@never_cache
@password_required('burn your quib for a new one', when=_has_agreed, summarize=_burning)
@chain_view
def reroll(request, garden_id):
    """What a player loses and gets when they burn their quib for a new one, and then doing so."""
    garden = _game(garden_id)
    word = request.POST.get('word', '')
    has_forgotten = request.method == 'POST' and not _has_agreed(request)
    if request.method == 'POST' and not has_forgotten:
        quib = _try(request, quibs.reroll, garden, request.user, request.POST.get('asset', ''), word)
        if quib:
            announce(request, quib.moves.last().action, 'Your old quib is burned, and you got a new one. Hatch its egg to see who is inside.')
            return redirect('quibloom', garden.pk)
    offered = _try(request, quibs.offer_reroll, garden, request.user)
    if offered is None:
        return redirect('quibloom', garden.pk)
    old, quib = offered
    cost, problem = None, ''
    try:
        cost = quibs.cost(garden, request.user, old)
    except ChainError as exc:
        problem = str(exc)
    return render(request, 'quibloom/new_quib.html', {
        **_new_quib_terms(garden, quib, cost), 'word': quib.word or word, 'has_forgotten': has_forgotten,
        'problem': problem, 'open_actions': _open_actions(request.user),
        'old': _shown(old), 'old_upkeep': _upkeep(old.keeper),
    })


def _wanted(request):
    """The time someone wants to pay for: (period, how often). The bookkeeping refuses what makes no sense."""
    count = request.POST.get('count', '1').strip()
    return request.POST.get('period', ''), int(count) if count.isdecimal() and len(count) < 4 else 0


def _upkeep_paid(garden, amount, in_coin):
    on_top = f' and {_amount(garden, in_coin)}' if in_coin else ''
    return f'{shown_amount(amount)} {upkeep.coin_name(garden)}{on_top}'


def _is_from_wallet(request):
    return request.POST.get('from') == 'wallet'


def _paying(request):
    """One line for the password prompt: how much time, and for how much."""
    garden, (period, count) = _game(request.resolver_match.kwargs['garden_id']), _wanted(request)
    if period not in upkeep.PERIODS or not count:
        return ''
    days = upkeep.PERIODS[period] * count
    return (
        f'{days} more day{"" if days == 1 else "s"} for your quib: '
        f'{_upkeep_paid(garden, upkeep.price(garden.rules, period) * count, upkeep.coin_price(garden.rules, period) * count)} '
        'plus a small network fee.'
    )


@login_required
@require_POST
@password_required('pay for your quib', recent_ok=True, when=_is_from_wallet, summarize=_paying)
@chain_view
def pay_upkeep(request, garden_id):
    garden = _game(garden_id)
    pay = quibs.pay_upkeep if _is_from_wallet(request) else upkeep.pay_from_earned
    payment = _try(request, pay, garden, request.user, *_wanted(request))
    if payment:
        text = f'You paid {_upkeep_paid(garden, payment.amount, payment.coin_amount)}.'
        if payment.settled_at:
            payment.quib.refresh_from_db()
            text += f' Your quib is paid until {_moment(payment.quib.paid_until):%B %-d, %Y}.'
        else:
            text += ' The time is added once the payment is through.'
        if payment.action:
            announce(request, payment.action, text)
        else:
            messages.success(request, text)
    return redirect(f'{reverse("quibloom", args=[garden.pk])}#quib-upkeep')


SAVED_WITH_IT = 'Its age, its needs, how it grew and what is paid for it are saved with it, and it goes on from there.'


@login_required
@require_POST
@password_required('take your quib out of the game', recent_ok=True, summarize=lambda request: SAVED_WITH_IT)
@chain_view
def take_out(request, garden_id):
    garden = _game(garden_id)
    quib = _try(request, quibs.take_out, garden, request.user)
    if quib:
        announce(request, quib.moves.last().action, 'Your quib is on its way to your wallet, with its stats. Time stands still for it now.')
    return redirect('quibloom', garden.pk)


@login_required
@require_POST
@password_required('bring this quib into the game', recent_ok=True)
@chain_view
def bring_in(request, garden_id):
    garden = _game(garden_id)
    quib = _try(request, quibs.bring_in, garden, request.user, request.POST.get('asset', ''))
    if quib:
        announce(request, quib.moves.last().action, 'Your quib is in the game, just as it was. It needs you from now on.')
    return redirect('quibloom', garden.pk)


@login_required
@require_POST
@password_required('swap your quib', recent_ok=True, summarize=lambda request: SAVED_WITH_IT)
@chain_view
def swap(request, garden_id):
    garden = _game(garden_id)
    quib = _try(request, quibs.swap, garden, request.user, request.POST.get('asset', ''))
    if quib:
        announce(request, quib.moves.last().action, 'Your quibs changed places. The new one needs you from now on, and time stands still for the other in your wallet.')
    return redirect('quibloom', garden.pk)


def _public_quib(quib_id):
    """A quib that somebody paid for."""
    found = Quib.objects.select_related('garden', 'origin', 'keeper', 'left_entry').exclude(status__in=Quib.UNPAID_STATUSES)
    return get_object_or_404(found, pk=quib_id)


@require_GET
def quib_page(request, quib_id):
    """Everything about one quib, for anyone. It names no player."""
    quib = _public_quib(quib_id)
    shown = _shown(quib)
    context = {
        **shown, 'garden': quib.garden,
        # A town of Quib Frontier where it works now.
        'stay': quib.frontier_stays.exclude(status='gone').select_related('land').first(),
        'is_mine': request.user.is_authenticated and quib.keeper.user_id == request.user.pk,
        'history': quib.moves.exclude(action__status=ChainAction.STATUS_FAILED).select_related('action', 'keeper__garden'),
        'burn': quib.moves.filter(
            kind=QuibMove.KIND_BURN, action__status__in=(ChainAction.STATUS_SENT, ChainAction.STATUS_CONFIRMED),
        ).first(),
    }
    from .views_families import family_tree
    context['family'] = family_tree(quib)
    if not shown['is_egg']:
        context.update(
            traits=_trait_details(quib.traits, quib.catalogue_version),
            has_trait_stats=quib.catalogue_version >= 2,
            care_bonuses=trait_stats.describe(trait_stats.profile(
                quib.traits, version=quib.catalogue_version,
            )) if quib.catalogue_version >= 2 else [],
            draw=_draw_check(quib),
        )
    if quib.saved and quib.saved['stage'] != 'Egg':
        context['saved'] = _saved(quib)
    if quib.left_reason == Quib.LEFT_REROLL:
        context['document'] = json.dumps(quib.burn_proof, indent=1, sort_keys=True)
    elif quib.retired_at:
        # Its holder retired it (retirement.py): its record, not a proof that it left.
        context['retired_document'] = json.dumps(quib.retired, indent=1, sort_keys=True)
    elif quib.left_at:
        document = quib.burn_proof or proofs.leaving_proof(quib)
        context['leaving'] = cache.get_or_set(
            f'quibloom-leaving-{quib.pk}-{quib.left_at.timestamp()}', lambda: proofs.check_leaving(document), CHECK_KEPT_SECONDS,
        )
        context['document'] = json.dumps(document, indent=1, sort_keys=True)
    return render(request, 'quibloom/quib.html', context)


def _trait_details(traits, version):
    """Each of the minted traits, with the real care effect of that item."""
    found = []
    for slot in art.SLOTS:
        thing = art.item(traits, slot, version=version)
        if thing is None or (slot == 'hat_colour' and not art.takes_colour(traits, version=version)):
            continue
        level = thing['level']
        effects = trait_stats.describe(trait_stats.item_profile(slot, thing)) if version >= 2 else []
        found.append((art.LABELS[slot], thing['name'], level, rules.RARITIES[level], effects))
    return found


def _saved(quib):
    """What a quib was like when it was last taken out, for reading."""
    record = quib.saved
    paid = record['upkeep']
    rows = [
        ('Stage', record['stage']), ('Age', f'{record["age_hours"]:g} hours'),
        *((name.capitalize(), f'{value:g} out of 100') for name, value in record['needs'].items()),
        *([('Average care as a baby', f'{record["average_care"]:g} out of 100')] if record['average_care'] is not None else []),
        ('Sun drops eaten', record['sun_fed']), ('Moon drops eaten', record['moon_fed']),
    ]
    if paid:
        rows.append(('Upkeep still paid for', f'{paid["seconds_left"] / DAY:.1f} days'))
    return {
        'rows': rows, 'at': _moment(record['taken_out']),
        # Once it plays again its stats move on, so there is nothing to compare with.
        'findings': proofs.check_stats(record, quib)[1] if quib.status == Quib.STATUS_OUT else (),
    }


def _draw_check(quib):
    """The draw repeated from what is public about the asset, or None when that cannot be read now."""
    key = f'quibloom-draw-{quib.pk}-{quib.metadata_cid}'
    check = cache.get(key)
    if check is None:
        try:
            # Not from the database, so that this is the check that anybody else could make.
            record = KuboAPIUploader(timeout=3).download_json(quib.metadata_cid).get('quibloom')
        except (OSError, ValueError, StorageUnavailable, httpx.HTTPError, httpx.InvalidURL):
            return None
        check = draw.check_draw(record, quib.asset)
        cache.set(key, check, CHECK_KEPT_SECONDS)
    return check


def _png(key, paint):
    """A picture that is painted once. The form is in the address, so browsers may keep it."""
    return HttpResponse(cache.get_or_set(key, paint, CHECK_KEPT_SECONDS), content_type='image/png', headers={
        'Cache-Control': f'private, max-age={CHECK_KEPT_SECONDS}',
    })


@require_GET
def quib_picture(request, quib_id):
    quib = _public_quib(quib_id)
    form = _form_of(quib)
    # The place is part of the surprise too.
    return _png(f'quibloom-picture-{quib.pk}-{form}', lambda: art.picture(quib.traits, form, scene=form != 'egg'))


@require_GET
def example_picture(request, level):
    """A quib of this level that nobody has, to show what can come out of an egg."""
    if level >= len(rules.RARITIES):
        raise Http404
    chosen = request.GET.get('catalogue', str(art.CATALOGUE_VERSION))
    if chosen not in map(str, art.CATALOGUE_VERSIONS):
        raise Http404
    version = int(chosen)
    chances = [100 if level == one else 0 for one in range(len(rules.RARITIES))]
    _level, traits = draw.draw('An example', EXAMPLES[level], '', chances, version=version, illustration=True)
    return _png(f'quibloom-example-{art.RENDER_VERSION}-{level}-{art.catalogue_hash(version)}',
                lambda: art.picture(traits, traits['kind']))


@require_GET
def gallery(request, garden_id):
    """All quibs of a game, and how rare each level is."""
    garden = _game(garden_id)
    _notice_absent(garden)
    made = garden.quibs.exclude(status__in=Quib.UNPAID_STATUSES)
    hatched = made.filter(HATCHED)
    count = dict(hatched.order_by().values_list('rarity').annotate(Count('pk')))
    chosen = request.GET.get('level', '')
    chosen = int(chosen) if chosen in map(str, range(len(rules.RARITIES))) else None
    # Which eggs are of a level stays a surprise, so they are only among all.
    listed = made if chosen is None else hatched.filter(rarity=chosen)
    page = Paginator(
        listed.select_related('garden', 'keeper', 'left_entry').order_by('-pk'), QUIBS_ON_A_PAGE,
    ).get_page(request.GET.get('page'))
    return render(request, 'quibloom/quibs.html', {
        'garden': garden, 'page': page, 'quibs': [_shown(quib) for quib in page], 'chosen': chosen,
        'chosen_name': '' if chosen is None else rules.RARITIES[chosen],
        'levels': [{**level, 'count': count.get(level['level'], 0)} for level in _levels(garden)],
        'has_power': rewards.has_power(garden.rules),
        'made': made.count(), 'eggs': made.count() - hatched.count(),
        'gone': made.filter(status__in=(Quib.STATUS_LEFT, Quib.STATUS_BURNED)).count(),
    })


# ---------- For everyone to read ----------

def _places(garden):
    """Where the coin can be used outside the game. Only places that exist."""
    return {
        'pool': TokenPool.objects.here().filter(
            Q(coin_a=garden.coin) | Q(coin_b=garden.coin), open_action__status=ChainAction.STATUS_CONFIRMED,
        ).first(),
        'market': LendingMarket.objects.here().filter(
            coin=garden.coin, is_open=True, open_action__status=ChainAction.STATUS_CONFIRMED,
        ).first(),
    }


@require_GET
@chain_view
def coin_page(request, garden_id):
    garden = _game(garden_id)
    context = {
        'garden': garden, 'rules': garden.rules, 'is_evr': garden.coin == EVR, 'is_ready': _is_ready(garden),
        'quib_cost': QUIB_COST, 'offers': _offers(garden), **_upkeep_terms(garden), 'can_manage': _can_manage_dec_admin(request.user),
        'dividends': dividends.summary(garden, request.user), **_places(garden),
    }
    if context['is_ready']:
        try:
            context['stats'], context['supply'] = coin.garden_stats(garden), _supply(garden)
        except ChainError:
            context['no_numbers'] = True
    return render(request, 'quibloom/coin.html', context)


def _supply(garden, user=None):
    """How many coins there are, and whether that can change. See coin.supply_info."""
    supply = coin.supply_info(garden, user)
    added = sum(more['amount'] for more in supply['added'])
    return {
        **supply, 'fee': supply['fee'].quantize(Decimal('0.0001'), ROUND_UP),
        'first': None if supply['supply'] is None else supply['supply'] - added,
    }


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
    if entry['kind'] == 'upkeep':
        days = round(data['seconds'] / DAY)
        return 'Upkeep', f'Paid for {days} more day{"" if days == 1 else "s"} of {data["quib"]}'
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
        'lines': [(*_entry_line(entry), entry['amount'], entry['kind'] == 'upkeep') for entry in payout.proof['entries']] if is_right else [],
        'document': json.dumps(payout.proof, indent=1, sort_keys=True),
    })


# ---------- Running games ----------

def admins_only(view):
    """As for the other games of the arcade."""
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
            except ChainError:
                pass
        pairs.append((garden, stats))
    return pairs, is_down


@admins_only
@require_GET
@chain_view
def manage(request):
    gardens = list(_games().exclude(status=Garden.STATUS_FAILED))
    for garden in gardens:
        _settle(garden)
    pairs, is_down = _stats(gardens)
    return render(request, 'quibloom/manage.html', {
        'games': pairs, 'is_down': is_down, 'open_actions': _open_actions(request.user),
    })


def _is_final(request):
    return request.POST.get('final') == 'yes'


STEPS = {
    'deposit': (lambda request, garden: coin.deposit(request.user, garden, request.POST.get('amount')),
                'You added to the reward fund.'),
    'make_more': (lambda request, garden: coin.make_more(
        request.user, garden, request.POST.get('amount'), final=_is_final(request)), ''),
}


def _sends_coins(request):
    return request.POST.get('step') in STEPS


def _sending(request):
    """One line for the password prompt."""
    if request.POST.get('step') != 'make_more':
        return ''
    name, amount = _game(request.resolver_match.kwargs['garden_id']).coin_name, request.POST.get('amount', '').strip()
    end = f'After that, no more {name} can ever be made.' if _is_final(request) else ''
    return f'Make {amount or "0"} more {name}, for {shown_amount(REISSUE_COST)} {evr_name()} and a small network fee. {end}'.strip()


def _more_quote(request, garden):
    """What an admin agrees to when they make more of a coin. Raises ChainError when it can't be done."""
    supply, is_final = _supply(garden, request.user), _is_final(request)
    if not supply['can_make_more']:
        raise ChainError(supply['why_not'] or f'There is already as much {garden.coin_name} as there can be.')
    typed = request.POST.get('amount', '').strip()
    amount = Decimal(0) if is_final and typed in ('', '0') else parse_amount(typed, garden.coin)
    total = supply['supply'] + amount
    if total > coin.MAX_SUPPLY:
        raise ChainError(f'There can be at most {coin.MAX_SUPPLY:,} of a coin. There are {shown_amount(supply["supply"])} now.')
    held, needed = coin.fee_estimates(garden, request.user)['wallet_evr'], supply['cost'] + supply['fee']
    if held < needed:
        raise ChainError(f'You need about {shown_amount(needed)} {evr_name()} for this, and you have {shown_amount(held)}.')
    return {'amount': amount, 'typed': proofs.plain(amount), 'total': total, 'is_final': is_final, 'supply': supply}


def _rule_fields(garden, typed=None):
    """(group, [(option, name of its field, what it shows)]) of the rules that an admin can change."""
    values, found = options.to_json(garden.rules), {}
    for option in rule_changes.changeable(garden):
        name = f'rule-{option.key}'
        shown = typed.get(name, '') if typed is not None else values[option.key]
        found.setdefault(option.group, []).append((option, name, shown))
    return list(found.items())


def _changing_rules(request):
    return request.method == 'POST'


@admins_only
@password_required('change the rules of this game', recent_ok=True, when=_changing_rules)
@chain_view
def manage_rules(request, garden_id):
    """Change the rules of a game that is open. Every change is a line of the money record first."""
    garden = _game(garden_id)
    typed = None
    if request.method == 'POST':
        typed = request.POST
        wanted = {}
        for option in rule_changes.changeable(garden):
            name = f'rule-{option.key}'
            if option.kind == options.YES_NO:
                wanted[option.key] = 'on' if request.POST.get(name) else ''
            elif name in request.POST:
                wanted[option.key] = request.POST.get(name, '')
        changed = attempt(request, rule_changes.change_rules, garden, wanted, request.POST.get('reason', '').strip())
        if changed:
            messages.success(request, f'Changed {len(changed)} rule{"s" if len(changed) != 1 else ""}. It is in the money record, and everything earned from now on follows the new rules.')
            return redirect('quibloom_manage_rules', garden.pk)
    return render(request, 'quibloom/rules.html', {
        'garden': garden, 'groups': _rule_fields(garden, typed), 'history': [ledger.as_data(entry) for entry in rule_changes.history(garden)[:50]],
        'reason': request.POST.get('reason', '') if typed is not None else '',
    })


@admins_only
@password_required('add coins to this game', recent_ok=True, when=_sends_coins, summarize=_sending)
@chain_view
def manage_garden(request, garden_id):
    garden = _game(garden_id)
    if request.method == 'POST':
        step = request.POST.get('step')
        if step in STEPS:
            send, text = STEPS[step]
            action = attempt(request, send, request, garden)
            if action:
                announce(request, action, text or f'{action.summary}.')
        elif step == 'check_more':
            quote = attempt(request, _more_quote, request, garden)
            if quote:
                return render(request, 'quibloom/make_more.html', {'garden': garden, 'quote': quote})
        elif step in ('pause', 'open'):
            attempt(request, _pause, request, garden, step == 'pause')
        return redirect('quibloom_manage_garden', garden.pk)
    _settle(garden)
    if _is_ready(garden):
        _tidy(garden)
        _look_at_fund(garden)
    [(_garden, stats)], is_down = _stats([garden])
    supply = None
    if stats:
        try:
            supply = _supply(garden, request.user)
        except ChainError:
            is_down = True
    return render(request, 'quibloom/manage_garden.html', {
        'supply': supply,
        'garden': garden, 'stats': stats, 'is_down': is_down, 'is_evr': garden.coin == EVR,
        'is_ready': _is_ready(garden), 'groups': described(garden.rules, garden.coin_name, interest.applies(garden)), **_upkeep_terms(garden),
        'dividends': dividends.summary(garden),
        'most_per_day': most_per_day(garden.rules), 'pace': proofs.percent(fund.pace_now(garden, uptime.now(garden.network_mode).timestamp())), 'open_actions': _open_actions(request.user),
    })


def _pause(request, garden, paused):
    coin.set_paused(garden, paused)
    messages.success(
        request, 'The game is paused. Pets wait as they are, and players can still collect.' if paused
        else 'The game is open. The pets go on from where they were.',
    )


@admins_only
@password_required('open this game', recent_ok=True, when=lambda request: request.POST.get('step') == 'confirm')
@chain_view
def create(request):
    """Fill in, check, then confirm. Nothing is sent before the last step, and nothing typed gets lost."""
    try:
        held, problem = held_coins(request.user), ''
    except ChainError as exc:
        held, problem = [], str(exc)
    typed = request.POST if request.method == 'POST' else None
    if problem and typed:
        # Nothing can be checked without the node, so only keep what was typed.
        form = GameForm(initial={name: typed.get(name, '') for name in GameForm.names()}, user=request.user, held=held)
    else:
        form = GameForm(typed, user=request.user, held=held)
    step = request.POST.get('step')
    context = {
        'form': form, 'problem': problem, 'issuer': get_issuer(), 'open_actions': _open_actions(request.user),
        'is_stored': storage_is_ready(), 'followed': GameForm.default_details('{title}', '{coin}')['description'],
    }
    can_go_on = not problem and form.is_valid()
    if can_go_on and form.cleaned_data['coin_choice'] == NEW and not context['is_stored']:
        # The page says so, next to the details of the coin.
        can_go_on = False
        messages.error(request, 'A new coin needs file storage (IPFS), which is off right now. Nothing was sent.')
    if step in ('check', 'confirm') and can_go_on:
        if step == 'check':
            return render(request, 'quibloom/create.html', {**context, 'quote': _quote(form)})
        garden = attempt(request, form.create)
        if garden:
            announce(request, garden.open_action, f'{garden.title} is being set up.')
            return redirect('quibloom_manage_garden', garden.pk)
    form.show_reissuable(_reissuable([name for name in form.held if name != EVR][:COINS_LOOKED_UP]))
    return render(request, 'quibloom/create.html', context)


def _reissuable(coins):
    """coin -> whether more of it can be made. Without those that the node says nothing about."""
    found = {}
    for name in coins:
        try:
            found[name] = coin.is_reissuable(name)
        except ChainError:
            break
    return found


def _more_text(form, is_new):
    if is_new:
        return 'You can make more later' if form.cleaned_data['reissuable'] else 'No more can ever be made'
    if form.coin == EVR:
        return 'Only by the network itself'
    try:
        can_grow = coin.is_reissuable(form.coin)
    except ChainError:
        return 'Not known right now'
    return f'Whoever has {form.coin}! can make more' if can_grow else 'No more can ever be made'


def _quote(form):
    """What the admin agrees to."""
    is_new, name = form.cleaned_data['coin_choice'] == NEW, form.coin_label()
    fund = f'{shown_amount(form.fund)} {name}'
    average, best = most_per_day(form.values)
    return {
        'title': form.cleaned_data['title'],
        'cost': f'100 {evr_name()}, plus a small network fee' if is_new else f'{fund}, plus a small network fee in EVR',
        'coin': f'{form.coin}, a new coin' if is_new else form.coin,
        'fund': fund,
        'most': f'{shown_amount(average)} {name}', 'best': f'{shown_amount(best)} {name}',
        'lasts': f'{int(form.fund / average):,}' if average else '',
        'is_short': form.fund < average * form.values['fund_days'], 'slow_days': form.values['fund_days'],
        'groups': described(form.values, name),
        'more': _more_text(form, is_new),
        'coin_name': name,
        'details': read_asset_metadata(form.coin_details()) if is_new else None,
        'button': f'Open the game for 100 {evr_name()}' if is_new else f'Open the game with {fund}',
    }
