"""The public page of the money record (ledger.py): anybody can see what the site's admins did with money."""
from django.core.paginator import Paginator
from django.db.models import Sum
from django.http import JsonResponse
from django.shortcuts import render

from Tome.rpc_client import get_current_network_mode

from . import ledger
from .models import LedgerEntry

PER_PAGE = 50


def _entries():
    return LedgerEntry.objects.here().select_related('action')


def money(request):
    entries = _entries()
    kind = request.GET.get('kind')
    shown = entries.filter(kind=kind) if kind in dict(LedgerEntry.KIND_CHOICES) else entries
    page = Paginator(shown.order_by('-number'), PER_PAGE).get_page(request.GET.get('page'))
    # All quib games on one page: per coin what was made, destroyed and is in circulation, and the Quibery rate beside it.
    from Quibery import money as quib_money
    summary = quib_money.summary()
    coins = summary['coins']
    lines, last = ledger.head()
    return render(request, 'chain/money.html', {
        'page_obj': page, 'rows': [ledger.as_data(entry) for entry in page], 'coins': coins, 'lines': lines, 'head': last,
        'kind': kind if kind in dict(LedgerEntry.KIND_CHOICES) else '', 'kinds': LedgerEntry.KIND_CHOICES,
        'broken_at': ledger.check(entries.order_by('number')), 'town_burns': _town_burns(),
        'rule_changes': entries.filter(kind=ledger.RULE).count(), 'quibery': summary,
    })


def money_json(request):
    """The whole record of this network, oldest first, to check without the site. ?after=N for the lines after N."""
    try:
        after = max(0, int(request.GET.get('after', 0)))
    except ValueError:
        after = 0
    entries = _entries().filter(number__gt=after).order_by('number')[:1000]
    return JsonResponse({
        'record': ledger.TITLE, 'version': ledger.VERSION, 'network': get_current_network_mode(),
        'lines': [ledger.as_data(entry) for entry in entries],
    }, json_dumps_params={'ensure_ascii': False})


def _town_burns():
    """Coins destroyed inside Quib Frontier towns. They lie in the town's pot under 'burned', where nothing can move them."""
    from Frontier.burning import BURNED
    from Frontier.models import COIN, Account
    rows = Account.objects.filter(
        land__network_mode=get_current_network_mode(), owner=BURNED, unit=COIN, sats__gt=0,
    ).values('land__pk', 'land__title').annotate(sats=Sum('sats')).order_by('land__title')
    return [{'town': row['land__title'], 'pk': row['land__pk'], 'amount': ledger.Decimal(row['sats']) / 100_000_000} for row in rows]
