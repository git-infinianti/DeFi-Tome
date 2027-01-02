"""Opening and running towns. Only for admins."""
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from Listings.dec_views import _can_manage_dec_admin
from Media.kubo_api import storage_is_ready
from Chain.actions import refresh_actions
from Chain.chain import EVR, ChainError, to_amount
from Chain.issuer import get_issuer
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from Quibloom.forms import held_coins
from Quibloom.network import evr_name
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from Chain import ledger
from Chain.models import LedgerEntry

from . import burning, open as opening, options as town_options, policy, wharf
from .forms import TownForm, described
from .models import COIN, Account, Land, Resident, Shipment


def admins_only(view):
    """As for the other games of the arcade."""
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if not _can_manage_dec_admin(request.user):
            messages.error(request, 'Only admins can manage towns.')
            return redirect('dec_poker_lobby')
        return view(request, *args, **kwargs)
    return login_required(never_cache(wrapped))


def _lands():
    return Land.objects.here().exclude(status=Land.STATUS_FAILED).select_related('pot', 'created_by')


def _get(land_id):
    return get_object_or_404(_lands(), pk=land_id)


def refresh(land):
    """Bring a town up to date with the network, whoever paid for what is on its way."""
    payers = {ware.action.user for ware in land.ware_set.filter(action__status__in=ChainAction.OPEN_STATUSES).select_related('action__user')}
    for waiting in wharf.on_the_way(land):
        payers |= {one.action.user for one in waiting.select_related('action__user')[:10]}
    payers |= {action.user for action in burning.waiting(land).select_related('user')}
    for user in payers:
        refresh_actions(user)
    opening.refresh_land(land)
    wharf.settle(land)


def _numbers(land):
    held = {owner: to_amount(sats) for owner, sats in Account.objects.filter(land=land, owner='chest', unit=COIN).values_list('owner', 'sats')}
    return {
        'land': land, 'coin': land.wares[COIN].name, 'chest': held.get('chest', 0), 'players': land.settlers.filter(is_town=False).count(),
        'quibs': land.residents.filter(status=Resident.HERE, quib__isnull=False).count(),
    }


@admins_only
@require_GET
@chain_view
def manage(request):
    lands = list(_lands())
    for land in lands:
        if land.status == Land.STATUS_SETTING_UP:
            refresh(land)
    from .guarding import kept_towns
    return render(request, 'frontier/manage.html', {'lands': [_numbers(land) for land in lands], **kept_towns()})


# ---------- Opening one ----------

def _is_confirmed(request):
    return request.POST.get('step') == 'confirm'


@admins_only
@password_required('open this town', recent_ok=True, when=_is_confirmed)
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
        form = TownForm(initial={name: value for name, value in typed.items()}, user=request.user, held=held)
    else:
        form = TownForm(typed, user=request.user, held=held)
    context = {
        'form': form, 'problem': problem, 'issuer': get_issuer(), 'is_stored': storage_is_ready(), 'can_use_existing': any(name != EVR for name, _amount in held),
        'price': evr_name(),
    }
    step = request.POST.get('step')
    if step in ('check', 'confirm') and not problem and form.is_valid():
        if any(ware.is_new for ware in form.plan.wares) and not context['is_stored']:
            messages.error(request, 'New coins and goods need file storage (IPFS), which is off right now. Nothing was sent.')
        elif step == 'check':
            quote = attempt(request, _quote, request.user, form)
            if quote:
                return render(request, 'frontier/check.html', {**context, 'quote': quote})
        else:
            land = attempt(request, form.create)
            if land:
                if land.problem:
                    messages.warning(request, f'{land.problem} What was sent is kept, and you can go on below.')
                else:
                    messages.success(request, f'{land.title} is being set up. It opens after the next block or two, in a few minutes.')
                return redirect('frontier_manage_land', land.pk)
    return render(request, 'frontier/create.html', context)


def _quote(user, form):
    """What the admin agrees to, and what the first day looks like. Raises ChainError."""
    plan, evr = form.plan, evr_name()
    price, first = opening.cost(user, plan.wares), opening.rehearse(user, plan)
    names = {ware.unit: ware.name for ware in plan.wares}

    def held(owner):
        return [(names[unit], to_amount(sats)) for unit, sats in first.get(owner, {}).items()]
    return {
        'title': plan.title, 'wares': plan.wares, 'price': price, 'evr': evr, 'coin': names[COIN],
        'start': [(name, held(owner)) for name, owner in (
            ('In the chest', 'chest'), ('Out in the wild', 'wild'), ('In the Granary', 'granary'),
            *((f'In the stall of {names[unit]}', f'stall:{unit}') for unit in names if unit != COIN),
        ) if held(owner)],
        'groups': described(plan.options, {ware.unit: ware.name for ware in plan.wares}), 'button': f'Open the town for about {shown_amount(price["total"])} {evr}',
    }


