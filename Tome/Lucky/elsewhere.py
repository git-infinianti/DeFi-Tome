"""Casinos of other copies of DeFi Tome, on the site where a player has their wallet, and this site's own casinos for the others.

Each copy tells about its open casinos on the relays (DeFi/shared_swaps.py). A player who picks one goes to that site with a pass
that their own site signed. There they play like everybody else. That site runs the games and holds what they bring, so they
have to trust it, and are told so. When they pay, it sends them back here with a bill. Here they see what it asks for and where it goes, and pay
from their own wallet. What they take out comes to the same wallet, with a proof that this site can check by itself.
"""
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_http_methods

from Casino.age import adults_only
from DeFi import shared_swaps
from Lightning import nostr, relays
from Practice.actions import perform, refresh_actions
from Practice.chain import EVR, PracticeError, user_party
from Practice.models import ChainAction
from Practice.page import practice_view
from Quibloom.coin import GameTransaction
from Quibloom.network import evr_name
from Settings.networks import site_network
from Tome.rpc_client import get_current_network_mode, using_network_mode
from User.password_check import password_required
from User.templatetags.site_tags import amount as shown_amount

from . import bank, guests, letters, play
from .models import House, SharedCasino, Transfer
from .proof import coins, plain

logger = logging.getLogger(__name__)

TOPIC = 'defi-tome-casino'
KIND = 'casino_elsewhere'
NOTE_FIELDS = {'v', 'network', 'number', 'title', 'url', 'pot', 'coin', 'coin_name', 'games', 'jackpot', 'chip_price', 'proof'}
# What the pot of a casino signs. The rest changes all the time, and nobody could check it.
SIGNED = ('site', 'network', 'number', 'url', 'pot', 'coin')
MAX_NOTE = 2048
MAX_OWN, MAX_FROM_ONE_SITE, MAX_CHECKS = 20, 20, 40
FORGET_AFTER = timedelta(days=90)
MAX_OUTPUTS = 60


# ---------- What this copy tells the others ----------

def _note(house):
    content = {
        'v': letters.VERSION, 'network': house.network_mode, 'number': house.pk, 'title': house.title, 'url': letters.own_place(),
        'pot': house.pot.address, 'coin': house.coin, 'coin_name': house.coin_name,
        'games': len(play.games_of(house)) + play.machines_of(house).count(), 'jackpot': plain(coins(play.jackpot(house))),
        'chip_price': plain(house.rules['chip_price']),
    }
    key = f'casino-note-proof-{house.pk}-{letters.own_place()}'
    content['proof'] = cache.get(key)
    if not content['proof']:
        signed = {'site': shared_swaps._site(), **{name: content[name] for name in SIGNED if name != 'site'}}
        content['proof'] = shared_swaps.RPC.signmessagewithprivkey(house.pot.wif, letters._statement('note', signed))
        cache.set(key, content['proof'], 24 * 3600)
    return nostr.make_event(
        shared_swaps.site_key(), shared_swaps.KIND_SWAP, json.dumps(content, separators=(',', ':')),
        [['d', f'defi-tome/casino/{house.network_mode}/{house.pk}'], ['t', TOPIC], ['client', 'defi-tome']],
    )


def own_events():
    """Notes about the casinos of this site, and what to call with the ids that arrived. Without an address of its own, nobody could come."""
    network, events, state = site_network(), [], {}
    if not letters.own_place() or not shared_swaps.can_send(network) or shared_swaps._is_resting(network):
        return events, lambda accepted: None
    with using_network_mode(network):
        for house in House.objects.here().filter(status=House.STATUS_OPEN).exclude(till=None).select_related('pot')[:MAX_OWN]:
            told = f'casino-note-told-{house.pk}'
            if cache.get(told):
                continue
            try:
                event = _note(house)
            except Exception as exc:  # The node is away, and the note goes out later.
                logger.info('Casino %s could not be shared: %s', house.pk, exc)
                continue
            events.append(event)
            state[event['id']] = told

    def arrived(accepted):
        for event_id in accepted:
            if event_id in state:
                cache.set(state[event_id], 1, shared_swaps.PUBLISH_AGAIN.total_seconds())
    return events, arrived


# ---------- What the others tell this copy ----------

def _is_amount(text):
    return isinstance(text, str) and bool(shared_swaps.PRICE.fullmatch(text)) and Decimal(text) <= shared_swaps.MAX_AMOUNT


