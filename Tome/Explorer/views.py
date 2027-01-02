"""The pages of the block explorer. chain.py reads the node, reading.py puts transactions into words."""
import datetime
import time
from contextlib import nullcontext
from functools import wraps
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_GET

from Announcements.models import AnnouncementFollow
from Announcements.services import (
    LIST_LIMIT,
    announcing_asset,
    voices,
    refresh_status,
    visible_announcements,
)
from API.channel_console_service import extract_asset_ipfs_hash
from Clubs.models import Club
from Clubs.sharing import clubs_elsewhere
from Companion.models import DiscordLink
from Lightning.holdings import asset_page_context
from Media.asset_metadata import fetch_metadata_json, read_asset_metadata
from Settings.evr_price import for_request as evr_market_for_request
from Frontier.house import valuation
from Tome.qr import build_qr_data_uri
from Tome.rpc_client import (
    NETWORK_MAINNET,
    NETWORK_TESTNET,
    BroadcastBlockedError,
    get_current_network_mode,
    using_network_mode,
)
from Wallet.holder_rules import describe_rule
from Wallet.models import WalletAddress

from . import chain, directory, reading
from .chain import ChainError, IndexOff, NotOnChain, rpc_call
from .names import KINDS, kind_of

BLOCKS_PER_PAGE = 25
TRANSACTIONS_PER_PAGE = 20
ROWS_PER_PAGE = 25
PARTS_SHOWN = 100


def _other(network):
    return NETWORK_TESTNET if network == NETWORK_MAINNET else NETWORK_MAINNET


def explorer_page(view):
    """Look at ?network=testnet or mainnet when asked, and say plainly why a page can't be shown."""
    @wraps(view)
    def shown(request, *args, **kwargs):
        network = request.GET.get('network')
        if network not in (NETWORK_MAINNET, NETWORK_TESTNET):
            network = None
        with using_network_mode(network) if network else nullcontext():
            here = get_current_network_mode()
            request.explorer = {
                'network_query': f'?network={network}' if network else '',
                'network': network,
                'shown_network': here.title(),
                'is_elsewhere': here != request.site_network,
                'other_network': _other(here),
                'own_addresses': _own_addresses(request, here),
            }
            try:
                return view(request, *args, **kwargs)
            except ChainError as problem:
                return _problem(request, problem)
    return shown


def _own_addresses(request, network):
    if not request.user.is_authenticated:
        return frozenset()
    return frozenset(WalletAddress.objects.filter(
        wallet__user=request.user, network_mode=network,
    ).values_list('address', flat=True))


def _show(request, template, context, status=200):
    return render(request, template, {**request.explorer, **context}, status=status)


def _problem(request, problem, searched=''):
    missing = isinstance(problem, NotOnChain)
    return _show(request, 'explorer/problem.html', {
        'problem': str(problem), 'is_missing': missing, 'is_index': isinstance(problem, IndexOff), 'searched': searched,
        'elsewhere_url': f'{request.path}?network={request.explorer["other_network"]}' if missing and not searched else '',
    }, status=404 if missing else 503)


def _page_number(request, name='page'):
    try:
        return max(1, min(int(request.GET.get(name, 1)), 10 ** 9))
    except ValueError:
        return 1


# ---------- Front page and search ----------

def _latest_txids(count, blocks_read=40):
    """The newest payments that are in a block, looking back over a limited number of blocks."""
    def load():
        tip, found = chain.status()['height'], []
        for start in range(tip, max(-1, tip - blocks_read), -8):
            for block in chain.together(chain.block, [height for height in range(start, start - 8, -1) if height > 0]):
                found += block['tx'][1:][::-1]
            if len(found) >= count:
                break
        return found[:count]
    return chain.cached(f'latest:{count}', 10, load)


def _recent_blocks(top, count):
    blocks = chain.together(chain.block, [height for height in range(top, top - count, -1) if height >= 0])
    return [{**block, 'tx_count': len(block['tx'])} for block in blocks]


