"""Turns a transaction of the node into something a person can read.

A transaction only lists the coins it uses up and the coins it makes, change included. What people want
to know is who ended up with less and who with more. read() works that out for each address, and says
what happened in one line.
"""
import re
from decimal import Decimal

from Wallet.rpc import BURN_ADDRESS_FALLBACKS, TESTNET_BURN_ADDRESS_FALLBACKS

from . import chain
from .names import kind_of

BURN_REASONS = {
    'issue_asset': 'cost of making an asset',
    'issue_sub_asset': 'cost of making a sub asset',
    'issue_unique_asset': 'cost of making a unique asset',
    'reissue_or_remint_asset': 'cost of changing an asset',
    'issue_restricted_asset': 'cost of making a restricted asset',
    'issue_qualifier_asset': 'cost of making a badge',
    'issue_sub_qualifier_asset': 'cost of making a badge under a badge',
    'issue_msg_channel_asset': 'cost of making a channel',
    'add_null_qualifier_tag': 'cost of giving a badge',
    'global_burn_address': 'destroyed on purpose',
}
BURNS = {
    address: BURN_REASONS.get(purpose, 'destroyed')
    for table in (BURN_ADDRESS_FALLBACKS, TESTNET_BURN_ADDRESS_FALLBACKS) for purpose, address in table.items()
}
OUTPUT_TYPES = {
    'pubkeyhash': 'Payment to an address',
    'pubkey': 'Payment to a public key',
    'scripthash': 'Payment to a script, such as a swap or a shared address',
    'multisig': 'Payment that several keys share',
    'witness_v0_keyhash': 'Payment to an address (segwit)',
    'witness_v0_scripthash': 'Payment to a script (segwit)',
    'transfer_asset': 'Asset sent',
    'new_asset': 'Asset made',
    'reissue_asset': 'Asset changed, or more of it made',
    'nullassetdata': 'Rule for a restricted asset, or a tag',
    'nulldata': 'Note, holds no coins',
}
# How many coins of earlier transactions are looked up.
INPUTS_IN_LIST = 12
INPUTS_ON_PAGE = 250


def _addresses(script):
    listed = script.get('addresses')
    if isinstance(listed, str):
        listed = [listed]
    found = [str(address).strip() for address in listed or [] if address]
    found = found or [str(script[key]).strip() for key in ('address', 'destination') if script.get(key)]
    return list(dict.fromkeys(found))


def _note(script):
    """The text someone wrote into a transaction, when it is text."""
    parts = str(script.get('asm') or '').split()
    data = ''.join(part for part in parts[1:] if re.fullmatch(r'(?:[0-9a-fA-F]{2})+', part))
    # Miners' own commitment to the block, not a note.
    if not data or data.startswith('aa21a9ed'):
        return ''
    try:
        text = bytes.fromhex(data).decode('utf-8')
    except ValueError:
        return ''
    return text if text.isprintable() else ''


