"""Players who come from another copy of DeFi Tome, on the site that runs the casino.

They have an account here that holds only their address on the network. It has no password and no wallet, and they get into
it with a pass: a note that their own site signs with the key of that address. What they pay, they pay on their own site. This
site writes them a bill for it and counts the payment once the network has it. What they take out goes to their address.

A payment out has a network fee, which players pay themselves. As this site can't use their wallet, guests set a little
EVR aside with what they pay in. It lies at the till like a won jackpot does, and they can take out what is left.
"""
import logging
import re
import secrets
import time
from datetime import timedelta
from decimal import ROUND_UP, Decimal
from urllib.parse import urlencode

from django.contrib import messages
from django.contrib.auth import get_user_model, login
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.core.exceptions import PermissionDenied
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.http import require_GET, require_POST

from Practice.actions import undo_for
from Practice.chain import EVR, Party, PracticeError, call, parse_amount, spendable_outputs, to_sats
from Practice.models import ChainAction
from Practice.page import practice_view
from Quibloom import coin as quibloom
from Quibloom.network import evr_name
from Tome.rpc_client import get_current_network_mode
from User.templatetags.site_tags import amount as shown_amount
from Wallet.rpc import TRANSACTION_FOUND, lookup_transaction

from . import bank, letters, play
from .models import Bill, Entry, Guest, House, Transfer
from .proof import coins, plain

logger = logging.getLogger(__name__)

# The casino where a guest came in, or the address of another game.
SESSION_KEY = 'casino_guest'
TICKET_KEY = 'casino_guest_ticket'
PASS_FIELDS = ('to', 'house', 'network', 'address', 'home', 'at')
BILL_FIELDS = ('pot', 'network', 'address', 'token', 'kind', 'amount', 'outputs', 'expires')
PASS_LIFETIME = timedelta(minutes=10)
BILL_LIFETIME = timedelta(hours=1)
# So much EVR a guest keeps here for network fees. A bill asks for what is missing.
KEPT_FOR_FEES = Decimal('0.1')
# The part of the bank that one bill can sell, because nothing is set aside for a bill that is not paid yet.
PART_OF_BANK = 100
MAX_OPEN_BILLS = 5


def guest_of(user):
    """The Guest that an account belongs to, or None for an account of this site."""
    return getattr(user, 'casino_guest', None) if user.is_authenticated else None


def require_here(user):
    """A guest whose address is on the network in use. The whole site can move to the other one while they are signed in."""
    guest = guest_of(user)
    if guest and guest.network_mode != get_current_network_mode():
        raise PracticeError('This site is on the other network now. Come in again from your own site.')
    return guest


# ---------- Coming in ----------

def read_pass(text, house):
    """Check a pass for this casino. Returns its content."""
    content = letters.read('pass', text, PASS_FIELDS, lambda one: one['address'])
    check_pass(content)
    if content['house'] != house.pk:
        raise letters.LetterError('This link is for another casino.')
    return content


def check_pass(content):
    """What every pass must say, for a casino or for another game (guest_wallet.py)."""
    now = time.time() * 1000
    # Another site that got a pass can't use it here, because it names where it is for.
    if not content['to'] or content['to'] not in (letters.own_url(), letters.own_place()):
        raise letters.LetterError('This link is for another site.')
    if content['network'] != get_current_network_mode():
        raise letters.LetterError('Your site and this one are on different networks right now.')
    if letters.clean_url(content['home'], any_scheme=True) != content['home']:
        raise letters.LetterError('This link does not say which site you come from.')
    if type(content['at']) is not int or not now - PASS_LIFETIME.total_seconds() * 1000 < content['at'] < now + 120_000:
        raise letters.LetterError('This link is too old. Go back to your site and start again.')


def _account(content):
    """The guest of a pass, made when they come for the first time. Each pass works once."""
    User = get_user_model()
    with transaction.atomic():
        guest = Guest.objects.select_for_update().filter(network_mode=content['network'], address=content['address']).first()
        if guest is None:
            name = f'guest_{content["address"][-8:]}'
            if User.objects.filter(username__iexact=name).exists():
                name = f'guest_{content["address"]}'
            user = User(username=name)
            user.set_unusable_password()
            user.save()
            guest = Guest(user=user, network_mode=content['network'], address=content['address'])
        if guest.last_pass >= content['at']:
            raise letters.LetterError('This link was used already. Go back to your site and start again.')
        guest.last_pass, guest.home = content['at'], content['home']
        guest.save()
    return guest