def _is_quiet(tip_time):
    """No block for an hour, while one a minute is normal: the node has probably lost the others."""
    return bool(tip_time) and time.time() - tip_time > 3600


def _own_rows(request):
    """The visitor's own latest payments."""
    own = sorted(request.explorer['own_addresses'])[:20]
    if not own:
        return []

    def load():
        rows = chain.history(own, list(chain.address_balances(*own))[:20], 4)
        for row in rows:
            row['time'] = chain.block_time(row['height'])
        return reading.add_titles(rows)
    return chain.quietly(lambda: chain.cached(f'own:{request.user.pk}', 20, load), default=[])


@require_GET
@explorer_page
def explorer(request):
    """What is happening on the network now, and a place to look anything up."""
    searched = request.GET.get('search', '').strip()
    if searched:
        return _search(request, searched)
    status = chain.status()
    waiting = chain.quietly(chain.waiting, default=[])
    latest = reading.read_many([txid for txid, _details in waiting[:3]] + _latest_txids(8))
    assets = chain.quietly(directory.all_assets)
    newest = _recent_blocks(status['height'], 6)
    return _show(request, 'explorer/index.html', {
        'status': status, 'blocks': newest, 'is_quiet': _is_quiet(newest[0]['time']), 'transactions': latest[:8],
        'waiting_count': len(waiting), 'own_rows': _own_rows(request),
        'asset_count': len(assets['assets']) if assets else None,
        'newest_assets': directory.newest(6) if assets else [],
    })


def _find(text):
    """Where a search leads: (page name, argument), or None when nothing is called that."""
    number = text.lstrip('#').replace(',', '').replace(' ', '')
    if number.isdecimal() and len(number) < 12:
        if int(number) <= chain.status()['height']:
            return 'block_detail', int(number)
        if not directory.exact(number):
            raise NotOnChain(f'Block {int(number):,} does not exist yet. The newest one is {chain.status()["height"]:,}.')
    if chain.TXID_RE.fullmatch(text):
        try:
            return 'block_detail', chain.block(text)['height']
        except NotOnChain:
            pass
        try:
            chain.transaction(text)
            return 'transaction_detail', text.lower()
        except NotOnChain:
            return None
    if chain.is_address(text):
        return 'explorer_address', text
    for name in dict.fromkeys((text, text.upper())):
        if len(name) <= 200 and chain.asset_data(name.removesuffix('!')):
            return 'explorer_asset_detail', name
    name = chain.quietly(directory.exact, text)
    return ('explorer_asset_detail', name) if name else None


def _search(request, text):
    query = request.explorer['network_query']
    try:
        found = _find(text)
        if found:
            return redirect(reverse(found[0], args=[found[1]]) + query)
        if chain.quietly(directory.browse, text, default=[]):
            return redirect(f'{reverse("explorer_assets")}{query}{"&" if query else "?"}{urlencode({'q': text})}')
    except NotOnChain as problem:
        return _problem(request, problem, searched=text)
    return _problem(request, NotOnChain(f'Nothing on {request.explorer["shown_network"]} matches this.'), searched=text)


@require_GET
@explorer_page
def suggest(request):
    """Asset names for what someone is typing in the search box."""
    return JsonResponse({'names': chain.quietly(directory.suggest, request.GET.get('q', '')[:100], default=[])})


# ---------- Blocks and transactions ----------

@require_GET
@explorer_page
def blocks(request):
    tip = chain.status()['height']
    day = request.GET.get('date', '')
    top, not_a_day = tip, False
    if day:
        try:
            moment = datetime.datetime.combine(datetime.date.fromisoformat(day), datetime.time.max, datetime.timezone.utc)
            top = chain.height_at(int(moment.timestamp()))
        except (ValueError, OverflowError):
            not_a_day = True
    pages = Paginator(range(top, -1, -1), BLOCKS_PER_PAGE)
    page = pages.get_page(_page_number(request))
    return _show(request, 'explorer/blocks.html', {
        'blocks': _recent_blocks(page.object_list[0], len(page.object_list)),
        'page_obj': page, 'day': '' if not_a_day else day, 'not_a_day': not_a_day,
    })


