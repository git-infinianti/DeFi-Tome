"""Quib Frontier: two towns, opened with interruptions, and players who bring, trade, gather, borrow, buy and take out.

What moved is read from the transactions on the node. After every block the books of every town are compared with what lies
at its address, and at the end every payment is taken apart to see who paid its fee. Time in the towns only jumps where the
scenario says so. One thing is not played: a quib grows up in the database, because that takes days of care in Quibloom.
"""
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import ROUND_DOWN, Decimal
from io import StringIO
from unittest.mock import patch

from e2e_regtest import MODE, check

from .quibloom import Play, connection_breaks, higher_fees, refused, values

APPLES, TICKETS = 'APPLES', 'TICKETS'
NEW_COST = 100
SATS = 10 ** 8
RESERVE = Decimal('0.04')


class Towns:
    """All towns as their players, their admin and the node see them."""

    def __init__(self, world):
        self.world, self.node, self.ahead, self.clients, self.blocks = world, world.node, 0, {}, 0

    # ---------- People ----------

    def person(self, name, evr=0, apples=0):
        account = self.world.make_user(name)
        if evr:
            self.world.send_evr(self.world.operator, account, Decimal(evr))
            self.world.mine()
        if apples:
            self.world.send_asset(self.world.operator, account, APPLES, Decimal(apples))
            self.world.mine()
        return account

    def ask(self, account, land, do, ok=True, **data):
        """What the game in the browser sends. Returns the town after it, or the refusal."""
        client = self.clients.setdefault(account.address, self.world.client(account))
        answer = client.post(f'/arcade/frontier/{land.pk}/api/act/', json.dumps({'do': do, **data}), content_type='application/json')
        check(answer.status_code == 200, f'{do} answered HTTP {answer.status_code}')
        body = answer.json()
        check(body['ok'] == ok, f'{do} went wrong: {body.get("problem", "it was not refused")}')
        return body if ok else body['problem']

    def see(self, account, land):
        """The town as the game shows it to a player."""
        return self.clients.setdefault(account.address, self.world.client(account)).get(f'/arcade/frontier/{land.pk}/api/state/').json()

    def town_page(self, account, land, name='wharf'):
        return self.world.page(account, f'frontier_{name}', (land.pk,))

    # ---------- What there is ----------

    def held(self, address, coin):
        return self.node.evr(address) if coin == 'EVR' else self.node.asset(address, coin)

    def purse(self, account, land, unit='coin'):
        """What the site counts for a player in town."""
        from Frontier.models import Account, Settler
        settler = Settler.objects.filter(land=land, user=account.user).first()
        sats = settler and Account.objects.filter(land=land, owner=settler.owner, unit=unit).values_list('sats', flat=True).first()
        return Decimal(sats or 0) / SATS

    def wallet(self, account, land):
        return [self.held(account.address, coin) for coin in ('EVR', *(ware.asset for ware in land.wares.values()))]

    def books(self, waiting=None):
        """What the site counts is what the node has at the pot, to the last satoshi. waiting: unit -> what is debited but not sent yet."""
        from Frontier import open as opening
        from Frontier.models import Land
        from Frontier.turn import totals
        for land in Land.objects.here().filter(status__in=('open', 'paused')).select_related('pot'):
            should = totals(land)
            for row in opening.check_money(land):
                ware = row['ware']
                gap = (waiting or {}).get((land.pk, ware.unit), 0)
                on_node = self.held(land.pot.address, ware.asset)
                check(row['pot'] == on_node == Decimal(should[ware.unit]) / SATS + gap,
                      f'{land}: {should[ware.unit]} satoshis of {ware.asset} are counted, and the node has {on_node}')

    def block(self, waiting=None):
        """Mine, do what the regular job does, and compare the books."""
        from django.core.management import call_command
        said = StringIO()
        self.world.mine()
        self.blocks += 1
        call_command('refresh_frontier', stdout=said)
        check(' 0 problems' in said.getvalue(), said.getvalue())
        self.books(waiting)

    def resend(self):
        """Two minutes later: what never got an answer is sent again, or given up."""
        from Chain.actions import refresh_actions
        with patch('Chain.actions.STILL_SENDING', timedelta(minutes=-1)):
            refresh_actions(limit=1000)
            refresh_actions(limit=1000)

    def pass_time(self, **time):
        from django.core.management import call_command
        self.ahead += int(timedelta(**time).total_seconds())
        call_command('refresh_frontier', stdout=StringIO())

    def fee(self, action):
        """What a transaction really cost, from the node. It has to be what the site wrote down."""
        paid = Decimal(0)
        transaction = self.node.rpc('getrawtransaction', action.txid, True)
        for source in transaction['vin']:
            output = self.node.rpc('getrawtransaction', source['txid'], True)['vout'][source['vout']]
            paid += output['value']
        paid -= sum(output['value'] for output in transaction['vout'])
        check(paid == action.fee_evr > 0, f'{action} cost {paid}, and the site says {action.fee_evr}')
        return paid

    def last(self, kind):
        action = self.world.latest_action(kind)
        check(action.status == 'confirmed' and self.node.confirmations(action.txid) > 0, f'{action} is {action.status}: {action.error}')
        return action


# ---------- Opening ----------

def form_of(world, title, **changes):
    """The form for a new town as the page gives it, with some fields changed."""
    from Frontier.forms import TownForm
    from Quibloom.forms import held_coins
    form = TownForm(user=world.operator.user, held=held_coins(world.operator.user))
    fields = {name: field.initial for name, field in form.fields.items() if field.initial not in (None, False)}
    return {**fields, 'title': title, **changes}


def from_before(fields):
    """A town as towns opened before players started with a grown quib (Frontier/hire.py), before daycares, taxes and burned fees:
    everybody starts at once, with the free helper, only grown quibs come in, and fees go to the chest. The first towns here are such
    towns, so that trades, loans and guards can be checked with round numbers and without raising a quib first. grown_start() opens
    a town the way towns open now."""
    return {**{name: value for name, value in fields.items() if name not in ('start_grown', 'taxes')}, 'daycare_places': '0', 'fee_burn_percent': '0'}


def existing(unit, coin, deposit):
    return {f'{unit}-from': 'existing', f'{unit}-coin': coin, f'{unit}-deposit': str(deposit)}