def sign_in(request, guest, place):
    login(request, guest.user, backend='django.contrib.auth.backends.ModelBackend')
    request.session[SESSION_KEY] = place
    if getattr(request, 'over', None):
        # Only the site that they came through can go on with this.
        from .over import CAME_KEY
        request.session[CAME_KEY] = request.over


def _house_for_guests(house_id):
    return get_object_or_404(House.objects.here().filter(status__in=(House.STATUS_OPEN, House.STATUS_PAUSED)), pk=house_id)


@csrf_exempt
@require_POST
@never_cache
def arrive(request, house_id):
    """A player comes from their own site. Nothing changes yet: another page could have sent them here."""
    house = _house_for_guests(house_id)
    try:
        content = read_pass(request.POST.get('pass', ''), house)
    except letters.LetterError as exc:
        return render(request, 'lucky/arrive.html', {'title': house.title, 'problem': str(exc)}, status=400)
    return render(request, 'lucky/arrive.html', {
        'title': house.title, 'action': reverse('lucky_guest_in', args=[house.pk]), 'pass': request.POST['pass'], 'address': content['address'], 'home': content['home'],
    })


@csrf_protect
@require_POST
@never_cache
def come_in(request, house_id):
    house = _house_for_guests(house_id)
    try:
        guest = _account(read_pass(request.POST.get('pass', ''), house))
    except letters.LetterError as exc:
        return render(request, 'lucky/arrive.html', {'title': house.title, 'problem': str(exc)}, status=400)
    sign_in(request, guest, house.pk)
    return redirect('lucky', house.pk)


class GuestMiddleware:
    """Guests only get to the games. Every other page of the site is made for people with an account here."""

    OPEN = re.compile(r'/(arcade/(?!quibloom/manage/|frontier/manage/|exchange/|dealer/|admin/|elsewhere/|over/|lucky/manage/)|static/|explorer/|user/logout/)')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if hasattr(request, 'session'):
            from .over import may_come
            if not may_come(request):
                raise PermissionDenied
        place = request.session.get(SESSION_KEY) if hasattr(request, 'session') else None
        if not place or not request.user.is_authenticated:
            return self.get_response(request)
        guest = guest_of(request.user)
        if guest and request.path.startswith('/wallet/'):
            # The pages of the games send people there to get EVR.
            return redirect('arcade_guest_wallet')
        if not self.OPEN.match(request.path):
            messages.info(request, 'As a guest you can only use the games here. Everything else is on your own site.')
            return redirect(place) if isinstance(place, str) else redirect('lucky', place)
        if guest and request.path.startswith(('/arcade/quibloom/', '/arcade/frontier/')) and guest.network_mode == get_current_network_mode():
            # Also for someone who came in at a casino and goes on to their quib or to a town.
            from .guest_wallet import ensure_wallet
            ensure_wallet(guest)
        return self.get_response(request)


# ---------- Paying in, on their own site ----------

def _missing_fees(seat):
    """EVR to set aside with the next payment, so that there is enough to take things out."""
    purse = seat.purses.filter(coin=EVR).first()
    missing = KEPT_FOR_FEES - (coins(purse.balance_sats) if purse else 0)
    return max(missing.quantize(Decimal('0.001'), ROUND_UP), bank.LEAST_EVR) if missing > 0 else Decimal(0)


