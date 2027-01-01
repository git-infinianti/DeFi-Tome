"""The money pages for players: the cashier, how chips work, the odds, and proofs of payouts.

Money is only moved by bank.py and counter.py. These pages show what it costs before anybody agrees, and open too
when the Evrmore node is off: then only what has to be asked from the network is missing.
"""
import json
import re
from collections import Counter
from datetime import datetime
from decimal import ROUND_DOWN, ROUND_UP, Decimal, InvalidOperation
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db import transaction
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from Casino.limits import limits_for
from Frontier.house.models import TokenPool
from Practice.chain import EVR, PracticeError
from Practice.models import ChainAction
from Practice.page import announce, attempt, practice_view
from Quibloom.network import evr_name
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import bank, counter, guests, play, refill
from .floor import _bar, _house, _seat, about
from .games import BY_SLUG
from .models import House, Machine, Transfer
from .proof import KIND_NAMES, check_proof, coins, plain

PAYMENTS_SHOWN = 8
CHECK_KEPT_SECONDS = 24 * 60 * 60
# Buttons for how many chips to buy, in smallest bets.
QUICK = (100, 500, 1000)
# A longer proof is a file to download, not a text to scroll through.
SHOWN_PROOF = 100_000
# The script on the page counts with fewer places than the site, so the totals can be this much apart.
ROUNDING = Decimal('0.0000001')


# ---------- The cashier ----------

def _smallest(units):
    return Decimal(1).scaleb(-units)


def _least_chips(house):
    """The fewest chips that can be bought, so that every admin gets an amount that the network sends."""
    # Any amount shows how many admins there are to share with, if it is large enough.
    sharing = len(bank.split_sale(Decimal(1_000_000)))
    least = bank.LEAST_EVR / bank.ADMIN_PART * sharing if sharing else bank.LEAST_EVR
    return max((least / house.rules['chip_price']).quantize(_smallest(house.units), ROUND_UP), _smallest(house.units)), sharing


def _offer(house):
    """What it takes to buy chips."""
    least, sharing = _least_chips(house)
    most = bank.quibloom._round_down(coins(max(house.bank_sats - play.at_risk(house), 0)), house.units)
    quick = [times * house.rules['min_bet'] for times in QUICK]
    return {
        'price': house.rules['chip_price'], 'least': least, 'most': most, 'sharing': sharing,
        'quick': [amount for amount in quick if least <= amount <= most], 'can_buy': least <= most,
        'first': min(max(least, quick[0]), most), 'admin_percent': int(bank.ADMIN_PART * 100) if sharing else 0,
        'jackpot_percent': 100 - (int(bank.ADMIN_PART * 100) if sharing else 0),
    }


def _holdings(house, seat):
    """Everything that a player has here, chips first. most is what can leave: a wallet only takes what a coin can be divided into."""
    rows = [{'coin': house.coin, 'name': house.coin_name, 'units': house.units, 'sats': seat.balance_sats, 'is_chips': True,
             'bought': coins(seat.bought_sats) if house.till_id else None}]
    rows += [
        {'coin': purse.coin, 'name': evr_name(house.network_mode) if purse.coin == EVR else purse.coin_name, 'units': purse.units,
         'sats': purse.balance_sats, 'is_evr': purse.coin == EVR}
        for purse in seat.purses.filter(balance_sats__gt=0)
    ]
    for row in rows:
        most = bank.most_out(seat, row['coin']) if row['sats'] else Decimal(0)
        if row['coin'] == EVR and most < bank.LEAST_EVR:
            most = Decimal(0)
        row.update(held=coins(row['sats']), most=most, stays=coins(row['sats']) - most, step=plain(_smallest(row['units'])),
                   least=plain(bank.LEAST_EVR if row['coin'] == EVR else _smallest(row['units'])))
    return rows


def _easy(price, rounding):
    """A price that is easy to read. It is rounded against the reader, so that nothing costs more than it says."""
    return price.quantize(Decimal(1).scaleb(max(price.adjusted() - 4, -8)) if price < 1 else Decimal('0.0001'), rounding)


