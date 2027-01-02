"""The pages of Quib Frontier around the game. The game itself is games/frontier, shown in frame(). Running a town is in manage.py."""
import json
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import cache_control, never_cache
from django.views.decorators.clickjacking import xframe_options_sameorigin
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST

from Listings.dec_views import _can_manage_dec_admin
from Chain.chain import ChainError, to_amount
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from Quibloom import art
from Quibloom.models import Quib
from Quibloom.network import evr_name
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import bond_wharf, bonds, clock, hire, play, rune_wharf, runes, specialty, wharf
from . import open as open_town
from .api import _land
from .clock import DAY, HOUR
from .forms import described
from .models import CARGO, COIN, GOODS, Account, Land, Resident, Rune, Settler, Shipment, TownBond, Ware
from .residents import is_grown, name_of
from .turn import plain

LAST_SHOWN = 8
SHOWN_STATEMENT = 200_000
CHECK_KEPT_SECONDS = 3600
# What the kinds of Event are called in a statement. All others are their own name in words.
KIND_NAMES = {
    'shipment_in': 'Came from the wallet', 'shipment_out': 'Moved to the wallet', 'shipment_back': 'A shipment that did not go through',
    'gather': 'Lunch for a trip', 'collect': 'Brought home by quibs', 'call_home': 'Called a quib home', 'salvage': 'Salvaged in a storm', 'build': 'Built something',
    'trade': 'Traded at a stall', 'swap': 'Traded at a stall', 'stock': 'Stocked a stall', 'unstock': 'Took goods from a stall', 'collect_stall': 'Bonus of a stall',
    'save': 'Saved in the Granary', 'take_savings': 'Took out savings', 'borrow': 'Borrowed', 'repay': 'Paid back a loan',
    'add_security': 'Gave more security', 'take_security': 'Took security back', 'pay_off': 'Paid a part of a loan', 'buy_quib': 'Bought or sold a quib',
    'fix_savings': 'Fixed savings', 'cash_certificate': 'A certificate was paid out', 'give': 'Given to or by another player', 'board_buy': 'Bought or sold on the notice board',
    'rune_fund': 'Funded an artisan', 'rune_add': 'Funded an artisan', 'rune_deliver': 'Goods for an artisan', 'rune_off': 'Funds of an artisan came back',
    'rune_repair': 'Repaired a rune', 'rune_merge': 'Joined two runes',
    'collect_wages': 'Wages of guards', 'scout': 'Put behind a price report', 'scouted': 'Price reports', 'scout_back': 'Price reports',
    'voyage_open': 'Put into a ship', 'voyage_join': 'Put into a ship', 'voyage_leave': 'Left a ship', 'voyage_home': 'A ship came home',
    'voyage_refund': 'A ship did not sail', 'voyage_off': 'A ship did not sail', 'guild_found': 'Founded a guild', 'banner': 'Raised a banner',
    'banner_back': 'A banner came back', 'council': 'Shared out by the council', 'guild_collect': 'Fees of a region',
    'shift_over': 'Tips from a night shift', 'collect_tips': 'Tips from a night shift',
    'rent_take': 'Rented a quib, or rented one out', 'rent_over': 'A rented quib went back', 'rent_return': 'A rented quib went back',
    'rent_call_back': 'A rented quib went back', 'feed': 'Food for quibs', 'repair': 'Repaired buildings',
    'bond_sold': 'Lent to the town', 'bond_paid': 'Paid on a town bond', 'bond_came': 'A town bond came from the wallet',
    'quibery_bought': 'Sold a town bond to the Quibery', 'quibery_sold': 'Bought a town bond from the Quibery',
}
# Owners of an Account, by what stands before the colon: what players read about each. In the order of the page.
PLACES = (
    ('settler', 'With players', 'In their purses. It is theirs, and they can move it to a wallet at any time.'),
    ('chest', 'The town chest', 'Pays wages, prizes and bonuses, always as a small part of what is in it. Fees and lost coins fill it up again.'),
    ('wild', 'Out in the wild', 'Goods that nobody has found yet. Quibs gather from here, and what players use up comes back here.'),
    ('trip', 'On the way home', 'What quibs are bringing home right now.'),
    ('stall', 'In the market stalls', 'What people trade with. It belongs to those who stocked the stalls, and a part of it to the town.'),
    ('granary', 'In the Granary', 'Savings that nobody has borrowed at the moment.'),
    ('term', 'In fixed savings', 'Saved for a fixed time, with all the interest that was promised for it.'),
    ('wages', 'Wages', 'Earned by guards and not collected yet.'),
    ('bonus', 'Bonuses for the stalls', 'Paid out over the next days to those who stock them.'),
    ('pledge', 'Security for loans', 'Goods of borrowers. They come back when the loan is paid.'),
    ('bond', 'Behind price reports', 'Scouts put them down, and lose half when their report is far off.'),
    ('voyage', 'On expeditions', 'Put in by the crew of a ship.'),
    ('craft', 'With artisans', 'What players gave them to make runes, and the goods for that.'),
    ('wrecks', 'In the wrecks', 'Lost by ships that failed. Later ships can find it.'),
    ('guild', 'With guilds', 'Their treasuries.'),
    ('banner', 'Under banners', 'Locked for the regions, and returned after the round.'),
    ('dues', 'Fees of the regions', 'Waiting for the guilds that hold them.'),
    ('tips', 'In the tip jar', 'Rent of the night district, paid out hour by hour to quibs on a night shift.'),
    ('shift_pay', 'Tips', 'Earned by quibs on a night shift and not paid yet.'),
    ('burned', 'Destroyed', 'A share of the fees, taken out of circulation for good. It stays in the town address, where no rule can move it.'),
    ('treasury', 'In the treasury', 'Taxes and what the town borrowed. It pays what falls due on town bonds first, then what taxpayers voted for.'),
    ('townbond', 'Due to bonds in wallets', 'Fell due to town bonds while they were in a wallet. Whoever brings one back gets it.'),
    ('quibery', 'With the Quibery', 'Its reserve, from which it buys and sells town bonds to steer the rate.'),
)