def refuse_second():
    """The node takes the first payment and refuses the second one."""
    from Chain import actions
    from Wallet.rpc import TransactionRejected
    send, calls = actions.submit_signed_transaction, []

    def submit(signed):
        calls.append(signed)
        if len(calls) == 2:
            raise TransactionRejected('e2e: no')
        return send(signed)
    return patch('Chain.actions.submit_signed_transaction', submit)


def open_mixed(towns):
    """A coin and a good that exist, and two new ones. The second payment is refused, and the third gets no answer."""
    from Frontier.models import Land
    world, node, admin = towns.world, towns.node, towns.world.operator
    fields = from_before(form_of(
        world, 'Apple Port', **existing('coin', APPLES, '5000.25'), **existing('crystal', TICKETS, 400), price_crystal='5',
        # Interest that brings a loan into trouble within weeks.
        rate_low='500', rate_middle='500', rate_high='500',
        **{f'quib_worth_{level}': '100' for level in ('common', 'uncommon', 'rare', 'epic', 'ultra')},
    ))
    before = [towns.held(admin.address, coin) for coin in ('EVR', APPLES, TICKETS)]
    page = world.client(admin).post('/arcade/frontier/manage/new/', {**fields, 'step': 'check'}).content.decode()
    check('Open the town for about' in page and not Land.objects.exists(), 'the form was not checked')
    world.post(admin, 'frontier_create', {**fields, 'crystal-deposit': '99999', 'step': 'confirm'})
    check(not Land.objects.exists(), 'a town was opened with more than the admin has')
    with refuse_second():
        world.post(admin, 'frontier_create', {**fields, 'step': 'confirm'}, expect='What was sent is kept, and you can go on below.')
    land = Land.objects.get()
    check([bool(ware.action_id) for ware in land.ware_set.all()] == [True, False, False, False], 'not only the first was sent')
    world.post(admin, 'frontier_give_up', args=(land.pk,), expect='can\'t be given up')
    towns.block()
    land.refresh_from_db()
    check(land.status == 'setting_up', 'a town opened with a part of its goods')

    with connection_breaks(arrives=False):
        said = world.post(admin, 'frontier_go_on', args=(land.pk,))
    check('Everything is sent' not in ' '.join(said), f'with an answer missing and more to send, the admin was told: {said}')
    check([ware.action.status if ware.action else '' for ware in land.ware_set.all()] == ['confirmed', 'sending', '', ''], 'more was sent without an answer')
    world.post(admin, 'frontier_go_on', args=(land.pk,), expect='has not answered yet')
    towns.resend()
    world.post(admin, 'frontier_go_on', args=(land.pk,), expect='Everything is sent')
    world.post(admin, 'frontier_go_on', args=(land.pk,))
    sent = [ware.action for ware in land.ware_set.all()]
    check(len({action.txid for action in sent}) == 4, 'not four payments')
    land.refresh_from_db()
    check(land.status == 'setting_up' and towns.world.client(admin).get(f'/arcade/frontier/{land.pk}/').status_code == 404, 'it opened before a block')
    towns.block()
    land = Land.objects.get(pk=land.pk)
    check(land.status == 'open', f'the town is {land.status}')
    fees = sum(towns.fee(ware.action) for ware in land.ware_set.all())
    after = [towns.held(admin.address, coin) for coin in ('EVR', APPLES, TICKETS)]
    check([old - new for old, new in zip(before, after)] == [2 * NEW_COST + fees, Decimal('5000.25'), 400], f'opening cost {before} to {after}')
    check_assets(towns, land)
    return land, fees


def open_new(towns):
    """Four new assets, all sent before the first is in a block."""
    from Frontier.models import Land
    world, admin = towns.world, towns.world.operator
    before = towns.node.evr(admin.address)
    fields = from_before(form_of(world, 'New Haven'))
    world.post(admin, 'frontier_create', {**fields, **{'coin-from': 'new', 'step': 'confirm'}}, expect='is being set up')
    towns.block()
    land = Land.objects.get(title='New Haven')
    fees = sum(towns.fee(ware.action) for ware in land.ware_set.all())
    check(land.status == 'open' and before - towns.node.evr(admin.address) == 4 * NEW_COST + fees, 'opening cost something else')
    check([towns.held(land.pot.address, ware.asset) for ware in land.wares.values()] == [1_000_000, *[10_000_000] * 3], 'the supply is wrong')
    check_assets(towns, land)
    page = world.client(admin).post('/arcade/frontier/manage/new/', {**fields, 'step': 'confirm'}).content.decode()
    check('There already is a town with that name' in page, 'a second town got the same name')
    return land, fees


def check_assets(towns, land):
    """What anybody can read about the new assets of a town."""
    from Frontier.open import rules_hash
    from Media.asset_metadata import read_asset_metadata
    for ware in land.wares.values():
        if not ware.is_new:
            continue
        data = towns.node.rpc('getassetdata', ware.asset)
        check((data['units'], data['reissuable'], data['amount'] * SATS) == (ware.units, int(ware.reissuable), ware.amount_sats), f'{ware.asset} is wrong: {data}')
        metadata = towns.world.ipfs.json(data['ipfs_hash'])
        read = read_asset_metadata(metadata, ware.asset)
        check(not read.problems and data['ipfs_hash'] == ware.metadata_cid, f'the metadata of {ware.asset} breaks the specification: {read.problems}')
        terms = metadata['practice']
        check((terms['pot'], terms['rules_hash'], terms['network']) == (land.pot.address, land.rules_hash, MODE), f'the terms are {terms}')
        check(rules_hash(terms['options'], terms['coins']) == land.rules_hash, 'the rules can\'t be checked')


# ---------- Coins and goods ----------

def bring(towns, account, land, unit, amount):
    """Through the page. It counts after one block, once, and the player pays the fee and nothing else."""
    before, had = towns.wallet(account, land), towns.purse(account, land, unit)
    towns.world.post(account, 'frontier_bring', {'unit': unit, 'amount': str(amount)}, (land.pk,), expect='is on its way into town')
    towns.town_page(account, land)
    check(towns.purse(account, land, unit) == had, 'it counted before it was in a block')
    towns.block()
    towns.town_page(account, land)
    fee = towns.fee(towns.last('frontier_bring'))
    check(towns.purse(account, land, unit) == had + Decimal(amount), f'{amount} came, and the player has {towns.purse(account, land, unit)}')
    check_wallet(towns, account, land, before, fee, unit, -Decimal(amount))
    return fee


