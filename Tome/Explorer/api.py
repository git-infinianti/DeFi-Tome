"""The explorer's data as JSON, for other programs. Read only, without a key."""
import ipaddress
import time
from functools import wraps

from django.core.cache import cache
from django.http import JsonResponse
from django.views.decorators.http import require_GET

from Tome.rpc_client import NETWORK_MAINNET, NETWORK_TESTNET, get_current_network_mode, using_network_mode
from User.templatetags.site_tags import amount

from . import chain, directory, reading, views
from .chain import ChainError, NotOnChain
from .names import kind_of

LIMIT_PER_MINUTE = 120
PER_PAGE = 50

ENDPOINTS = [
    ('/explorer/api/status/', 'The newest block, the difficulty and whether the node is up to date'),
    ('/explorer/api/block/<number or hash>/', 'A block and the IDs of its transactions'),
    ('/explorer/api/tx/<transaction ID>/', 'A transaction: what happened, who had less and more, its parts and its fee'),
    ('/explorer/api/waiting/', 'Transactions that are not in a block yet'),
    ('/explorer/api/address/<address>/?page=1&coin=EVR', 'What an address holds, and its history, 50 at a time. Leave out coin for everything'),
    ('/explorer/api/assets/?q=GOLD&kind=unique&sort=new&page=1', 'Assets, 50 at a time. kind: main, sub, unique, channel, restricted, qualifier or sub-qualifier. sort: new, name or most'),
    ('/explorer/api/asset/?name=GOLD&page=1', 'One asset and who holds it, 50 at a time. Write # in a name as %23'),
]


def _visitor(request):
    """The visitor's own address, also behind the Cloudflare tunnel, which runs on the same computer."""
    seen = request.META.get('REMOTE_ADDR', '')
    try:
        if ipaddress.ip_address(seen).is_loopback:
            return request.META.get('HTTP_CF_CONNECTING_IP', seen)
    except ValueError:
        pass
    return seen


def _too_often(request):
    key = f'explorer-api:{_visitor(request)}:{int(time.time() // 60)}'
    cache.add(key, 0, 90)
    try:
        return cache.incr(key) > LIMIT_PER_MINUTE
    except ValueError:
        return False


def data(view):
    @require_GET
    @wraps(view)
    def answer(request, *args, **kwargs):
        if _too_often(request):
            response = JsonResponse({'error': 'Too many questions. Wait a minute.'}, status=429)
            response['Retry-After'] = '60'
            return response
        network = request.GET.get('network') or get_current_network_mode()
        if network not in (NETWORK_MAINNET, NETWORK_TESTNET):
            return JsonResponse({'error': 'network must be mainnet or testnet.'}, status=400)
        with using_network_mode(network):
            try:
                found, status = {'network': network, **view(request, *args, **kwargs)}, 200
            except NotOnChain as problem:
                found, status = {'error': str(problem)}, 404
            except ChainError as problem:
                found, status = {'error': str(problem)}, 503
        response = JsonResponse(found, status=status)
        response['Access-Control-Allow-Origin'] = '*'
        return response
    return answer


def _text(sats):
    return amount(chain.to_coins(sats)).replace(',', '')


def _changes(changes):
    return {coin: _text(sats) for coin, sats in changes.items()}


@require_GET
@views.explorer_page
def guide(request):
    return views._show(request, 'explorer/api.html', {'endpoints': ENDPOINTS, 'limit': LIMIT_PER_MINUTE})


@data
def status(request):
    now = chain.status()
    return {
        'height': now['height'], 'best_block_hash': now['best_hash'], 'best_block_time': chain.block_time(now['height']),
        'difficulty': now['difficulty'], 'blocks_behind': now['behind'],
    }


@data
def block(request, reference):
    if reference.isdecimal() and len(reference) < 12:
        found = chain.block(int(reference))
    elif chain.TXID_RE.fullmatch(reference):
        found = chain.block(reference)
    else:
        raise NotOnChain('Name a block by its number or its hash.')
    keys = ('height', 'hash', 'confirmations', 'time', 'size', 'version', 'bits', 'difficulty', 'merkleroot',
            'previousblockhash', 'nextblockhash')
    return {**{key: found.get(key) for key in keys}, 'tx_count': len(found['tx']), 'tx': found['tx']}