def parse_note(text):
    """The content of a note, or None when its form is wrong."""
    try:
        note = json.loads(text) if len(text) <= MAX_NOTE else None
    except (ValueError, RecursionError):
        return None
    if not isinstance(note, dict) or set(note) != NOTE_FIELDS or note['v'] != letters.VERSION or note['network'] not in shared_swaps.NETWORKS:
        return None
    texts = ('title', 'url', 'pot', 'coin', 'coin_name', 'proof')
    if not all(isinstance(note[name], str) for name in texts) or not all(type(note[name]) is int and 0 <= note[name] < 2 ** 31 for name in ('number', 'games')):
        return None
    if (
        not 1 <= len(note['title']) <= 60 or not note['title'].isprintable() or not 1 <= len(note['coin_name']) <= 32 or not note['coin_name'].isprintable()
        or letters.clean_place(note['url']) != note['url'] or not letters.ADDRESS.fullmatch(note['pot']) or len(note['coin']) > 32
        or note['coin'] == EVR or not shared_swaps._is_name(note['coin']) or not _is_amount(note['jackpot']) or not _is_amount(note['chip_price'])
    ):
        return None
    return note


def remember(events):
    """Keep the newest note about each casino elsewhere, when its pot has signed it."""
    now, network, seen, checks = time.time(), site_network(), set(), 0
    for event in events:  # Newest first.
        if event['pubkey'] == shared_swaps._site() or event['created_at'] > now + 600:
            continue
        note = parse_note(event['content'])
        if note is None or note['network'] != network or note['url'] == letters.own_place() or (event['pubkey'], note['number']) in seen:
            continue
        seen.add((event['pubkey'], note['number']))
        at = datetime.fromtimestamp(event['created_at'], tz=UTC)
        mine = Q(site=event['pubkey'], network_mode=network, number=note['number'])
        known = SharedCasino.objects.filter(mine).first()
        if known and known.seen_at >= at:
            continue
        fields = {name: note[name] for name in ('title', 'url', 'pot', 'coin', 'coin_name', 'games')}
        fields.update(jackpot=Decimal(note['jackpot']), chip_price=Decimal(note['chip_price']), seen_at=at)
        if known is None or (known.url, known.pot, known.coin) != (note['url'], note['pot'], note['coin']):
            if checks >= MAX_CHECKS or shared_swaps._is_resting(network):
                continue
            if known is None and SharedCasino.objects.filter(site=event['pubkey']).count() >= MAX_FROM_ONE_SITE:
                continue
            checks += 1
            signed = {'site': event['pubkey'], **{name: note[name] for name in SIGNED if name != 'site'}}
            with using_network_mode(network):
                if not letters.is_signed('note', signed, note['proof'], note['pot']):
                    continue
            # Only the owner of a pot can sign for it, and the signature names the site. So this is the same casino,
            # and its site has a new key or the casino has a new number. What people paid there stays with it.
            moved = SharedCasino.objects.filter(pot=note['pot']).exclude(mine).first()
            if moved:
                if moved.seen_at >= at or known:
                    continue
                SharedCasino.objects.filter(pk=moved.pk).update(site=event['pubkey'], network_mode=network, number=note['number'])
        SharedCasino.objects.update_or_create(site=event['pubkey'], network_mode=network, number=note['number'], defaults=fields)
    SharedCasino.objects.filter(seen_at__lt=timezone.now() - FORGET_AFTER).delete()


# ---------- For players ----------

def open_elsewhere():
    """Casinos of other copies on the network in use that told of themselves a short while ago."""
    if not relays.is_configured():
        return SharedCasino.objects.none()
    return SharedCasino.objects.filter(
        network_mode=get_current_network_mode(), seen_at__gte=timezone.now() - shared_swaps.OFFER_LIFETIME,
    )


def _payments(user, casino):
    """What this player paid there from here, newest first. back: where that site counts it."""
    found = ChainAction.objects.here().filter(user=user, kind=KIND, details__casino=casino.pk).order_by('-id')[:10]
    return [{'action': one, 'back': _back(casino, one)} for one in found]


def _back(casino, action):
    return f'{letters.door(casino.url)}/arcade/lucky/guest/paid/{action.details["token"]}/?{urlencode({"txid": action.txid})}'


@require_GET
@login_required
@never_cache
@adults_only
@practice_view
def visit(request, casino_id):
    """What there is to know before somebody goes there."""
    casino = get_object_or_404(SharedCasino, pk=casino_id, network_mode=get_current_network_mode())
    refresh_actions(request.user)
    problem = pass_ = ''
    if guests.guest_of(request.user) is None:
        try:
            party = user_party(request.user)
            pass_ = letters.sign('pass', {
                'to': casino.url, 'house': casino.number, 'network': casino.network_mode, 'address': party.change,
                'home': letters.clean_url(request.build_absolute_uri('/'), any_scheme=True), 'at': int(time.time() * 1000),
            }, party.keys[party.change])
        except PracticeError as exc:
            problem = str(exc)
    return render(request, 'lucky/elsewhere.html', {
        'casino': casino, 'door': letters.door(casino.url), 'pass': pass_, 'problem': problem, 'is_here': open_elsewhere().filter(pk=casino.pk).exists(),
        'payments': _payments(request.user, casino),
    })