# ---------- The game ----------

@require_GET
@never_cache
@chain_view
def page(request, land_id):
    land = _land(land_id)
    return render(request, 'frontier/play.html', {'land': land, 'can_manage': _can_manage_dec_admin(request.user)})


@require_GET
@never_cache
@ensure_csrf_cookie
@xframe_options_sameorigin
def frame(request, land_id):
    land = _land(land_id)
    urls = {name: reverse(f'frontier_{name}', args=[land.pk]) for name in ('state', 'act')}
    # Other pages of the site that the game can open. site.go('wharf').
    pages = {
        'wharf': reverse('frontier_wharf', args=[land.pk]), 'caravan': reverse('frontier_caravan', args=[land.pk]), 'how': reverse('frontier_how', args=[land.pk]),
        'guild': reverse('frontier_guild', args=[land.pk]), 'arcade': reverse('dec_poker_lobby'),
        'login': f'{reverse("login")}?next={reverse("frontier", args=[land.pk])}',
    }
    night = _night(land, None)
    if night:
        pages['casino'] = reverse('lucky_district', args=[night['house'].pk])
    return render(request, 'frontier/frame.html', {'land': land, 'site': {'urls': urls, 'pages': pages}})


@require_GET
@cache_control(public=True, max_age=86_400)
def picture(request, quib_id):
    """A grown quib without a background, 48 pixels wide or so, for the town."""
    quib = get_object_or_404(Quib.objects.exclude(status__in=Quib.UNPAID_STATUSES), pk=quib_id)
    form = quib.pet.get('form') if is_grown(quib) else quib.traits['kind']
    return HttpResponse(art.picture(quib.traits, form, scale=1, scene=False), content_type='image/png')


# ---------- The wharf ----------

def _catch_up(land, user=None):
    """Count what arrived, and let quibs come home whose work is done. Without a node too."""
    wharf.settle(land, user)
    if land.status == Land.STATUS_OPEN:
        play.pass_time(land)


def _purse(land, settler):
    if settler is None:
        return {}
    return dict(Account.objects.filter(land=land, owner=settler.owner, unit__in=CARGO).values_list('unit', 'sats'))


def _wares(land, settler, fees):
    purse = _purse(land, settler)
    return [{
        'unit': unit, 'ware': ware, 'town': to_amount(purse.get(unit, 0)), 'out': plain(wharf.most_out(purse.get(unit, 0), ware.units)),
        'wallet': None if fees is None else fees['wallet'][unit], 'most_in': None if fees is None else f'{fees["wallet"][unit].normalize():f}',
        'step': f'{Decimal(1).scaleb(-ware.units):f}',
    } for unit, ware in land.cargo.items()]


