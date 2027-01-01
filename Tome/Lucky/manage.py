"""Running casinos and their slot machines. Only for admins, who decide everything here that moves money of the casino."""
import re
from collections import defaultdict
from datetime import datetime
from decimal import ROUND_DOWN, Decimal
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, F, Q, Sum
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from Listings.dec_views import _can_manage_dec_admin
from Media.asset_metadata import read_asset_metadata
from Media.kubo_api import storage_is_ready
from Chain.actions import refresh_actions
from Chain.chain import EVR, NodeUnavailable, ChainError
from Chain.issuer import get_issuer
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from Quibloom.forms import held_coins
from Quibloom.network import evr_name
from Settings import coin_supply
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import bank, district, floor, machines, play, refill
from .forms import NEW, CasinoForm, MachineForm, described, shared_gardens
from .games import BY_SLUG, GAMES
from .models import House, Machine, Round, Transfer
from .proof import coins, plain

EVENTS_SHOWN = 10


def admins_only(view):
    """As for the other games of the arcade."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not _can_manage_dec_admin(request.user):
            messages.error(request, 'Only admins can manage casinos.')
            return redirect('dec_poker_lobby')
        return view(request, *args, **kwargs)
    return login_required(never_cache(wrapped))


# ---------- What the pages need ----------

def _houses():
    return House.objects.here().exclude(status=House.STATUS_FAILED).select_related('pot', 'till', 'garden', 'created_by')


def _house(house_id):
    return get_object_or_404(_houses(), pk=house_id)


def _machine(machine_id):
    found = Machine.objects.filter(house__in=_houses()).exclude(status=Machine.STATUS_FAILED)
    return get_object_or_404(found.select_related('house__pot', 'house__till', 'house__garden', 'owner', 'open_action'), pk=machine_id)


def _open_actions(user):
    return ChainAction.objects.here().filter(user=user, status__in=ChainAction.OPEN_STATUSES)


def _settle(house):
    """Bring a casino up to date with the network, whoever paid for what is on its way."""
    payers = {house.created_by} if house.status == House.STATUS_SETTING_UP else set()
    payers |= {one.owner for one in house.machines.filter(status=Machine.STATUS_SETTING_UP).select_related('owner') if one.owner}
    payers |= {one.action.user for one in _on_the_way(house).select_related('action__user')[:10]}
    for user in payers:
        refresh_actions(user)
    bank.refresh_house(house)
    bank.settle(house)


def _on_the_way(house):
    """Payments that the network or the site did not count yet."""
    return house.transfers.filter(
        Q(action__status__in=ChainAction.OPEN_STATUSES)
        | Q(action__status=ChainAction.STATUS_CONFIRMED, settled_at=None, kind__in=Transfer.INCOMING),
    )


def _is_ready(house):
    return house.status in (House.STATUS_OPEN, House.STATUS_PAUSED)


def ran_empty(houses):
    """The machines that closed by themselves and wait to be filled. This is how admins hear of it."""
    return Machine.objects.filter(house__in=houses, status=Machine.STATUS_CLOSED, ran_empty=True).select_related('house')


def _status(machine):
    """(what to say, whether it can be played) for a machine."""
    return {
        Machine.STATUS_SETTING_UP: ('Being set up. It opens after the next block, in about a minute.', False),
        Machine.STATUS_OPEN: ('Open', True), Machine.STATUS_PAUSED: ('Paused', False),
        Machine.STATUS_CLOSED: ('Ran empty, opens again once refilled' if machine.ran_empty else 'Closed', False),
    }[machine.status]


def _described(machine):
    """A machine with its numbers, for a list."""
    text, is_open = _status(machine)
    held = machine.pool_sats
    return {
        'machine': machine, 'game': BY_SLUG[machine.game], 'sprites': floor.SCREENS.get(machine.game, ()), 'status': text, 'is_open': is_open,
        'pool': coins(held), 'target': coins(machine.target_sats), 'filled': min(100, held * 100 // machine.target_sats) if machine.target_sats else 0,
    }


# ---------- The money ----------

def _money(house):
    """The numbers of check_money, and what to say about them: 'right', 'waiting', 'missing' or 'more'."""
    money = bank.check_money(house)
    rows = [{**one, 'gap': one['pot'] - one['should']} for one in money['coins']]
    if house.till_id:
        rows.append({'coin': EVR, 'should': money['till_should'], 'pot': money['till'], 'gap': money['till'] - money['till_should']})
    is_waiting = _on_the_way(house).exists() or house.machines.filter(status=Machine.STATUS_SETTING_UP).exists()
    state = (
        'right' if not any(one['gap'] for one in rows) else 'waiting' if is_waiting
        else 'missing' if any(one['gap'] < 0 for one in rows) else 'more'
    )
    return {**money, 'rows': rows, 'state': state}


def _with_percent(text):
    return re.sub(r'[\d.]+', r'\g<0>%', text)


def returns(house):
    """What was bet and paid at each game and machine, next to what should come back in the long run."""
    found = defaultdict(lambda: {'rounds': 0, 'bet': 0, 'paid': 0, 'worth': Decimal(0)})
    rows = Round.objects.filter(seat__house=house, is_done=True).order_by().values('game', 'machine', 'rate').annotate(
        count=Count('pk'), bet=Sum('staked_sats'), paid=Sum('paid_sats'),
    )
    for row in rows:
        one = found[row['game'], row['machine']]
        one['rounds'] += row['count']
        one['bet'] += row['bet']
        one['paid'] += row['paid']
        # A prize in another coin counts as the chips that it stood for.
        one['worth'] += row['paid'] / Decimal(row['rate'])
    order, named = [game.slug for game in GAMES], {one.pk: one for one in house.machines.all()}
    return [
        {
            'machine_id': pk, 'name': named[pk].title if pk else BY_SLUG[slug].name, 'rounds': one['rounds'], 'bet': coins(one['bet']), 'paid': coins(one['paid']),
            'paid_coin': named[pk].coin_name if pk else house.coin_name,
            'actual': (one['worth'] * 100 / one['bet']).quantize(Decimal('0.01')) if one['bet'] else None,
            'expected': _with_percent(BY_SLUG[slug].returned), 'note': BY_SLUG[slug].returned_note,
        }
        for (slug, pk), one in sorted(found.items(), key=lambda item: (order.index(item[0][0]), item[0][1] or 0))
    ]


def _sold(house):
    """What players paid for chips, and what became of it."""
    sold = house.transfers.filter(kind=Transfer.KIND_BUY).exclude(settled_at=None).aggregate(
        chips=Sum('amount'), evr=Sum('evr'), to_admins=Sum('to_admins_sats'))
    won = Round.objects.filter(seat__house=house, jackpot_sats__gt=0).aggregate(sum=Sum('jackpot_sats'), count=Count('pk'))
    return {'chips': sold['chips'] or 0, 'evr': sold['evr'] or 0, 'to_admins': coins(sold['to_admins'] or 0),
            'jackpots': won['count'], 'jackpots_evr': coins(won['sum'] or 0)}


# ---------- All casinos ----------

@admins_only
@require_GET
@chain_view
def manage(request):
    houses = list(_houses())
    for house in houses:
        if house.status == House.STATUS_SETTING_UP:
            _settle(house)
    return render(request, 'lucky/manage.html', {
        'houses': [
            {'house': house, 'bank': coins(house.bank_sats), 'jackpot': coins(house.till_sats),
             'open_machines': house.machines.filter(status=Machine.STATUS_OPEN).count()} for house in houses
        ],
        'empty': ran_empty([house.pk for house in houses]), 'open_actions': _open_actions(request.user),
    })


# ---------- Opening one ----------

def _is_confirmed(request):
    return request.POST.get('step') == 'confirm'


@admins_only
@password_required('open this casino', recent_ok=True, when=_is_confirmed)
@chain_view
def create(request):
    """Fill in, check, then confirm. Nothing is sent before the last step, and nothing typed gets lost."""
    try:
        held, problem = held_coins(request.user), ''
        gardens = shared_gardens(dict(held))
    except ChainError as exc:
        held, gardens, problem = [], [], str(exc)
    typed = request.POST if request.method == 'POST' else None
    if problem and typed:
        # Nothing can be checked without the node, so only keep what was typed.
        form = CasinoForm(initial={name: typed.get(name, '') for name in CasinoForm.names()}, user=request.user, held=held, gardens=gardens)
    else:
        form = CasinoForm(typed, user=request.user, held=held, gardens=gardens)
    context = {
        'form': form, 'problem': problem, 'issuer': get_issuer(), 'open_actions': _open_actions(request.user), 'gardens': gardens,
        'is_stored': storage_is_ready(), 'followed': CasinoForm.default_details('{title}', '{coin}')['description'],
        'can_use_existing': any(name != EVR for name, _amount in held),
    }
    step = request.POST.get('step')
    if step in ('check', 'confirm') and not problem and form.is_valid():
        if form.cleaned_data['coin_choice'] == NEW and not context['is_stored']:
            # The page says so, next to the details of the coin.
            messages.error(request, 'A new coin needs file storage (IPFS), which is off right now. Nothing was sent.')
        elif step == 'check':
            return render(request, 'lucky/create.html', {**context, 'quote': _quote(form)})
        else:
            house = attempt(request, form.create)
            if house:
                announce(request, house.open_action, f'{house.title} is being set up.')
                return redirect('lucky_manage_house', house.pk)
    return render(request, 'lucky/create.html', context)


def _quote(form):
    """What the admin agrees to."""
    house, first = form.preview()
    is_new, name = form.source == House.FROM_NEW, house.coin_name
    fund = f'{shown_amount(form.fund)} {name}'
    limits = {game.name: play.highest_bet(house, game, 0) for game in play.games_of(house)}
    return {
        'title': form.cleaned_data['title'], 'coin': f'{form.coin}, a new coin' if is_new else form.coin, 'coin_name': name, 'fund': fund,
        'cost': {
            House.FROM_NEW: f'100 {evr_name()}, plus a small network fee',
            House.FROM_GARDEN: 'Only a small network fee in EVR',
            House.FROM_WALLET: f'{fund}, plus a small network fee in EVR',
        }[form.source],
        'from': {
            House.FROM_NEW: 'The new coin', House.FROM_WALLET: 'Your wallet',
            House.FROM_GARDEN: f'The reward fund of {form.linked.title}' if form.linked else '',
        }[form.source],
        'garden': form.linked, 'can_withdraw': form.source == House.FROM_WALLET,
        'machines': len(first), 'pool': f'{shown_amount(coins(first[0].pool_sats))} {name}' if first else '',
        'bank': f'{shown_amount(coins(house.bank_sats))} {name}',
        'too_low': [game for game, highest in limits.items() if not highest],
        'sells': house.sells_chips, 'groups': described(form.values, name, bool(form.linked)),
        'details': read_asset_metadata(form.coin_details()) if is_new else None,
        'button': f'Open the casino for 100 {evr_name()}' if is_new else f'Open the casino with {fund}',
    }


# ---------- Managing one ----------

@admins_only
@require_GET
@chain_view
def manage_house(request, house_id):
    house = _house(house_id)
    _settle(house)
    house = _house(house_id)
    money, is_down = None, False
    if _is_ready(house):
        try:
            money = _money(house)
        except NodeUnavailable:
            is_down = True
    playing = play.at_risk(house)
    listed = [_described(one) for one in house.machines.exclude(status=Machine.STATUS_FAILED)]
    return render(request, 'lucky/manage_house.html', {
        'house': house, 'is_ready': _is_ready(house), 'money': money, 'is_down': is_down, 'coin': house.coin_name,
        'in_town': district.of_house(house),
        'bank': coins(house.bank_sats), 'free': coins(max(house.bank_sats - playing, 0)), 'playing': coins(playing), 'jackpot': coins(house.till_sats),
        'jackpot_least': coins(play.JACKPOT_LEAST), 'can_withdraw': bank.can_withdraw(house), 'players': house.seats.count(),
        # Those that were closed for good are out of the way.
        'machines': [one for one in listed if one['machine'].status != Machine.STATUS_CLOSED or one['machine'].ran_empty],
        'closed': [one for one in listed if one['machine'].status == Machine.STATUS_CLOSED and not one['machine'].ran_empty],
        'empty': ran_empty([house.pk]), 'returns': returns(house), 'sold': _sold(house), 'groups': described(house.rules, house.coin_name, bool(house.garden_id)),
        'moved': house.transfers.filter(kind__in=(Transfer.KIND_DEPOSIT, Transfer.KIND_WITHDRAW)).select_related('action')[:EVENTS_SHOWN],
        'open_actions': _open_actions(request.user),
    })


def _typed_amount(request, coin_name):
    return f'{request.POST.get("amount", "").strip()[:30] or "0"} {coin_name}'


def _of_house(request):
    house = _house(request.resolver_match.kwargs['house_id'])
    return f'{_typed_amount(request, house.coin_name)}, plus a small network fee.'


@admins_only
@require_POST
@password_required('add to the bank', recent_ok=True, summarize=_of_house)
@chain_view
def deposit(request, house_id):
    house = _house(house_id)
    action = attempt(request, bank.deposit, request.user, house, request.POST.get('amount'))
    if action:
        announce(request, action, f'{action.summary}.')
    return redirect('lucky_manage_house', house.pk)


@admins_only
@require_POST
@password_required('take from the bank', recent_ok=True, summarize=_of_house)
@chain_view
def withdraw(request, house_id):
    house = _house(house_id)
    action = attempt(request, bank.withdraw, request.user, house, request.POST.get('amount'))
    if action:
        announce(request, action, f'{action.summary}.')
    return redirect('lucky_manage_house', house.pk)


@admins_only
@require_POST
def set_paused(request, house_id):
    house, paused = _house(house_id), request.POST.get('paused') == 'yes'

    def change():
        bank.set_paused(house, paused)
        messages.success(request, 'The casino is paused. Nobody can bet, and players can still cash out.' if paused else 'The casino is open.')
    attempt(request, change)
    return redirect('lucky_manage_house', house.pk)


# ---------- A new machine ----------

def _rates(house, held):
    """What a win of one chip can pay in each coin that is traded for chips on this site."""
    found = {}
    for coin, _amount in held:
        try:
            rate = refill.rate_for(house, coin)
        except NodeUnavailable:
            raise
        except ChainError:
            # A pool that nobody can trade in right now.
            continue
        if rate:
            found[coin] = rate
    return found


@admins_only
@password_required('open this slot machine', recent_ok=True, when=_is_confirmed)
@chain_view
def new_machine(request, house_id):
    house = _house(house_id)
    if not _is_ready(house):
        messages.info(request, 'The casino is being set up. Open machines once it is ready, in about a minute.')
        return redirect('lucky_manage_house', house.pk)
    held, rates, problem = [], {}, ''
    try:
        held = [one for one in held_coins(request.user) if one[0] != house.coin]
        rates = _rates(house, [one for one in held if one[0] != EVR])
    except ChainError as exc:
        problem = str(exc)
    form = MachineForm(request.POST if request.method == 'POST' and not problem else None, house=house, held=held, rates=rates,
                       initial=dict(request.POST.items()) if request.method == 'POST' else None)
    context = {
        'house': house, 'form': form, 'problem': problem, 'coin': house.coin_name, 'open_actions': _open_actions(request.user),
        'free': coins(max(house.bank_sats - play.at_risk(house), 0)), 'sprites': floor.SCREENS,
        'issuer': get_issuer(), 'is_stored': storage_is_ready(), 'followed': form.default_details('{title}', '')['description'],
        'games': [{'game': game, 'chosen': chosen, 'sprites': floor.SCREENS[game.slug], 'pays': game.exposure + 1} for game, chosen in form.games()],
    }
    if request.POST.get('step') in ('check', 'confirm') and not problem:
        try:
            is_valid = form.is_valid()
        except ChainError as exc:
            is_valid, context['problem'] = False, str(exc)
        if is_valid and form.is_new and not context['is_stored']:
            # The page says so, next to the details of the coin.
            messages.error(request, 'A new coin needs file storage (IPFS), which is off right now. Nothing was sent.')
        elif is_valid and _is_confirmed(request):
            machine = attempt(request, form.create, request.user)
            if machine:
                if machine.open_action:
                    announce(request, machine.open_action, f'{machine.title} is being set up.')
                else:
                    messages.success(request, f'{machine.title} is open.')
                return redirect('lucky_manage_machine', machine.pk)
        elif is_valid:
            return render(request, 'lucky/machine_form.html', {**context, 'quote': _machine_quote(form, form.machine)})
    return render(request, 'lucky/machine_form.html', context)


def _covers(machine):
    """What the pool of a machine means: what the biggest win takes, and how many of them are in it."""
    needed = machines.needed_for(machine)
    return {'needed': needed, 'covers': int(coins(machine.pool_sats) // needed) if needed else 0, 'highest': coins(play.highest_at(machine))}


def _machine_quote(form, machine):
    return {
        **_covers(machine), 'machine': machine, 'game': BY_SLUG[machine.game], 'sprites': floor.SCREENS[machine.game], 'pool': coins(machine.pool_sats),
        'rate': machine.terms['rate'], 'is_traded': machine.coin in form.rates, 'follows': machine.follows_price,
        'cost': f'100 {evr_name()}, plus a small network fee' if form.is_new else f'{shown_amount(coins(machine.pool_sats))} {machine.coin_name} ' + (
            'from the bank. No network fee.' if machine.pays_chips else 'from your wallet, plus a small network fee in EVR'),
        'is_new': form.is_new, 'details': read_asset_metadata(form.coin_details()) if form.is_new else None,
        'can_grow': form.is_new and coin_supply.new_coins_reissuable(),
        'button': f'Open the machine for 100 {evr_name()}' if form.is_new else 'Open the machine',
    }


# ---------- Managing a machine ----------

@admins_only
@require_GET
@chain_view
def manage_machine(request, machine_id):
    machine = _machine(machine_id)
    _settle(machine.house)
    return _show_machine(request, machine_id)


def _show_machine(request, machine_id, typed=None):
    """typed: settings that were refused, so that nobody has to type them again."""
    machine = _machine(machine_id)
    house, refilled = machine.house, machine.refilled
    is_mine = machine.owner_id is None or machine.owner_id == request.user.pk
    traded = refill.pool_of(house, machine.coin) if not machine.pays_chips else None
    in_use = machine.status in (Machine.STATUS_OPEN, Machine.STATUS_PAUSED) or machine.ran_empty
    return render(request, 'lucky/manage_machine.html', {
        'house': house, **_described(machine), **_covers(machine), 'coin': house.coin_name, 'typed': typed or {**machine.terms, 'follows': machine.follows_price},
        'in_use': in_use, 'is_mine': is_mine, 'is_ready': machine.status != Machine.STATUS_SETTING_UP, 'is_traded': traded is not None,
        'average': (Decimal(BY_SLUG[machine.game].returned) / 100 * machine.term('rate')).quantize(Decimal('0.0001'), ROUND_DOWN),
        'waiting': coins(machine.trade_sats), 'for_sale': coins(machine.sale_sats), 'rest': machines.rest_of(machine),
        'helped': coins(refilled.get('sats', 0)) if refilled.get('day') == timezone.now().date().isoformat() else 0,
        'problem': _problem(machine) if in_use or machines.rest_of(machine) else None, 'past': _past_terms(machine), 'free': coins(max(house.bank_sats - play.at_risk(house), 0)),
        'events': machine.transfers.select_related('action')[:EVENTS_SHOWN], 'returns': [one for one in returns(house) if one['machine_id'] == machine.pk],
        'open_actions': _open_actions(request.user),
    })


def _problem(machine):
    """What kept the regular job from looking after a machine the last time, or None."""
    found = machine.refilled.get('problem')
    return found and {'text': found['text'], 'at': datetime.fromisoformat(found['at'])}


def note_problem(machine, text):
    """Keep what the regular job ran into for the admins. An empty text clears it."""
    if not text and not machine.refilled.get('problem'):
        return
    with transaction.atomic():
        play.lock(machine.house)
        refilled = Machine.objects.values_list('refilled', flat=True).get(pk=machine.pk)
        refilled.pop('problem', None)
        if text:
            refilled['problem'] = {'text': text, 'at': timezone.now().isoformat(timespec='seconds')}
        Machine.objects.filter(pk=machine.pk).update(refilled=refilled)


def _past_terms(machine):
    return [{**one['terms'], 'until': datetime.fromisoformat(one['until'])} for one in reversed(machine.past_terms)]


def _of_machine(request):
    machine = _machine(request.resolver_match.kwargs['machine_id'])
    return f'{_typed_amount(request, machine.coin_name)} for {machine.title}.'


def _from_a_wallet(request):
    """Only what moves on the network needs the password. Chips that change places in the casino don't."""
    return _machine(request.resolver_match.kwargs['machine_id']).owner_id is not None


