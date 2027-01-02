"""What the game asks: look at the vault, and do something in it.

    look(user)                   -> everything the game shows, see _state
    act(user, do, data)          -> do: seat, unseat, take, drop. data has key: new for each thing a player does. The same key
                                    again does nothing and gives the same result, for when an answer got lost.

Nothing here moves coins. Swaps, pools, loans, savings, prices and seals are transactions, which the player confirms with their
password on the pages of the site. The game opens those pages and counts what comes of them.
"""
from datetime import datetime, timezone as dt_timezone

from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from Chain.chain import ChainError, RPC
from Chain.models import ChainAction
from Tome.rpc_client import get_current_network_mode

from . import bank, clerks, ledger, orders, record, rules, seals
from .models import Clerk, Entry, Seal

KEY_LENGTH = 40


def today():
    return timezone.now().astimezone(dt_timezone.utc).date().isoformat()


def _block_time(action):
    """When the transaction got into a block, in seconds since 1970. What the node says, or when the site saw it confirmed."""
    try:
        seconds = int((RPC.getrawtransaction(action.txid, True) or {}).get('blocktime') or 0)
    except Exception:
        seconds = 0
    return seconds or int(action.updated_at.timestamp())


def _day_of(seconds):
    return datetime.fromtimestamp(seconds, dt_timezone.utc).date().isoformat()


def catch_up(vault):
    """Put the player's newly confirmed transactions into the record as work, and finish the orders they complete.

    Only transactions made since the vault was opened count. Returns the new work entries.
    """
    seen = set(Entry.objects.filter(vault=vault, kind='work').values_list('data__txid', flat=True))
    new = [
        action for action in ChainAction.objects.filter(
            network_mode=vault.network_mode, user=vault.user, kind__in=rules.WATCHED_KINDS, status=ChainAction.STATUS_CONFIRMED,
            pk__gt=vault.counts_after,
        ).order_by('id') if action.txid not in seen
    ]
    if not new:
        return []
    times = {action.pk: _block_time(action) for action in new}
    added = []
    with transaction.atomic():
        vault = record.locked(vault.pk)
        done = set(Entry.objects.filter(vault=vault, kind='work').values_list('data__txid', flat=True))
        state = record.replay(vault)
        for action in new:
            if action.txid in done:
                continue
            at = times[action.pk]
            details = {name: action.details[name] for name in ('pool',) if name in (action.details or {})}
            work = {'txid': action.txid, 'kind': action.kind, 'day': _day_of(at), 'at': at, 'details': details}
            added.append(record.add(vault, 'work', work))
            for taken in state.taken.values():
                if rules.finishes(taken, work):
                    record.add(vault, 'done', {'order': taken.order, 'txid': action.txid})
                    taken.done_by = action.txid
                    break
    return added


def _clerk_row(clerk_row, state):
    clerk = state.clerks.get(clerk_row.desk)
    works = clerk.works if clerk else 0
    return {
        'desk': clerk_row.desk, **clerks.show(clerk_row.quib), 'works': works, 'skill': rules.skill_of(works),
        'skill_name': rules.SKILL_NAMES[rules.skill_of(works)], 'next_skill': rules.next_skill(works),
        'finds': rules.orders_per_desk(clerk),
    }


def _rank_row(rank, state):
    return {
        'number': rank.number, 'name': rank.name, 'room': rank.room, 'desks': list(rank.open_desks), 'orders_a_day': rank.orders_a_day,
        'needs': {'works': rank.works, 'days': rank.days, 'desks': rank.desks, 'orders': rank.orders,
                  'also': [rules.NEEDS_WORDS[need] for need in rank.needs]},
        'missing': state.missing(rank), 'sealed': state.seals.get(rank.number, ''),
    }


def _links():
    return {
        'house': reverse('counting_house'), 'swap': reverse('swap'), 'pools': reverse('liquidity'), 'lending': reverse('lending_home'),
        'savings': reverse('rates_marketplace'), 'prices': reverse('price_feeds'), 'history': reverse('transactions'),
        'seal': reverse('quibery_seal'), 'record': reverse('quibery_record'), 'exchange': reverse('exchange'),
        'frontier': reverse('dec_poker_lobby') + '#frontier-games', 'quibloom': reverse('dec_poker_lobby') + '#quibloom-games',
        'login': reverse('login') + '?next=' + reverse('quibery'),
    }


def _visitor():
    return {
        'is_signed_in': False, 'title': 'The Quibery', 'network': get_current_network_mode(),
        'desks': [{'id': desk, 'name': rules.DESK_NAMES[desk], 'job': rules.DESK_JOBS[desk]} for desk in rules.DESKS],
        'ranks': [_rank_row(rank, rules.Vault()) for rank in rules.RANKS], 'links': _links(),
    }