def _rule(script):
    """A tag or a rule: (what, asset, address)."""
    data = script.get('asset_data')
    if isinstance(data, dict):
        what = str(data.get('qualifier_type') or data.get('restricted_type') or '').lower()
        action = ('untag' if 'remov' in what else 'tag') if 'qualifier' in what else ('unfreeze' if 'un' in what else 'freeze')
        return action, data.get('asset_name') or '', data.get('address') or ''
    # Rules without an address aren't spelled out by the node: c0 50 50, a length, then a length, the name and 0 or 1.
    match = re.match(r'c05050([0-9a-f]{2})([0-9a-f]+)$', str(script.get('hex') or '').lower())
    if match:
        body = bytes.fromhex(match.group(2)[:len(match.group(2)) // 2 * 2])
        if len(body) >= 2 and len(body) == body[0] + 2:
            name = body[1:1 + body[0]].decode('ascii', 'replace')
            return ('freeze-all' if body[-1] else 'unfreeze-all'), name, ''
    return 'verifier', '', ''


def read_output(raw, index=0):
    script = raw.get('scriptPubKey') if isinstance(raw.get('scriptPubKey'), dict) else {}
    asset = script.get('asset') if isinstance(script.get('asset'), dict) else {}
    addresses = _addresses(script)
    kind = script.get('type') or 'unknown'
    name = str(asset.get('name') or asset.get('asset_name') or '').strip()
    return {
        'index': raw.get('n', index),
        'address': addresses[0] if addresses else '',
        'other_addresses': addresses[1:],
        'burn': BURNS.get(addresses[0], '') if addresses else '',
        'kind': kind,
        'kind_label': OUTPUT_TYPES.get(kind, 'Another kind of output'),
        'coin': name or 'EVR',
        'sats': chain.to_sats(asset.get('amount')) if name else int(raw.get('valueSat', chain.to_sats(raw.get('value')))),
        'message': str(asset.get('message') or '').strip(),
        'file': str(asset.get('ipfs_hash') or '').strip(),
        'note': _note(script) if kind == 'nulldata' else '',
        'rule': _rule(script) if kind == 'nullassetdata' else None,
        'script': str(script.get('hex') or ''),
        'spent_in': raw.get('spentTxId') or '',
    }


def _read_input(raw):
    """One used-up coin. The node tells its value with spentindex=1; without it, look at where it was made."""
    known = {'txid': raw.get('txid'), 'vout': raw.get('vout'), 'coinbase': raw.get('coinbase') or '',
             'script': str((raw.get('scriptSig') or {}).get('hex') or ''), 'sequence': raw.get('sequence'),
             'address': '', 'coin': '', 'sats': 0}
    if known['coinbase']:
        return known
    # An asset is always on an output without EVR, and then the node doesn't say which asset.
    if raw.get('valueSat') and raw.get('address'):
        return {**known, 'address': raw['address'], 'coin': 'EVR', 'sats': int(raw['valueSat'])}
    outputs = chain.quietly(chain.transaction, raw.get('txid'), default={}).get('vout') or []
    for output in outputs:
        if output.get('n') == raw.get('vout'):
            made = read_output(output)
            return {**known, 'address': made['address'], 'coin': made['coin'], 'sats': made['sats']}
    return known


def _net(inputs, outputs):
    """{address: {coin: sats}} of what each address has more or less of afterwards."""
    totals = {}
    for sign, parts in ((-1, inputs), (1, outputs)):
        for part in parts:
            if part['coin'] and part['address'] and part['sats']:
                mine = totals.setdefault(part['address'], {})
                mine[part['coin']] = mine.get(part['coin'], 0) + sign * part['sats']
    return {address: {coin: sats for coin, sats in coins.items() if sats} for address, coins in totals.items()}


def _amounts(coins):
    return [{'coin': coin, 'sats': abs(sats)} for coin, sats in sorted(coins.items(), key=lambda item: (item[0] == 'EVR', item[0]))]


def _story(tx):
    """(kind, title, amounts): one line about what happened. Amounts are shown after the title, then tx['tail']."""
    outputs, net = tx['outputs'], tx['net']
    if tx['is_coinbase']:
        return 'reward', 'Reward for making a block', _amounts({'EVR': sum(o['sats'] for o in outputs if o['coin'] == 'EVR')})

    made = [o for o in outputs if o['kind'] == 'new_asset' and not o['coin'].endswith('!')]
    if len(made) == 1:
        return 'create', f'Made {kind_of(made[0]["coin"])["a"]}', _amounts({made[0]['coin']: made[0]['sats']})
    if made:
        return 'create', f'Made {len(made)} assets', _amounts({o['coin']: o['sats'] for o in made[:3]})
    for output in outputs:
        if output['kind'] == 'reissue_asset':
            if output['sats']:
                return 'create', 'Made more of an asset', _amounts({output['coin']: output['sats']})
            return 'rule', f'Changed the settings of {output["coin"]}', []
    for output in outputs:
        if output['rule'] and output['rule'][0] != 'verifier':
            action, name, _address = output['rule']
            return 'rule', {
                'tag': f'Gave an address the badge {name}', 'untag': f'Took the badge {name} away from an address',
                'freeze': f'Froze {name} at one address', 'unfreeze': f'Unfroze {name} at one address',
                'freeze-all': f'Froze {name} for everyone', 'unfreeze-all': f'Unfroze {name} for everyone',
            }[action], []

    for output in outputs:
        if '~' in output['coin'] and output['message']:
            return 'message', f'Posted a message on {output["coin"]}', []

    if not tx['inputs_known']:
        return 'send', f'Coins sent to {len({o["address"] for o in outputs if o["address"]})} addresses', []

    # A trade: at least two sides signed, and each gave one thing and got another.
    traders = [coins for coins in net.values() if len(coins) > 1 and min(coins.values()) < 0 < max(coins.values())]
    if len(traders) > 1:
        moved = {}
        for coins in net.values():
            for coin, sats in coins.items():
                if sats > 0:
                    moved[coin] = moved.get(coin, 0) + sats
        return 'trade', 'Traded', _amounts(moved)

    payers = {i['address'] for i in tx['inputs']}
    gained = [(address, coin, sats) for address, coins in net.items() for coin, sats in coins.items()
              if sats > 0 and address not in payers]
    burned = [item for item in gained if item[0] in BURNS]
    if burned and len(burned) == len(gained):
        return 'burn', 'Destroyed for good', _amounts({coin: sats for _address, coin, sats in burned})
    assets = [item for item in gained if item[1] != 'EVR']
    picked = assets or gained
    if not picked:
        return 'self', 'Moved between coins of the same address', []
    totals = {}
    for _address, coin, sats in picked:
        totals[coin] = totals.get(coin, 0) + sats
    people = len({item[0] for item in picked})
    names = sorted(totals)
    shown = _amounts({coin: totals[coin] for coin in names[:3]})
    if people == 1:
        return 'send', 'Sent', shown
    # Change that went to a new address of the sender can be in here, so this doesn't claim it was all paid.
    tx['tail'] = f'to {people} addresses'
    return 'send', 'Moved', shown


def read(raw, inputs_shown=INPUTS_ON_PAGE):
    """Everything the pages show about one transaction."""
    raw_inputs = raw.get('vin') or []
    looked_up = raw_inputs if len(raw_inputs) <= inputs_shown else []
    inputs = [_read_input(entry) for entry in looked_up]
    outputs = [read_output(entry, index) for index, entry in enumerate(raw.get('vout') or [])]
    is_coinbase = bool(raw_inputs and raw_inputs[0].get('coinbase'))
    inputs_known = is_coinbase or (len(inputs) == len(raw_inputs) and all(entry['coin'] for entry in inputs))

    confirmations = int(raw.get('confirmations') or 0)
    height = raw.get('height')
    if confirmations and height is not None and height >= 0:
        # A remembered answer keeps counting.
        tip = chain.quietly(chain.status, default={}).get('height')
        confirmations = max(confirmations, tip - height + 1) if tip else confirmations
    spent = sum(entry['sats'] for entry in inputs if entry['coin'] == 'EVR')
    paid = sum(entry['sats'] for entry in outputs if entry['coin'] == 'EVR')
    tx = {
        'txid': raw.get('txid'), 'hash': raw.get('hash'), 'size': raw.get('size'), 'vsize': raw.get('vsize'),
        'version': raw.get('version'), 'locktime': raw.get('locktime'),
        'block_hash': raw.get('blockhash') or '', 'height': height,
        'time': raw.get('blocktime') or raw.get('time'),
        'confirmations': confirmations,
        'inputs': inputs, 'input_count': len(raw_inputs), 'outputs': outputs,
        'is_coinbase': is_coinbase, 'inputs_known': inputs_known,
        'evr_out': paid,
        'fee': spent - paid if inputs_known and not is_coinbase and spent >= paid else None,
    }
    tx['net'] = _net(inputs, outputs) if inputs_known else {}
    tx['notes'] = [entry['note'] for entry in outputs if entry['note']]
    tx['tail'] = ''
    tx['kind'], tx['title'], tx['amounts'] = _story(tx)

    def side(sign):
        rows = []
        for address, coins in tx['net'].items():
            mine = {coin: sats for coin, sats in coins.items() if sats * sign > 0}
            if mine:
                rows.append({'address': address, 'burn': BURNS.get(address, ''), 'amounts': _amounts(mine)})
        return sorted(rows, key=lambda row: (bool(row['burn']), -max(amount['sats'] for amount in row['amounts'])))
    tx['gave'], tx['got'] = side(-1), side(1)
    # A wallet that sends its change to a new address of its own looks like a second receiver.
    fresh = [row for row in tx['got'] if not row['burn']]
    tx['may_hold_change'] = tx['kind'] in ('send', 'create', 'rule') and len(fresh) > 1
    tx['tags'] = [
        {'action': rule[0], 'asset': rule[1], 'address': rule[2]}
        for rule in (entry['rule'] for entry in outputs) if rule and rule[1]
    ]
    tx['fee_rate'] = Decimal(tx['fee']) / raw['size'] if tx['fee'] is not None and raw.get('size') else None
    return tx


def title_for(tx, changes):
    """What a transaction was, seen from an address with these changes."""
    signs = {sats > 0 for sats in changes.values() if sats}
    if tx is None or tx['kind'] in ('send', 'trade', 'reward', 'burn') or signs == {True}:
        if signs == {True}:
            return 'Mined' if tx and tx['kind'] == 'reward' else 'Received'
        return {frozenset({False}): 'Sent', frozenset(): 'Moved within this address'}.get(frozenset(signs), 'Traded')
    return tx['title']


def add_titles(rows):
    """Put into words the rows of an address's history."""
    known = {tx['txid']: tx for tx in read_many([row['txid'] for row in rows])}
    return [{**row, 'title': title_for(known.get(row['txid']), row['changes'])} for row in rows]


def read_many(txids):
    """Short readings for a list. A transaction the node no longer knows is left out."""
    def one(txid):
        raw = chain.quietly(chain.transaction, txid)
        return read(raw, INPUTS_IN_LIST) if raw else None
    return [tx for tx in chain.together(one, txids) if tx]

