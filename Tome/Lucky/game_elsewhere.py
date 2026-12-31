"""Quibloom and Hold'em on other copies of DeFi Tome, on the site where a player has their wallet.

Casino/shared_games.py knows which games there are. A player goes to one with a pass that their wallet here signed, and
plays there like everybody else, with a guest wallet that the other site keeps (guest_wallet.py). When they want to put
something in it, that site sends them back here with a letter. It counts only when it carries the code of a ticket that this
site gave to that site, for this player. So nobody else can ask for coins with it, whatever address they claim to have.
"""
import secrets
import time
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from Casino import shared_games
from Casino.models import SharedGame
from Practice.actions import perform
from Practice.chain import EVR, AtomicTransaction, PracticeError, balance, user_addresses, user_party
from Practice.models import ChainAction
from Practice.page import practice_view
from Quibloom import coin as quibloom
from Quibloom.network import evr_name
from Tome.rpc_client import get_current_network_mode
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import guests, letters
from .elsewhere import _is_amount
from .guest_wallet import KIND_WALLET

KIND = 'arcade_fill'
SESSION_KEY = 'arcade_tickets'
MAX_TICKETS = 20
LETTER_FIELDS = ('address', 'network', 'to', 'coin', 'amount', 'token')


def _tickets(request):
    """What this player's passes said: [[ticket, address of the site, title of the game]], oldest first."""
    return request.session.get(SESSION_KEY) or []


def _pass(request, url, title, game):
    """A pass for a site, signed by the wallet of the player. Remembers its ticket."""
    party = user_party(request.user)
    # The same one for the same site, so that a letter still counts after the player looked at this page again.
    ticket = next((one[0] for one in _tickets(request) if one[1] == url), None) or secrets.token_hex(32)
    text = letters.sign('arcade pass', {
        'to': url, 'game': game, 'network': get_current_network_mode(), 'address': party.change,
        'home': letters.clean_url(request.build_absolute_uri('/'), any_scheme=True), 'at': int(time.time() * 1000), 'ticket': ticket,
    }, party.keys[party.change])
    kept = [one for one in _tickets(request) if one[1] != url]
    request.session[SESSION_KEY] = [*kept, [ticket, url, title]][-MAX_TICKETS:]
    return text


def _go_page(request, url, title, target, **more):
    pass_ = problem = ''
    if guests.guest_of(request.user) is None:
        try:
            pass_ = _pass(request, url, title, target)
        except PracticeError as exc:
            problem = str(exc)
    return render(request, 'lucky/game_elsewhere.html', {
        'url': url, 'door': letters.door(url), 'title': title, 'pass': pass_, 'problem': problem, 'sent': _sent(request.user).filter(details__url=url)[:10], **more,
    })


@require_GET
@login_required
@never_cache
@practice_view
def visit(request, site, kind, number):
    """What there is to know before somebody goes to play there."""
    # By name and not by row: each new note of a site replaces its rows.
    game = get_object_or_404(shared_games.open_elsewhere(), site=site, kind=kind, number=number)
    if not game.takes_guests:
        raise Http404
    return _go_page(request, game.url, game.title, [game.kind, game.number], game=game)


def _sent(user):
    return ChainAction.objects.here().filter(user=user, kind=KIND).exclude(status=ChainAction.STATUS_FAILED).order_by('-id')


def places(user):
    """The sites where this player put something in a guest wallet, newest first, so that they always find the way back."""
    found = {}
    for action in _sent(user)[:200]:
        found.setdefault(action.details['url'], action)
    return list(found.values())


@require_GET
@login_required
@never_cache
@practice_view
def back(request, action_id):
    """The way to a guest wallet, also when the game there is no longer listed."""
    action = get_object_or_404(_sent(request.user), pk=action_id)
    return _go_page(request, action.details['url'], 'Your guest wallet', [KIND_WALLET, 0])


# ---------- Filling the guest wallet ----------

def _read(request):
    """(content, address of the site, title of the game). Raises LetterError when it can't be agreed to."""
    known = {letters.ticket_id(ticket): (ticket, url, title) for ticket, url, title in _tickets(request)}
    text = request.POST.get('letter') or request.GET.get('letter') or ''
    content, ticket = letters.read_with_ticket(text, LETTER_FIELDS, {name: one[0] for name, one in known.items()})
    _ticket, url, title = known[letters.ticket_id(ticket)]
    if content['network'] != get_current_network_mode():
        raise letters.LetterError('That site and this one are on different networks right now. Nothing was sent.')
    if not letters.ADDRESS.fullmatch(content['to']) or not letters.TOKEN.fullmatch(content['token']) or not _is_amount(content['amount']) or not Decimal(content['amount']):
        raise letters.LetterError('This request makes no sense. Nothing was sent.')
    if len(content['coin']) > 32:
        raise letters.LetterError('This request makes no sense. Nothing was sent.')
    try:
        address = user_party(request.user).change
    except PracticeError as exc:
        raise letters.LetterError(str(exc)) from exc
    if content['address'] != address:
        raise letters.LetterError('This request is for another wallet. Open the game again from the arcade here. Nothing was sent.')
    from Wallet.views import SMALLEST_WITHDRAWAL
    if content['coin'] == EVR and Decimal(content['amount']) < SMALLEST_WITHDRAWAL:
        raise letters.LetterError(f'The smallest amount you can send is {SMALLEST_WITHDRAWAL} {evr_name()}. Nothing was sent.')
    return content, url, title


def _words(content):
    return content['coin'] if '#' in content['coin'] else f'{shown_amount(Decimal(content["amount"]))} {evr_name() if content["coin"] == EVR else content["coin"]}'


def _filling(request):
    try:
        content, url, _title = _read(request)
    except (letters.LetterError, PracticeError) as exc:
        return str(exc)
    return f'{_words(content)} from your wallet to your guest wallet at {letters.place_name(url)}, plus a small network fee.'


def _return_to(url, action):
    return f'{letters.door(url)}/arcade/guest/filled/?{urlencode({"txid": action.txid})}'


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
@password_required('send this', summarize=_filling)
@practice_view
def fill(request):
    """A request from a site where the player is a guest. Nothing is sent before they agree here, with their password."""
    try:
        content, url, title = _read(request)
    except letters.LetterError as exc:
        return render(request, 'lucky/fill.html', {'problem': str(exc)}, status=400)
    sent = _sent(request.user).filter(details__token=content['token']).first()
    if sent:
        return redirect(_return_to(url, sent))
    if request.method == 'POST':
        try:
            return redirect(_return_to(url, _send(request.user, content, url, title)))
        except PracticeError as exc:
            messages.error(request, str(exc))
    try:
        addresses = user_addresses(request.user)
        wallet = {'evr': balance(addresses, EVR), 'fee': quibloom.fee_for(600)}
    except PracticeError as exc:
        wallet = {'node_problem': str(exc)}
    return render(request, 'lucky/fill.html', {
        **wallet, 'url': url, 'title': title, 'words': _words(content), 'letter': request.POST.get('letter') or request.GET.get('letter'),
        'is_evr': content['coin'] == EVR,
    })


def _send(user, content, url, title):
    player = user_party(user)
    build = AtomicTransaction(player)
    build.move(player, content['to'], content['coin'], Decimal(content['amount']))

    def record(action):
        if _sent(user).filter(details__token=content['token']).exclude(pk=action.pk).exists():
            raise PracticeError('This was sent already.')
    return perform(
        user, KIND, f'Sent {_words(content)} to your guest wallet at {letters.place_name(url)}', build,
        details={'url': url, 'title': title, 'token': content['token'], 'to': content['to']}, record=record,
    )