def _counter(house, seat):
    """What can be traded with the machines themselves right now."""
    held, rows = {purse.coin: coins(purse.balance_sats) for purse in seat.purses.all()}, []
    for machine in house.machines.select_related('house').exclude(coin=house.coin):
        for_sale, buys = coins(machine.sale_sats), counter.can_sell(machine)
        if not counter.is_open(machine) or not (for_sale or buys):
            continue
        have = held.get(machine.coin, Decimal(0))
        selling, buying = counter.selling_price(machine), counter.buying_price(machine)
        rows.append({
            'machine': machine, 'step': plain(_smallest(machine.units)), 'for_sale': for_sale, 'buys': buys, 'have': have,
            'selling': _easy(selling, ROUND_UP), 'buying': _easy(buying, ROUND_DOWN),
            'exact_selling': f'{selling:.18f}', 'exact_buying': f'{buying:.18f}',
            'can_sell': counter._whole(min(have, buys), machine),
        })
    return rows


def _payments(house, seat):
    """What is on its way, and the last payments that are through or came to nothing."""
    names = {purse.coin: purse.coin_name for purse in seat.purses.all()} | {house.coin: house.coin_name, EVR: evr_name(house.network_mode)}
    found = seat.transfers.select_related('action').order_by('-id')

    def rows(transfers):
        return [{'transfer': one, 'name': names.get(one.coin, one.coin), 'failed': one.action.status == ChainAction.STATUS_FAILED} for one in transfers]
    is_open = Q(action__status__in=ChainAction.OPEN_STATUSES)
    return rows(found.filter(is_open)), rows(found.exclude(is_open)[:PAYMENTS_SHOWN])


def _places(house):
    """Where players can trade chips with each other. Only places that exist."""
    return {'pool': TokenPool.objects.here().filter(
        Q(coin_a=house.coin) | Q(coin_b=house.coin), open_action__status=ChainAction.STATUS_CONFIRMED,
    ).first()}


@login_required
@require_GET
@never_cache
@practice_view
def cashier(request, house_id):
    """Also during a break: whatever somebody has here, they can always take it out."""
    house = _house(house_id)
    bank.settle(house, request.user)
    seat = play.seat_of(house, request.user)
    guest, fees, problem, guest_fee = guests.guest_of(request.user), None, '', None
    try:
        if guest:
            # Their wallet is on another site. What they set aside here pays for taking things out.
            guest_fee = guests.fee_for(house, house.coin)
        else:
            fees = bank.fees(house, request.user)
    except PracticeError as exc:
        problem = str(exc)
    waiting, payments = _payments(house, seat)
    limits = limits_for(request.user)
    return render(request, 'lucky/cashier.html', {
        **_bar(house, seat, 'cashier'), **_places(house), 'holdings': _holdings(house, seat), 'fees': fees, 'problem': problem,
        'can_pay_out': _guest_can_pay(seat, guest_fee) if guest else not fees or fees['wallet_evr'] >= fees['cash_out'],
        'guest': guest, 'guest_fee': guest_fee, 'kept_for_fees': guests.KEPT_FOR_FEES,
        'is_ready': house.status in (House.STATUS_OPEN, House.STATUS_PAUSED), 'is_open': house.status == House.STATUS_OPEN,
        'open_round': seat.rounds.filter(is_done=False).first(), 'is_leaving': any(one['transfer'].kind == Transfer.KIND_CASH_OUT for one in waiting),
        'offer': _offer(house) if house.sells_chips else None, 'jackpot': coins(house.till_sats), 'step': plain(_smallest(house.units)),
        'waiting': waiting, 'payments': payments, 'counter': _counter(house, seat), 'limits': limits,
        'can_bet': house.status == House.STATUS_OPEN and not limits['break_until'],
    })


def _guest_can_pay(seat, fee):
    purse = seat.purses.filter(coin=EVR).first()
    return fee is None or bool(purse) and coins(purse.balance_sats) >= fee


