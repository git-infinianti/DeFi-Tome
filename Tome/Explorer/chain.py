"""What the explorer reads from the node, with short caching and clear reasons when it can't.

Everything comes from the site's own node of the network this thread is on.
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal, InvalidOperation

import requests
from django.core.cache import cache

from Tome.rpc_client import RPC, get_active_network_mode, using_network_mode

COIN = 10 ** 8
NO_ANSWER = 'The network could not be reached. Try again in a moment.'
TXID_RE = re.compile(r'[0-9a-fA-F]{64}')
# A block this deep doesn't change any more, for the purpose of a cache.
SETTLED_DEPTH = 60
_pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix='explorer-rpc')
_MISSING = object()


class ChainError(Exception):
    """The node could not answer. The text is fit to show to a visitor."""


class NotOnChain(ChainError):
    """The node answered: there is no such thing on this network."""


class IndexOff(ChainError):
    """The node runs without an index that this question needs."""

    def __init__(self, index):
        self.index = index
        super().__init__(
            f"This site's node can't answer this yet. Whoever runs the site has to add {index}=1 "
            'to evrmore.conf and start the node once with -reindex.'
        )


def rpc_call(method_name, *args):
    """Ask the node one thing. Tests replace this."""
    return getattr(RPC, method_name)(*args)


def message_of(exc):
    """The node's own words, without the wrapping of the client."""
    match = re.search(r"['\"]message['\"]: ?['\"](.+?)['\"][,}]", str(exc))
    return match.group(1) if match else str(exc)


def reason(exc):
    """What to tell a visitor about a failed call."""
    lowered = str(exc).lower()
    code = re.search(r"(?:code['\"]?\s*:\s*|error \()(-\d+)", lowered)
    code = int(code.group(1)) if code else 0
    if isinstance(exc, (requests.RequestException, OSError)):
        return ChainError(NO_ANSWER)
    if 'txindex' in lowered:
        return IndexOff('txindex')
    if 'assetindex' in lowered:
        return IndexOff('assetindex')
    if 'no information available for address' in lowered or 'address index' in lowered:
        return IndexOff('addressindex')
    if code == -28:
        return ChainError("This site's node is still starting. Try again in a few minutes.")
    if code in (-5, -8) or 'not found' in lowered or 'out of range' in lowered:
        return NotOnChain('Nothing like this is recorded on this network.')
    return ChainError(NO_ANSWER)


def ask(method_name, *args):
    """rpc_call, with every failure turned into a ChainError."""
    # A computer that is off takes many seconds to not answer. Only one visitor in a while waits for that.
    off = f'explorer:{get_active_network_mode()}:off'
    if cache.get(off):
        raise ChainError(NO_ANSWER)
    try:
        answer = rpc_call(method_name, *args)
    except Exception as exc:
        if isinstance(exc, requests.ConnectionError):
            cache.set(off, True, 15)
        raise reason(exc) from exc
    # The asset calls report a missing index as an ordinary answer.
    if isinstance(answer, str) and 'is not functional unless' in answer:
        raise IndexOff('assetindex')
    return answer


def cached(key, seconds, load):
    """Remember what load() returns. seconds may be a function of the answer; 0 is not kept."""
    key = f'explorer:{get_active_network_mode()}:{key}'
    known = cache.get(key, _MISSING)
    if known is not _MISSING:
        return known
    answer = load()
    keep = seconds(answer) if callable(seconds) else seconds
    if keep:
        cache.set(key, answer, keep)
    return answer


def together(function, items):
    """function(item) for all items at once, in order, on the network of this thread."""
    network = get_active_network_mode()

    def run(item):
        with using_network_mode(network):
            return function(item)

    items = list(items)
    if len(items) < 2:
        return [run(item) for item in items]
    return list(_pool.map(run, items))


def quietly(function, *args, default=None):
    """For the parts of a page that it can do without."""
    try:
        return function(*args)
    except ChainError:
        return default


def to_sats(value):
    try:
        return int((Decimal(str(value)) * COIN).to_integral_value())
    except (InvalidOperation, TypeError, ValueError, OverflowError):
        return 0