@require_GET
@explorer_page
def block_detail(request, height):
    block = chain.block(height)
    page = Paginator(block['tx'], TRANSACTIONS_PER_PAGE).get_page(_page_number(request))
    # Not named 'block': Django reserves that name inside template blocks.
    return _show(request, 'explorer/block_detail.html', {
        'block_info': {**block, 'tx_count': len(block['tx'])},
        'has_next_block': height < chain.status()['height'],
        'transactions': reading.read_many(page.object_list), 'page_obj': page,
    })


@require_GET
@explorer_page
def transaction_detail(request, txid):
    tx = reading.read(chain.transaction(txid, fresh=True))
    if tx['height'] is None and tx['block_hash']:
        tx['height'] = chain.quietly(lambda: chain.block(tx['block_hash'])['height'])
    return _show(request, 'explorer/transaction_detail.html', _transaction_context(tx))


def _transaction_context(tx):
    return {
        'transaction': tx, 'inputs': tx['inputs'][:PARTS_SHOWN], 'outputs': tx['outputs'][:PARTS_SHOWN],
        'gave': tx['gave'][:10], 'got': tx['got'][:10], 'parts_shown': PARTS_SHOWN,
        'output_count': len(tx['outputs']), 'more_gave': max(0, len(tx['gave']) - 10), 'more_got': max(0, len(tx['got']) - 10),
    }


@require_GET
@explorer_page
def waiting(request):
    pages = Paginator(chain.waiting(), TRANSACTIONS_PER_PAGE)
    page = pages.get_page(_page_number(request))
    details = dict(page.object_list)
    transactions = reading.read_many(details)
    for tx in transactions:
        tx['time'] = details[tx['txid']]['time']
    return _show(request, 'explorer/waiting.html', {'transactions': transactions, 'page_obj': page, 'count': pages.count})


# ---------- Addresses ----------