def _typed(request):
    """The amount in a form, to talk about before anything checks it. None when it is not one."""
    try:
        amount = Decimal(request.POST.get('amount', '').strip())
    except InvalidOperation:
        return None
    return amount if amount.is_finite() and 0 < amount <= 21_000_000_000 else None


def _about(request):
    return _house(request.resolver_match.kwargs['house_id']), _typed(request)


def _buying(request):
    """One line for the password prompt: what is bought, for how much, and who gets it."""
    house, amount = _about(request)
    if not amount or not house.sells_chips:
        return ''
    evr = bank.evr_for(house, amount)
    try:
        admins = sum(bank.split_sale(evr).values())
    except PracticeError as exc:
        return str(exc)
    parts = f'{shown_amount(admins)} goes to the admins of this site and {shown_amount(evr - admins)} into the jackpot. ' if admins else ''
    return (
        f'{shown_amount(amount)} {house.coin_name} for {shown_amount(evr)} {evr_name()}, plus a small network fee. {parts}'
        'The casino never buys chips back.'
    )


def _bringing(request):
    house, amount = _about(request)
    return f'{shown_amount(amount)} {house.coin_name} from your wallet to {house.title}, plus a small network fee in {evr_name()}.' if amount else ''


def _leaving(request):
    house, amount = _about(request)
    coin = request.POST.get('coin') or house.coin
    purse = coin != house.coin and request.user.is_authenticated and play.seat_of(house, request.user).purses.filter(coin=coin).first()
    if not amount or coin != house.coin and not purse:
        return ''
    name = evr_name() if coin == EVR else purse.coin_name if purse else house.coin_name
    return f'{shown_amount(amount)} {name} from {house.title} to your wallet. You pay a small network fee in {evr_name()}.'


def _try(request, function, *args):
    """Like attempt, for functions that the casino can refuse too."""
    try:
        return attempt(request, function, *args)
    except play.LuckyError as exc:
        messages.error(request, str(exc))
        return None


def _guests_pay_at_home(kind):
    """Guests from another copy of this site pay there, where their wallet and their password are."""
    def decorator(view):
        @wraps(view)
        def wrapped(request, house_id):
            if guests.guest_of(request.user) is None:
                return view(request, house_id)
            house = _house(house_id)
            address = _try(request, guests.send_to_pay, house, request.user, kind, request.POST.get('amount', ''))
            return redirect(address) if address else redirect('lucky_cashier', house.pk)
        return practice_view(wrapped)
    return decorator


def _is_no_guest(request):
    return guests.guest_of(request.user) is None


@login_required
@require_POST
@_guests_pay_at_home(Transfer.KIND_BUY)
@password_required('buy chips', recent_ok=True, summarize=_buying)
@practice_view
def buy(request, house_id):
    house = _house(house_id)
    transfer = _try(request, bank.buy, house, request.user, request.POST.get('amount', ''))
    if transfer:
        announce(request, transfer.action, f'You bought {shown_amount(transfer.amount)} {house.coin_name} for {shown_amount(transfer.evr)} {evr_name()}.')
    return redirect('lucky_cashier', house.pk)


@login_required
@require_POST
@_guests_pay_at_home(Transfer.KIND_BRING)
@password_required('bring chips to the casino', recent_ok=True, summarize=_bringing)
@practice_view
def bring(request, house_id):
    house = _house(house_id)
    transfer = _try(request, bank.bring, house, request.user, request.POST.get('amount', ''))
    if transfer:
        announce(request, transfer.action, f'{shown_amount(transfer.amount)} {house.coin_name} is on the way from your wallet to your seat.')
    return redirect('lucky_cashier', house.pk)