def _payment(shipment, land):
    return {
        'shipment': shipment, 'amount': to_amount(shipment.sats), 'name': land.cargo[shipment.unit].name,
        'failed': shipment.action.status == ChainAction.STATUS_FAILED and not shipment.raw, 'is_signed': bool(shipment.action.signed_tx),
        'is_out': shipment.kind == Shipment.OUT, 'is_hire': shipment.kind == Shipment.HIRE,
    }


def _travel(passage):
    return {'passage': passage, 'name': name_of(passage.resident), 'quib': passage.resident.quib, 'failed': passage.action.status == ChainAction.STATUS_FAILED}


@login_required
@require_GET
@never_cache
@chain_view
def wharf_page(request, land_id):
    """Between a wallet and the town. Also while the town is paused: what somebody has here, they can always take out."""
    land = _land(land_id)
    _catch_up(land, request.user)
    settler = Settler.objects.filter(land=land, user=request.user).first()
    fees, arriving, problem, rune_cost, rune_wallet, bond_cost, bond_wallet = None, [], '', None, [], None, []
    try:
        rune_cost, rune_wallet = rune_wharf.cost(land), rune_wharf.wallet_runes(land, request.user)
        bond_cost, bond_wallet = bond_wharf.cost(land), bond_wharf.wallet_bonds(land, request.user)
        fees = wharf.fees(land, request.user)
        arriving = wharf.wallet_quibs(land, request.user)
    except ChainError as exc:
        problem = str(exc)
    shipments, passages = wharf.on_the_way(land, settler) if settler else ((), ())
    here = wharf.quibs_of(settler) if settler else ()
    done = [one for one in settler.shipments.select_related('action')[:LAST_SHOWN * 2] if one not in shipments][:LAST_SHOWN] if settler else ()
    town_coin = land.wares[COIN].asset
    other_currencies = list(Ware.objects.filter(unit=COIN, land__network_mode=land.network_mode,
        land__status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED)).exclude(asset=town_coin)
        .values('asset', 'land__title').order_by('land__title', 'asset'))
    # Each town accepts only its own assets. Exchange exported goods for the
    # matching destination commodity in a real, funded direct pool.
    other_goods = list(Ware.objects.filter(
        unit__in=GOODS, land__network_mode=land.network_mode,
        land__status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED),
    ).exclude(land=land).select_related('land').order_by('land__title', 'unit'))
    good_routes = [
        {'from': local, 'targets': [one for one in other_goods if one.unit == unit and one.asset != local.asset]}
        for unit, local in land.wares.items() if unit in GOODS
    ]
    good_routes = [route for route in good_routes if route['targets']]
    return render(request, 'frontier/wharf.html', {
        'town_coin': town_coin, 'other_currencies': other_currencies, 'good_routes': good_routes,
        'land': land, 'is_open': land.status == Land.STATUS_OPEN, 'fees': fees, 'problem': problem, 'wares': _wares(land, settler, fees),
        'arriving': [{'quib': quib, 'name': art.title(quib.traits), 'why_not': why} for quib, why in arriving],
        'here': [{'resident': one, 'name': name_of(one), 'quib': one.quib, 'why_not': why} for one, why in here],
        'room': wharf.room_left(settler) if settler else None,
        'runes': [_rune(one, rune_wharf.why_not_out(one)) for one in settler.runes.filter(status=Rune.HERE).order_by('-level', 'id')] if settler else (),
        'rune_wallet': [_rune(one) for one in rune_wallet], 'rune_cost': rune_cost,
        'rune_ways': [{'way': one, 'name': runes.name_of(one.rune), 'failed': one.action.status == ChainAction.STATUS_FAILED}
                      for one in rune_wharf.on_the_way(land, settler)] if settler else (),
        'waiting': [_payment(one, land) for one in shipments], 'travelling': [_travel(one) for one in passages],
        'is_leaving': any(one.kind == Shipment.OUT for one in shipments), 'last': [_payment(one, land) for one in done],
        'can_manage': _can_manage_dec_admin(request.user), 'night': _night(land, settler), 'house': _at_the_house(land),
        'helper': _helper(land, settler), 'rules': land.rules,
        'bonds': [_bond(land, one, bond_wharf.why_not_out(one)) for one in settler.bonds.filter(status=TownBond.HERE).order_by('ends', 'id')] if settler else (),
        'bond_wallet': [_bond(land, one) for one in bond_wallet], 'bond_cost': bond_cost,
        'bond_ways': list(bond_wharf.on_the_way(land, settler)) if settler else (),
    })