def look(user):
    if not user.is_authenticated:
        return _visitor()
    network = get_current_network_mode()
    vault = record.open_vault(user, network)
    left = clerks.let_go_of_gone(vault, user)
    fresh = catch_up(vault)
    seals.note_made(vault)
    vault.refresh_from_db()
    state = record.replay(vault)
    rank, day = state.rank, today()
    board, problems = orders.board(user, state, day)
    taken_today = state.taken_on(day)
    seated = Clerk.objects.filter(vault=vault).select_related('quib')
    lender = state.clerks.get(rules.LENDER)
    rows, market, node_problem = ledger.read(user, rules.loan_warning(lender))
    news = [
        {'number': entry.number, 'kind': entry.kind, 'data': entry.data}
        for entry in vault.entries.filter(number__gt=vault.seen_entry, kind__in=('work', 'done', 'unseat', 'seal')).order_by('number')
    ]
    summaries = dict(ChainAction.objects.filter(txid__in=[one['data'].get('txid') for one in news if one['data'].get('txid')])
                     .values_list('txid', 'summary'))
    for one in news:
        one['summary'] = summaries.get(one['data'].get('txid'), '')
    try:
        wallet = [
            {**clerks.show(quib), 'why_not': why, 'desk': desk}
            for quib, why, desk in clerks.wallet_quibs(user, network)
        ]
    except ChainError as exc:
        wallet, node_problem = [], node_problem or str(exc)
    type(vault).objects.filter(pk=vault.pk).update(seen_at=timezone.now())
    next_rank = rules.RANKS[rank.number + 1] if rank.number + 1 < len(rules.RANKS) else None
    return {
        'is_signed_in': True, 'title': 'The Quibery', 'network': network, 'day': day,
        'rank': _rank_row(rank, state), 'next_rank': next_rank and _rank_row(next_rank, state),
        'ranks': [_rank_row(one, state) for one in rules.RANKS],
        'progress': {'works': state.works, 'days': state.days, 'desks': state.desks, 'orders': state.orders_done},
        'desks': [{'id': desk, 'name': rules.DESK_NAMES[desk], 'job': rules.DESK_JOBS[desk], 'is_open': desk in rank.open_desks}
                  for desk in rules.DESKS],
        'clerks': [_clerk_row(one, state) for one in seated], 'wallet': wallet, 'left': left,
        'board': [{**order.shown(), 'taken': order.id in state.taken, 'done': bool(state.taken.get(order.id) and state.taken[order.id].done_by)}
                  for order in board],
        'taken_today': len(taken_today), 'orders_a_day': rank.orders_a_day,
        'open_orders': [{'id': one.order, 'kind': one.kind, 'desk': one.desk, 'day': one.day}
                        for one in state.taken.values() if not one.done_by and one.day >= day],
        'ledger': rows, 'quibery_rate': f'{bank.reference_rate(network=network):f}',
        'market_rate': str(market) if market is not None else '', 'rate_note': bank.latest_reason(network), 'news': news, 'new_work': len(fresh),
        'problems': problems, 'node_problem': node_problem,
        'seals': [{'rank': seal.rank, 'name': rules.RANKS[seal.rank].name, 'asset': seal.asset, 'status': seal.action.status}
                  for seal in Seal.objects.filter(vault=vault).select_related('action')],
        'can_seal': rank.number > 0 and rank.number not in state.seals and not seals.pending(vault).exists(),
        'seal_cost': f'{seals.COST.normalize():f}',
        'record': {'entries': state.entries, 'head': vault.head, 'rules': state.rules},
        'links': _links(),
    }


# ---------- Doing something ----------

def _take(vault, user, data):
    wanted = str(data.get('order') or '')
    with transaction.atomic():
        vault = record.locked(vault.pk)
        state = record.replay(vault)
        day = today()
        if wanted in state.taken:
            raise ChainError('You already took this order.')
        if len(state.taken_on(day)) >= state.rank.orders_a_day:
            raise ChainError(f'As {state.rank.name.lower()}, you can take {state.rank.orders_a_day} orders a day. '
                             'A higher rank takes more.')
    board, _problems = orders.board(user, state, day)
    order = next((one for one in board if one.id == wanted), None)
    if order is None:
        raise ChainError('This order is no longer on the board. Look at it again.')
    with transaction.atomic():
        vault = record.locked(vault.pk)
        state = record.replay(vault)
        if wanted in state.taken or len(state.taken_on(day)) >= state.rank.orders_a_day:
            raise ChainError('The board changed. Look at it again.')
        record.add(vault, 'take', {
            'order': order.id, 'desk': order.desk, 'kind': order.kind, 'finish': list(order.finish), 'match': order.match,
            'day': day, 'at': int(timezone.now().timestamp()),
        })
    return {'url': order.url, 'order': order.id}


def _drop(vault, data):
    wanted = str(data.get('order') or '')
    with transaction.atomic():
        vault = record.locked(vault.pk)
        taken = record.replay(vault).taken.get(wanted)
        if taken is None or taken.done_by:
            raise ChainError('That order is not open.')
        record.add(vault, 'drop', {'order': wanted, 'at': int(timezone.now().timestamp())})
    return {}


def act(user, do, data):
    """Do something, once for each key. Returns {result, ...look}."""
    key = str(data.get('key') or '')[:KEY_LENGTH]
    if not key:
        raise ChainError('The game sent something the site cannot read. Please reload the page.')
    vault = record.open_vault(user, get_current_network_mode())
    if vault.last_key == key:
        return {'result': vault.last_result, **look(user)}
    state = record.replay(vault)
    if do == 'seat':
        quib = clerks.seat(vault, user, str(data.get('desk') or ''), data.get('quib'), state.rank)
        result = {'words': f'{clerks.show(quib)["name"]} sits at the {rules.DESK_NAMES[data["desk"]].lower()}\'s desk now.'}
    elif do == 'unseat':
        clerks.unseat(vault, str(data.get('desk') or ''))
        result = {'words': 'The clerk went back to your wallet.'}
    elif do == 'take':
        result = _take(vault, user, data)
    elif do == 'drop':
        result = _drop(vault, data)
    elif do == 'seen':
        type(vault).objects.filter(pk=vault.pk).update(seen_entry=vault.entries.count())
        result = {}
    else:
        raise ChainError('The game sent something the site cannot read. Please reload the page.')
    type(vault).objects.filter(pk=vault.pk).update(last_key=key, last_result=result)
    return {'result': result, **look(user)}
