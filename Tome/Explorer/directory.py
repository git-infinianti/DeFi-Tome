"""The list of all assets on the network, kept in memory.

The node can list assets only in its own order, by length of name, a stretch at a time. Sorting by name,
size or age, filtering by kind and suggesting names while someone types need the whole list. It is read
in the background once it is a few minutes old, and visitors see the previous one meanwhile.
"""
import threading
import time

from Tome.rpc_client import get_active_network_mode, using_network_mode

from . import chain
from .names import KINDS, kind_of

FRESH_SECONDS = 300
RETRY_SECONDS = 30
CHUNK = 5000

_lists = {}
_loading = {}
_guard = threading.Lock()

SORTS = {
    'new': ('Newest first', lambda asset: (-asset['height'], asset['name'])),
    'name': ('By name', lambda asset: asset['name'].lstrip('#$')),
    'most': ('Most units first', lambda asset: (-asset['sats'], asset['name'])),
}


def _read_all():
    found, start = [], 0
    while True:
        answer = chain.ask('listassets', '*', True, CHUNK, start)
        if not isinstance(answer, dict):
            break
        for name, data in answer.items():
            if not isinstance(data, dict):
                continue
            found.append({
                'name': name, 'sats': chain.to_sats(data.get('amount')), 'units': data.get('units', 0),
                'reissuable': bool(data.get('reissuable')), 'file': data.get('ipfs_hash') or '',
                'height': data.get('block_height') or 0, 'kind': kind_of(name)['slug'],
            })
        if len(answer) < CHUNK:
            break
        start += CHUNK
    counts = {kind['slug']: 0 for kind in KINDS.values()}
    for asset in found:
        counts[asset['kind']] += 1
    return {'assets': found, 'counts': counts, 'by_name': {asset['name']: asset for asset in found}, 'sorted': {}}


def _load(network):
    try:
        with using_network_mode(network):
            answer = _read_all()
        _lists[network] = {**answer, 'read_at': time.monotonic()}
    except Exception as exc:
        if network in _lists:
            # Keep showing the older list, and try again a little later.
            _lists[network]['read_at'] = time.monotonic() - FRESH_SECONDS + RETRY_SECONDS
        else:
            raise exc
    finally:
        with _guard:
            _loading.pop(network, None)


def _load_quietly(network):
    try:
        _load(network)
    except Exception:
        pass  # The next visitor asks again and is told why.


def forget():
    _lists.clear()


def all_assets():
    """The whole list. Only the very first visitor waits for it."""
    network = get_active_network_mode()
    known = _lists.get(network)
    if known is None:
        with _guard:
            lock = _loading.setdefault(network, threading.Lock())
        with lock:
            if network not in _lists:
                _load(network)
        return _lists[network]
    if time.monotonic() - known['read_at'] > FRESH_SECONDS:
        with _guard:
            if network not in _loading:
                _loading[network] = threading.Lock()
                threading.Thread(target=_load_quietly, args=(network,), daemon=True).start()
    return known


def newest(count):
    return browse(sort='new')[:count]


def browse(text='', kind='', sort='new'):
    """Assets that match, in the chosen order."""
    known = all_assets()
    sort = sort if sort in SORTS else 'new'
    if sort not in known['sorted']:
        known['sorted'][sort] = sorted(known['assets'], key=SORTS[sort][1])
    wanted = text.strip().upper()
    return [
        asset for asset in known['sorted'][sort]
        if (not kind or asset['kind'] == kind) and (not wanted or wanted in asset['name'].upper())
    ]


def suggest(text, count=8):
    """Names for what someone has typed so far: those that start with it first, short ones before long ones."""
    wanted = text.strip().upper()
    if not wanted:
        return []
    found = browse(wanted, sort='name')
    return [asset['name'] for asset in sorted(
        found, key=lambda asset: (not asset['name'].upper().lstrip('#$').startswith(wanted), len(asset['name']), asset['name']),
    )[:count]]


def exact(text):
    """The real spelling of a name typed in any case, or ''. Only a unique asset's tag can have small letters."""
    wanted = text.strip().upper()
    names = [asset['name'] for asset in all_assets()['assets'] if asset['name'].upper() == wanted]
    return text.strip() if text.strip() in names else (names[0] if names else '')


def family(name):
    """What was made under a name: its sub assets, unique assets, channels and restricted twin."""
    root = name.rstrip('!')
    own = [
        asset for asset in browse(sort='name')
        if asset['name'] != name and (asset['name'].startswith((f'{root}/', f'{root}#', f'{root}~')) or asset['name'] == f'${root}')
    ]
    return own