@data
def transaction(request, txid):
    tx = reading.read(chain.transaction(txid))

    def sides(rows):
        return [{'address': row['address'], 'amounts': {part['coin']: _text(part['sats']) for part in row['amounts']}} for row in rows]
    return {
        'txid': tx['txid'], 'kind': tx['kind'], 'title': tx['title'], 'confirmations': tx['confirmations'],
        'block_height': tx['height'], 'block_hash': tx['block_hash'] or None, 'time': tx['time'], 'size': tx['size'],
        'fee': None if tx['fee'] is None else _text(tx['fee']),
        'gave': sides(tx['gave']), 'got': sides(tx['got']),
        'inputs': [
            {'coinbase': part['coinbase']} if part['coinbase'] else {
                'txid': part['txid'], 'vout': part['vout'], 'address': part['address'] or None,
                'coin': part['coin'] or None, 'amount': _text(part['sats']) if part['coin'] else None,
            } for part in tx['inputs']
        ],
        'outputs': [{
            'n': part['index'], 'address': part['address'] or None, 'coin': part['coin'], 'amount': _text(part['sats']),
            'type': part['kind'], 'message': part['message'] or None, 'note': part['note'] or None,
            'spent_txid': part['spent_in'] or None,
        } for part in tx['outputs']],
    }


@data
def waiting(request):
    found = chain.waiting()
    return {'count': len(found), 'transactions': [{'txid': txid, **details, 'fee': str(details['fee'])} for txid, details in found[:500]]}


@data
def address(request, address):
    if not chain.is_address(address):
        raise NotOnChain('This is not an address on this network.')
    balances = chain.address_balances(address)
    coin = request.GET.get('coin', '')
    page = min(views._page_number(request), chain.HISTORY_ROWS // PER_PAGE)
    rows, has_more = chain.address_history(address, [coin] if coin in balances else balances, page, PER_PAGE)
    return {
        'address': address, 'balances': _changes({coin: held['balance'] for coin, held in balances.items()}),
        'page': page, 'has_more': has_more,
        'history': [
            {'txid': row['txid'], 'height': row['height'], 'time': row['time'], 'changes': _changes(row['changes'])}
            for row in rows
        ],
    }


def _asset(entry):
    return {
        'name': entry['name'], 'kind': entry['kind'], 'amount': _text(entry['sats']), 'units': entry['units'],
        'reissuable': entry['reissuable'], 'ipfs_hash': entry['file'] or None, 'block_height': entry['height'],
    }


@data
def assets(request):
    found = directory.browse(request.GET.get('q', ''), request.GET.get('kind', ''), request.GET.get('sort', 'new'))
    page = views._page_number(request)
    return {
        'count': len(found), 'page': page, 'has_more': len(found) > page * PER_PAGE,
        'assets': [_asset(entry) for entry in found[(page - 1) * PER_PAGE:page * PER_PAGE]],
    }


@data
def asset(request):
    name = request.GET.get('name', '').strip()
    recorded = chain.asset_data(name.removesuffix('!')) if name else None
    if not recorded:
        raise NotOnChain('No asset with this name exists on this network.')
    count, held_by = chain.holders(name)
    page = views._page_number(request)
    height, moment, txid = chain.quietly(chain.asset_birth, name.removesuffix('!'), default=(None, None, None))
    return {
        'name': name, 'kind': kind_of(name)['slug'],
        'amount': '1' if name.endswith('!') else _text(chain.to_sats(recorded.get('amount'))),
        'units': recorded.get('units', 0), 'reissuable': bool(recorded.get('reissuable')),
        'ipfs_hash': recorded.get('ipfs_hash') or None, 'block_height': height, 'time': moment, 'txid': txid,
        'holder_count': count, 'page': page, 'has_more': len(held_by) > page * PER_PAGE,
        'holders': [
            {'address': address, 'amount': _text(sats)} for address, sats in held_by[(page - 1) * PER_PAGE:page * PER_PAGE]
        ],
    }