def check_wallet(towns, account, land, before, fee, unit=None, change=0):
    units = [None, *land.wares]
    expected = [had - fee * (one is None) + change * (one == unit if one else unit == 'evr') for one, had in zip(units, before)]
    check(towns.wallet(account, land) == expected, f'the wallet of {account.user.username} went from {before} to {towns.wallet(account, land)}, not {expected}')


def take(towns, account, land, unit, amount=''):
    """Through the page, with a statement that is read back from the node and adds up."""
    from Frontier.models import Shipment
    before, had = towns.wallet(account, land), towns.purse(account, land, unit)
    towns.world.post(account, 'frontier_take', {'unit': unit, 'amount': str(amount)}, (land.pk,), expect='is on its way to your wallet')
    shipment = Shipment.objects.select_related('action').filter(kind='out', settler__user=account.user).first()
    left = Decimal(shipment.sats) / SATS
    check(towns.purse(account, land, unit) == had - left, 'it was not taken off at once')
    towns.world.post(account, 'frontier_take', {'unit': unit, 'amount': str(amount)}, (land.pk,), expect='still on its way')
    towns.block()
    fee = towns.fee(towns.last('frontier_take'))
    check_wallet(towns, account, land, before, fee, unit, left)
    check_statement(towns, shipment, account, land)
    return shipment, fee


def check_statement(towns, shipment, account, land):
    """The transfer on the node carries the file whose sums the page shows."""
    from Frontier.wharf import check_statement as add_up
    ware = land.cargo[shipment.unit]
    outputs = [output['scriptPubKey'] for output in towns.node.rpc('getrawtransaction', shipment.action.txid, True)['vout']]
    sent = [(one['addresses'], one['asset']['amount'], one['asset']['message']) for one in outputs if (one.get('asset') or {}).get('message')]
    # A transfer of EVR can't carry it. The next statement names it.
    expected = [] if shipment.unit == 'evr' else [([account.address], Decimal(shipment.sats) / SATS, shipment.statement_cid)]
    check(sent == expected, f'the transfer is {sent}')
    document = towns.world.ipfs.json(shipment.statement_cid)
    ok, findings = add_up(document)
    check(ok and document == shipment.statement, f'the statement is not right: {findings}')
    check((document['sent']['asset'], document['sent']['to'], document['rules_hash']) == (ware.asset, account.address, land.rules_hash), 'it is about something else')
    now = {unit: towns.purse(account, land, unit) for unit in land.cargo}
    ends = {unit: Decimal(document['end'].get(unit, 0)) for unit in land.cargo}
    check(ends == now, f'the statement ends with {ends}, and the player has {now}')
    visitor = towns.world.client(towns.world.other)
    page = visitor.get(f'/arcade/frontier/statement/{shipment.pk}/').content.decode()
    check('Everything adds up' in page and 'is-wrong' not in page, 'the page of the statement does not add up')
    check(visitor.get(f'/arcade/frontier/statement/{shipment.pk}/?file').json() == document, 'the file is another one')
    check(account.user.username not in json.dumps(document), 'the statement names the player')


def first_days(towns, land, haven, ann, ben):
    """Bring coins, trade, gather, collect, and take coins and goods out."""
    in_fee = bring(towns, ann, land, 'coin', '900.55')
    bring(towns, ben, land, 'coin', 500)
    helper = towns.see(ann, land)['me']['residents'][0]['id']
    quote = towns.ask(ann, land, 'quote', good='berry', side='buy', amount='33.33')['result']
    order = {'good': 'berry', 'side': 'buy', 'amount': '33.33', 'least': quote['get'], 'key': 'one'}
    got = Decimal(towns.ask(ann, land, 'trade', **order)['result']['get'])
    towns.ask(ann, land, 'trade', **order)
    check((towns.purse(ann, land), towns.purse(ann, land, 'berry')) == (Decimal('867.22'), got), 'a trade that was sent twice happened twice')
    towns.ask(ann, land, 'gather', resident=helper, good='timber', hours=8)
    check('is busy' in towns.ask(ann, land, 'gather', ok=False, resident=helper, good='timber', hours=1), 'one quib went on two trips')
    towns.pass_time(hours=9)
    towns.ask(ann, land, 'collect', resident=helper)
    timber = towns.purse(ann, land, 'timber')
    check(timber > 0, 'nothing was gathered')
    towns.books()
    towns.ask(ann, land, 'trade', good='berry', side='sell', amount='100', least='0.01', key='two')

    first, out_fee = take(towns, ann, land, 'coin', '100.5')
    second, _fee = take(towns, ann, land, 'timber')
    check(Decimal(second.sats) / SATS == timber.quantize(Decimal('0.01'), ROUND_DOWN), 'the rounding is wrong')
    check(second.statement['previous'] == first.statement_cid and second.statement['start'] == first.statement['end'], 'the statements don\'t follow each other')
    check([kind for _number, _at, kind, _lines in first.statement['events']] == ['shipment_in', 'trade', 'collect', 'trade'],
          f'the statement tells of {[event[2] for event in first.statement["events"]]}')

    # A good that only comes whole.
    towns.ask(ann, land, 'trade', good='crystal', side='buy', amount='22.22', least='0.01', key='three')
    whole = towns.purse(ann, land, 'crystal')
    third, _fee = take(towns, ann, land, 'crystal')
    check(third.sats == int(whole) * SATS > 0 and towns.purse(ann, land, 'crystal') == whole - int(whole) > 0, f'{third.sats} of {whole} left')

    # In the other town all coins come from work: gather, sell, take them out, and bring them back.
    helper = towns.see(ann, haven)['me']['residents'][0]['id']
    towns.ask(ann, haven, 'gather', resident=helper, good='berry', hours=8)
    towns.pass_time(hours=9)
    towns.ask(ann, haven, 'collect', resident=helper)
    towns.ask(ann, haven, 'trade', good='berry', side='sell', amount=str(towns.purse(ann, haven, 'berry')), least='0.01')
    shipment, _fee = take(towns, ann, haven, 'coin')
    bring(towns, ann, haven, 'coin', Decimal(shipment.sats) / SATS)
    return in_fee, out_fee


