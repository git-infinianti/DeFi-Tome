"""The pages of a night district: for players, between their purse in town and their seat here, and for admins, to join a casino to a town."""
from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from Exchange.models import Company
from Frontier import night, wharf
from Frontier.models import GOODS, Land, Loan, Settler
from Frontier.turn import plain as town_plain
from Chain.chain import ChainError, to_amount
from Chain.models import ChainAction
from Chain.page import announce, attempt, chain_view
from Quibloom.network import evr_name
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import bank, district, play
from .floor import _bar, _house
from .manage import _house as _managed_house, admins_only
from .models import District, Transfer
from .proof import coins

SHOWN = 8


def _typed(request):
    try:
        amount = Decimal(request.POST.get('amount', '').strip())
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and 0 < amount <= 21_000_000_000 else None


def company_of(coin, network_mode):
    """The company of Quib Exchange whose stock is this coin, or None."""
    return Company.objects.filter(network_mode=network_mode, coin=coin).exclude(status=Company.CLOSED).first()


# ---------- For players ----------

def _holdings(house, seat, land):
    """What can move from the seat into town: the chips, and prizes in goods of the town."""
    rows = [{'coin': house.coin, 'name': house.coin_name, 'amount': bank.most_out(seat), 'unit': 'coin'}]
    for purse in seat.purses.all():
        unit = district.unit_of(land, purse.coin)
        if unit in GOODS and purse.balance_sats:
            rows.append({'coin': purse.coin, 'name': land.wares[unit].name, 'amount': bank.most_out(seat, purse.coin), 'unit': unit})
    return rows


def _moves(house, seat):
    """The last moves between the seat and the town, with those still on their way."""
    found = seat.transfers.filter(kind__in=(Transfer.KIND_BRING, Transfer.KIND_CASH_OUT)).select_related('action')
    found = [one for one in found[:SHOWN * 3] if one.action.summary.endswith(('night district', 'into town'))][:SHOWN]
    return [{
        'transfer': one, 'into_town': one.kind == Transfer.KIND_CASH_OUT, 'amount': one.amount,
        'is_waiting': one.action.status in ChainAction.OPEN_STATUSES or one.kind == Transfer.KIND_BRING and not one.settled_at
        and one.action.status != ChainAction.STATUS_FAILED,
        'failed': one.action.status == ChainAction.STATUS_FAILED,
    } for one in found]


@login_required
@require_GET
@never_cache
@chain_view
def page(request, house_id):
    house = _house(house_id)
    joined = district.of_house(house)
    if joined is None:
        messages.info(request, f'{house.title} is not the night district of a town.')
        return redirect('lucky', house.pk)
    land = joined.land
    bank.settle(house, request.user)
    wharf.settle(land, request.user)
    seat = play.seat_of(house, request.user)
    settler = Settler.objects.filter(land=land, user=request.user).first()
    fees, problem = None, ''
    try:
        fees = bank.fees(house, request.user)
    except ChainError as exc:
        problem = str(exc)
    shown = night.of(land)
    return render(request, 'lucky/district.html', {
        **_bar(house, seat, 'district'), 'district': joined, 'land': land, 'fees': fees, 'problem': problem,
        'in_town': to_amount(district.most_to_seat(land, request.user)) if settler else Decimal(0),
        'holdings': _holdings(house, seat, land), 'moves': _moves(house, seat),
        'loan': district.loan_problem(house, request.user),
        'has_loan': settler is not None and Loan.objects.filter(land=land, settler=settler, status__in=Loan.RUNNING).exists(),
        'is_open': house.status == house.STATUS_OPEN, 'is_guarded': bool(land.pot_script),
        'open_round': seat.rounds.filter(is_done=False).first(), 'rent': district.rent_text(joined),
        'rent_paid': coins(shown.rent_sats) if shown else Decimal(0), 'dues_percent': land.rules['night_dues'], 'tips_percent': land.rules['night_tips'],
        'company': company_of(house.coin, house.network_mode), 'step': f'{Decimal(1).scaleb(-house.units):f}',
    })


def _about(request):
    house = _house(request.resolver_match.kwargs['house_id'])
    joined = district.of_house(house)
    return house, joined.land.title if joined else 'town', _typed(request)


def _to_seat_text(request):
    house, town, amount = _about(request)
    what = f'{shown_amount(amount)} {house.coin_name}' if amount else f'All your {house.coin_name}'
    return f'{what} from your purse in {town} to your seat at {house.title}. You pay a small network fee in {evr_name()}.'