# ---------- Running one ----------

def _money(land):
    """The rows of check_money, and what to say about them: 'right', 'waiting', 'missing' or 'more'."""
    rows = [{**one, 'gap': one['pot'] - one['should']} for one in opening.check_money(land)]
    state = (
        'right' if not any(one['gap'] for one in rows) else 'waiting' if (burning.waiting(land).exists() or any(found.exists() for found in wharf.on_the_way(land)))
        else 'missing' if any(one['gap'] < 0 for one in rows) else 'more'
    )
    return {'rows': rows, 'state': state}


@admins_only
@require_GET
@chain_view
def manage_land(request, land_id):
    land = _get(land_id)
    refresh(land)
    land = _get(land_id)
    is_ready = land.status in (Land.STATUS_OPEN, Land.STATUS_PAUSED)
    money, price, is_down = None, None, False
    left = [ware for ware in land.wares.values() if ware.action_id is None] if not is_ready else []
    try:
        if is_ready:
            money = _money(land)
        elif left:
            price = opening.cost(request.user, left)
    except ChainError:
        is_down = True
    shipments, passages = wharf.on_the_way(land)
    from .guarding import guards_of
    from Exchange.models import Company
    town_asset = land.wares[COIN].asset
    town_company = Company.objects.filter(network_mode=land.network_mode, coin=town_asset).exclude(status=Company.CLOSED).first() if is_ready else None
    issuer = get_issuer()
    return render(request, 'frontier/manage_land.html', {
        'town_company': town_company, 'town_asset': town_asset,
        'monetary': policy.summary(land) if is_ready else None,
        'can_found_town_company': is_ready and (not issuer or town_asset != issuer.root_name),
        **_numbers(land), 'is_ready': is_ready, 'guards': guards_of(land) if is_ready else None, 'money': money, 'is_down': is_down, 'left': left, 'price': price,
        'wares': [(ware, to_amount(ware.amount_sats), ware.action) for ware in land.ware_set.select_related('action')],
        'can_give_up': not is_ready and not land.ware_set.exclude(action=None).exists(),
        'waiting': shipments.count() + passages.count(), 'groups': described(land.rules, {unit: ware.name for unit, ware in land.wares.items()}),
        'given': [(one, to_amount(one.sats), land.wares[one.unit].name) for one in land.shipments.filter(
            kind__in=(Shipment.SUPPLY, Shipment.FUND)).select_related('action')[:10]],
        'quibery_trades': bool(land.rules.get('bond_limit_weeks') and land.rules.get('quibery_band')),
    })


def _changing(request):
    return request.method == 'POST'


@admins_only
@password_required('change the rules of this town', recent_ok=True, when=_changing)
@chain_view
def rules(request, land_id):
    """Change options of a town that is open. Every change is a deed of its record and a line of the money record first."""
    land = _get(land_id)
    if land.status not in (Land.STATUS_OPEN, Land.STATUS_PAUSED):
        messages.error(request, 'The rules of a town can change once it is open.')
        return redirect('frontier_manage_land', land.pk)
    typed = request.POST if request.method == 'POST' else None
    if typed is not None and typed.get('action') == 'detach_rate':
        changed = attempt(request, opening.detach_rate, land, typed.get('reason', '').strip())
        if changed:
            messages.success(request, 'This town now sets its own rates. Existing contracts keep their terms.')
        return redirect('frontier_rules', land.pk)
    if typed is not None and typed.get('action') == 'activate_reserve':
        changed = attempt(request, opening.change_rules, land, {'reserve_policy': True},
                          'Protect 30 days of essentials before new discretionary spending')
        if changed:
            messages.success(request, 'Essential reserve protection is now active for this town.')
        return redirect('frontier_rules', land.pk)
    hidden = {'follows_reference', 'local_policy', 'reserve_policy'}
    if land.rules.get('local_policy') or land.rules.get('follows_reference'):
        hidden.update(('rate_low', 'rate_middle', 'rate_high'))
    if typed is not None:
        wanted = {}
        for option in town_options.all_options():
            name = f'rule-{option.key}'
            if option.fixed or option.key in hidden:
                continue
            if option.kind == town_options.YES_NO:
                wanted[option.key] = 'on' if typed.get(name) else ''
            elif name in typed:
                wanted[option.key] = typed.get(name, '')
        changed = attempt(request, opening.change_rules, land, wanted, typed.get('reason', '').strip())
        if changed:
            messages.success(request, f'Changed {len(changed)} rule{"s" if len(changed) != 1 else ""}. Guards do the same from the town record, and it is in the money record.')
            return redirect('frontier_rules', land.pk)
    values, groups = town_options.to_json(land.rules), {}
    for option in town_options.all_options():
        if not option.fixed and option.key not in hidden:
            name = f'rule-{option.key}'
            groups.setdefault(option.group, []).append((option, name, typed.get(name, '') if typed is not None else values[option.key]))
    history = LedgerEntry.objects.filter(network_mode=land.network_mode, kind=ledger.RULE, place=f'frontier:{land.pk}').order_by('-number')[:50]
    return render(request, 'frontier/rules.html', {
        'land': land, 'coin': land.wares[COIN].name, 'monetary': policy.summary(land), 'groups': list(groups.items()), 'history': [ledger.as_data(entry) for entry in history],
        'reason': typed.get('reason', '') if typed is not None else '', 'destroyed': to_amount(burning.destroyed(land)),
    })


