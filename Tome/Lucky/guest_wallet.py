"""Guests from another copy of DeFi Tome in every game of this arcade, on the site that runs the games.

Lucky/guests.py lets people into a casino, which keeps books of what they have. Quibloom moves real coins and one-of-a-kind
assets for each step, and a town takes them in and out at its wharf, so both need a wallet. A guest gets one here: this site holds its keys, as a casino holds chips. They
fill it from their own wallet, on their own site, and everything in it can only be spent in the games or go home to their address.

Their own site has to know that a request for coins comes from the site that the player went to. It puts a secret, the
ticket, in the pass. The request carries a code that only someone with the ticket can make (see letters.py).
"""
import re
import secrets
from decimal import Decimal
from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_POST

from Casino.models import SharedGame
from Frontier.models import Land, Ware
from Listings.dec_service import _ensure_external_address, _ensure_wallet
from Poker.models import PokerTable
from Practice.actions import perform
from Practice.chain import (
    EVR,
    MAX_INPUTS_PER_COIN,
    AtomicTransaction,
    Party,
    PracticeError,
    balance,
    call,
    parse_amount,
    spendable_outputs,
    to_amount,
    user_addresses,
    user_party,
)
from Practice.page import announce, attempt, practice_view
from Quibloom import coin as quibloom
from Quibloom.models import Garden, Quib
from Quibloom.network import evr_name
from Tome.rpc_client import get_current_network_mode
from User.templatetags.site_tags import amount as shown_amount

from . import guests, letters
from .proof import plain

PASS_FIELDS = ('to', 'game', 'network', 'address', 'home', 'at', 'ticket')
KIND_WALLET = 'wallet'  # a pass for no game: only to get at what lies here
USUAL_EVR = 10  # what the form suggests: a quib and some days of upkeep


# ---------- Coming in ----------

def _place(game):
    """The page of the game that a pass names. A game that closed leads to the wallet, where things may still lie."""
    if not isinstance(game, list) or len(game) != 2 or type(game[1]) is not int or not isinstance(game[0], str):
        raise letters.LetterError('This link does not say which game it is for.')
    kind, number = game
    if kind == SharedGame.QUIBLOOM:
        found = Garden.objects.here().filter(pk=number, status__in=(Garden.STATUS_OPEN, Garden.STATUS_PAUSED)).first()
        if found:
            return found.title, reverse('quibloom', args=[found.pk])
    elif kind == SharedGame.HOLDEM:
        found = PokerTable.objects.filter(pk=number, network_mode=get_current_network_mode(), house__isnull=False).select_related('house').first()
        if found:
            return found.name, f'{reverse("lucky", args=[found.house_id])}?at=table-{found.pk}'
    elif kind == SharedGame.FRONTIER:
        found = Land.objects.here().filter(pk=number, status__in=(Land.STATUS_OPEN, Land.STATUS_PAUSED)).first()
        if found:
            return found.title, reverse('frontier', args=[found.pk])
    elif kind != KIND_WALLET:
        raise letters.LetterError('This link does not say which game it is for.')
    return 'Your guest wallet', reverse('arcade_guest_wallet')


def _read_pass(request):
    content = letters.read('arcade pass', request.POST.get('pass', ''), PASS_FIELDS, lambda one: one['address'])
    guests.check_pass(content)
    if not isinstance(content['ticket'], str) or not letters.TICKET.fullmatch(content['ticket']):
        raise letters.LetterError('This link is damaged or incomplete. Go back and try again.')
    return content, _place(content['game'])


def _refused(request, exc):
    return render(request, 'lucky/arrive.html', {'title': 'Arcade', 'problem': str(exc)}, status=400)


@csrf_exempt
@require_POST
@never_cache
def arrive(request):
    """A player comes from their own site. Nothing changes yet: another page could have sent them here."""
    try:
        content, (title, _url) = _read_pass(request)
    except letters.LetterError as exc:
        return _refused(request, exc)
    return render(request, 'lucky/arrive.html', {
        'title': title, 'action': reverse('arcade_guest_in'), 'pass': request.POST['pass'], 'address': content['address'],
        'home': content['home'], 'has_wallet': True,
    })


@csrf_protect
@require_POST
@never_cache
def come_in(request):
    try:
        content, (_title, url) = _read_pass(request)
        guest = guests._account(content)
    except letters.LetterError as exc:
        return _refused(request, exc)
    guests.sign_in(request, guest, url)
    request.session[guests.TICKET_KEY] = content['ticket']
    ensure_wallet(guest)
    return redirect(url)


def ensure_wallet(guest):
    """The wallet of a guest on this site, with keys of its own."""
    wallet = _ensure_wallet(guest.user)
    if not wallet.addresses.filter(network_mode=guest.network_mode).exists():
        _ensure_external_address(wallet, guest.network_mode, 0)
    guest.user.user_wallet = wallet
    return wallet


# ---------- The wallet ----------