def refusals(towns, land, ann):
    """Too little of something, and things that are no amount."""
    from Frontier import wharf
    from Media.kubo_api import StorageUnavailable
    from Chain.models import ChainAction
    broke, poor = towns.person('penniless', apples=5), towns.person('poor-of-town', evr='0.001', apples=5)
    before, count, had = [towns.wallet(one, land) for one in (ann, broke, poor)], ChainAction.objects.count(), towns.purse(ann, land)
    refused('you have none', wharf.bring, land, broke.user, 'coin', 5)
    refused('including network costs', wharf.bring, land, poor.user, 'coin', 5)
    refused('in your wallet', wharf.bring, land, ann.user, 'coin', 99999)
    refused('decimal', wharf.bring, land, ann.user, 'coin', '0.001')
    refused('more than zero', wharf.bring, land, ann.user, 'coin', '-5')
    refused('You can move at most', wharf.take, land, ann.user, 'coin', 99999)
    refused('nothing in this town', wharf.take, land, towns.world.miner.user, 'coin', 1)
    with patch('Frontier.wharf.store_asset_metadata', side_effect=StorageUnavailable('off')):
        refused('still in town', wharf.take, land, ann.user, 'coin', 1)
    check([towns.wallet(one, land) for one in (ann, broke, poor)] == before and ChainAction.objects.count() == count, 'a refusal cost something')
    check(towns.purse(ann, land) == had, 'a refusal took something in town')
    # An admin who can pay for one new asset and not for four opens nothing.
    from Frontier import open as opening
    from Frontier.models import Land
    thrifty = towns.person('thrifty', evr=150)
    lands = Land.objects.count()
    refused('Nothing was sent', opening.create_land, thrifty.user, 'Too Dear', {unit: {'name': f'DEAR{unit.upper()}'} for unit in land.wares})
    check((towns.node.evr(thrifty.address), Land.objects.count()) == (150, lands), 'a town that nobody can pay for was begun')
    # What is in town can't leave without EVR for the fee, and it stays there.
    towns.world.send_evr(towns.world.operator, broke, Decimal('0.2'))
    towns.block()
    bring(towns, broke, land, 'coin', 5)
    towns.world.send_evr(broke, towns.world.other, towns.node.evr(broke.address) - Decimal('0.015'))
    towns.block()
    refused('including network costs' if towns.node.evr(broke.address) else 'you have none', wharf.take, land, broke.user, 'coin')
    check(towns.purse(broke, land) == 5, 'a payment without a fee took coins')
    towns.books()


def lost_answers(towns, land, ann, ben):
    """The node stops answering while something is sent. Sometimes the coins are spent elsewhere before it is sent again."""
    from Frontier import wharf
    world, unit = towns.world, land.pk
    for arrives in (True, False):
        before, had = towns.wallet(ann, land), towns.purse(ann, land)
        with connection_breaks(arrives):
            shipment = wharf.bring(land, ann.user, 'coin', 10)
        check(shipment.action.status == 'sending', f'the payment is {shipment.action.status}')
        towns.resend()
        towns.block()
        check(towns.purse(ann, land) == had + 10, 'it did not count once')
        check_wallet(towns, ann, land, before, towns.fee(towns.last('frontier_bring')), 'coin', -10)

        before, had = towns.wallet(ann, land), towns.purse(ann, land)
        with connection_breaks(arrives):
            shipment = wharf.take(land, ann.user, 'coin', 10)
        refused('still on its way', wharf.take, land, ann.user, 'coin', 10)
        towns.resend()
        towns.block()
        check(towns.purse(ann, land) == had - 10, 'it did not leave once')
        check_wallet(towns, ann, land, before, towns.fee(towns.last('frontier_take')), 'coin', 10)
        shipment.refresh_from_db()
        check_statement(towns, shipment, ann, land)

    # The same coins twice: into town, and to a friend. Only the second one happens.
    before, had = towns.wallet(ann, land), towns.purse(ann, land)
    with connection_breaks(arrives=False):
        shipment = wharf.bring(land, ann.user, 'coin', 10)
    world.send_asset(ann, world.other, APPLES, before[1])
    towns.block()
    towns.resend()
    towns.block()
    shipment.action.refresh_from_db()
    check(shipment.action.status == 'failed' and towns.purse(ann, land) == had, f'coins that were spent elsewhere came in: {shipment.action.status}')
    check(towns.held(ann.address, APPLES) == 0, 'the coins are still in the wallet')
    world.send_asset(world.other, ann, APPLES, before[1])
    towns.block()

    # Ann's shipment out is lost, and Ben's takes the same piece of the pot.
    before, had = towns.wallet(ann, land), towns.purse(ann, land)
    with connection_breaks(arrives=False):
        shipment = wharf.take(land, ann.user, 'coin', 10)
    ben_had = towns.held(ben.address, APPLES)
    wharf.take(land, ben.user, 'coin', 20)
    towns.block(waiting={(unit, 'coin'): 10})
    towns.resend()
    towns.block()
    shipment.action.refresh_from_db()
    check(shipment.action.status == 'failed' and towns.purse(ann, land) == had, 'a shipment that never happened took coins')
    check(towns.wallet(ann, land) == before and towns.held(ben.address, APPLES) == ben_had + 20, 'the wallets are wrong')
    again, _fee = take(towns, ann, land, 'coin', 10)
    check([event[2] for event in again.statement['events']][-2:] == ['shipment_out', 'shipment_back'], 'the next statement does not tell of it')


def at_once(towns, land, ann, ben):
    """The same button five times at the same moment, and two players for the same piece of the pot."""
    from django.db import connection
    from Frontier import wharf
    from Chain.chain import ChainError

    def press(function, account, amount):
        try:
            return function(land, account.user, 'coin', amount)
        except ChainError as exc:
            return str(exc)
        finally:
            connection.close()

    def pressed(function, *who):
        with ThreadPoolExecutor(5) as pool:
            return [one for one in pool.map(lambda account: press(function, account, 7), who) if not isinstance(one, str)]
    before, had = towns.wallet(ann, land), towns.purse(ann, land)
    done = pressed(wharf.bring, *[ann] * 5)
    towns.block()
    check(done and towns.purse(ann, land) == had + 7 * len(done), f'{len(done)} payments brought {towns.purse(ann, land) - had}')
    check_wallet(towns, ann, land, before, sum(towns.fee(one.action) for one in done), 'coin', -7 * len(done))

    before, had = towns.wallet(ann, land), towns.purse(ann, land)
    out = pressed(wharf.take, *[ann] * 5)
    towns.block()
    check(len(out) == 1 and towns.purse(ann, land) == had - 7, f'five presses sent {len(out)} shipments')
    check_wallet(towns, ann, land, before, towns.fee(out[0].action), 'coin', 7)

    both = towns.held(ann.address, APPLES), towns.held(ben.address, APPLES)
    check(len(pressed(wharf.take, ann, ben)) == 2, 'two players at once were not both served')
    towns.block()
    check((towns.held(ann.address, APPLES), towns.held(ben.address, APPLES)) == (both[0] + 7, both[1] + 7), 'not both were paid')
    return len(done)


