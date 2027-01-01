"""The Quibery: a grown quib from Quibloom becomes a clerk, finds a pool out of line with the reported price, and a real swap through
the Counting House finishes the order. Everything the game counts is read back from the node and checked against the record."""
import json
import re
from decimal import Decimal
from unittest.mock import patch

from e2e_regtest import MODE, check

from .frontier import grow
from .quibloom import Play, values

COIN = 'APPLES'


def state(world, account):
    from django.urls import reverse
    response = world.client(account).get(reverse('quibery_state'))
    check(response.status_code == 200, f'the state returned HTTP {response.status_code}')
    return response.json()


def act(world, account, do, **data):
    from django.urls import reverse
    data = {'do': do, 'key': f'{do}-{len(str(data))}-{id(data)}', **data}
    answer = world.client(account).post(reverse('quibery_act'), json.dumps(data), content_type='application/json').json()
    return answer


def evr_pool(world):
    """The EVR/APPLES pool, opened and filled through the site if there is none yet."""
    from Frontier.house.models import TokenPool
    pool = TokenPool.objects.filter(coin_a='EVR', coin_b=COIN).select_related('vault').first()
    if pool is None:
        world.post(world.seller, 'open_pool', {'first': COIN, 'second': 'EVR', 'fee': '0.30', 'step': 'confirm'}, expect='is being opened')
        world.confirm('pool_open')
        pool = TokenPool.objects.select_related('vault').latest('id')
    from Frontier.house.pools import load_state
    from Tome.rpc_client import using_network_mode
    with using_network_mode(MODE):
        is_empty = not load_state(pool).has_coins
    if is_empty:
        # An earlier scenario may have left it empty.
        world.post(world.seller, 'liquidity', quote(world, world.seller, 'liquidity', pool, action='add', amount_a='1000', amount_b='4000'), expect='Put ')
        world.confirm('pool_deposit')
    return pool


def quote(world, account, url_name, pool, **data):
    import html
    from django.urls import reverse
    page = world.client(account).post(reverse(url_name), {'step': 'preview', 'pool': pool.pk, **data}).content.decode()
    found = re.search(r'id="quote".*?</section>', page, re.S)
    check(found, f'{url_name} showed no numbers for {data}')
    fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', found.group()))
    fields.pop('csrfmiddlewaretoken', None)
    return {name: html.unescape(value) for name, value in fields.items()}


def report_price(world, price):
    from Frontier.house.prices import active_source
    from Tome.rpc_client import using_network_mode
    with using_network_mode(MODE):
        has_source = active_source(world.operator.user)
    if not has_source:
        world.post(world.operator, 'manage_oracle', {'action': 'register', 'name': 'Quibery desk'}, expect='Registered')
        world.confirm('price_source')
    # Twice the pool price is unusual, so the form asks to confirm it first.
    world.post(world.operator, 'submit_price', {'coin': COIN, 'price': str(price), 'accept_unusual': f'{COIN} {price}'}, expect='Reported')
    world.confirm('price_report')


def run(world):
    from Chain.models import ChainAction
    from Exchange.work import start
    from Frontier.house.pools import load_state
    from Quibery import record as records
    from Quibery.models import Vault
    from Quibloom import coin as quib_coin
    from Tome.rpc_client import using_network_mode

    world.set_up_house()
    node = world.node
    pool = evr_pool(world)
    with using_network_mode(MODE):
        in_pool = load_state(pool).price  # EVR per APPLES
    # Price reporters say APPLES is worth far more than the pool asks, so the teller should buy.
    report_price(world, (in_pool * 2).quantize(Decimal('0.0001')))

    quincy = world.make_user('quincy-of-quibery')
    world.send_evr(world.operator, quincy, Decimal(300))
    world.mine()
    with patch('Quibloom.fund.look'):
        garden = quib_coin.create_garden(world.operator.user, title='Quibery Meadow', coin_choice='existing', coin=COIN, deposit='50', options=values())
        world.confirm('quibloom_open')
        play = Play(world, quib_coin.refresh_garden(garden))
        quib = grow(play, quincy)

    shown = state(world, quincy)
    check(shown['rank']['name'] == 'Counter hand' and shown['progress']['works'] == 0, f'a new vault is {shown["rank"]}')
    check([one['id'] for one in shown['wallet']] == [quib.pk], f'the grown quib is not offered: {shown["wallet"]}')
    answer = act(world, quincy, 'seat', desk='teller', quib=quib.pk)
    check(answer['ok'] and answer['clerks'][0]['asset'] == quib.asset, f'the quib did not sit down: {answer}')
    # A clerk can't also work for a company.
    with using_network_mode(MODE):
        try:
            start(quincy.user, type('Open', (), {'status': 'open', 'network_mode': MODE})(), quib.pk, 'work')
            check(False, 'a clerk also got a job at a company')
        except Exception as exc:
            check('Quibery' in str(exc), f'the company refused for another reason: {exc}')

    board = state(world, quincy)['board']
    gap = next((order for order in board if order['kind'] == 'gap'), None)
    check(gap and gap['id'].startswith(f'gap:{pool.pk}:') and gap['title'].startswith('Buy'), f'the teller found no gap: {board}')
    answer = act(world, quincy, 'take', order=gap['id'])
    check(answer['ok'] and answer['result']['url'].endswith(f'?pool={pool.pk}'), f'taking the order: {answer}')

    # The order is done where all swaps are done: on the swap page, with the password.
    form = quote(world, quincy, 'swap', pool, coin='EVR', amount='20')
    world.post(quincy, 'swap', form, expect='Swapped')
    swap = world.confirm('pool_swap')
    shown = state(world, quincy)
    check(shown['progress'] == {'works': 1, 'days': 1, 'desks': 1, 'orders': 1}, f'the swap did not count: {shown["progress"]}')
    check(shown['clerks'][0]['works'] == 1, 'the clerk did not learn from the swap')
    check(any(one['data'].get('txid') == swap.txid for one in shown['news']), 'the ledger does not tell of the swap')
    check(next(one for one in shown['board'] if one['id'] == gap['id'])['done'], 'the order is not done')

    # Anyone can check the record: an unbroken chain, whose work is confirmed on the network.
    entries = world.client(quincy).get('/arcade/quibery/record/').json()['entries']
    check(records.check(entries), 'the record is not one unbroken chain')
    works = [entry['data'] for entry in entries if entry['kind'] == 'work']
    check([work['txid'] for work in works] == [swap.txid], f'the record holds {works}')
    check(all(node.confirmations(work['txid']) >= 1 for work in works), 'work in the record is not on the network')
    check(Vault.objects.get(user=quincy.user).head == entries[-1]['hash'], 'the head is not the last entry')

    # A clerk that leaves the wallet leaves its desk.
    world.send_asset(quincy, world.buyer, quib.asset, 1)
    world.mine()
    shown = state(world, quincy)
    check(shown['clerks'] == [] and len(shown['left']) == 1, f'the clerk stayed at its desk: {shown["clerks"]}')
    check(not ChainAction.objects.filter(user=quincy.user, status__in=('sending', 'sent', 'failed')).exists(), 'something did not go through')
    return f'clerk {quib.asset} found "{gap["title"]}" and a real swap finished it'