def _read_bill(request):
    """The bill in a request with its casino. Raises LetterError when it isn't one that this player can pay."""
    text = request.POST.get('bill') or request.GET.get('bill') or ''
    found = {}

    def signer(content):
        # Only a casino that this site knows can ask for money, and only with the key of its pot.
        found['casino'] = SharedCasino.objects.filter(pot=str(content['pot']), network_mode=get_current_network_mode()).first()
        if found['casino'] is None:
            raise letters.LetterError('This site doesn\'t know the casino that sent you here. It may be on another network. Nothing was paid.')
        return content['pot']
    content, casino = letters.read('bill', text, guests.BILL_FIELDS, signer), found['casino']
    outputs = content['outputs']
    if not isinstance(content['token'], str) or not letters.TOKEN.fullmatch(content['token']) or not isinstance(outputs, list) or not 1 <= len(outputs) <= MAX_OUTPUTS:
        raise letters.LetterError('This bill makes no sense. Nothing was paid.')
    for output in outputs:
        if not isinstance(output, list) or len(output) != 3 or not all(isinstance(part, str) for part in output) or not letters.ADDRESS.fullmatch(output[0]) \
                or output[1] not in (EVR, casino.coin) or not _is_amount(output[2]) or not Decimal(output[2]):
            raise letters.LetterError('This bill makes no sense. Nothing was paid.')
    if content['kind'] not in (Transfer.KIND_BUY, Transfer.KIND_BRING, Transfer.KIND_FEES) or not _is_amount(content['amount']):
        raise letters.LetterError('This bill makes no sense. Nothing was paid.')
    if type(content['expires']) is not int or content['expires'] < time.time():
        raise letters.LetterError('This bill is too old. Go back to the casino and ask for a new one. Nothing was paid.')
    try:
        address = user_party(request.user).change
    except PracticeError as exc:
        raise letters.LetterError(str(exc)) from exc
    if content['address'] != address:
        raise letters.LetterError('This bill is for another wallet. Go to the casino again from the arcade here. Nothing was paid.')
    return casino, content


def _sums(content):
    """How much of each coin a bill asks for."""
    sums = {}
    for _address, coin, amount in content['outputs']:
        sums[coin] = sums.get(coin, Decimal(0)) + Decimal(amount)
    return sums


def _in_words(casino, sums):
    return ' and '.join(f'{shown_amount(amount)} {evr_name() if coin == EVR else casino.coin_name}' for coin, amount in sums.items())


def _paying(request):
    try:
        casino, content = _read_bill(request)
    except (letters.LetterError, PracticeError) as exc:
        return str(exc)
    return f'{_in_words(casino, _sums(content))} from your wallet to {casino.title} at {letters.place_name(casino.url)}, plus a small network fee.'


@login_required
@require_http_methods(['GET', 'POST'])
@never_cache
@adults_only
@password_required('pay this', recent_ok=True, summarize=_paying)
@practice_view
def pay(request):
    """A bill from a casino elsewhere. Nothing is paid before the player agrees to it here, with their password."""
    try:
        casino, content = _read_bill(request)
    except letters.LetterError as exc:
        return render(request, 'lucky/bill.html', {'problem': str(exc)}, status=400)
    paid = ChainAction.objects.filter(kind=KIND, user=request.user, details__token=content['token']).exclude(status=ChainAction.STATUS_FAILED).first()
    if paid:
        return redirect(_back(casino, paid))
    sums = _sums(content)
    if request.method == 'POST':
        try:
            return redirect(_back(casino, _send(request.user, casino, content, sums)))
        except PracticeError as exc:
            messages.error(request, str(exc))
    wallet = bank.fees(House(coin=casino.coin, network_mode=casino.network_mode), request.user)
    return render(request, 'lucky/bill.html', {
        'casino': casino, 'content': content, 'bill': request.POST.get('bill') or request.GET.get('bill'), 'words': _in_words(casino, sums),
        'amount': Decimal(content['amount']), 'fee': wallet['buy'], 'evr': wallet['wallet_evr'], 'coins': wallet['wallet_coin'], 'needs_coin': casino.coin in sums,
    })


def _send(user, casino, content, sums):
    player = user_party(user)

    def send():
        build = GameTransaction(player, letters.note_of(content['token']))
        for address, coin, amount in content['outputs']:
            build.move(player, address, coin, Decimal(amount))

        def record(action):
            if ChainAction.objects.filter(kind=KIND, details__token=content['token']).exclude(pk=action.pk).exclude(status=ChainAction.STATUS_FAILED).exists():
                raise PracticeError('This bill was paid already.')
        return perform(
            user, KIND, f'Paid {_in_words(casino, sums)} to {casino.title} at {letters.place_name(casino.url)}', build,
            details={'casino': casino.pk, 'token': content['token'], 'evr': plain(sums.get(EVR, Decimal(0)))}, record=record,
        )
    return bank._spending(user, sums[EVR], send) if EVR in sums else send()