# ---------- Quibs ----------

def grow(play, account, is_grown=True):
    """A quib in a wallet. It is bought, hatched and taken out as always, and only its growing up is written into the database."""
    from Quibloom import quibs
    from Quibloom.care import EVOLVED, GROWS_INTO
    from Quibloom.models import Keeper, Quib
    play.world.send_evr(play.world.operator, account, Decimal(6))
    play.world.mine()
    quib = play.adopt(account)
    play.act(account, 'hatch', utc_offset=0)
    if is_grown:
        keeper = Keeper.objects.get(garden=play.garden, user=account.user)
        pet = {**keeper.pet, 'stage': EVOLVED, 'form': GROWS_INTO[quib.traits['kind']][0]}
        Keeper.objects.filter(pk=keeper.pk).update(pet=pet, care_from={}, care_log=[])
    quibs.take_out(play.garden, account.user)
    play.world.confirm('quibloom_take_out')
    check(play.node.asset(account.address, quib.asset) == 1, 'the quib is not in the wallet')
    return Quib.objects.select_related('vault').get(pk=quib.pk)


def life_of_a_quib(towns, land, haven, ann, ben):
    """From a wallet into town, security for a loan, bought by somebody else, and to the wallet of the buyer."""
    from Frontier import wharf
    from Frontier.models import Loan, Resident
    from Quibloom import coin
    world, node = towns.world, towns.node
    garden = coin.create_garden(world.operator.user, title='Nursery', coin_choice='existing', coin=APPLES, deposit='1', options=values())
    world.confirm('quibloom_open')
    play = Play(world, garden)
    quib, baby = grow(play, ann), grow(play, ben, is_grown=False)
    vault = quib.vault.address
    refused('Only fully grown quibs', wharf.settle_quib, land, ben.user, baby.asset)
    refused('not in your wallet', wharf.settle_quib, land, ben.user, quib.asset)
    check(node.evr(vault) == 0, 'something was left in the vault')
    # Only just too little EVR for the fee and the way back. The quib stays where it is.
    lender, evr = world.other, node.evr(ann.address)
    world.send_evr(ann, lender, evr - Decimal('0.055'))
    world.mine()
    # Either the fee or the way back is what it says is missing: that depends on what sending the rest away cost.
    refused(' EVR', wharf.settle_quib, land, ann.user, quib.asset)
    check(node.asset(ann.address, quib.asset) == 1 and not Resident.objects.filter(quib=quib).exists(), 'a quib left without its EVR')
    world.send_evr(lender, ann, evr - Decimal('0.1'))
    world.mine()

    before = towns.wallet(ann, land)
    world.post(ann, 'frontier_settle', {'asset': quib.asset}, (land.pk,), expect='is on its way into town')
    world.post(ann, 'frontier_settle', {'asset': quib.asset}, (land.pk,), expect='already lives in a town')
    resident = Resident.objects.get(quib=quib)
    check('not in your town' in towns.ask(ann, land, 'borrow', ok=False, amount='50', resident=resident.pk), 'a quib worked before it was there')
    towns.block()
    in_fee = towns.fee(towns.last('frontier_settle'))
    check((node.asset(vault, quib.asset), node.asset(ann.address, quib.asset), node.evr(vault)) == (1, 0, RESERVE), 'the quib is not in its vault')
    check_wallet(towns, ann, land, before, in_fee + RESERVE)
    refused('already lives in a town', wharf.settle_quib, haven, ann.user, quib.asset)

    had = towns.purse(ann, land)
    towns.ask(ann, land, 'borrow', amount='50', resident=resident.pk)
    check(towns.purse(ann, land) == had + 50, 'the loan was not paid out')
    refused('security for a loan', wharf.leave_town, land, ann.user, resident.pk)
    loan = Loan.objects.get(land=land)
    check('not for sale' in towns.ask(ben, land, 'buy_quib', ok=False, loan=loan.pk, most='100'), 'a good loan lost its quib')
    for days in range(1, 200):
        towns.pass_time(days=1)
        loan.refresh_from_db()
        if loan.status == 'sale':
            break
    check(loan.status == 'sale', 'the loan never got into trouble')
    refused('for sale', wharf.leave_town, land, ann.user, resident.pk)
    towns.books()

    # One press, and nobody is asked.
    towns.pass_time(hours=6)
    shown = next(one for one in towns.see(ben, land)['lodge']['others'] if one['id'] == loan.pk)
    had = towns.purse(ann, land), towns.purse(ben, land)
    paid = Decimal(towns.ask(ben, land, 'buy_quib', loan=loan.pk, most=shown['most'], key='buy')['result']['price'])
    towns.ask(ben, land, 'buy_quib', loan=loan.pk, most=shown['most'], key='buy')
    check(75 < paid < 100 and towns.purse(ben, land) == had[1] - paid, f'the quib cost {paid}')
    rest = towns.purse(ann, land) - had[0]
    check(0 < rest < paid - 75, f'{rest} was left for the one who lost the quib')
    towns.books()
    refused('not in your town', wharf.leave_town, land, ann.user, resident.pk)

    rented_out(towns, land, ben, ann, resident)
    evr = node.evr(ann.address), node.evr(ben.address)
    world.post(ben, 'frontier_leave', {'resident': resident.pk}, (land.pk,), expect='is on its way to your wallet')
    refused('on its way', wharf.leave_town, land, ben.user, resident.pk)
    towns.block()
    left = towns.last('frontier_leave')
    out_fee = towns.fee(left)
    check([node.asset(address, quib.asset) for address in (vault, ann.address, ben.address)] == [0, 0, 1], 'the quib did not go to its buyer')
    check((node.evr(ann.address), node.evr(ben.address), node.evr(vault)) == (evr[0], evr[1] + RESERVE - out_fee, 0), 'the reserve went elsewhere')
    check(play.message_of(left.txid) == quib.saved, 'the quib lost the record of its stats')
    resident.refresh_from_db()
    check(resident.status == 'gone', f'the quib is {resident.status}')

    troubles_of_quibs(towns, land, ben, quib)
    artisan(towns, land, ann, ben, quib)
    grown_start(towns, ben, quib)
    # It goes on in Quibloom as it was.
    from Quibloom import quibs
    quibs.bring_in(garden, ben.user, quib.asset)
    world.confirm('quibloom_bring_in')
    pet = play.keeper(ben).pet
    check((pet['stage'], pet['form']) == (quib.pet['stage'], quib.pet['form']), 'it is another pet')
    refused('not a quib that can move', wharf.settle_quib, land, ben.user, quib.asset)
    return days, paid, in_fee, out_fee


