"""Pages for the bitcoin in a person's own wallet."""
import secrets

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.cache import cache
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_GET, require_POST

from Tome.qr import build_qr_data_uri
from User.password_check import password_required

from . import bitcoin, earnings
from .errors import LightningError
from .forms import SendBitcoinForm


def _ask(function, *args):
    """The answer, or None and why there is none."""
    try:
        return function(*args), ''
    except LightningError as exc:
        return None, str(exc)


def _require_wallet(request):
    if not bitcoin.is_available() or not hasattr(request.user, 'user_wallet'):
        raise Http404


@login_required
@never_cache
@require_GET
def card(request):
    """The balance and address on the Wallet page, which asks for them after it has loaded."""
    _require_wallet(request)
    overview, problem = _ask(bitcoin.overview, request.user)
    return render(request, 'lightning/_bitcoin_card.html', {'overview': overview, 'problem': problem})


def _summarize(request):
    sats = 'everything' if request.POST.get('everything') else f"{request.POST.get('sats', '').strip()} sats"
    if request.path == reverse('lightning_bitcoin_to_node'):
        return f'Move {sats} to the Lightning node of this site'
    return f"Send {sats} to {request.POST.get('address', '').strip()}"


def _new_form(rate, to_node=False):
    return SendBitcoinForm(
        initial={'form_id': secrets.token_hex(12), 'fee_rate': rate}, to_node=to_node, auto_id='node_%s' if to_node else 'id_%s',
    )


def _pay(request, form, function, *args):
    """Make one payment for one form, however often the browser sends it."""
    if not cache.add(f'bitcoin-form-{request.user.pk}-{form.cleaned_data["form_id"]}', True, 24 * 3600):
        messages.info(request, 'This was already sent once. See the history below.')
        return
    try:
        txid, sats = function(request.user, *args, form.cleaned_data['sats'], form.cleaned_data['fee_rate'])
    except bitcoin.PaymentUncertain as exc:
        messages.warning(request, str(exc))
    except LightningError as exc:
        messages.error(request, f'Nothing was sent. {exc}')
    else:
        messages.success(request, f'{sats:,} sats are on their way. Transaction ID: {txid}')


def _page(request, form=None, node_form=None):
    overview, problem = _ask(bitcoin.overview, request.user)
    rows, history_problem = _ask(bitcoin.history, request.user) if overview else (None, '')
    node_funds = _ask(bitcoin.node_funds, request.user)[0] if overview else None
    network = overview.network if overview else ''
    rate, fee_problem = _ask(bitcoin.current_fee_rate) if overview else (None, '')
    return render(request, 'lightning/bitcoin.html', {
        'overview': overview, 'problem': problem, 'rows': rows, 'history_problem': history_problem,
        'node_funds': node_funds, 'owed': earnings.owed() if node_funds else 0,
        'from_sales': earnings.balance(request.user), 'form': form or _new_form(rate),
        'node_form': node_form or _new_form(rate, to_node=True), 'fee_problem': fee_problem,
        'fee_rate': rate, 'usual_fee': rate and rate * bitcoin.USUAL_SIZE,
        'address_qr': build_qr_data_uri(overview.address) if overview else '',
        'faucets': bitcoin.FAUCETS.get(network, ()), 'explorer': bitcoin.EXPLORERS.get(network, ''),
    })


@login_required
@never_cache
@password_required('send this bitcoin', summarize=_summarize)
def wallet(request):
    """Address, balance, history and sending."""
    _require_wallet(request)
    if request.method != 'POST':
        return _page(request)
    form = SendBitcoinForm(request.POST)
    if not form.is_valid():
        return _page(request, form=form)
    _pay(request, form, bitcoin.send, form.cleaned_data['address'])
    return redirect('lightning_bitcoin')


@login_required
@never_cache
@require_POST
@password_required('move this bitcoin', summarize=_summarize)
def to_node(request):
    """Staff: hand bitcoin to the site's Lightning node, which opens channels with it."""
    _require_wallet(request)
    if not request.user.is_staff:
        raise Http404
    form = SendBitcoinForm(request.POST, to_node=True, auto_id='node_%s')
    if not form.is_valid():
        return _page(request, node_form=form)
    _pay(request, form, bitcoin.send_to_node)
    return redirect('lightning_bitcoin')