def _bond(land, bond, why_not=''):
    return {
        'bond': bond, 'face': to_amount(bond.face), 'coupon': to_amount(bond.coupon), 'rate': bonds._percent(bond.rate), 'why_not': why_not,
        'weeks_left': bond.weeks - bond.due_count, 'waiting': to_amount(Account.objects.filter(land=land, owner=bond.owner, unit=COIN).values_list('sats', flat=True).first() or 0),
    }


def _helper(land, settler):
    """A town helper that this player rented before there were none any more (hire.py), for the page of the wharf, or None."""
    rented = hire.rented_helper(settler) if settler else None
    if rented is None:
        return None
    return {'power': land.rules['helper_power'], 'days_left': round(max(0, rented.until - clock.now(land)) / DAY, 1)}


def _at_the_house(land):
    """What the Counting House has for the coin and goods of the town: pools, lending and savings on the network."""
    from django.db.models import Q

    from Frontier.house.models import LendingMarket, SavingsDesk, TokenPool

    found = []
    for ware in land.ware_set.all():
        confirmed = {'network_mode': land.network_mode, 'open_action__status': ChainAction.STATUS_CONFIRMED}
        pools = TokenPool.objects.filter(Q(coin_a=ware.asset) | Q(coin_b=ware.asset), **confirmed).exists()
        market = LendingMarket.objects.filter(coin=ware.asset, is_open=True, **confirmed).exists()
        desk = SavingsDesk.objects.filter(network_mode=land.network_mode, coin=ware.asset, is_open=True).exists()
        if pools or market or desk:
            found.append({'ware': ware, 'pools': pools, 'market': market, 'desk': desk})
    return found


def _night(land, settler):
    """The casino of the night district, for the page of the wharf, or None."""
    from Lucky.district import of_land
    found = of_land(land)
    if found is None:
        return None
    has_loan = settler is not None and settler.loans.filter(status__in=('open', 'sale')).exists()
    return {'house': found.house, 'has_loan': has_loan}


def _rune(rune, why_not=''):
    return {
        'rune': rune, 'name': runes.name_of(rune), 'picture': f'images/frontier/rune_{rune.kind}_{rune.level}.png', 'why_not': why_not,
        'does': [runes.kind_text(kind, rune.level) for kind in (rune.kind, rune.second) if kind], 'hours': round(rune.left / HOUR),
    }


def _about(request):
    """The town and the thing that a form talks about, for the password prompt. Nothing here is checked yet."""
    land = _land(request.resolver_match.kwargs['land_id'])
    ware = land.cargo.get(request.POST.get('unit'))
    typed = request.POST.get('amount', '').strip()[:30]
    try:
        typed = shown_amount(Decimal(typed)) if typed else 'All'
    except (InvalidOperation, ValueError):
        pass
    if ware is None:
        return land, 'Nothing'
    return land, f'{typed} {ware.name}' + (f' ({ware.asset})' if ware.name != ware.asset else '')


def _bringing(request):
    land, what = _about(request)
    return f'{what} from your wallet into {land.title}, plus a small network fee in {evr_name(land.network_mode)}.'


def _taking(request):
    land, what = _about(request)
    return f'{what} from {land.title} to your wallet. You pay a small network fee in {evr_name(land.network_mode)}.'


def _settling(request):
    land = _land(request.resolver_match.kwargs['land_id'])
    evr = evr_name(land.network_mode)
    asset = request.POST.get('asset', '')[:40]
    return f'{asset} from your wallet into {land.title}. {wharf.QUIB_RESERVE} {evr} goes along for its way back, plus a small network fee.'


def _leaving(request):
    land = _land(request.resolver_match.kwargs['land_id'])
    return f'Your quib leaves {land.title} for your wallet. The {evr_name(land.network_mode)} that came with it pays the fee, and you get the rest.'


def _rune_leaving(request):
    land = _land(request.resolver_match.kwargs['land_id'])
    price = rune_wharf.cost(land)
    return (f'Your rune leaves {land.title} for your wallet as an asset of its own. It costs up to {price["total"]:f} {evr_name(land.network_mode)}: '
            f'{price["issue"]:f} for the new asset, and the network fee.')


def _rune_coming(request):
    land = _land(request.resolver_match.kwargs['land_id'])
    asset = request.POST.get('asset', '')[:40]
    return f'{asset} from your wallet into {land.title}. The asset is destroyed, and the rune is in your bag in town. You pay a small network fee.'