def grown_start(towns, account, quib):
    """In a town that opens as towns do now, a player starts with a grown quib of their own, and can then rent the town helper for EVR.
    The rent is a real payment to the pot, shared by the players whose quibs are out gathering, or on guard, or else kept in the chest."""
    from Frontier import hire, wharf
    from Frontier.models import Land, Resident, Settler
    world, node = towns.world, towns.node
    world.post(world.operator, 'frontier_create', {**form_of(world, 'Grown Cove'), 'coin-from': 'new', 'step': 'confirm'}, expect='is being set up')
    towns.block()
    cove = Land.objects.get(title='Grown Cove')
    check(cove.status == 'open' and cove.rules['start_grown'], 'the town does not start players with a grown quib')
    said = towns.ask(account, cove, 'trade', ok=False, good='berry', side='buy', amount='1', least='0.01')
    check('You start here with a quib of your own' in said, f'a player did something before a quib of theirs arrived: {said}')
    refused('Bring a grown one first', wharf.hire_helper, cove, account.user)
    world.post(account, 'frontier_settle', {'asset': quib.asset}, (cove.pk,), expect='is on its way into town')
    towns.block()
    check(Settler.objects.get(land=cove, user=account.user).started, 'the player did not start when the grown quib arrived')
    pot = node.evr(cove.pot.address)
    wharf.hire_helper(cove, account.user)
    towns.block()
    settler = Settler.objects.get(land=cove, user=account.user)
    helper = hire.rented_helper(settler)
    rent = hire.price(cove.rules)
    check(helper is not None and helper.until > 0 and node.evr(cove.pot.address) - pot == Decimal(rent) / SATS, 'the helper was not rented')
    towns.books()
    resident = Resident.objects.get(land=cove, quib=quib)
    world.post(account, 'frontier_leave', {'resident': resident.pk}, (cove.pk,), expect='is on its way to your wallet')
    towns.block()
    check(node.asset(account.address, quib.asset) == 1, 'the quib did not come back')


def artisan(towns, land, ann, ben, quib):
    """Ben funds his quib with EVR, Ann brings the goods for that. The rune is sold to her as an asset, and comes back into town."""
    from Frontier import rune_wharf, runes, wharf
    from Frontier.models import Craft, Resident, Rune
    from Media.asset_metadata import read_asset_metadata
    world, node = towns.world, towns.node
    world.post(ben, 'frontier_settle', {'asset': quib.asset}, (land.pk,), expect='is on its way into town')
    towns.block()
    home = Resident.objects.filter(quib=quib).last()
    bring(towns, ben, land, 'evr', '4.5')
    check(node.evr(land.pot.address) == Decimal('4.5'), 'the EVR is not in the pot')
    craft = towns.ask(ben, land, 'rune_fund', resident=home.pk, size='small', evr='4')['result']['craft']
    bring(towns, ann, land, 'coin', 200)
    for good, wants in next(one for one in towns.see(ann, land)['runes']['wanted'] if one['id'] == craft)['wants'].items():
        for number in range(40):
            if towns.purse(ann, land, good) >= Decimal(wants['missing']):
                break
            towns.ask(ann, land, 'trade', good=good, side='buy', amount='10', least='0.01', key=f'{good}{number}')
        towns.ask(ann, land, 'rune_deliver', craft=craft, good=good, amount=wants['missing'])
    check(towns.purse(ann, land, 'evr') == 4 and towns.purse(ben, land, 'evr') == Decimal('0.5'), 'the EVR did not go to who brought the goods')
    towns.pass_time(hours=3)
    check(not towns.see(ben, land)['runes']['mine']['runes'], 'the rune was there before its block')
    world.mine(16)
    towns.block()
    made = Craft.objects.get(pk=craft)
    check(made.status == Craft.DONE and made.secret == node.rpc('getblockhash', made.draw_height), f'the rune is {made.status}')
    check(runes.outcome(made.secret, made.word, made.odds) == (made.rune.level, made.rune.kind, made.rune.second), 'another rune was drawn')
    take(towns, ann, land, 'evr', '1.5')
    take(towns, ann, land, 'evr')
    take(towns, ben, land, 'evr')
    check(node.evr(land.pot.address) == 0, 'EVR was left')

    # To his wallet, to hers, and into town again.
    rune, before = made.rune, towns.wallet(ben, land)
    world.post(ben, 'frontier_rune_out', {'rune': rune.pk}, (land.pk,), expect='is on its way to your wallet')
    refused('busy', rune_wharf.take_out, land, ben.user, rune.pk)
    towns.block()
    rune.refresh_from_db()
    check(rune.status == Rune.OUT and node.asset(ben.address, rune.asset) == 1, f'the rune is {rune.status}')
    check_wallet(towns, ben, land, before, 5 + towns.fee(towns.last('frontier_rune_out')))
    found = node.rpc('getassetdata', rune.asset)
    metadata = world.ipfs.json(found['ipfs_hash'])
    check(not read_asset_metadata(metadata, rune.asset).problems and found['reissuable'] == 0, 'its metadata breaks the specification')
    world.send_asset(ben, ann, rune.asset, Decimal(1))
    world.mine()
    refused('not in your wallet', rune_wharf.bring_in, land, ben.user, rune.asset)
    earner = rune_wharf.earner_of(rune)
    earned = node.evr(earner)
    world.post(ann, 'frontier_rune_in', {'asset': rune.asset}, (land.pk,), expect='is on its way into town')
    towns.block()
    if world.has_tolls:
        # The rune pays whoever has the artisan that made it, each time it is sent: here Ben, when Ann brings it in.
        check(node.evr(earner) - earned == rune_wharf.RUNE_TOLL, f'the maker earned {node.evr(earner) - earned}')
    check(metadata['evrmore_asset']['type'] == 'Unique asset', 'its metadata does not say what it is')
    rune.refresh_from_db()
    check(rune.status == Rune.HERE and rune.settler.user_id == ann.user.pk, f'the rune is {rune.status} at {rune.settler}')
    check(node.asset(ann.address, rune.asset) == 0, 'the asset is still there')
    towns.fee(towns.last('frontier_rune_in'))

    # She sells it to him for coins, and his quib uses it and leaves without it.
    offer = towns.ask(ann, land, 'board_offer', what='rune', rune=rune.pk, price='1', money='coin')['result']['offer']
    bring(towns, ben, land, 'coin', 5)
    towns.ask(ben, land, 'board_buy', offer=offer, price='1')
    towns.ask(ben, land, 'rune_on', rune=rune.pk, resident=home.pk)
    wharf.leave_town(land, ben.user, home.pk)
    towns.block()
    rune.refresh_from_db()
    check(rune.on_id is None and node.asset(ben.address, quib.asset) == 1, 'the quib left with its rune')