def write_bill(house, user, kind, amount=None):
    """Ask a guest to pay for chips (Transfer.KIND_BUY), bring some, or set EVR aside for fees. Returns the Bill."""
    require_here(user)
    bank._require_open(house)
    if house.till_id is None:
        raise PracticeError('This casino can\'t take payments from other sites.')
    bank._check_may_bet(user)
    seat = play.seat_of(house, user)
    if seat.bills.filter(transfer=None, expires_at__gt=timezone.now()).count() >= MAX_OPEN_BILLS:
        raise PracticeError('You have several payments that you did not make yet. Make one of them, or wait an hour.')
    evr, shares, fees = Decimal(0), {}, _missing_fees(seat)
    outputs = {}

    def pay(address, coin, sum_):
        if sum_:
            outputs[address, coin] = outputs.get((address, coin), Decimal(0)) + sum_
    if kind == Transfer.KIND_FEES:
        amount = fees = KEPT_FOR_FEES
    else:
        amount = parse_amount(amount, house.coin)
    if kind == Transfer.KIND_BUY:
        if not house.sells_chips:
            raise PracticeError('This casino doesn\'t sell chips.')
        most = quibloom._round_down(coins(max(house.bank_sats - play.at_risk(house), 0)) / PART_OF_BANK, house.units)
        if amount > most:
            raise PracticeError(f'Players from other sites can buy at most {plain(most)} {house.coin_name} at once here.')
        evr = bank.evr_for(house, amount)
        shares = bank.split_sale(evr)
        for address, share in shares.items():
            pay(address, EVR, share)
        pay(house.till.address, EVR, evr - sum(shares.values()))
    elif kind == Transfer.KIND_BRING:
        pay(house.pot.address, house.coin, amount)
    pay(house.till.address, EVR, fees)

    def save():
        return Bill.objects.create(
            token=secrets.token_hex(16), seat=seat, kind=kind, amount=amount, evr=evr, to_admins_sats=to_sats(sum(shares.values())),
            fees_sats=to_sats(fees), outputs=[[address, coin, plain(sum_)] for (address, coin), sum_ in outputs.items()],
            expires_at=timezone.now() + BILL_LIFETIME,
        )
    return bank._spending(user, evr, save) if evr else save()


def letter_of(bill):
    """The bill as the guest's own site reads it, signed by the pot of the casino."""
    house, guest = bill.seat.house, bill.seat.user.casino_guest
    return letters.sign('bill', {
        'pot': house.pot.address, 'network': house.network_mode, 'address': guest.address, 'token': bill.token, 'kind': bill.kind,
        'amount': plain(bill.amount), 'outputs': bill.outputs, 'expires': int(bill.expires_at.timestamp()),
    }, house.pot.wif)


def send_to_pay(house, user, kind, amount=None):
    """Where the browser of a guest goes to pay."""
    bill = write_bill(house, user, kind, amount)
    return f'{user.casino_guest.home}/arcade/elsewhere/pay/?{urlencode({"bill": letter_of(bill)})}'


def claim(bill, txid):
    """Take a payment for a bill, if the network has one that says so. Returns its Transfer, or None while nobody knows it."""
    if bill.transfer_id:
        return bill.transfer
    if not re.fullmatch('[0-9a-f]{64}', txid or '') or lookup_transaction(txid) != TRANSACTION_FOUND:
        return None
    raw = call('getrawtransaction', txid)
    if not _pays(bill, call('decoderawtransaction', raw)):
        raise PracticeError('This payment is not for this bill, so it was not counted.')
    with transaction.atomic():
        house = play.lock(bill.seat.house)
        bill = Bill.objects.select_related('seat__user', 'transfer').get(pk=bill.pk)
        if bill.transfer_id:
            return bill.transfer
        if ChainAction.objects.filter(txid=txid).exists():
            raise PracticeError('This payment was counted already.')
        action = ChainAction.objects.create(
            user=bill.seat.user, kind='lucky_guest', summary=f'Paid into {house.title} from another site'[:255], txid=txid, signed_tx=raw,
            status=ChainAction.STATUS_SENT,
        )
        bill.transfer = Transfer.objects.create(
            house=house, seat=bill.seat, kind=bill.kind, coin=EVR if bill.kind == Transfer.KIND_FEES else house.coin, amount=_amount_now(bill), evr=bill.evr,
            to_admins_sats=bill.to_admins_sats, action=action,
        )
        bill.save(update_fields=['transfer'])
        return bill.transfer


def _amount_now(bill):
    """What a payment brings. An old bill can't be kept to buy chips at an old price: it brings what the EVR buys now."""
    price = bill.seat.house.rules['chip_price']
    if bill.kind != Transfer.KIND_BUY or bill.expires_at > timezone.now() or not price:
        return bill.amount
    return min(bill.amount, quibloom._round_down(bill.evr / price, bill.seat.house.units))