def _for_guests(view):
    @wraps(view)
    def wrapped(request):
        guest = guests.guest_of(request.user)
        if guest is None:
            raise Http404
        try:
            guests.require_here(request.user)
        except PracticeError as exc:
            messages.error(request, str(exc))
            return redirect('dec_poker_lobby')
        ensure_wallet(guest)
        return view(request, guest)
    return never_cache(login_required(practice_view(wrapped)))


def _coins_at(addresses):
    """name -> amount of all assets at some addresses."""
    found = {}
    for address in addresses:
        for name, amount in (call('listassetbalancesbyaddress', address) or {}).items():
            found[name] = found.get(name, Decimal(0)) + Decimal(str(amount))
    return found


def _describe(coins):
    """What a guest reads about assets: the name of a quib with its picture, or that of a coin."""
    quibs = {one.asset: one for one in Quib.objects.filter(asset__in=[name for name in coins if '#' in name])}
    return [
        {'coin': name, 'amount': amount, 'plain': plain(amount), 'quib': quibs.get(name), 'is_single': '#' in name}
        for name, amount in sorted(coins.items()) if amount > 0
    ]


def _wanted_here(names):
    """Those of the assets in somebody's own wallet that are of use in the games here."""
    network = get_current_network_mode()
    coins = set(Garden.objects.filter(network_mode=network, status=Garden.STATUS_OPEN).exclude(coin=EVR).values_list('coin', flat=True))
    coins |= set(Ware.objects.filter(land__network_mode=network, land__status=Land.STATUS_OPEN).values_list('asset', flat=True))
    return coins | set(Quib.objects.filter(garden__network_mode=network, status=Quib.STATUS_OUT, asset__in=names).values_list('asset', flat=True))


def _all_evr(addresses):
    """All EVR that can go in one payment, and the network fee that has to come out of it."""
    outputs = spendable_outputs(addresses, EVR)[:MAX_INPUTS_PER_COIN]
    fee = quibloom.fee_for(quibloom.INPUT_BYTES * (len(outputs) + 1) + 320)
    return max(to_amount(sum(one.sats for one in outputs)) - fee, Decimal(0))


@require_GET
@_for_guests
def wallet(request, guest):
    context = {'guest': guest, 'usual': USUAL_EVR, 'can_ask': bool(request.session.get(guests.TICKET_KEY)), 'evr': None}
    try:
        addresses = user_addresses(request.user)
        at_home = _coins_at([guest.address])
        useful = _wanted_here(at_home)
        context.update(
            evr=balance(addresses, EVR), here=_describe(_coins_at(addresses)),
            at_home=_describe({name: amount for name, amount in at_home.items() if name in useful}),
        )
    except PracticeError as exc:
        context['problem'] = str(exc)
    place = request.session.get(guests.SESSION_KEY)
    return render(request, 'lucky/guest_wallet.html', {
        **context, 'back': place if isinstance(place, str) and place != reverse('arcade_guest_wallet') else '',
    })


@require_POST
@_for_guests
def ask(request, guest):
    """Send the browser home with a request for coins. Nothing is paid before they agree to it there."""
    ticket = request.session.get(guests.TICKET_KEY)
    if not ticket:
        messages.error(request, f'Open the game again from the arcade at {guest.home}. Then you can add things here.')
        return redirect('arcade_guest_wallet')

    def letter():
        name = request.POST.get('coin') or EVR
        amount = parse_amount(request.POST.get('amount', ''), name)
        return letters.sign_with_ticket(ticket, {
            'address': guest.address, 'network': guest.network_mode, 'to': user_party(request.user).change, 'coin': name,
            'amount': plain(amount), 'token': secrets.token_hex(16),
        })
    text = attempt(request, letter)
    if text is None:
        return redirect('arcade_guest_wallet')
    return redirect(f'{guest.home}/arcade/elsewhere/fill/?{urlencode({"letter": text})}')


@require_POST
@_for_guests
def send_home(request, guest):
    """From the wallet here to the address that the guest came with, and nowhere else."""
    name, typed = request.POST.get('coin') or EVR, request.POST.get('amount', '').strip()

    def send():
        player = user_party(request.user)
        most = _all_evr(player.addresses) if name == EVR else balance(player.addresses, name)
        if most <= 0:
            raise PracticeError(f'There is no {evr_name() if name == EVR else name} here that could be sent.')
        amount = parse_amount(typed, name) if typed else most
        if name == EVR and amount == most:
            # What the fee leaves over goes home too, instead of staying here as change.
            player = Party(keys=player.keys, change=guest.address)
        build = AtomicTransaction(player)
        build.move(player, guest.address, name, amount)
        return amount, perform(request.user, 'guest_home', f'Sent {plain(amount)} {name} home from the arcade', build)
    sent = attempt(request, send)
    if sent:
        amount, action = sent
        announce(request, action, f'{shown_amount(amount)} {evr_name() if name == EVR else name} is on the way to your own wallet.')
    return redirect('arcade_guest_wallet')


@require_GET
@_for_guests
def filled(request, guest):
    """Back from their own site, after they paid there."""
    if re.fullmatch('[0-9a-f]{64}', request.GET.get('txid', '')):
        messages.success(request, 'It is on the way. You can use it here once it is in a block, in about a minute.')
    return redirect('arcade_guest_wallet')