@login_required
@require_POST
@password_required('move this to your wallet', recent_ok=True, when=_is_no_guest, summarize=_leaving)
@practice_view
def cash_out(request, house_id):
    """Also open to somebody on a break, and while the casino is paused."""
    house, coin = _house(house_id), request.POST.get('coin') or None
    transfer = _try(request, bank.cash_out, house, request.user, request.POST.get('amount', '').strip() or None, coin)
    if transfer:
        name = {house.coin: house.coin_name, EVR: evr_name()}.get(transfer.coin) or bank.quibloom.coin_title(transfer.coin)
        announce(request, transfer.action, f'{shown_amount(transfer.amount)} {name} is on the way to your wallet, with the proof of your rounds.')
    return redirect('lucky_cashier', house.pk)


# ---------- The counter ----------

class _NotAgreed(Exception):
    """The player did not see this price yet. Raised to take the trade back."""

    def __init__(self, chips):
        self.chips = chips


@login_required
@require_POST
def counter_buy(request, house_id, machine_id):
    return _trade(request, house_id, machine_id, counter.buy)


@login_required
@require_POST
def counter_sell(request, house_id, machine_id):
    return _trade(request, house_id, machine_id, counter.sell)


def _trade(request, house_id, machine_id, do):
    """Trade with a machine at the total that the player saw. It needs no payment on the network, so no password either."""
    house, is_buying = _house(house_id), do is counter.buy
    machine = get_object_or_404(house.machines.select_related('house').exclude(coin=house.coin), pk=machine_id)
    typed, agreed = request.POST.get('amount', ''), _decimal(request.POST.get('total'))
    back = redirect(f'{reverse("lucky_cashier", args=[house.pk])}#counter')

    def trade():
        # The price can move until the machine is locked, so look at what it came to and take it back if that is worse.
        with transaction.atomic():
            chips = do(house, request.user, machine, typed)
            if agreed is None or (chips > agreed + ROUNDING if is_buying else chips < agreed - ROUNDING):
                raise _NotAgreed(chips)
            return chips
    try:
        chips = _try(request, trade)
    except _NotAgreed as exc:
        return render(request, 'lucky/_money_agree.html', {
            'house': house, 'machine': machine, 'amount': _typed(request), 'typed': typed, 'chips': exc.chips, 'total': plain(exc.chips),
            'is_buying': is_buying, 'has_moved': agreed is not None,
        })
    if chips is not None:
        traded, paid = f'{shown_amount(_typed(request))} {machine.coin_name}', f'{shown_amount(chips)} {house.coin_name}'
        messages.success(request, f'You bought {traded} for {paid}.' if is_buying else f'You sold {traded} for {paid}.')
    return back


def _decimal(text):
    try:
        number = Decimal((text or '').strip())
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


# ---------- How chips work ----------

def _jackpot(house):
    """What a page tells about the jackpot, or None where chips are not sold."""
    if not house.till_id:
        return None
    odds = house.rules['jackpot_odds']
    return {'evr': coins(house.till_sats), 'can_be_won': bool(play.jackpot(house)), 'least': coins(play.JACKPOT_LEAST), 'odds': odds, 'address': house.till.address}


def _pools(house):
    """The machines with their pools, also those that wait to be refilled."""
    shown = Q(status__in=(Machine.STATUS_OPEN, Machine.STATUS_PAUSED)) | Q(status=Machine.STATUS_CLOSED, ran_empty=True)
    return [
        {'machine': one, 'pool': coins(one.pool_sats), 'target': coins(one.target_sats), 'waiting': coins(one.trade_sats), 'for_sale': coins(one.sale_sats),
         'swaps': None if one.pays_chips else refill.pool_of(house, one.coin)}
        for one in house.machines.filter(shown).select_related('house')
    ]