def rented_out(towns, land, owner, renter, resident):
    """While somebody else uses a quib nobody can take it to a wallet. It goes back to its owner by itself."""
    from Frontier import wharf
    from Frontier.models import Lease
    towns.ask(owner, land, 'rent_offer', resident=resident.pk, price='2', share=20, days=3)
    offer = towns.see(renter, land)['rentals']['offers'][0]
    had = towns.purse(owner, land), towns.purse(renter, land)
    towns.ask(renter, land, 'rent_take', offer=offer['id'], days=1)
    check((towns.purse(owner, land), towns.purse(renter, land)) == (had[0] + Decimal('1.9'), had[1] - 2), 'the rent is wrong')
    refused('You rented this quib out', wharf.leave_town, land, owner.user, resident.pk)
    refused('', wharf.leave_town, land, renter.user, resident.pk)
    check('ok' not in towns.ask(renter, land, 'borrow', ok=False, amount='1', resident=resident.pk), 'somebody borrowed on a rented quib')
    resident.refresh_from_db()
    check((resident.hold, resident.status) == ('rented', 'here'), 'a rented quib moved')
    towns.books()
    towns.pass_time(days=1, minutes=1)
    resident.refresh_from_db()
    check((resident.hold, Lease.objects.get(pk=offer['id']).status) == ('', 'over'), 'a rented quib did not go back')
    check(resident.settler.user_id == owner.user.pk, 'a rented quib went to somebody else')
    refused('not in your town', wharf.leave_town, land, renter.user, resident.pk)
    towns.books()


def troubles_of_quibs(towns, land, ben, quib):
    """Lost answers, refusals, five presses, and fees that rose above what came along."""
    from django.db import connection
    from Frontier import wharf
    from Frontier.models import Resident
    from Chain.chain import ChainError
    from Wallet.rpc import TransactionRejected
    node, vault = towns.node, quib.vault.address

    def stay():
        return Resident.objects.filter(quib=quib).last()

    def together(function, *args):
        def press(_attempt):
            try:
                return function(land, ben.user, *args)
            except ChainError:
                return None
            finally:
                connection.close()
        with ThreadPoolExecutor(5) as pool:
            done = [one for one in pool.map(press, range(5)) if one]
        check(len(done) == 1, f'five presses moved it {len(done)} times')
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        refused('did not accept', wharf.settle_quib, land, ben.user, quib.asset)
    check(stay().status == 'gone', 'a quib that never came takes up a place')
    with connection_breaks(arrives=False):
        wharf.settle_quib(land, ben.user, quib.asset)
    check(stay().status == 'arriving', 'the quib is there too early')
    towns.resend()
    towns.block()
    check(stay().status == 'here' and node.evr(vault) == RESERVE, 'the quib did not come once')
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        refused('did not accept', wharf.leave_town, land, ben.user, stay().pk)
    check(stay().status == 'here', 'a refusal took the quib')

    before = node.evr(ben.address)
    with higher_fees():
        wharf.leave_town(land, ben.user, stay().pk)
    towns.block()
    fee = towns.fee(towns.last('frontier_leave'))
    check(fee > RESERVE and node.evr(ben.address) == before + RESERVE - fee, f'with a fee of {fee} the wallet is wrong')
    check((node.asset(ben.address, quib.asset), node.evr(vault)) == (1, 0), 'the quib did not leave')

    before = node.evr(ben.address)
    together(wharf.settle_quib, quib.asset)
    towns.block()
    check(node.evr(ben.address) == before - RESERVE - towns.fee(towns.last('frontier_settle')), 'five presses cost more than one')
    together(wharf.leave_town, stay().pk)
    towns.block()
    check((node.asset(ben.address, quib.asset), stay().status) == (1, 'gone'), 'the quib did not leave once')


# ---------- The admin, and the end ----------

def running(towns, land, ann):
    """Adding to a town, and a pause in which everybody can still take out what they have."""
    from Frontier import wharf
    from Frontier.models import Shipment
    world, admin = towns.world, towns.world.operator
    before = towns.wallet(admin, land)
    world.post(admin, 'frontier_supply', {'unit': 'coin', 'amount': '250.75'}, (land.pk,), expect='Gave 250.75')
    towns.block()
    check_wallet(towns, admin, land, before, towns.fee(towns.last('frontier_supply')), 'coin', Decimal('-250.75'))
    wharf.bring(land, ann.user, 'coin', 3)
    had = towns.purse(ann, land)
    world.post(admin, 'frontier_pause', {'paused': 'yes'}, (land.pk,), expect='is paused')
    towns.block()
    check(towns.purse(ann, land) == had + 3, 'what was on its way was lost in the pause')
    refused('is paused', wharf.bring, land, ann.user, 'coin', 3)
    check('paused' in towns.ask(ann, land, 'collect_all', ok=False), 'a paused town was played')
    take(towns, ann, land, 'coin')
    check(towns.purse(ann, land) < Decimal('0.01'), 'not all could be taken out')
    world.post(admin, 'frontier_pause', {'paused': 'no'}, (land.pk,), expect='open again')
    page = towns.town_page(admin, land, 'manage_land')
    check(land.title in page and not Shipment.objects.filter(action__status='sending').exists(), 'something is still open')