@require_GET
@explorer_page
def address_detail(request, address):
    if not chain.is_address(address):
        raise NotOnChain(f'This is not an address on {request.explorer["shown_network"]}. Check that all of it was copied.')
    balances = chain.address_balances(address)
    coin = request.GET.get('coin', '')
    coin = coin if coin in balances else ''
    page = min(_page_number(request), chain.HISTORY_ROWS // ROWS_PER_PAGE)
    rows, has_more = chain.address_history(address, [coin] if coin else balances, page, ROWS_PER_PAGE)
    held = [(name, held) for name, held in balances.items() if held['balance'] and name != 'EVR']
    evr = balances['EVR']
    return _show(request, 'explorer/address_detail.html', {
        'shown_address': address, 'is_own': address in request.explorer['own_addresses'],
        'burn': reading.BURNS.get(address, ''), 'evr': {**evr, 'sent': evr['received'] - evr['balance']},
        'held': held, 'coins_seen': list(balances), 'coin': coin,
        'rows': reading.add_titles(rows), 'page': page, 'has_more': has_more and page * ROWS_PER_PAGE < chain.HISTORY_ROWS,
        'reached_limit': has_more and page * ROWS_PER_PAGE >= chain.HISTORY_ROWS, 'row_limit': chain.HISTORY_ROWS,
        'waiting': reading.add_titles([
            {'txid': txid, 'changes': changes} for txid, changes in chain.quietly(chain.address_waiting, address, default={}).items()
        ][:50]) if page == 1 else [],
        'tags': _names(chain.quietly(chain.ask, 'listtagsforaddress', address)),
        'frozen': _names(chain.quietly(chain.ask, 'listaddressrestrictions', address)),
        'qr': build_qr_data_uri(address), 'coins_followed': chain.HISTORY_COINS,
    })


def _names(answer):
    return [str(name) for name in answer] if isinstance(answer, list) else []


# ---------- Assets ----------

@require_GET
@explorer_page
def assets(request):
    """Every asset on the network, to search, filter and sort."""
    text, kind, sort = (request.GET.get(key, '').strip() for key in ('q', 'kind', 'sort'))
    sort = sort if sort in directory.SORTS else 'new'
    known = directory.all_assets()
    # Control tokens come with their asset and are not listed by the node.
    kinds = [{**each, 'count': known['counts'][each['slug']]} for each in KINDS.values() if each['slug'] != 'control']
    chosen = next((each for each in kinds if each['slug'] == kind), None)
    found = directory.browse(text, chosen['slug'] if chosen else '', sort)
    page = Paginator(found, ROWS_PER_PAGE).get_page(_page_number(request))
    rows = [
        {**asset, 'time': moment, 'kind_label': kind_of(asset['name'])['label']}
        for asset, moment in zip(page.object_list, chain.together(chain.block_time, [asset['height'] for asset in page]))
    ]
    prices_by_asset = valuation.estimates([row['name'] for row in rows], get_current_network_mode(), evr_market_for_request(request))
    for row in rows:
        row['valuation'] = prices_by_asset.get(row['name'])
    return _show(request, 'explorer/assets.html', {
        'rows': rows, 'page_obj': page, 'found': len(found), 'total': len(known['assets']),
        'valuation_testnet': get_current_network_mode() == NETWORK_TESTNET,
        'text': text, 'kinds': kinds, 'chosen': chosen, 'sort': sort,
        'sorts': [(key, label) for key, (label, _key) in directory.SORTS.items()],
    })


def _announcement_context(request, asset_name):
    """What the creator announced, and what this visitor can do about it."""
    source = announcing_asset(asset_name)
    if not source:
        return {}
    network_mode = get_current_network_mode()
    refresh_status(network_mode, [source])
    signed_in = request.user.is_authenticated
    return {
        'announcing_asset': source,
        'announcements': visible_announcements(network_mode, [source])[:LIST_LIMIT],
        'can_announce': any(announcing_asset(voice) == source for voice in voices(request.user, network_mode)),
        'is_following': signed_in and AnnouncementFollow.objects.filter(
            user=request.user, network_mode=network_mode, asset_name=source,
        ).exists(),
        'discord_linked': signed_in and DiscordLink.objects.filter(user=request.user).exists(),
    }


@require_GET
@explorer_page
def asset_detail(request, asset_name):
    """What the chain records about an asset, who holds it, what its creator says, and what to do with it here.

    Trading and announcements belong to the site's own network, so they are left out on the other one.
    """
    network = get_current_network_mode()
    is_control = asset_name.endswith('!')
    main_name = asset_name.removesuffix('!')
    context = {
        'asset_name': asset_name, 'main_name': main_name, 'is_control': is_control, 'asset_kind': kind_of(asset_name),
        'site_context': not request.explorer['is_elsewhere'],
    }
    status = 200
    asset = None
    try:
        # A control token isn't recorded by itself. It exists when its asset does.
        asset = chain.asset_data(main_name)
    except NotOnChain:
        status = 404
    except ChainError as problem:
        status, context['error_message'] = 503, str(problem)
    else:
        status = 200 if asset else 404
    if status == 404:
        context['error_message'] = f'No asset named {asset_name} exists on this network.'
        context['similar'] = chain.quietly(directory.suggest, asset_name, 6, default=[])

    if asset:
        context.update({'asset': asset, **_asset_facts(request, asset_name, main_name, is_control, asset)})
        context['asset_valuation'] = valuation.estimates([asset_name], network, evr_market_for_request(request)).get(asset_name)
        context['valuation_testnet'] = network == NETWORK_TESTNET
        cid = '' if is_control else extract_asset_ipfs_hash(asset)
        context['metadata_cid'] = cid
        if cid:
            try:
                context['asset_metadata'] = read_asset_metadata(fetch_metadata_json(cid), asset_name)
            except ValueError as exc:
                context['metadata_error'] = str(exc)
    if status != 404 and not request.explorer['is_elsewhere']:
        context.update(_announcement_context(request, asset_name))
        if network == NETWORK_TESTNET:
            context.update(asset_page_context(request.user, asset_name))
    return _show(request, 'explorer/asset_detail.html', context, status=status)


def _asset_facts(request, asset_name, main_name, is_control, asset):
    """The parts that need more questions to the node. The page also works without them."""
    supply = chain.COIN if is_control else chain.to_sats(asset.get('amount'))
    count, held_by = chain.quietly(chain.holders, asset_name, default=(0, []))
    page = Paginator(held_by, 10 if 'holders' not in request.GET else ROWS_PER_PAGE).get_page(_page_number(request, 'holders'))
    height, moment, txid = chain.quietly(chain.asset_birth, main_name, default=(None, None, None))
    family = [] if is_control else chain.quietly(directory.family, main_name, default=[])
    facts = {
        'supply': supply, 'holder_count': count, 'holders_page': page, 'show_all_holders': 'holders' in request.GET,
        'holders': [
            {'address': address, 'sats': sats, 'place': page.start_index() + index,
             'share': min(100, sats * 100 / supply) if supply else 0, 'burn': reading.BURNS.get(address, '')}
            for index, (address, sats) in enumerate(page.object_list)
        ],
        'born_height': height, 'born_time': moment, 'born_txid': txid,
        'family': family[:12], 'family_count': len(family),
        'moves': chain.quietly(chain.asset_moves, asset_name, [address for address, _sats in held_by], default=[]),
    }
    parent = main_name
    for mark in ('#', '~', '/'):
        if mark in main_name.lstrip('#$'):
            parent = main_name[:main_name.rindex(mark)]
            break
    facts['parent'] = parent if parent != main_name else (main_name[1:] if main_name.startswith('$') else '')
    if main_name.startswith('$') and not is_control:
        facts['verifier'] = asset.get('verifier_string') or chain.quietly(chain.ask, 'getverifierstring', main_name)
        who = describe_rule(facts['verifier'])
        facts['who_can_hold'], facts['is_shown_here'] = who[:1].upper() + who[1:], not request.explorer['is_elsewhere']
        facts['is_frozen'] = chain.quietly(chain.ask, 'checkglobalrestriction', main_name) is True
    if main_name.startswith('#'):
        tagged = _names(chain.quietly(chain.ask, 'listaddressesfortag', main_name))
        if not request.explorer['is_elsewhere']:
            facts['club'] = next((club for club in [*Club.objects.here(), *clubs_elsewhere()] if club.badge == main_name.partition('/')[0]), None)
        facts.update({'is_tag': True, 'tagged': tagged[:50], 'tagged_count': len(tagged)})
    if not is_control and not main_name.startswith('#') and kind_of(main_name)['slug'] in ('main', 'sub'):
        controllers = chain.quietly(chain.holders, f'{main_name}!', default=(0, []))[1]
        facts['controller'] = controllers[0][0] if controllers else ''
    if not is_control:
        facts['creator_fee'] = chain.to_sats(asset.get('toll_amount') or 0)
    return facts


# ---------- The network, and tools ----------

@require_GET
@explorer_page
def network(request):
    status = chain.status()
    tip_time = chain.block_time(status['height'])
    pulse = chain.quietly(chain.pulse, default=None)
    charts = []
    if pulse and len(pulse['rows']) > 1:
        rows = pulse['rows']
        charts = [
            _chart('Payments', 'Transactions in each stretch, without the rewards for miners', rows, 'payments', lambda value: f'{value:,}'),
            _chart('Mining difficulty', 'How hard it was to add a block', rows, 'difficulty', _plain),
            _chart('Seconds between blocks', 'The network aims for 60', rows, 'block_seconds', lambda value: f'{value:,.0f}'),
        ]
    return _show(request, 'explorer/network.html', {
        'status': status, 'details': chain.network_details(), 'pulse': pulse, 'charts': charts,
        'tip_time': tip_time, 'is_quiet': _is_quiet(tip_time),
    })


def _plain(value):
    return f'{value:,.0f}' if value >= 100 else f'{value:,.2f}' if value >= 0.01 or not value else f'{value:.2g}'


def _chart(title, note, rows, key, words):
    """Columns drawn as SVG. The page adds the tooltips, and a table with the same numbers."""
    highest = max(row[key] for row in rows) or 1
    width, height, gap = 600, 150, 3
    step = width / len(rows)
    return {
        'title': title, 'note': note, 'highest': words(max(row[key] for row in rows)), 'width': width, 'height': height,
        'first': rows[0]['time'], 'last': rows[-1]['time'],
        'bars': [{
            'x': round(index * step + gap / 2, 1), 'width': round(step - gap, 1),
            'tall': round(row[key] / highest * (height - 4), 1), 'y': round(height - row[key] / highest * (height - 4), 1),
            'slot_x': round(index * step, 1), 'slot_width': round(step, 1),
            'time': row['time'], 'from_height': row['from_height'], 'height': row['height'], 'words': words(row[key]),
        } for index, row in enumerate(rows)],
    }


# A transaction on Evrmore is far smaller than this.
LONGEST_HEX = 400_000


@explorer_page
def tools(request):
    """Check a signature, or look into a signed transaction and send it. Always on the site's own network."""
    if request.method != 'POST':
        return _show(request, 'explorer/tools.html', {})
    with using_network_mode(request.site_network):
        action = request.POST.get('action')
        if action == 'verify':
            return _verify(request)
        if action in ('read', 'send'):
            return _raw_transaction(request, action == 'send')
    return redirect('explorer_tools')


def _verify(request):
    address, signature, message = (request.POST.get(key, '') for key in ('address', 'signature', 'message'))
    context = {'address': address.strip(), 'signature': signature.strip(), 'message': message}
    try:
        # A textarea sends line ends as CR LF, and the signer had only LF.
        context['is_valid'] = rpc_call('verifymessage', address.strip(), signature.strip(), message.replace('\r\n', '\n')) is True
    except Exception as exc:
        problem = chain.reason(exc)
        if isinstance(problem, NotOnChain) or '-3' in str(exc):
            context['is_valid'] = False
            context['verify_note'] = 'The address or the signature is not complete.'
        else:
            context['verify_error'] = str(problem)
    return _show(request, 'explorer/tools.html', context)


def _raw_transaction(request, send):
    raw = ''.join(request.POST.get('raw', '').split())
    context = {'raw': raw}
    try:
        if not raw or len(raw) > LONGEST_HEX or any(letter not in '0123456789abcdefABCDEF' for letter in raw):
            raise NotOnChain('')
        decoded = chain.ask('decoderawtransaction', raw)
        if not isinstance(decoded, dict) or 'vout' not in decoded:
            raise NotOnChain('')
    except NotOnChain:
        context['raw_error'] = 'This is not a complete transaction. It should be one long line of the digits 0 to 9 and letters a to f.'
        return _show(request, 'explorer/tools.html', context)
    if send and request.user.is_authenticated:
        try:
            txid = rpc_call('sendrawtransaction', raw)
            messages.success(request, 'The transaction was sent. It is waiting for the next block.')
            return redirect('transaction_detail', txid=txid)
        except BroadcastBlockedError as exc:
            context['raw_error'] = str(exc)
        except Exception as exc:
            context['raw_error'] = f'The network did not accept it: {chain.message_of(exc)}'
    return _show(request, 'explorer/tools.html', {**context, **_transaction_context(reading.read(decoded))})