@require_GET
@never_cache
@practice_view
def coin_page(request, house_id):
    """All numbers are the site's own books, so the page never waits for the network."""
    house = _house(house_id)
    seats = house.seats.aggregate(sum=Sum('balance_sats'))['sum'] or 0
    pools = _pools(house)
    return render(request, 'lucky/coin.html', {
        **_bar(house, _seat(house, request.user), 'coin'), **_places(house), 'pools': pools, 'jackpot': _jackpot(house), 'rules': house.rules,
        'bank': coins(house.bank_sats), 'players': coins(seats + bank.on_tables(house)),
        'in_chip_pools': sum((row['pool'] for row in pools if row['machine'].pays_chips), Decimal(0)),
        'has_chip_pools': any(row['machine'].pays_chips for row in pools), 'has_other_pools': any(not row['machine'].pays_chips for row in pools),
        'is_new_coin': house.source == House.FROM_NEW, 'can_withdraw': bank.can_withdraw(house), 'is_paused': house.status == House.STATUS_PAUSED,
        'least_evr': bank.LEAST_EVR, 'most_a_day': refill.MOST_A_DAY, 'part_of_bank': refill.PART_OF_BANK, 'trades_a_day': refill.TRADES_A_DAY,
        'full': refill.FULL, 'low': refill.LOW,
    })


# ---------- The odds ----------

def comes_back(game, machine=None):
    """What to expect of 100 chips, as sentences. Said for the whole of the bets, never for one evening."""
    if machine and not machine.pays_chips:
        average = (Decimal(game.returned) * machine.term('rate')).quantize(Decimal('0.01'), ROUND_DOWN)
        return (
            f'For every 100 {machine.house.coin_name} bet, about {shown_amount(average)} {machine.coin_name} come back on average. '
            'At the prices that this machine goes by, that is less than was bet, so you lose in the long run.'
        )
    if game.returned_note.startswith('of the first bet'):
        lost = 100 - Decimal(game.returned)
        return (
            f'For every 100 chips of first bets, you lose about {plain(lost)} on average with the best choices, and more with others. '
            'So you lose in the long run.'
        )
    numbers = re.sub(r'(\d+\.\d*?)0+\b', lambda found: found[1].rstrip('.'), game.returned)
    how = ' with the best choices, and fewer with others' if game.returned_note else ''
    return f'Out of every 100 chips bet, about {numbers} come back on average{how}. So you lose in the long run.'


def _why_at(machine, highest):
    if machine.status == Machine.STATUS_PAUSED:
        return 'It is paused, so it takes no bets.'
    if machine.status == Machine.STATUS_CLOSED:
        return 'It is closed, because its pool can\'t pay the biggest win any more. It opens again once it is refilled.'
    if highest >= machine.term('max_bet'):
        return 'That is the limit of this machine. Its pool could pay more.'
    most = shown_amount(Decimal(BY_SLUG[machine.game].most_paid) * machine.term('rate'))
    return (
        f'The biggest win is {most} {machine.coin_name} for each {machine.house.coin_name} you bet, and there are '
        f'{shown_amount(coins(machine.pool_sats))} {machine.coin_name} in the pool. A bet is only taken when the pool can pay that win.'
    )


def _why(house, game, highest):
    risk = f'{plain(house.rules["risk_percent"])}% of the bank'
    if highest and highest >= house.rules['max_bet']:
        return 'That is the limit of this casino for every bet.'
    return (
        f'One round can win at most {risk}, and here it can win {shown_amount(game.exposure)} times the bet. '
        + ('The bank is too low for the smallest bet right now.' if not highest else 'When the bank grows, so does the highest bet.')
    )


def _past_terms(machine):
    """Every setting that a machine had before, newest first, with the time it was in use."""
    since, rows = machine.created_at, []
    for past in machine.past_terms:
        until = datetime.fromisoformat(past['until'])
        rows.append({'since': since, 'until': until, **{name: Decimal(value) for name, value in past['terms'].items()}})
        since = until
    return rows[::-1], since


def _machine_odds(machine):
    game, highest = BY_SLUG[machine.game], coins(play.highest_at(machine)) if machine.status == Machine.STATUS_OPEN else Decimal(0)
    past, since = _past_terms(machine)
    return {
        **about(game, machine), 'machine': machine, 'anchor': f'machine-{machine.pk}', 'name': machine.title, 'back': comes_back(game, machine),
        'highest': highest, 'why': _why_at(machine, highest), 'least': machine.term('min_bet'), 'most': machine.term('max_bet'),
        'rate': machine.term('rate'), 'biggest': Decimal(game.most_paid) * machine.term('rate') * machine.term('min_bet'),
        'pool': coins(machine.pool_sats), 'past': past, 'since': since,
    }