def _pays(bill, found):
    """Whether a transaction carries the note of a bill and brings every address at least what it asks."""
    came, notes = {}, []
    for output in found['vout']:
        script = output['scriptPubKey']
        if script.get('type') == 'nulldata':
            notes.append(script.get('hex'))
            continue
        addresses, asset = script.get('addresses') or [], script.get('asset')
        if len(addresses) != 1 or asset and script.get('type') != 'transfer_asset':
            continue
        key, sats = (addresses[0], asset['name'] if asset else EVR), to_sats(asset.get('amount', 0) if asset else output['value'])
        came[key] = came.get(key, 0) + sats
    return notes == [f'6a20{letters.note_of(bill.token)}'] and all(
        came.get((address, coin), 0) >= to_sats(amount) for address, coin, amount in bill.outputs
    )


@undo_for('lucky_guest')
def _undo_claim(action):
    """The payment never came into a block. The bill is open again, for another try."""
    Bill.objects.filter(transfer__action=action).update(transfer=None)


def can_settle(house, transfer):
    """Nothing was set aside for a guest who buys chips, so the bank must still have them when the payment is there."""
    return not (is_from_guest(transfer) and transfer.kind == Transfer.KIND_BUY) or house.bank_sats - play.at_risk(house) >= to_sats(transfer.amount)


def is_from_guest(transfer):
    return transfer.action.kind == 'lucky_guest'


def settle(house, seat, transfer):
    """What only the payment of a guest brings, for a locked casino and seat."""
    if transfer.kind == Transfer.KIND_BUY:
        house.bank_sats -= to_sats(transfer.amount)
        play.save(house, 'bank_sats')
    fees = transfer.bill.fees_sats
    if fees:
        play.add_won(seat, Entry.KIND_FEES, play.purse_of(seat, EVR, EVR, 8), fees, txid=transfer.action.txid)


@require_GET
@never_cache
@practice_view
def paid(request, token):
    """The guest's own site sends them back here with the transaction. The payment proves itself, so it can be anyone's browser."""
    if not letters.TOKEN.fullmatch(token):
        raise Http404
    bill = get_object_or_404(Bill.objects.select_related('seat__house', 'seat__user', 'transfer'), token=token)
    house = bill.seat.house
    if house.network_mode != get_current_network_mode():
        raise Http404
    try:
        transfer, problem = claim(bill, request.GET.get('txid', '')), ''
    except PracticeError as exc:
        transfer, problem = None, str(exc)
    if transfer and request.user == bill.seat.user:
        messages.success(request, 'Your payment is on its way. It counts here once it is in a block, in about a minute.')
        return redirect('lucky_cashier', house.pk)
    return render(request, 'lucky/paid.html', {'house': house, 'bill': bill, 'transfer': transfer, 'problem': problem})


@login_required
@require_POST
@practice_view
def add_fees(request, house_id):
    house = _house_for_guests(house_id)
    if guest_of(request.user) is None:
        raise Http404
    try:
        return redirect(send_to_pay(house, request.user, Transfer.KIND_FEES))
    except PracticeError as exc:
        messages.error(request, str(exc))
        return redirect('lucky_cashier', house.pk)


# ---------- Taking out ----------

def payer(house):
    """The till, which pays the network fee of a guest out of the EVR that they set aside."""
    return Party(keys={house.till.address: house.till.wif}, change=house.till.address)


def fee_for(house, coin):
    """About what taking a coin out costs. EVR lies there in many small pieces, and each of them makes a payment larger."""
    pieces = min(len(spendable_outputs([house.till.address], EVR)), 100) if coin == EVR else 3
    return quibloom.fee_for(quibloom.INPUT_BYTES * (pieces + 1) + 320).quantize(Decimal('0.0001'), ROUND_UP)


def charge(seat, fee):
    """Take a network fee out of what a locked guest has set aside."""
    purse = seat.purses.filter(coin=EVR).first()
    if purse is None or purse.balance_sats < to_sats(fee):
        raise PracticeError(
            f'Taking this out costs a network fee of {shown_amount(fee)} {evr_name(seat.house.network_mode)}, and you have less set aside for it here. '
            'Add some at the cashier first.'
        )
    purse.balance_sats -= to_sats(fee)
    play.save(purse, 'balance_sats')


def give_back(seat, fee):
    purse = play.purse_of(seat, EVR, EVR, 8)
    purse.balance_sats += to_sats(fee)
    play.save(purse, 'balance_sats')