def to_coins(sats):
    return Decimal(int(sats)) / COIN


# ---------- The chain as a whole ----------

def status():
    """Where the chain is now. Ten seconds old at most."""
    def load():
        info = ask('getblockchaininfo')
        if not isinstance(info, dict) or 'blocks' not in info:
            raise ChainError(NO_ANSWER)
        blocks = int(info['blocks'])
        headers = int(info.get('headers') or blocks)
        return {
            'height': blocks,
            'best_hash': info.get('bestblockhash', ''),
            'difficulty': info.get('difficulty') or 0,
            'behind': max(0, headers - blocks),
            'chain': info.get('chain', ''),
            'size_on_disk': info.get('size_on_disk'),
        }
    return cached('status', 10, load)


def block_hash(height):
    tip = status()['height']
    if not 0 <= height <= tip:
        raise NotOnChain('This block does not exist yet.' if height > tip else 'There is no such block.')
    return cached(f'hash:{height}', 3600 if tip - height > SETTLED_DEPTH else 10, lambda: ask('getblockhash', height))


def block(reference):
    """A block by height or by hash, with the IDs of its transactions."""
    known_hash = block_hash(reference) if isinstance(reference, int) else str(reference).lower()
    answer = cached(
        f'block:{known_hash}',
        # The genesis block holds one enormous transaction, but only its ID is listed here.
        lambda found: 3600 if (found.get('confirmations') or 0) > SETTLED_DEPTH else 20,
        lambda: ask('getblock', known_hash),
    )
    if not isinstance(answer, dict) or 'height' not in answer:
        raise NotOnChain('There is no such block.')
    found = dict(answer)
    if found.get('confirmations', 0) > 0:
        found['confirmations'] = max(1, status()['height'] - found['height'] + 1)
    return found


def block_time(height):
    """When a block was made, or None."""
    if height is None or height < 0:
        return None

    def load():
        header = ask('getblockheader', block_hash(height))
        return header.get('time') if isinstance(header, dict) else None
    return quietly(lambda: cached(f'time:{height}', 86400 if status()['height'] - height > SETTLED_DEPTH else 20, load))


def height_at(moment):
    """The first block made at or after a Unix time. Block times are nearly in order, which is enough."""
    low, high = 0, status()['height']
    if (block_time(high) or 0) < moment:
        return high
    while low < high:
        middle = (low + high) // 2
        if (block_time(middle) or 0) < moment:
            low = middle + 1
        else:
            high = middle
    return low


# ---------- Transactions ----------

def transaction(txid, fresh=False):
    """One transaction as the node tells it."""
    txid = str(txid).lower()
    if not TXID_RE.fullmatch(txid):
        raise NotOnChain('This is not a transaction ID. An ID has 64 characters, from 0 to 9 and a to f.')

    def load():
        raw = ask('getrawtransaction', txid, True)
        if not isinstance(raw, dict) or not isinstance(raw.get('vout'), list):
            raise NotOnChain('Nothing like this is recorded on this network.')
        return raw

    def keep(raw):
        if len(raw['vout']) > 2000:
            return 0
        return 300 if (raw.get('confirmations') or 0) > SETTLED_DEPTH else 10

    return load() if fresh else cached(f'tx:{txid}', keep, load)


def confirmations_of(raw):
    """How many blocks hold a transaction and lie on top of it: 0 while it waits for a block."""
    confirmations = int(raw.get('confirmations') or 0)
    height = raw.get('height')
    if confirmations and height is not None and height >= 0:
        # A remembered answer keeps counting.
        tip = quietly(status, default={}).get('height')
        confirmations = max(confirmations, tip - height + 1) if tip else confirmations
    return confirmations


def waiting():
    """Transactions that no block holds yet, newest first: [(txid, details)]."""
    def load():
        answer = ask('getrawmempool', True)
        if not isinstance(answer, dict):
            return []
        return sorted(
            ((txid, {'time': entry.get('time'), 'size': entry.get('size'), 'fee': entry.get('fee')})
             for txid, entry in answer.items() if isinstance(entry, dict)),
            key=lambda item: item[1]['time'] or 0, reverse=True,
        )
    return cached('waiting', 5, load)