def _go(request, land, function, *args, say):
    done = attempt(request, function, land, request.user, *args)
    if done and done.action.status == ChainAction.STATUS_SENDING and not done.action.signed_tx:
        messages.info(request, (
            f'{say(done)} The sites that guard the town have to sign it first, and not enough of them have answered yet. '
            'This goes on by itself. What you moved is already taken off in town, and nobody else can get it.'
        ))
    elif done:
        announce(request, done.action, say(done))
    return redirect('frontier_wharf', land.pk)


@login_required
@require_POST
@password_required('move this into town', recent_ok=True, summarize=_bringing)
def bring(request, land_id):
    land = _land(land_id)
    return _go(request, land, wharf.bring, request.POST.get('unit'), request.POST.get('amount'), say=lambda one: (
        f'{shown_amount(to_amount(one.sats))} {land.cargo[one.unit].name} is on its way into town.'
    ))


@login_required
@require_POST
@password_required('move this to your wallet', recent_ok=True, summarize=_taking)
def take(request, land_id):
    land = _land(land_id)
    return _go(request, land, wharf.take, request.POST.get('unit'), request.POST.get('amount'), say=lambda one: (
        f'{shown_amount(to_amount(one.sats))} {land.cargo[one.unit].name} is on its way to your wallet.'
    ))


@login_required
@require_POST
@password_required('move this quib into town', recent_ok=True, summarize=_settling)
def settle(request, land_id):
    land = _land(land_id)
    return _go(request, land, wharf.settle_quib, request.POST.get('asset'), say=lambda one: f'{name_of(one.resident)} is on its way into town.')


@login_required
@require_POST
@password_required('move this quib to your wallet', recent_ok=True, summarize=_leaving)
def leave(request, land_id):
    land = _land(land_id)
    # It may have come home since the page was opened.
    _catch_up(land)
    return _go(request, land, wharf.leave_town, request.POST.get('resident'), say=lambda one: f'{name_of(one.resident)} is on its way to your wallet.')


@login_required
@require_POST
@password_required('move this rune to your wallet', recent_ok=True, summarize=_rune_leaving)
def rune_out(request, land_id):
    land = _land(land_id)
    _catch_up(land)
    return _go(request, land, rune_wharf.take_out, request.POST.get('rune'), say=lambda one: f'{runes.name_of(one.rune)} is on its way to your wallet.')


def _bond_leaving(request):
    land = _land(request.resolver_match.kwargs['land_id'])
    price = bond_wharf.cost(land)
    return (f'Your bond leaves {land.title} for your wallet as an asset of its own. What falls due to it waits in town for whoever brings it back. '
            f'It costs up to {price["total"]:f} {evr_name(land.network_mode)}: {price["issue"]:f} for the new asset, and the network fee.')


def _bond_coming(request):
    land = _land(request.resolver_match.kwargs['land_id'])
    asset = request.POST.get('asset', '')[:40]
    return f'{asset} from your wallet into {land.title}. The asset is destroyed, and you hold the bond in town. You pay a small network fee.'


@login_required
@require_POST
@password_required('move this bond to your wallet', recent_ok=True, summarize=_bond_leaving)
def bond_out(request, land_id):
    land = _land(land_id)
    _catch_up(land)
    return _go(request, land, bond_wharf.take_out, request.POST.get('bond'), say=lambda one: f'Bond {one.bond.pk} is on its way to your wallet.')


@login_required
@require_POST
@password_required('move this bond into town', recent_ok=True, summarize=_bond_coming)
def bond_in(request, land_id):
    land = _land(land_id)
    return _go(request, land, bond_wharf.bring_in, request.POST.get('asset'), say=lambda one: f'Bond {one.bond.pk} is on its way into town.')


@login_required
@require_POST
@password_required('move this rune into town', recent_ok=True, summarize=_rune_coming)
def rune_in(request, land_id):
    land = _land(land_id)
    return _go(request, land, rune_wharf.bring_in, request.POST.get('asset'), say=lambda one: f'{runes.name_of(one.rune)} is on its way into town.')


# ---------- For anybody ----------