def _continuing(request):
    land = _get(request.resolver_match.kwargs['land_id'])
    return f'What is still missing for {land.title} is paid from your wallet.'


@admins_only
@require_POST
@password_required('go on opening this town', recent_ok=True, summarize=_continuing)
@chain_view
def go_on(request, land_id):
    land = _get(land_id)
    refresh(land)

    def send():
        opening.continue_opening(land, request.user)
        messages.success(request, 'Everything is sent. The town opens after the next block or two, in a few minutes.')
    attempt(request, send)
    return redirect('frontier_manage_land', land.pk)


@admins_only
@require_POST
def give_up(request, land_id):
    land = _get(land_id)
    if opening.give_up(land):
        messages.success(request, 'The town was given up. Nothing had been sent for it.')
        return redirect('frontier_manage')
    messages.error(request, 'Something was already sent for this town, so it can\'t be given up. Go on with it instead.')
    return redirect('frontier_manage_land', land.pk)


def _supplying(request):
    land = _get(request.resolver_match.kwargs['land_id'])
    ware = land.wares.get(request.POST.get('unit'))
    typed = request.POST.get('amount', '').strip()[:30] or '0'
    where = f'the reserve of the Quibery in {land.title}' if request.POST.get('to') == 'quibery' else land.title
    return f'{typed} {ware.asset if ware else ""} from your wallet to {where}, plus a small network fee. You can\'t take it out again.'


@admins_only
@require_POST
@password_required('give this to the town', recent_ok=True, summarize=_supplying)
@chain_view
def supply(request, land_id):
    land = _get(land_id)
    shipment = attempt(request, opening.supply, land, request.user, request.POST.get('unit'), request.POST.get('amount'),
                       request.POST.get('to') == 'quibery')
    if shipment:
        announce(request, shipment.action, f'{shipment.action.summary}.')
    return redirect('frontier_manage_land', land.pk)


@admins_only
@require_POST
def set_paused(request, land_id):
    land, paused = _get(land_id), request.POST.get('paused') == 'yes'

    def change():
        (opening.pause if paused else opening.reopen)(land)
        messages.success(request, 'The town is paused. Time stands still there, and players can still move things out.' if paused else 'The town is open again.')
    attempt(request, change)
    return redirect('frontier_manage_land', land.pk)


def _mint_summary(request):
    land = _get(request.resolver_match.kwargs['land_id'])
    return f"Issue {request.POST.get('amount', '')} {land.wares[COIN].asset} into {land.title}'s chest. Positive reissue costs 100 EVR plus the network fee and cannot be undone."


@admins_only
@require_POST
@password_required('issue more of this town currency', recent_ok=False, summarize=_mint_summary)
@chain_view
def mint_currency(request, land_id):
    land = _get(land_id)
    made = attempt(request, policy.mint, land, request.user, request.POST.get('amount'),
                   request.POST.get('typed_coin'), request.POST.get('reason'))
    if made:
        announce(request, made, 'New currency will enter the chest only after confirmation.')
    return redirect('frontier_manage_land', land.pk)


@admins_only
@password_required('permanently burn previously retired town coins', recent_ok=False, when=_changing)
@chain_view
def retire_burn(request, land_id):
    land = _get(land_id)
    if request.method == 'POST':
        action = attempt(request, burning.settle_retired, land, request.user, request.POST.get('amount'), request.POST.get('typed_coin'))
        if action:
            announce(request, action, 'The retired coin burn is on its way to the network.')
            return redirect('frontier_retire_burn', land.pk)
    return render(request, 'frontier/retire_burn.html', {
        'land': land, 'burns': burning.summary(land), 'asset': land.wares[COIN].asset,
        'ready': land.status in (Land.STATUS_OPEN, Land.STATUS_PAUSED) and not land.pot_script,
    })