@require_GET
@never_cache
@practice_view
def odds(request, house_id):
    house = _house(house_id)
    risk, games = play.at_risk(house), []
    for game in play.games_of(house):
        highest = coins(play.highest_bet(house, game, risk))
        games.append({
            **about(game), 'anchor': f'game-{game.slug}', 'name': game.name, 'back': comes_back(game), 'highest': highest,
            'why': _why(house, game, highest), 'least': house.rules['min_bet'], 'most': house.rules['max_bet'],
        })
    shown = Q(status__in=(Machine.STATUS_OPEN, Machine.STATUS_PAUSED)) | Q(status=Machine.STATUS_CLOSED, ran_empty=True)
    return render(request, 'lucky/odds.html', {
        **_bar(house, _seat(house, request.user), 'odds'), 'jackpot': _jackpot(house), 'games': games, 'is_paused': house.status == House.STATUS_PAUSED,
        'machines': [_machine_odds(one) for one in house.machines.filter(shown).select_related('house')],
    })


# ---------- Proofs ----------

def _names(document, house):
    """Coin -> how to call it in a proof that adds up."""
    names = {coin: bank.quibloom.coin_title(coin) for coin in {*document['start'], *document['end'], document['paid_coin']}}
    return names | {house.coin: house.coin_name, EVR: evr_name(house.network_mode)}


def _played(document, names):
    """The rounds of a proof added up for each game, and for each coin that it paid."""
    found = {}
    for book in document['books']:
        for slug, _bet, _moves, staked, paid, *other in book['rounds']:
            coin = other[0] if other else document['coin']
            row = found.setdefault((slug, coin), {'name': BY_SLUG[slug].name, 'coin': names.get(coin, coin), 'count': 0, 'staked': 0, 'paid': 0})
            row['count'] += 1
            row['staked'] += staked
            row['paid'] += paid
    return [{**row, 'staked': coins(row['staked']), 'paid': coins(row['paid'])} for row in found.values()]


def _others(document, names):
    """What changed the balances outside of the rounds, added up for each kind and coin."""
    found = Counter()
    for entry in document['other']:
        found[entry['kind'], entry.get('coin', document['coin'])] += Decimal(entry['amount'])
    return [(KIND_NAMES.get(kind, kind), names.get(coin, coin), amount) for (kind, coin), amount in found.items() if amount]


@require_GET
def proof_page(request, transfer_id):
    """Check a payout again and show what came out, for anyone. It names no player."""
    transfer = get_object_or_404(Transfer.objects.select_related('action', 'house__garden', 'house__till'), pk=transfer_id, kind=Transfer.KIND_CASH_OUT)
    house, document = transfer.house, transfer.proof
    if 'file' in request.GET:
        return JsonResponse(document, json_dumps_params={'indent': 1, 'sort_keys': True}, headers={
            'Content-Disposition': f'attachment; filename="proof-of-play-{transfer.pk}.json"',
        })
    # A proof never changes, and playing thousands of rounds again takes a moment.
    is_right, findings = cache.get_or_set(f'lucky-proof-{transfer.pk}-{transfer.proof_cid}', lambda: check_proof(document), CHECK_KEPT_SECONDS)
    names = _names(document, house) if is_right else {}
    text = json.dumps(document, indent=1, sort_keys=True)
    return render(request, 'lucky/proof.html', {
        'house': house, 'transfer': transfer, 'is_right': is_right, 'findings': [(names.get(label, label), *rest) for label, *rest in findings],
        'name': names.get(transfer.coin, transfer.coin), 'played': _played(document, names) if is_right else [],
        'others': _others(document, names) if is_right else [],
        'jackpots': [coins(sats) for book in document['books'] for _number, sats in book['jackpots'] if sats] if is_right else [],
        'evr_name': evr_name(house.network_mode), 'document': text if len(text) <= SHOWN_PROOF else '',
    })