def _to_town_text(request):
    house, town, amount = _about(request)
    what = f'{shown_amount(amount)}' if amount else 'All'
    return f'{what} of it from your seat at {house.title} to your purse in {town}. You pay a small network fee in {evr_name()}.'


def _go(request, house, function, *args, say):
    try:
        done = attempt(request, function, house, request.user, *args)
    except play.LuckyError as exc:
        messages.error(request, str(exc))
        done = None
    if done:
        announce(request, done.action, say(done))
    return redirect('lucky_district', house.pk)


@login_required
@require_POST
@password_required('move coins to your seat', recent_ok=True, summarize=_to_seat_text)
@chain_view
def to_seat(request, house_id):
    house = _house(house_id)
    return _go(request, house, district.to_seat, request.POST.get('amount', ''), say=lambda one: (
        f'{town_plain(one.sats)} {house.coin_name} is on its way to your seat.'
    ))


@login_required
@require_POST
@password_required('move this into town', recent_ok=True, summarize=_to_town_text)
@chain_view
def to_town(request, house_id):
    house = _house(house_id)
    return _go(request, house, district.to_town, request.POST.get('amount', ''), request.POST.get('coin') or None, say=lambda one: (
        f'{shown_amount(one.amount)} is on its way into town.'
    ))


# ---------- For admins ----------

@admins_only
@require_GET
@chain_view
def manage(request, house_id):
    house = _managed_house(house_id)
    joined = District.objects.filter(house=house).select_related('land').first()
    paid = house.transfers.filter(kind=Transfer.KIND_RENT).select_related('action')[:SHOWN]
    return render(request, 'lucky/manage_district.html', {
        'house': house, 'district': joined if joined and joined.is_open else None, 'was': joined if joined and not joined.is_open else None,
        'candidates': district.candidates(house), 'others': _others(house), 'rent_due': coins(district.rent_due(joined)[0]) if joined else None,
        'paid': paid, 'most_rent': district.MOST_RENT, 'coin': house.coin_name,
    })


def _others(house):
    """Towns of the same network that can't take this casino, with the reason, so that an admin knows what to change."""
    found = Land.objects.filter(network_mode=house.network_mode).exclude(status=Land.STATUS_FAILED)
    return [{'land': land, 'why': why} for land in found if (why := district.why_not(house, land))][:SHOWN]


def _joining(request):
    house = _managed_house(request.resolver_match.kwargs['house_id'])
    land = Land.objects.filter(pk=request.POST.get('land') if str(request.POST.get('land', '')).isdecimal() else None).first()
    rent = request.POST.get('rent', '').strip()[:10] or '0'
    return (f'{house.title} becomes the night district of {land.title if land else "a town"}. Players move {house.coin_name} straight between the two, '
            f'and the bank pays the town {rent} percent of all bets once a day, with network fees from your wallet.')


@admins_only
@require_POST
@password_required('make this casino a night district', recent_ok=True, summarize=_joining)
@chain_view
def join(request, house_id):
    house = _managed_house(house_id)
    land = get_object_or_404(Land.objects.filter(network_mode=house.network_mode), pk=request.POST.get('land') or 0)
    if attempt(request, district.join, request.user, house, land, request.POST.get('rent', '')):
        messages.success(request, f'{house.title} is now the night district of {land.title}, and open.')
    return redirect('lucky_manage_district', house.pk)


@admins_only
@require_POST
@chain_view
def set_rent(request, house_id):
    house = _managed_house(house_id)
    joined = district.of_house(house)
    if joined is None:
        messages.error(request, 'This casino is not a night district.')
    elif attempt(request, district.set_rent, joined, request.POST.get('rent', '')):
        messages.success(request, f'The rent is now {district.rent_text(joined)}.')
    return redirect('lucky_manage_district', house.pk)


@admins_only
@require_POST
@chain_view
def leave(request, house_id):
    house = _managed_house(house_id)
    joined = district.of_house(house)
    if joined and attempt(request, district.leave, joined):
        messages.success(request, f'{house.title} is no longer the night district of {joined.land.title}. Quibs on a night shift came home with their tips. '
                                  'The casino is paused until it joins a town again: nobody can bet, and players can still finish and cash out.')
    return redirect('lucky_manage_district', house.pk)