# ---------- Addresses ----------

def is_address(text):
    if not re.fullmatch(r'[1-9A-HJ-NP-Za-km-z]{25,40}', text or ''):
        return False

    def load():
        answer = ask('validateaddress', text)
        return bool(isinstance(answer, dict) and answer.get('isvalid'))
    return cached(f'valid:{text}', 3600, load)


def address_balances(*addresses):
    """{coin: {'balance': sats, 'received': sats}} with EVR first, then by name."""
    def load():
        answer = ask('getaddressbalance', {'addresses': list(addresses)}, True)
        found = {'EVR': {'balance': 0, 'received': 0}}
        for entry in answer if isinstance(answer, list) else []:
            found[entry['assetName']] = {'balance': int(entry['balance']), 'received': int(entry['received'])}
        return dict(sorted(found.items(), key=lambda item: (item[0] != 'EVR', item[0])))
    return cached(f'balance:{"+".join(addresses)}', 10, load)


# How many coins of one address are followed for its history.
HISTORY_COINS = 60
HISTORY_ROWS = 2000


def _changes(addresses, coins, start, end):
    """What changed for these addresses between two heights: {txid: {...}}, newest first."""
    def load(coin):
        question = {'addresses': addresses, 'start': start, 'end': end}
        if coin != 'EVR':
            question['assetName'] = coin
        answer = ask('getaddressdeltas', question)
        return answer if isinstance(answer, list) else []

    found = {}
    for deltas in together(load, coins):
        for delta in deltas:
            entry = found.setdefault(delta['txid'], {
                'txid': delta['txid'], 'height': delta['height'],
                'order': delta.get('blockindex') or 0, 'changes': {}, 'by_address': {},
            })
            coin = delta['assetName']
            entry['changes'][coin] = entry['changes'].get(coin, 0) + int(delta['satoshis'])
            mine = entry['by_address'].setdefault(delta['address'], {})
            mine[coin] = mine.get(coin, 0) + int(delta['satoshis'])
    return sorted(found.values(), key=lambda entry: (-entry['height'], -entry['order']))


def history(addresses, coins, needed):
    """The newest rows, reading only as far back as it takes to find `needed` of them.

    An address of a mining pool can have millions of changes, so the whole of it is never asked for.
    """
    needed = min(needed, HISTORY_ROWS)
    rows, end, span = [], status()['height'], 5000
    while end >= 1 and len(rows) < needed:
        start = max(1, end - span)
        rows += _changes(addresses, coins, start, end)
        end, span = start - 1, span * 6
    return rows[:needed]


def address_history(address, coins, page, per_page):
    """One page of (rows, has_more). The time of each row is added."""
    coins = list(coins)[:HISTORY_COINS]
    needed = page * per_page + 1
    rows = cached(
        f'history:{address}:{",".join(coins) if len(coins) == 1 else "all"}:{needed}', 15,
        lambda: history([address], coins, needed),
    )
    shown = [dict(row) for row in rows[(page - 1) * per_page:page * per_page]]
    for row, moment in zip(shown, together(block_time, [row['height'] for row in shown])):
        row['time'] = moment
    return shown, len(rows) > page * per_page


def address_waiting(address):
    """What is on its way to or from an address: {txid: {coin: sats}}."""
    answer = ask('getaddressmempool', {'addresses': [address]}, True)
    found = {}
    for entry in answer if isinstance(answer, list) else []:
        changes = found.setdefault(entry['txid'], {})
        changes[entry['assetName']] = changes.get(entry['assetName'], 0) + int(entry['satoshis'])
    return found


# ---------- Assets ----------

def asset_data(name):
    """What the chain records about an asset, or None."""
    answer = ask('getassetdata', name)
    return answer if isinstance(answer, dict) and answer else None