@admins_only
@require_POST
@password_required('fill this slot machine', recent_ok=True, when=_from_a_wallet, summarize=_of_machine)
@chain_view
def fill_machine(request, machine_id):
    machine = _machine(machine_id)

    def fill():
        action = machines.fill(request.user, machine.house, machine, request.POST.get('amount'))
        if action:
            announce(request, action, f'{action.summary}.')
            return
        # Otherwise the next spin would send what is above the old size back to the bank.
        Machine.objects.filter(pk=machine.pk, pool_sats__gt=F('target_sats')).update(target_sats=F('pool_sats'))
        messages.success(request, f'{machine.title} is filled.')
    attempt(request, fill)
    return redirect('lucky_manage_machine', machine.pk)


@admins_only
@require_POST
@chain_view
def set_terms(request, machine_id):
    machine = _machine(machine_id)
    typed = {name: request.POST.get(name, '').strip() for name in ('min_bet', 'max_bet', 'rate')}
    try:
        machines.set_terms(machine, min_bet=typed['min_bet'], max_bet=typed['max_bet'], rate=typed['rate'] or machine.terms['rate'])
    except ChainError as exc:
        messages.error(request, str(exc))
        return _show_machine(request, machine_id, {**typed, 'follows': 'follows_price' in request.POST})
    if not machine.pays_chips:
        Machine.objects.filter(pk=machine.pk).update(follows_price='follows_price' in request.POST)
    messages.success(request, 'Saved. The settings are for new spins.')
    return redirect('lucky_manage_machine', machine.pk)