def guild_badges(towns, land):
    """A guild with a badge on Evrmore: made by its leader, collected by a member, and taken back after the member left."""
    from Frontier.models import GuildBadge
    gil, gus, eve = (towns.person(f'{name}-of-town', evr=evr, apples=150) for name, evr in (('gil', 1005), ('gus', 5), ('eve', 5)))
    for one in (gil, gus, eve):
        bring(towns, one, land, 'coin', 120)
    guild = towns.ask(gil, land, 'guild_found', name='Tide Riders', crest=1)['result']['guild']
    towns.ask(gil, land, 'guild_open', open=True)
    towns.ask(gus, land, 'guild_join', guild=guild)
    has = lambda one: towns.node.rpc('checkaddresstag', one.address, '#TIDERIDERS') is True  # noqa: E731

    def press(one, do, expect, **data):
        return towns.world.post(one, 'frontier_guild', {'do': do, **data}, (land.pk,), expect=expect)
    press(gus, 'make', 'Only the leader', name='TIDERIDERS')
    press(gus, 'collect', 'no badge yet')
    press(gil, 'make', 'is being made', name='tideriders')
    press(gus, 'collect', 'no badge yet')
    towns.block()
    check(GuildBadge.objects.get().club.badge == '#TIDERIDERS' and towns.held(gil.address, '#TIDERIDERS') == 1, 'the badge was not made')
    before, leader = towns.node.evr(gus.address), towns.node.evr(gil.address)
    press(gus, 'collect', 'on its way')
    towns.block()
    paid = before - towns.node.evr(gus.address)
    check(has(gus) and Decimal('0.1') < paid < Decimal('0.2'), f'the badge did not arrive, or cost {paid}')
    check(towns.node.evr(gil.address) == leader and towns.held(gil.address, '#TIDERIDERS') == 1, 'the leader paid for the badge of a member')
    press(gus, 'collect', 'have the badge already')
    answer = towns.world.client(eve).post(f'/arcade/frontier/{land.pk}/guild/', {'do': 'collect'})
    check(answer.status_code == 404 and not has(eve), 'a stranger got the badge')
    press(gil, 'take', 'belongs to somebody in your guild', address=gus.address)
    towns.ask(gus, land, 'guild_leave')
    check('Not in the guild now' in towns.town_page(gil, land, 'guild'), 'the page does not say who left')
    press(gil, 'take', 'is being taken back', address=gus.address)
    towns.block()
    check(not has(gus), 'the badge is still there')
    return paid


def everything_adds_up(towns, supplies):
    """Nothing appeared or vanished, nothing is on its way, and no town paid for anything."""
    from Frontier import wharf
    from Frontier.manage import _money
    from Frontier.models import Land
    from Chain.models import ChainAction
    towns.block()
    mine = ChainAction.objects.filter(kind__startswith='frontier')
    check(not mine.filter(status__in=('sending', 'sent')).exists(), 'something is still on its way')
    for land in Land.objects.here():
        check(_money(land)['state'] == 'right' and not any(found.exists() for found in wharf.on_the_way(land)), f'{land} is not settled')
        for ware in land.wares.values():
            found = sum(towns.node.rpc('listaddressesbyasset', ware.asset).values())
            check(found == supplies.get(ware.asset, Decimal(ware.amount_sats) / SATS), f'there are {found} {ware.asset} now')
        for shipment in land.shipments.filter(action__status='confirmed'):
            pays_for_itself(towns, shipment, land.pot.address)
    return mine.filter(status='confirmed').count()


def pays_for_itself(towns, shipment, pot):
    """The pot gives and gets what the shipment says, and never EVR for a fee."""
    action = shipment.action
    transaction = towns.node.rpc('getrawtransaction', action.txid, True)
    sources = [towns.node.rpc('getrawtransaction', one['txid'], True)['vout'][one['vout']] for one in transaction['vin']]
    came = sum(sign * one['value'] for sign, outputs in ((1, transaction['vout']), (-1, sources)) for one in outputs if one['scriptPubKey']['addresses'] == [pot])
    # The rent of the town helper comes in like EVR that a player brings (hire.py).
    should = 0 if shipment.unit != 'evr' else Decimal(shipment.sats) / SATS * (1 if shipment.kind in ('in', 'hire') else -1)
    check(came == should, f'{action} moved {came} EVR of the pot, not {should}')


def run(world):
    from Frontier import clock
    world.set_up_house()
    towns = Towns(world)
    supplies = {coin: sum(world.node.rpc('listaddressesbyasset', coin).values()) for coin in (APPLES, TICKETS)}
    usual = clock.now
    with patch('Frontier.clock.now', lambda land: usual(land) + towns.ahead), patch('Frontier.manage.storage_is_ready', lambda: True), \
            patch('Quibloom.fund.look'):
        land, mixed_fee = open_mixed(towns)
        haven, new_fee = open_new(towns)
        ann, ben = towns.person('ann-of-town', evr=20, apples='1000.99'), towns.person('ben-of-town', evr=20, apples=800)
        in_fee, out_fee = first_days(towns, land, haven, ann, ben)
        refusals(towns, land, ann)
        lost_answers(towns, land, ann, ben)
        presses = at_once(towns, land, ann, ben)
        days, price, quib_in, quib_out = life_of_a_quib(towns, land, haven, ann, ben)
        badge = guild_badges(towns, land)
        running(towns, land, ann)
        count = everything_adds_up(towns, supplies)
    return (
        f'fees in EVR: open with two new assets {mixed_fee}, with four {new_fee}, bring {in_fee}, take {out_fee}, quib in {quib_in}, quib out {quib_out}, guild badge {badge}; '
        f'a quib was for sale after {days} days and sold for {price.normalize():f}; five presses of bring made {presses} payments; '
        f'{count} payments confirmed, and the books were right after each of {towns.blocks} blocks'
    )