def asset_birth(name):
    """(height, time, txid) of the block an asset was made in. Parts can be None."""
    def load():
        answer = ask('listassets', name, True, 1, 0)
        entry = answer.get(name) if isinstance(answer, dict) else None
        height = entry.get('block_height') if isinstance(entry, dict) else None
        if height is None:
            return None, None, None
        return height, block_time(height), quietly(_issuance_in, name, height)
    return cached(f'birth:{name}', 600, load)


def _issuance_in(name, height):
    if height == 0:
        return None
    for txid in block(height)['tx'][:2000]:
        for output in transaction(txid)['vout']:
            script = output.get('scriptPubKey') or {}
            if script.get('type') == 'new_asset' and (script.get('asset') or {}).get('name') == name:
                return txid
    return None


HOLDERS_READ = 5000


def holders(name):
    """(how many addresses hold it, [(address, sats)] with the largest first)."""
    def load():
        total = ask('listaddressesbyasset', name, True)
        total = total if isinstance(total, int) else 0
        answer = ask('listaddressesbyasset', name, False, HOLDERS_READ, 0)
        found = [(address, to_sats(held)) for address, held in answer.items()] if isinstance(answer, dict) else []
        return total or len(found), sorted(found, key=lambda item: (-item[1], item[0]))
    return cached(f'holders:{name}', 30, load)


def asset_moves(name, held_by, limit=10):
    """The latest transactions with an asset, found through the addresses that hold it now.

    The node has no list of transactions by asset. Whatever moved last is where it was moved to, so
    the newest moves always show up here. Older ones between former holders can be missing.
    """
    def load():
        rows = history(held_by[:300], [name], limit)
        for row in rows:
            row['time'] = block_time(row['height'])
        return rows
    return cached(f'moves:{name}', 20, load) if held_by else []


# ---------- The network page ----------

def pulse(points=14):
    """Payments and difficulty in equal stretches of blocks up to now, oldest first."""
    def load():
        tip = status()['height']
        # A day has 1,440 blocks of a minute. A young chain gets shorter stretches.
        span = min(1440, max(1, tip // points))
        edges = [tip - span * step for step in range(points, -1, -1) if tip - span * step >= 1]

        def read(height):
            known_hash = block_hash(height)
            header = ask('getblockheader', known_hash)
            totals = ask('getchaintxstats', 1, known_hash) if height > 1 else {'txcount': 2}
            return {'height': height, 'time': header['time'], 'difficulty': header['difficulty'], 'total': totals['txcount']}
        marks = together(read, edges)
        rows = []
        for before, after in zip(marks, marks[1:]):
            blocks = after['height'] - before['height']
            rows.append({
                **after, 'from_height': before['height'] + 1, 'blocks': blocks,
                # Each block starts with the reward of its miner, which is not a payment.
                'payments': max(0, after['total'] - before['total'] - blocks),
                'block_seconds': max(0, after['time'] - before['time']) / blocks,
            })
        return {'span': span, 'rows': rows, 'total': marks[-1]['total'] if marks else 0}
    return cached(f'pulse:{points}', 300, load)


def network_details():
    def load():
        node, mining, pool, peers = together(
            lambda method: quietly(ask, method, default=None),
            ['getnetworkinfo', 'getmininginfo', 'getmempoolinfo', 'getpeerinfo'],
        )
        versions = {}
        for peer in peers if isinstance(peers, list) else []:
            name = str(peer.get('subver') or 'Unknown').strip('/') or 'Unknown'
            versions[name] = versions.get(name, 0) + 1
        node, mining, pool = (part if isinstance(part, dict) else {} for part in (node, mining, pool))
        return {
            'version': str(node.get('subversion') or '').strip('/'),
            'connections': node.get('connections'),
            'relay_fee': node.get('relayfee'),
            'warnings': node.get('warnings') or '',
            'hashrate': mining.get('networkhashps'),
            'waiting': pool.get('size'),
            'waiting_bytes': pool.get('bytes'),
            'peer_versions': sorted(versions.items(), key=lambda item: (-item[1], item[0])),
            'read_at': int(time.time()),
        }
    return cached('network', 15, load)