@admins_only
@require_POST
def pause_machine(request, machine_id):
    machine, paused = _machine(machine_id), request.POST.get('paused') == 'yes'
    machines.set_paused(machine, paused)
    messages.success(request, f'{machine.title} is paused. Nobody can bet on it.' if paused else f'{machine.title} is open.')
    return redirect('lucky_manage_machine', machine.pk)


def _return(request, machine):
    """Send back what is left. The regular job does the same, so nothing is lost when it can't be done now."""
    action = machines.return_rest(machine.house, machine)
    if action:
        announce(request, action, f'{plain(machines.rest_of(machine))} {machine.coin_name} goes back to the wallet of {machine.owner}.')
    return action


@admins_only
@require_POST
@password_required('close this slot machine', recent_ok=True, when=_from_a_wallet)
@chain_view
def close_machine(request, machine_id):
    machine = _machine(machine_id)
    machines.close(machine)
    messages.success(request, f'{machine.title} is closed.' + (' What was in it went back to the bank.' if machine.pays_chips else ''))
    machine = _machine(machine_id)
    if machines.rest_of(machine):
        attempt(request, _return, request, machine)
    return redirect('lucky_manage_machine', machine.pk)


@admins_only
@require_POST
@password_required('send back what is left', recent_ok=True)
@chain_view
def return_rest(request, machine_id):
    machine = _machine(machine_id)

    def send():
        if not _return(request, machine):
            messages.info(request, 'There is nothing to send back right now. A payment may still be on its way, so try again in a few minutes.')
    attempt(request, send)
    return redirect('lucky_manage_machine', machine.pk)