def _where_it_is(land):
    """[(name, explanation, [(ware, amount)])] of all that the town holds."""
    found = {}
    for owner, unit, sats in Account.objects.filter(land=land, unit__in=CARGO, sats__gt=0).values_list('owner', 'unit', 'sats').iterator():
        place = found.setdefault(owner.partition(':')[0], dict.fromkeys(CARGO, 0))
        place[unit] += sats
    names = {key: (name, text) for key, name, text in PLACES}
    order = [*names, *(key for key in found if key not in names)]
    return [
        (*names.get(key, (key.capitalize(), '')), [(land.cargo[unit], to_amount(sats)) for unit, sats in found[key].items() if sats])
        for key in order if key in found
    ]


@require_GET
@chain_view
def how(request, land_id):
    """How a town works, and what somebody can lose in it. Open to everybody."""
    land = _land(land_id)
    from .guarding import guards_of
    from . import policy
    return render(request, 'frontier/how.html', {
        'monetary': policy.summary(land),
        'land': land, 'guards': guards_of(land), 'rules': land.rules, 'wares': land.wares, 'coin': land.wares[COIN].name, 'places': _where_it_is(land), 'groups': described(land.rules, {unit: ware.name for unit, ware in land.wares.items()}),
        'specialty': specialty.sentences(land.rules, {unit: ware.name for unit, ware in land.wares.items()}),
        'made': [(ware, to_amount(ware.amount_sats)) for ware in land.wares.values()], 'players': land.settlers.filter(is_town=False).count(),
        'quibs': land.residents.filter(status=Resident.HERE, quib__isnull=False).count(),
        'given': [
            (land.wares[unit], to_amount(sats)) for unit, sats in land.shipments.filter(kind=Shipment.SUPPLY).exclude(settled_at=None)
            .order_by().values_list('unit').annotate(Sum('sats'))
        ],
    })


def _unit_name(unit, names):
    """What to call something in a statement. Shares only exist in the town."""
    if unit == '~granary':
        return 'Granary shares'
    if unit.startswith('~stall:'):
        return f'Shares of the stall of {names.get(unit.partition(":")[2], "goods")}'
    return names.get(unit, unit)


def _kinds(document, names):
    """What happened, added up for each kind and thing."""
    found = {}
    for _number, _at, kind, lines in document['events']:
        for unit, amount, _who in lines:
            row = found.setdefault((kind, unit), {
                'kind': KIND_NAMES.get(kind) or kind.replace('_', ' ').capitalize(), 'name': _unit_name(unit, names), 'came': Decimal(0), 'went': Decimal(0), 'count': 0,
            })
            row['count'] += 1
            amount = Decimal(amount)
            row['came' if amount > 0 else 'went'] += abs(amount)
    return list(found.values())


@require_GET
def statement(request, shipment_id):
    """Add up a statement again and show what came out, for anyone. It names no player."""
    shipment = get_object_or_404(Shipment.objects.select_related('action', 'land'), pk=shipment_id, kind=Shipment.OUT)
    land, document = shipment.land, shipment.statement
    if 'file' in request.GET:
        return JsonResponse(document, json_dumps_params={'indent': 1, 'sort_keys': True}, headers={
            'Content-Disposition': f'attachment; filename="town-statement-{shipment.pk}.json"',
        })
    # A statement never changes, and adding up thousands of lines takes a moment.
    is_right, findings = cache.get_or_set(
        f'frontier-statement-{shipment.pk}-{shipment.statement_cid}', lambda: wharf.check_statement(document), CHECK_KEPT_SECONDS,
    )
    names = {unit: ware.name for unit, ware in land.cargo.items()}
    if is_right:
        hashes = open_town.rules_hashes(land)
        same = document['rules_hash'] in hashes and document['network'] == land.network_mode
        is_now = document['rules_hash'] == land.rules_hash
        findings = [*findings, ('Rules', (
            ('The rules are those that the town opened with.' if len(hashes) == 1 else 'The rules are those that the town has now.') if is_now else 'The rules are those that the town had then. An admin has changed them since, as the money record shows.'
        ) if same else 'The rules are not those of this town.', same)]
        is_right = same
    text = json.dumps(document, indent=1, sort_keys=True)
    previous = Shipment.objects.filter(settler=shipment.settler_id, kind=Shipment.OUT, statement_cid=document.get('previous') or None).first()
    return render(request, 'frontier/statement.html', {
        'land': land, 'shipment': shipment, 'amount': to_amount(shipment.sats), 'name': names[shipment.unit], 'is_right': is_right,
        'findings': [(_unit_name(label, names), *rest) for label, *rest in findings], 'kinds': _kinds(document, names) if is_right else [],
        'previous': previous, 'document': text if len(text) <= SHOWN_STATEMENT else '',
    })
