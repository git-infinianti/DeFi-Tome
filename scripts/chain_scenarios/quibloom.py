"""Quibloom: three games at once, each with its own coin, a proof of game with every payment, and quibs.

Rounds are really played, with a clock that only the scenario moves, and proofs are read back
from the payments on the node. Every quib is an asset, whose making, moves and end are read there too.
"""
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace
from unittest.mock import patch

import requests
from e2e_regtest import MODE, REAL_POST, check

from .pools import PoolCheck

SETUP_COST = 100
SUPPLY = 1_000_000_000
# EVR that lies at the address of a game from the start. It must still be there at the end.
BAIT = 1


class Play:
    """One game as its players and the node see it."""

    # Always ahead of the real time, so that nothing else moves the pets.
    clock = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=1)

    def __init__(self, world, garden):
        from Tome.rpc_client import using_network_mode
        from Quibloom import coin
        from Wallet.rpc import _resolve_burn_address
        self.world, self.node, self.coin, self.garden = world, world.node, coin, garden
        self.name, self.pot = garden.coin, garden.pot.address
        with using_network_mode(MODE):
            self.burn = _resolve_burn_address('global_burn_address')

    def held(self, address):
        return self.node.evr(address) if self.name == 'EVR' else self.node.asset(address, self.name)

    def act(self, account, action, **data):
        from Quibloom import game
        with patch('Quibloom.game.timezone.now', lambda: Play.clock):
            return game.act(self.garden, account.user, action, data)[1]

    def state(self, account):
        from Quibloom import game
        with patch('Quibloom.game.timezone.now', lambda: Play.clock):
            return game.state(self.garden, account.user)

    def adopt(self, account):
        from Quibloom import quibs
        quib = quibs.adopt(self.garden, account.user, f'word of {account.user.username}')
        self.world.confirm('quibloom_adopt')
        check(quib.status == 'playing', f'the quib is {quib.status}')
        return quib

    def play(self, account, spare=5):
        """Play one real round, and look after the pet. Returns what the site made of the round.

        spare: EVR for the fees of later payments, on top of what a quib costs.
        """
        from Quibloom import quibs
        from Quibloom.care import EGG
        from Quibloom.game import GameError
        from Quibloom.test_round import play
        if self.state(account)['needs_quib']:
            cost = quibs.cost(self.garden, account.user)
            self.world.send_evr(self.world.operator, account, cost['total'] + spare)
            self.world.mine()
            self.adopt(account)
        if self.keeper(account).pet['stage'] == EGG:
            self.act(account, 'hatch', utc_offset=0)
        for _hour in range(48):
            Play.clock += timedelta(hours=1)
            try:
                self.care(account)
                drawn = self.act(account, 'round_start', width=328, height=500)['round']
                break
            except GameError as exc:
                check('asleep' in str(exc) or 'happy' in str(exc), f'no round: {exc}')
        played = play(drawn['seed'], drawn['width'], drawn['height'], drawn['net'], every=20)
        Play.clock += timedelta(seconds=played.clock / 60)
        result = self.act(account, 'round_end', taps=played.taps, end=played.clock)['round_result']
        check(result['score'] == played.score > 0, f'the site counted {result} for a score of {played.score}')
        return result

    def care(self, account):
        """Feed and clean the pet as far as it lets, because a neglected one earns nothing. The bag stays as it was."""
        from Quibloom.game import GameError
        from Quibloom.models import Keeper
        keeper = self.keeper(account)
        mine = Keeper.objects.filter(pk=keeper.pk)
        mine.update(bag={**keeper.bag, 'sun_drop': 9, 'cloth': 9})
        for action in ('feed', 'wipe'):
            for _time in range(4):
                try:
                    self.act(account, action, kind='sun')
                except GameError:
                    break
        mine.update(bag=keeper.bag)

    def credit(self, account, amount):
        """Earned coins without a real round, for what is only about sending them."""
        from Chain.chain import to_sats
        from Quibloom.models import Keeper, ProofEntry
        keeper = self.keeper(account)
        ProofEntry.objects.create(keeper=keeper, kind='round', amount_sats=to_sats(amount), data={})
        Keeper.objects.filter(pk=keeper.pk).update(earned_sats=keeper.earned_sats + to_sats(amount))

    def keeper(self, account):
        from Quibloom import game
        return game.keeper_for(self.garden, account.user)

    def earned(self, account):
        from Quibloom import game
        return Decimal(game.state(self.garden, account.user)['earned'])

    def bag(self, account, item):
        return self.keeper(account).bag.get(item, 0)

    def collect(self, account):
        return self.coin.collect(self.garden, account.user)

    def buy(self, account, **items):
        return self.coin.buy(self.garden, account.user, items)

    def proof_on_the_node(self, payout):
        """The proof that a payment points to, found with nothing but the transaction."""
        from Quibloom.coin import cid_digest
        if self.name != 'EVR':
            return self.message_of(payout.action.txid)
        outputs = self.node.rpc('getrawtransaction', payout.action.txid, True)['vout']
        notes = [output['scriptPubKey']['hex'][4:] for output in outputs if output['scriptPubKey']['type'] == 'nulldata']
        check(len(notes) == 1, f'the payment has {len(notes)} notes')
        return next(self.world.ipfs.json(cid) for cid in self.world.ipfs.files if cid_digest(cid) == notes[0])

    def message_of(self, txid):
        """The file on IPFS that an asset was sent with."""
        scripts = [output['scriptPubKey'] for output in self.node.rpc('getrawtransaction', txid, True)['vout']]
        messages = [script['asset']['message'] for script in scripts if script.get('asset', {}).get('message')]
        check(len(messages) == 1, f'the payment has {len(messages)} messages')
        return self.world.ipfs.json(messages[0])

    def check_payout(self, payout, account):
        """The proof on the node is right, and is about this payment."""
        from Quibloom.proof import check_proof
        document = self.proof_on_the_node(payout)
        ok, findings = check_proof(document)
        check(ok, f'the proof is not right: {findings}')
        check(document == payout.proof, 'the proof on the node is another one')
        about = document['to'], Decimal(document['amount'])
        check(about == (account.address, payout.amount), f'the proof is about {about}')
        check(document['rules_hash'] == self.garden.rules_hash, 'the proof is not about this game')
        return document


def refused(reason, function, *args, **kwargs):
    from Chain.chain import ChainError
    from Quibloom.game import GameError
    try:
        function(*args, **kwargs)
    except (ChainError, GameError) as exc:
        check(reason in str(exc), f'refused with "{exc}", expected "{reason}"')
    else:
        check(False, f'this was not refused: {reason}')


def values(**changes):
    """The options of a game in which every reward pays in full, so that amounts can be added up by hand."""
    from Quibloom import options
    from Quibloom.test_game import FLAT
    return {**options.to_json({**options.defaults(), **FLAT}), 'fund_days': '1', 'catches_per_day': '100000', **changes}


def open_games(world):
    """A new coin, an existing coin with decimals, and EVR, opened by the operator within one block."""
    from django.core.management import call_command
    from Quibloom import coin
    from Quibloom.models import Garden
    node, operator = world.node, world.operator
    before = node.evr(operator.address), node.asset(operator.address, 'APPLES')
    meadow = coin.create_garden(operator.user, title='Meadow', coin_choice='new', options=values(burn_percent='50', upkeep_first_days='30'))
    orchard = coin.create_garden(
        operator.user, title='Orchard', coin_choice='existing', coin='APPLES', deposit='300.25', options=values(
            upkeep_first_days='30', catches_per_day='400', care_per_hour='1.5', per_catch='0.25', min_collect='1', burn_percent='25', price_cloth='0.75',
            needs_speed='50',
        ),
    )
    river = coin.create_garden(
        operator.user, title='River', coin_choice='existing', coin='EVR', deposit='20', options=values(
            upkeep_first_days='30', catches_per_day='400', care_per_hour='0.01', per_catch='0.0125', min_collect='0.05', burn_percent='100', price_cloth='0.03',
            grown_bonus='0',
        ),
    )
    refused('being set up', coin.require_open, meadow)
    world.confirm('quibloom_open')
    call_command('refresh_quibloom', stdout=StringIO())
    check(Garden.objects.filter(status='open').count() == 3, 'the games did not open')
    fees = [garden.open_action.fee_evr for garden in (meadow, orchard, river)]
    check(before[0] - node.evr(operator.address) == SETUP_COST + 20 + sum(fees), 'opening the games cost something else')
    check(before[1] - node.asset(operator.address, 'APPLES') == Decimal('300.25'), 'the deposit is wrong')

    data = node.rpc('getassetdata', meadow.coin)
    from Settings import coin_supply
    check((data['units'], data['reissuable']) == (0, int(coin_supply.new_coins_reissuable())), f'the coin is wrong: {data}')
    terms = world.ipfs.json(data['ipfs_hash'])['practice']
    check((terms['fund'], terms['rules_hash']) == (meadow.pot.address, meadow.rules_hash), f'the terms are {terms}')
    plays = [Play(world, garden) for garden in (meadow, orchard, river)]
    check([play.held(play.pot) for play in plays] == [SUPPLY, Decimal('300.25'), 20], 'the funds are wrong')
    for play in plays[:2]:
        world.send_evr(operator, SimpleNamespace(address=play.pot), Decimal(BAIT))
    world.mine()
    return plays, fees[0]


def first_play(play, pip):
    """A player plays, collects and buys, and pays the network fee of both."""
    world, node = play.world, play.node
    play.play(pip, spare=0)
    play.play(pip)
    earned = play.earned(pip)
    # What the quib left over is less than a fee. Nobody pays instead.
    refused('including network costs', play.collect, pip)
    broke = world.make_user('broke')
    play.credit(broke, 10)
    refused('and you have none', play.collect, broke)
    check((play.earned(pip), play.earned(broke)) == (earned, 10), 'a refused collect took something')
    world.send_evr(world.operator, pip, Decimal(5))
    world.mine()

    shown, before = play.coin.fee_estimates(play.garden, pip.user), node.evr(pip.address)
    check(shown['wallet_evr'] == before, f'{shown["wallet_evr"]} EVR was shown, not {before}')
    collected = play.collect(pip)
    check(collected.amount == earned, f'{collected.amount} was paid, not {earned}')
    # Spends the coins before they are in a block.
    bought = play.buy(pip, sun_drop=1, cloth=1)
    check(bought.delivered_at and (bought.total, bought.burned) == (11, 5), f'the order is {bought.__dict__}')
    world.confirm('quibloom_buy')
    check(play.held(pip.address) == earned - 11, f'the player has {play.held(pip.address)}')
    check(play.held(play.burn) == 5 and play.held(play.pot) == SUPPLY - earned + 6, 'the burn or the fund is wrong')
    fees = collected.action.fee_evr, bought.action.fee_evr
    check(before - node.evr(pip.address) == sum(fees), 'the player did not pay exactly the two fees')
    check(node.evr(play.pot) == BAIT, 'the game paid')
    check_estimates(shown, collect=fees[0], buy=fees[1])
    document = play.check_payout(collected, pip)
    check({'round', 'care'} <= {entry['kind'] for entry in document['entries']}, 'the proof does not hold what was done')
    return fees, document


def check_estimates(shown, **paid):
    for name, fee in paid.items():
        check(fee * Decimal('0.9') <= shown[name] <= 2 * fee, f'{name} cost {fee}, and {shown[name]} was shown')


def forgeries(play, pip, document):
    """Proofs that someone changed, and rounds that were not played."""
    from Quibloom.proof import check_proof, rules_hash

    def forged(change):
        fake = copy.deepcopy(document)
        change(fake)
        return fake

    def first(fake, kind):
        return next(entry for entry in fake['entries'] if entry['kind'] == kind)

    def more_score(fake):
        entry = first(fake, 'round')
        entry['data']['score'] += 5
        entry['data']['counted'] += 5
        entry['amount'] = str(Decimal(entry['amount']) + 5)
        fake['amount'] = str(Decimal(fake['amount']) + 5)

    def better_rules(fake):
        fake['rules']['per_catch'] = '1000'
        fake['rules_hash'] = rules_hash(fake['rules'], fake['coin'])

    fakes = {
        'a higher amount': lambda fake: fake.update(amount=str(Decimal(fake['amount']) + 1)),
        'a higher score': more_score,
        'another seed': lambda fake: first(fake, 'round')['data'].update(seed='ab' * 32),
        'a round twice': lambda fake: fake['entries'].append(copy.deepcopy(first(fake, 'round'))),
        'better care': lambda fake: first(fake, 'care')['data']['pet'].update(food=100, happy=100, care_sum=5),
        'other rules': better_rules,
    }
    for name, change in fakes.items():
        check(not check_proof(forged(change))[0], f'a proof with {name} was believed')

    for _hour in range(24):
        Play.clock += timedelta(hours=1)
        try:
            play.act(pip, 'round_start', width=328, height=500)
            break
        except Exception as exc:
            check('asleep' in str(exc) or 'happy' in str(exc), f'no round: {exc}')
    before = play.earned(pip)
    # A thousand ticks take 17 seconds, and no time has passed.
    refused('faster than time', play.act, pip, 'round_end', taps=[], end=1000)
    check(play.earned(pip) == before, 'a round that was not played earned something')
    return len(fakes)


def other_coins(orchard, river, pip, kim):
    """Two more games at the same time, one with decimals and one with EVR."""
    world, node = orchard.world, orchard.node
    paid = []
    for play, account in ((orchard, pip), (orchard, kim), (river, pip)):
        result = play.play(account)
        before, fund = play.held(account.address), play.held(play.pot)
        payout = play.collect(account)
        world.confirm('quibloom_collect')
        check(payout.amount >= Decimal(result['earned']) > 0, 'the round was not paid')
        spent = payout.action.fee_evr if play is river else 0
        check(play.held(account.address) - before == payout.amount - spent, 'the payment is not exact')
        check(fund - play.held(play.pot) == payout.amount, 'the fund is wrong')
        document = play.check_payout(payout, account)
        check(play.keeper(account).earned_sats == Decimal(document['carried_out']) * 10 ** 8, 'the rest was not kept')
        paid.append(payout)

    for play, account, total, burned in (
        (orchard, pip, Decimal('1.5'), Decimal('0.37')), (river, pip, Decimal('0.06'), Decimal('0.06')),
    ):
        before = [play.held(address) for address in (account.address, play.burn, play.pot)]
        order = play.buy(account, cloth=2)
        world.confirm('quibloom_buy')
        after = [play.held(address) for address in (account.address, play.burn, play.pot)]
        spent = order.action.fee_evr if play is river else 0
        check([new - old for old, new in zip(before, after)] == [-total - spent, burned, total - burned],
              f'buying in {play.garden} moved {before} to {after}')
    refused('You have earned 0 so far', orchard.collect, world.seller)

    # The whole EVR fund is for rewards: the fee is the player's.
    river.credit(kim, 100)
    before, fund = node.evr(kim.address), node.evr(river.pot)
    payout = river.collect(kim)
    world.confirm('quibloom_collect')
    check(node.evr(kim.address) - before == payout.amount - payout.action.fee_evr, 'the last EVR was not paid')
    check(payout.amount == fund and node.evr(river.pot) == 0, f'{node.evr(river.pot)} EVR stayed behind')
    river.coin.deposit(world.operator.user, river.garden, '3')
    river.coin.set_paused(river.garden, True)
    refused('is paused', river.buy, pip, cloth=1)
    check(river.collect(kim).amount == 3, 'a paused game did not pay')
    world.confirm('quibloom_collect')
    river.coin.set_paused(river.garden, False)
    return paid[0].action.fee_evr, paid[-1].action.fee_evr


@contextmanager
def connection_breaks(arrives):
    """The node stops answering while a transaction is sent, which may or may not have arrived."""
    broken = []

    def post(url, *args, **kwargs):
        sending = (kwargs.get('json') or {}).get('method') == 'sendrawtransaction'
        if sending and arrives and not broken:
            REAL_POST(url, *args, **kwargs)
        if sending or broken:
            broken.append(True)
            raise requests.exceptions.ReadTimeout('e2e: no answer')
        return REAL_POST(url, *args, **kwargs)
    with patch('Tome.rpc_client.requests.post', post):
        yield
    check(broken, 'nothing was sent')


def troubles(play, pip):
    """Lost answers, refusals, no file storage and too few coins."""
    from Media.kubo_api import StorageUnavailable
    from Chain.actions import refresh_actions
    from Wallet.rpc import TransactionRejected
    world, coin = play.world, play.coin

    def settle():
        with patch('Chain.actions.STILL_SENDING', timedelta(minutes=-1)):
            # The first visit sends a missing transaction again, the second one finds it.
            refresh_actions(pip.user)
            refresh_actions(pip.user)
        coin.deliver_paid(play.garden, pip.user)
        coin.deliver_paid()

    for count, arrives in enumerate((True, False), start=1):
        play.play(pip)
        earned, before = play.earned(pip), play.held(pip.address)
        with connection_breaks(arrives):
            payout = play.collect(pip)
        refused('from 10 Spark on', play.collect, pip)
        settle()
        world.confirm('quibloom_collect')
        check(play.held(pip.address) - before == earned == payout.amount, 'the player was not paid once')
        play.check_payout(payout, pip)

        before = play.held(pip.address)
        with connection_breaks(arrives):
            order = play.buy(pip, soft_brush=1)
        check(order.action.status == 'sending', f'the payment is {order.action.status}')
        coin.deliver_paid()
        check(not order.delivered_at and play.bag(pip, 'soft_brush') == count - 1, 'unpaid items were delivered')
        settle()
        check(play.bag(pip, 'soft_brush') == count, 'the item was not delivered exactly once')
        world.confirm('quibloom_buy')
        check(before - play.held(pip.address) == 14, 'the player did not pay once')

    play.play(pip)
    earned, before = play.earned(pip), play.held(pip.address)
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        refused('did not accept', play.buy, pip, soft_brush=1)
        refused('did not accept', play.collect, pip)
    with patch('Quibloom.coin.store_asset_metadata', side_effect=StorageUnavailable('off')):
        refused('stays yours', play.collect, pip)
    check(play.earned(pip) == earned and play.bag(pip, 'soft_brush') == 2, 'a refusal changed something')
    refused('This costs 3000 Spark, and you have', play.buy, pip, skip_day=1)
    refused('Your bag has room for 3 more', play.buy, pip, soft_brush=4)
    world.mine()
    check(play.held(pip.address) == before, 'a refused payment moved coins')
    # What was given back can still be proven and collected.
    payout = play.collect(pip)
    world.confirm('quibloom_collect')
    check(payout.amount == earned, 'not everything was given back')
    play.check_payout(payout, pip)


def races(play, pip, kim):
    """At the same moment: one player five times, and two players."""
    from django.db import connection
    from Chain.chain import AtomicTransaction, ChainError
    world = play.world

    def collect(_attempt):
        try:
            return play.collect(pip).amount
        except ChainError:
            return 0
        finally:
            connection.close()
    play.play(pip)
    earned, before = play.earned(pip), play.held(pip.address)
    with ThreadPoolExecutor(5) as pool:
        paid = list(pool.map(collect, range(5)))
    world.mine()
    check(sorted(paid) == [0, 0, 0, 0, earned], f'five collects at once paid {paid}')
    check(play.held(pip.address) - before == earned, 'the player was not paid once')

    # Someone else collects after this transaction was signed, but before it is sent.
    build, turns = AtomicTransaction.build, []

    def overtaken(transaction):
        signed = build(transaction)
        if not turns:
            turns.append(True)
            turns.append(play.collect(kim))
        return signed
    play.play(pip)
    play.play(kim)
    earned, before = play.earned(pip), play.held(pip.address)
    with patch.object(AtomicTransaction, 'build', overtaken):
        payout = play.collect(pip)
    check([item.action.status for item in play.keeper(pip).payouts.all()[:2]] == ['sent', 'failed'],
          'the network did not refuse the first attempt')
    world.confirm('quibloom_collect')
    check(play.held(pip.address) - before == earned and play.held(kim.address) == turns[1].amount, 'they were not paid')
    play.check_payout(payout, pip)
    play.check_payout(turns[1], kim)


def one_block(play, lou):
    """How many players the fund can serve within one block, and what happens after that."""
    from Chain.chain import ChainError
    world = play.world
    world.send_evr(world.operator, lou, Decimal(20))
    world.mine()
    before, evr, served = play.held(lou.address), world.node.evr(lou.address), 0
    while served < 400:
        play.credit(lou, 10)
        try:
            play.collect(lou)
        except ChainError as exc:
            check('since the last block' in str(exc), f'unexpected refusal: {exc}')
            break
        served += 1
    check(play.earned(lou) == 10, 'the refused coins were not given back')
    world.mine()
    play.collect(lou)
    world.confirm('quibloom_collect')
    check(play.held(lou.address) - before == (served + 1) * 10, 'the payments do not add up')
    pieces = world.node.rpc('getaddressutxos', {'addresses': [lou.address], 'assetName': play.name})
    check(len(pieces) < play.coin.JOIN_PIECES, f'the coins are still in {len(pieces)} pieces')
    fees = [payout.action.fee_evr for payout in play.keeper(lou).payouts.filter(action__status='confirmed')]
    check(evr - world.node.evr(lou.address) == sum(fees), 'the player did not pay exactly the fees')
    return served, max(fees)


def ordinary_coin(play):
    """Spark in a token pool against EVR, bought there, spent in the game, sent on, and used for another game."""
    from Frontier.house.models import TokenPool
    from Quibloom import coin
    world, seller, buyer = play.world, play.world.seller, play.world.buyer
    play.credit(seller, 2000)
    play.collect(seller)
    world.confirm('quibloom_collect')
    world.post(seller, 'open_pool', {
        'first': play.name, 'second': 'EVR', 'fee': '1', 'step': 'confirm',
    }, expect='is being opened')
    world.confirm('pool_open')
    pool = PoolCheck(world, TokenPool.objects.select_related('vault').get(coin_b=play.name), (8, 0))
    form = pool.quote(seller, 'liquidity', action='add', amount_a='100', amount_b='1000')
    world.post(seller, 'liquidity', form, expect='Put ')
    world.confirm('pool_deposit')
    check(pool.reserves() == (100, 1000), f'the pool holds {pool.reserves()}')
    world.post(buyer, 'swap', pool.quote(buyer, 'swap', coin='EVR', amount='10'), expect='Swapped')
    world.confirm('pool_swap')
    # 1000 * 9.9 / 109.9 = 90.08...
    check(play.held(buyer.address) == 90, f'10 EVR bought {play.held(buyer.address)} Spark')
    world.post(seller, 'swap', pool.quote(seller, 'swap', coin=play.name, amount='100'), expect='Swapped')
    world.confirm('pool_swap')
    check(play.buy(buyer, night_timer=1).delivered_at, 'bought coins cannot be spent in the game')
    world.confirm('quibloom_buy')

    friend = world.make_user('friend')
    world.send_asset(buyer, friend, play.name, 25)
    world.mine()
    check((play.held(friend.address), play.held(buyer.address)) == (25, 25), 'sending Spark failed')
    check(coin.wallet_amount(play.garden, friend.user) == 25, 'the friend cannot see the Spark')

    fund = play.held(play.pot)
    second = coin.create_garden(
        seller.user, title='Second meadow', coin_choice='existing', coin=play.name, deposit='200', options=values(),
    )
    world.confirm('quibloom_open')
    check((second.coin_name, play.held(second.pot.address), play.held(play.pot)) == ('Spark', 200, fund),
          'two games with one coin are not separate')


def everything_adds_up(play):
    from Chain.models import ChainAction
    holders = play.node.rpc('listaddressesbyasset', play.name)
    stats = play.coin.garden_stats(play.garden)
    check(not ChainAction.objects.filter(kind__startswith='quibloom', status='sending').exists(), 'something is still open')
    check(stats['pot'] == holders[play.pot] and stats['burned'] == holders[play.burn], f'the numbers are {stats}')
    check(stats['supply'] == sum(holders.values()) == SUPPLY, 'Spark appeared or vanished')
    returned = sum(order.total - order.burned for keeper in play.garden.keepers.all()
                   for order in keeper.orders.filter(action__status='confirmed'))
    check(stats['pot'] == SUPPLY - stats['paid_out'] + returned, f'the fund does not follow from the payments: {stats}')
    check(play.node.evr(play.pot) == BAIT, 'the game paid a fee')
    return stats


def in_vault(play, asset):
    from Quibloom.models import Quib
    return play.node.asset(Quib.objects.get(asset=asset).vault.address, asset) == 1


def quibs_as_assets(play):
    """Paying for quibs, alone and at once, and taking them out and in, also to someone else."""
    from Media.asset_metadata import read_asset_metadata
    from Chain.chain import AtomicTransaction
    from Chain.issuer import get_issuer
    from Quibloom import quibs
    from Quibloom.draw import check_draw
    from Wallet.rpc import TransactionRejected
    world, node, garden = play.world, play.node, play.garden
    zoe, max_, ida = (world.make_user(name) for name in ('zoe', 'max', 'ida'))
    for account in (zoe, max_, ida):
        world.send_evr(world.operator, account, Decimal(50))
        world.mine()

    # One quib, to the last satoshi.
    offered = quibs.offer(garden, zoe.user)
    cost = quibs.cost(garden, zoe.user)
    before = node.evr(zoe.address)
    quib = play.adopt(zoe)
    made = world.latest_action('quibloom_adopt')
    vault, reserve = quib.vault.address, quibs.BURN_RESERVE
    check(before - node.evr(zoe.address) == 5 + made.fee_evr + reserve, 'the quib cost something else')
    check(cost['total'] == 5 + cost['fee'] + reserve and node.evr(vault) == reserve, 'the reserve is wrong')
    check(made.fee_evr <= cost['fee'] <= 2 * made.fee_evr, f'the fee was {made.fee_evr}, and {cost["fee"]} was said')
    outputs = [output for output in node.rpc('getrawtransaction', made.txid, True)['vout'] if output['value']]
    paid_to = sorted((output['value'], output['scriptPubKey']['addresses'][0]) for output in outputs)
    check(len(paid_to) == 3 and paid_to[0] == (reserve, vault) and paid_to[1][0] == 5 and paid_to[2][1] == zoe.address,
          f'the EVR went to {paid_to}')
    check(in_vault(play, quib.asset), 'the asset is not in the game')
    check(node.asset(get_issuer().treasury.address, f'{get_issuer().root_name}!') == 1, 'the owner token was lost')

    # What anyone can read from the asset.
    data = node.rpc('getassetdata', quib.asset)
    check((data['amount'], data['units'], data['reissuable']) == (1, 0, 0), f'the asset is wrong: {data}')
    metadata = world.ipfs.json(data['ipfs_hash'])
    read = read_asset_metadata(metadata, quib.asset)
    check(not read.problems and read.icon_data_uri, f'the metadata breaks the specification: {read.problems}')
    check(world.ipfs.files[read.image_cid].startswith(b'\x89PNG'), 'the picture cannot be read')
    ok, findings = check_draw(metadata['quibloom'], quib.asset)
    check(ok, f'the draw is not right: {findings}')
    check(metadata['quibloom']['draw']['commitment'] == offered.commitment, 'the draw was not fixed beforehand')
    metadata['quibloom']['rarity'] = (metadata['quibloom']['rarity'] + 1) % 5
    check(not check_draw(metadata['quibloom'], quib.asset)[0], 'another rarity was believed')

    # A refused payment keeps the draw.
    before = node.evr(max_.address)
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        refused('did not accept', quibs.adopt, garden, max_.user, 'first')
    kept = quibs.offer(garden, max_.user)
    drawn = kept.asset, kept.traits
    check(play.state(max_)['needs_quib'] and node.evr(max_.address) == before, 'a refused payment changed something')

    # Someone else pays after this transaction was signed, but before it is sent.
    build, turns = AtomicTransaction.build, []

    def overtaken(transaction):
        signed = build(transaction)
        if not turns:
            turns.append(True)
            turns.append(quibs.adopt(garden, ida.user, 'faster'))
        return signed
    with patch.object(AtomicTransaction, 'build', overtaken):
        second = quibs.adopt(garden, max_.user, 'second')
    check([move.action.status for move in second.moves.all()] == ['failed', 'failed', 'sent'], 'nobody was overtaken')
    world.confirm('quibloom_adopt')
    check((second.asset, second.traits) == drawn, 'trying again gave another draw')
    check(all(in_vault(play, item.asset) for item in (second, turns[1])), 'not both quibs were made')

    at_once(world, play)

    # Out to a wallet. Days pass, and nothing happens to it.
    play.act(zoe, 'hatch', utc_offset=0)
    evr, shown = node.evr(zoe.address), play.coin.fee_estimates(garden, zoe.user)
    quibs.take_out(garden, zoe.user)
    taken = world.confirm('quibloom_take_out')
    check((node.asset(vault, quib.asset), node.asset(zoe.address, quib.asset)) == (0, 1), 'it was not taken out')
    check(node.evr(zoe.address) - evr == reserve - taken.fee_evr and node.evr(vault) == 0, 'the reserve did not come back')
    Play.clock += timedelta(days=30)
    check(play.state(zoe)['needs_quib'] and quibs.movable(garden, zoe.user) == [quib], 'it is not in the wallet')
    quib.refresh_from_db()
    pet = quib.pet

    # To a new owner, with whom it lives on.
    leo = world.make_user('leo')
    world.send_asset(zoe, leo, quib.asset, 1)
    world.send_evr(world.operator, leo, Decimal(2))
    world.mine()
    evr = node.evr(leo.address)
    refused('not in your wallet', quibs.bring_in, garden, zoe.user, quib.asset)
    quibs.bring_in(garden, leo.user, quib.asset)
    brought = world.confirm('quibloom_bring_in')
    check((node.asset(vault, quib.asset), node.asset(leo.address, quib.asset)) == (1, 0), 'it was not brought in')
    check(evr - node.evr(leo.address) == brought.fee_evr + reserve and node.evr(vault) == reserve, 'the reserve is wrong')
    check_estimates(shown, take_out=taken.fee_evr, bring_in=brought.fee_evr)
    shown = play.keeper(leo).pet
    check((shown['stage'], shown['food'], shown['form']) == (pet['stage'], pet['food'], pet['form']), 'it is another pet')

    # When it leaves, what is left of the reserve goes to the one who set it aside.
    evr = node.evr(leo.address), node.evr(zoe.address)
    Play.clock += timedelta(days=5)
    check(play.state(leo)['needs_quib'] and quibs.burn_departed(garden) == 1, 'it did not leave')
    burned = world.confirm('quibloom_burn')
    check(node.asset(play.burn, quib.asset) == 1 and node.evr(vault) == 0, 'it was not burned')
    check((node.evr(leo.address), node.evr(zoe.address)) == (evr[0] + reserve - burned.fee_evr, evr[1]),
          'the rest of the reserve went to someone else')
    return made.fee_evr, cost['fee'], taken.fee_evr, brought.fee_evr


def at_once(world, play):
    """One player pays five times at the same moment, and so do three players."""
    from django.db import connection
    from Chain.chain import ChainError
    from Quibloom import quibs
    players = [world.make_user(f'crowd{number}') for number in range(4)]
    for account in players:
        world.send_evr(world.operator, account, Decimal(30))
        world.mine()

    def adopt(account):
        try:
            return quibs.adopt(play.garden, account.user, 'now').asset
        except ChainError as exc:
            return exc
        finally:
            connection.close()
    for group in (players[:1] * 5, players[1:]):
        with ThreadPoolExecutor(len(group)) as pool:
            results = list(pool.map(adopt, group))
        world.mine()
        made = {result for result in results if isinstance(result, str)}
        wanted = len({account.address for account in group})
        check(len(made) == wanted, f'{wanted} players at once got {results}')
        check(all(in_vault(play, asset) for asset in made), 'an asset is missing')
        for account in {account.address for account in group}:
            check(Decimal(24) < play.node.evr(account) < 25, f'a player has {play.node.evr(account)} EVR left')


@contextmanager
def higher_fees():
    """The network asks for five times as much as before."""
    from Chain import chain
    usual = chain._resolve_fee_satoshis
    with patch.object(chain, '_resolve_fee_satoshis', lambda *args, **kwargs: 5 * usual(*args, **kwargs)):
        yield


def leaving(world):
    """A quib that is neglected leaves for good, and its asset is burned once, with the proof."""
    from django.db import connection
    from Chain.actions import refresh_actions
    from Quibloom import coin, quibs
    from Quibloom.models import Quib
    from Quibloom.proof import check_leaving
    node = world.node
    garden = coin.create_garden(
        world.operator.user, title='Hermitage', coin_choice='existing', coin='APPLES', deposit='1', options=values(),
    )
    world.confirm('quibloom_open')
    play = Play(world, garden)
    nora, otto = world.make_user('nora'), world.make_user('otto')
    for account in (nora, otto):
        world.send_evr(world.operator, account, Decimal(20))
        world.mine()
    quib, other = play.adopt(nora), play.adopt(otto)
    play.act(nora, 'hatch', utc_offset=0)
    evr = node.evr(nora.address)

    def visit_all():
        with patch('Quibloom.game.timezone.now', lambda: Play.clock):
            quibs.visit_absent(garden)
        quib.refresh_from_db()
    Play.clock += timedelta(hours=20)
    visit_all()
    check(quib.status == 'playing' and quibs.burn_departed(garden) == 0, 'it left too early')
    # Not even when the database says so: the care is lived again first.
    Quib.objects.filter(pk=quib.pk).update(status='left', left_entry=_last_care(play, nora))
    check(quibs.burn_departed(garden) == 0, 'a quib was burned that is still there')
    Quib.objects.filter(pk=quib.pk).update(status='playing', left_entry=None)

    Play.clock += timedelta(days=5)
    visit_all()
    check(quib.status == 'left' and play.state(nora)['needs_quib'], f'the quib is {quib.status}')
    vault, reserve = quib.vault.address, quibs.BURN_RESERVE
    with higher_fees():
        check(quibs.burn_departed(garden) == 0, 'it was burned with more than was set aside')
    check((node.evr(nora.address), node.evr(vault)) == (evr, reserve), 'someone paid for a quib that waits')

    def burn(_attempt):
        try:
            return quibs.burn_departed(garden)
        finally:
            connection.close()
    with ThreadPoolExecutor(4) as pool:
        burned = list(pool.map(burn, range(4)))
    check(sum(burned) == 1, f'burning four times at once burned {burned}')
    action = world.confirm('quibloom_burn')
    refresh_actions()
    quibs.settle()
    quib.refresh_from_db()
    check(quib.status == 'burned' and quibs.burn_departed(garden) == 0, f'the quib is {quib.status}')
    check((node.asset(vault, quib.asset), node.asset(play.burn, quib.asset)) == (0, 1), 'the asset was not burned')
    check(in_vault(play, other.asset), 'the quib of someone else was touched')
    check(node.evr(nora.address) - evr == reserve - action.fee_evr, 'the rest of the reserve did not come back')
    check((node.evr(vault), node.evr(play.pot)) == (0, 0), 'the wrong one paid')

    document = play.message_of(action.txid)
    ok, findings = check_leaving(document)
    check(ok and document['asset'] == quib.asset, f'the proof is not right: {findings}')
    check(document['rules_hash'] == garden.rules_hash, 'the proof is about another game')
    document['entry']['data']['until'] -= 5 * 24 * 3600
    check(not check_leaving(document)[0], 'a proof that ends before it left was believed')

    # Life goes on with a new one.
    check(play.adopt(nora).asset != quib.asset, 'the same quib came back')

    # Someone who takes a quib out while fees are high pays from the wallet, and still gets the whole reserve.
    evr = node.evr(otto.address)
    with higher_fees():
        quibs.take_out(garden, otto.user)
    taken = world.confirm('quibloom_take_out')
    check(taken.fee_evr > reserve and node.evr(otto.address) - evr == reserve - taken.fee_evr, 'the fee is not exact')
    check((node.evr(other.vault.address), node.asset(otto.address, other.asset)) == (0, 1), 'something stayed behind')
    return action.fee_evr


def moving(world):
    """Two games as an admin gets them: a quib earns by its power, moves to the other game, and is swapped."""
    from Chain.models import ChainAction
    from Quibloom import coin, fund, options, quibs, rewards
    node, operator, ada = world.node, world.operator, world.make_user('ada')
    plays = []
    for title in ('Hill', 'Lake'):
        garden = coin.create_garden(
            operator.user, title=title, coin_choice='existing', coin='APPLES', deposit='20',
            options={**options.to_json(options.defaults()), 'min_collect': '0.01'},
        )
        world.confirm('quibloom_open')
        plays.append(Play(world, coin.refresh_garden(garden)))
    hill, lake = plays
    result = hill.play(ada, spare=30)
    [first] = hill.keeper(ada).quibs.all()
    power = rewards.power_of(first)
    check(result['earned'] != str(result['counted']) or power == rewards.FULL, f'{result} has no power in it')
    # 20 apples are not enough for a week of this, and the proof shows how much slower it goes.
    pace = fund.look(hill.garden)
    check(0 < pace < rewards.FULL, f'the pace is {pace}')
    hill.play(ada)
    payout = hill.collect(ada)
    world.confirm('quibloom_collect')
    document = hill.check_payout(payout, ada)
    paces = [entry['data']['pace'] for entry in document['entries'] if entry['kind'] == 'round']
    check(set(document['quibs']) == {first.asset} and paces[-1] == pace, f'the proof has the paces {paces}')
    from Quibloom.proof import check_proof
    document['quibs'][first.asset]['secret'] = '00' * 32
    check(not check_proof(document)[0], 'a quib with another draw was believed')

    with at_clock():
        quibs.take_out(hill.garden, ada.user)
        world.confirm('quibloom_take_out')
        evr = node.evr(ada.address)
        quibs.bring_in(lake.garden, ada.user, first.asset)
        moved = world.confirm('quibloom_bring_in')
        first.refresh_from_db()
        price = lake.garden.rules['upkeep_day']
        check((first.garden, first.status) == (lake.garden, 'playing'), f'the quib is in {first.garden}, {first.status}')
        check(in_vault(lake, first.asset) and node.evr(first.vault.address) == quibs.BURN_RESERVE, 'the vault is wrong')
        check(node.evr(lake.garden.upkeep_vault.address) == price, 'the first day was not paid')
        check(evr - node.evr(ada.address) == price + quibs.BURN_RESERVE + moved.fee_evr, 'moving cost something else')

        # One transaction puts another quib in its place.
        second = hill.adopt(ada)
        quibs.take_out(hill.garden, ada.user)
        world.confirm('quibloom_take_out')
        evr, count = node.evr(ada.address), ChainAction.objects.count()
        quibs.swap(lake.garden, ada.user, second.asset)
        swapped = world.confirm('quibloom_swap')
        for quib in (first, second):
            quib.refresh_from_db()
        check((first.status, second.status, second.garden) == ('out', 'playing', lake.garden), 'the swap is not in the game')
        check(ChainAction.objects.count() == count + 1, 'the swap took more than one transaction')
        check((node.asset(ada.address, first.asset), node.asset(ada.address, second.asset)) == (1, 0), 'the wrong quib is in the wallet')
        check(in_vault(lake, second.asset) and node.evr(first.vault.address) == 0, 'the vaults are wrong')
        # An egg pays no upkeep yet, and what was set aside for one goes in for the other.
        check(evr - node.evr(ada.address) == swapped.fee_evr, 'the swap cost more than its fee')
        check(hill.message_of(swapped.txid) == first.saved, 'the stats did not go along')
        shown = coin.fee_estimates(lake.garden, ada.user)
        check_estimates(shown, bring_in=moved.fee_evr, swap=swapped.fee_evr)
    return moved.fee_evr, swapped.fee_evr


def rerolling(world):
    """A quib is burned for a new one in one transaction, also when others are faster, and nothing changes when it is refused."""
    from Chain.chain import AtomicTransaction
    from Quibloom import coin, options, quibs
    from Quibloom.draw import check_draw
    from Wallet.rpc import TransactionRejected
    node, operator, uma, vic = world.node, world.operator, world.make_user('uma'), world.make_user('vic')
    for account in (uma, vic):
        world.send_evr(operator, account, Decimal(50))
        world.mine()
    garden = coin.create_garden(
        operator.user, title='Phoenix', coin_choice='existing', coin='APPLES', deposit='20',
        options={**options.to_json(options.defaults()), 'min_collect': '0.01'},
    )
    world.confirm('quibloom_open')
    play = Play(world, coin.refresh_garden(garden))
    garden = play.garden
    old = play.adopt(uma)
    play.act(uma, 'hatch', utc_offset=0)
    Play.clock += timedelta(hours=1)

    before = node.evr(uma.address)
    with patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        refused('did not accept', quibs.reroll, garden, uma.user, old.asset, 'first')
    old.refresh_from_db()
    check(old.status == 'playing' and in_vault(play, old.asset) and node.evr(uma.address) == before, 'a refusal burned it')
    check(play.state(uma)['pet']['stage'] == 1, 'the pet did not come back')
    drawn = quibs.offer_reroll(garden, uma.user)[1]

    # Someone else is faster with the owner token.
    build, turns = AtomicTransaction.build, []

    def overtaken(transaction):
        signed = build(transaction)
        if not turns:
            turns.append(True)
            turns.append(quibs.adopt(garden, vic.user, 'faster'))
        return signed
    said, burned = quibs.cost(garden, uma.user, old), node.asset(play.burn, old.asset)
    with patch.object(AtomicTransaction, 'build', overtaken):
        new = quibs.reroll(garden, uma.user, old.asset, 'second')
    action = world.confirm('quibloom_reroll')
    quibs.settle(garden)
    old.refresh_from_db()
    check((old.status, old.left_reason, new.status) == ('burned', 'reroll', 'playing'), f'they are {old.status} and {new.status}')
    check((new.pk, new.traits, new.word) == (drawn.pk, drawn.traits, 'first'), 'trying again gave another draw')
    check((burned, node.asset(play.burn, old.asset)) == (0, 1) and in_vault(play, new.asset), 'the assets are wrong')
    check((node.evr(old.vault.address), node.evr(new.vault.address)) == (0, quibs.BURN_RESERVE), 'the reserve did not move')
    check(before - node.evr(uma.address) == 5 + action.fee_evr, 'it cost something else')
    check(action.fee_evr <= said['fee'] <= 2 * action.fee_evr, f'the fee was {action.fee_evr}, and {said["fee"]} was said')
    record = play.message_of(action.txid)
    check((record['asset'], record['replaced_by'], record['reason']) == (old.asset, new.asset, 'reroll'), f'the burn says {record}')
    metadata = world.ipfs.json(node.rpc('getassetdata', new.asset)['ipfs_hash'])
    check(check_draw(metadata['quibloom'], new.asset)[0], 'the draw is not right')
    check(quibs.burn_departed(garden) == 0, 'it was burned twice')
    # The new one lives, and can be taken out like any other.
    play.act(uma, 'hatch', utc_offset=0)
    quibs.take_out(garden, uma.user)
    world.confirm('quibloom_take_out')
    check(node.asset(uma.address, new.asset) == 1, 'the new one cannot be taken out')
    return action.fee_evr


def coin_supply(world, meadow, river):
    """A new coin with all its details, making more of it and of an admin's own coin, and the last time."""
    import base64
    from Media.asset_metadata import PLAIN_TEXT_MIME, SPEC_FIELDS, read_asset_metadata
    from Chain import chain
    from Quibloom import art, coin
    from Quibloom.models import Quib
    from Wallet import rpc
    node, operator = world.node, world.operator
    icon = art.icon(Quib.objects.exclude(traits={}).first().traits, 'egg')
    details = {
        **coin.default_details('Mint', 'PRACTICE/GLOW'), 'name': 'Glow of the mint', 'issuer': 'Mint and sons',
        'description_mime': PLAIN_TEXT_MIME, 'keywords': 'glow, pet', 'website_url': 'https://example.com/glow',
        'image_url': f'ipfs://{world.ipfs.upload(icon).cid}', 'icon': base64.b64encode(icon).decode(),
        'domain': 'example.com', 'contract_url': 'https://example.com/terms.pdf', 'contract_hash': 'ab' * 32,
        'contract_signature': 'signed', 'contract_address': operator.address, 'contact_name': 'Jo',
        'contact_email': 'jo@example.com', 'contact_address': 'Mint|1 Main Street', 'contact_phone': '123',
        'forsale': True, 'forsale_price': '5000 EVR', 'restricted': 'rule144',
    }
    check({*details, 'symbol'} == set(SPEC_FIELDS), 'a field of the specification is missing here')
    garden = coin.create_garden(
        operator.user, title='Mint', coin_choice='new', new_name='GLOW', new_supply='1000', new_units='2',
        reissuable=True, details=details, options=values(burn_percent='2.5'),
    )
    world.confirm('quibloom_open')
    play, token = Play(world, garden), f'{garden.coin}!'

    def on_the_network(supply, reissuable):
        """Everything that the network and the metadata it points to say about the coin."""
        data = node.rpc('getassetdata', garden.coin)
        check((Decimal(str(data['amount'])), data['reissuable'], data['units']) == (supply, int(reissuable), 2),
              f'the coin is {data}')
        metadata = world.ipfs.json(data['ipfs_hash'])
        read = read_asset_metadata(metadata, garden.coin)
        fields = dict(read.fields)
        words = fields.pop('keywords', '')
        check(not read.problems and fields == {key: value for key, value in {**details, 'symbol': garden.coin}.items() if key != 'keywords'},
              f'the details are {read}')
        # What the admin typed stays first; the guide adds what kind of asset it is and where it belongs (Chain/asset_guide.py).
        check(words.startswith(details.get('keywords', '')) and 'evrmore' in words and metadata['evrmore_asset']['type'] == 'Sub asset',
              f'the metadata does not say what the coin is: {words}, {metadata.get("evrmore_asset")}')
        terms = read.extra['practice']
        check((Decimal(terms['supply']), terms['more_can_be_made']) == (supply, reissuable), f'the terms are {terms}')
        garden.refresh_from_db()
        check(garden.metadata_cid == data['ipfs_hash'], 'the game shows other details')
        check(node.asset(play.pot, token) == 1, 'the owner token is not in the fund')
        return terms
    check('2.5 percent' in on_the_network(1000, True)['spending'], 'the terms do not say how much is destroyed')

    # More, to the last satoshi.
    info, evr = coin.supply_info(garden, operator.user), node.evr(operator.address)
    check(info['can_make_more'] and info['cost'] == 100, f'the site says {info}')
    refused('at most 20999999000 more', coin.make_more, operator.user, garden, '20999999000.01')
    coin.make_more(operator.user, garden, '250.55')
    refused('being made right now', coin.make_more, operator.user, garden, '1')
    made = world.confirm('quibloom_reissue')
    check(evr - node.evr(operator.address) == 100 + made.fee_evr, 'making more cost something else')
    check(made.fee_evr * Decimal('0.9') <= info['fee'] <= 2 * made.fee_evr, f'{info["fee"]} was said, {made.fee_evr} paid')
    check(play.held(play.pot) == Decimal('1250.55'), f'the fund has {play.held(play.pot)}')
    check(on_the_network(Decimal('1250.55'), True)['first_supply'] == '1000', 'the first supply was forgotten')

    # A transaction that does something else is not signed.
    real = rpc._reissue_asset_script
    for name, forged in {
        'amount': lambda to, data: real(to, {**data, 'asset_quantity': 6}),
        'flag': lambda to, data: real(to, {**data, 'reissuable': False}),
        'details': lambda to, data: real(to, {**data, 'ipfs_hash': ''}),
    }.items():
        with patch.object(rpc, '_reissue_asset_script', forged):
            refused('did not match', coin.make_more, operator.user, garden, '5')
    create = chain.create_raw_transaction

    def elsewhere(spent, outputs):
        *rest, new = outputs
        return create(spent, [*rest, {world.seller.address: next(iter(new.values()))}])
    with patch.object(chain, 'create_raw_transaction', elsewhere):
        refused('did not match', coin.make_more, operator.user, garden, '5')
    world.mine()
    on_the_network(Decimal('1250.55'), True)

    # 2.5 percent of 6 is destroyed.
    player = world.make_user('minter')
    world.send_evr(operator, player, Decimal(1))
    world.mine()
    play.credit(player, 100)
    play.collect(player)
    world.confirm('quibloom_collect')
    fund = play.held(play.pot)
    play.buy(player, cloth=1)
    world.confirm('quibloom_buy')
    check((play.held(play.burn), play.held(play.pot) - fund) == (Decimal('0.15'), Decimal('5.85')), 'the split is wrong')

    # More for the last time.
    coin.make_more(operator.user, garden, '9.45', final=True)
    world.confirm('quibloom_reissue')
    on_the_network(1260, False)
    refused('No more Glow can ever be made', coin.make_more, operator.user, garden, '1')
    added = coin.supply_info(garden)['added']
    check([(item['amount'], item['final']) for item in added] == [(Decimal('250.55'), False), (Decimal('9.45'), True)],
          f'what was added is {added}')
    from Settings import coin_supply
    # Since new coins are reissuable by default (PR 144), Spark can be made more of unless an admin made new coins fixed.
    fixed = [] if coin_supply.new_coins_reissuable() else [(meadow, 'No more Spark can ever be made')]
    for play_, reason in (*fixed, (river, 'belongs to the network')):
        refused(reason, coin.make_more, operator.user, play_.garden, '1')

    # A coin of the admin, whose owner token and details stay their own. Nothing is destroyed in this game.
    own = Play(world, coin.create_garden(
        operator.user, title='Own orchard', coin_choice='existing', coin='APPLES', deposit='10',
        options=values(burn_percent='0', min_collect='1'),
    ))
    world.confirm('quibloom_open')
    refused('Only someone who has APPLES!', coin.make_more, world.seller.user, own.garden, '1')
    before, held = node.rpc('getassetdata', 'APPLES'), own.held(operator.address)
    coin.make_more(operator.user, own.garden, '12.34')
    world.confirm('quibloom_reissue')
    after = node.rpc('getassetdata', 'APPLES')
    check(Decimal(str(after['amount'])) - Decimal(str(before['amount'])) == Decimal('12.34'), 'the supply is wrong')
    check(after.get('ipfs_hash') == before.get('ipfs_hash') and after['reissuable'] == 1, 'their coin was changed')
    check((own.held(own.pot), own.held(operator.address)) == (Decimal('22.34'), held), 'the new coins went elsewhere')
    check(node.asset(operator.address, 'APPLES!') == 1, 'the owner token was lost')
    own.credit(player, 10)
    own.collect(player)
    world.confirm('quibloom_collect')
    burned, fund = own.held(own.burn), own.held(own.pot)
    own.buy(player, cloth=1)
    world.confirm('quibloom_buy')
    check((own.held(own.burn), own.held(own.pot) - fund) == (burned, 6), 'something was destroyed')
    return made.fee_evr


def upkeep_scene(world):
    """Paying EVR and the coin to keep a quib, its stats in a wallet, not paying, and the last dividend from what was paid."""
    from Chain.models import ChainAction
    from Quibloom import coin, game, quibs, upkeep
    from Quibloom.models import Keeper
    from Quibloom.proof import check_leaving, check_stats
    node, operator = world.node, world.operator
    garden = coin.create_garden(
        operator.user, title='Boarding house', coin_choice='existing', coin='APPLES', deposit='40', options=values(
            per_catch='0.25', care_per_hour='0', grown_bonus='0', min_collect='1', upkeep_day='0.2', upkeep_week='1.05',
            upkeep_coin_day='0.5', upkeep_coin_week='2.5',
            upkeep_first_days='1', upkeep_grace_days='1',
        ),
    )
    world.confirm('quibloom_open')
    play = Play(world, garden)
    ann, bea = world.make_user('ann'), world.make_user('bea')
    world.send_asset(operator, ann, 'APPLES', 10)
    world.send_evr(operator, bea, Decimal(5))
    world.mine()

    def paid_for():
        quib.refresh_from_db()
        return round((quib.paid_until - Play.clock.timestamp()) / 86400, 6)

    def keep_well(account, days):
        """The quib is looked after, but nothing is paid."""
        Play.clock += timedelta(days=days)
        pet = {**play.keeper(account).pet, 'food': 100, 'rest': 100, 'joy': 100, 'clean': 100,
               'last_time': Play.clock.timestamp()}
        Keeper.objects.filter(pk=play.keeper(account).pk).update(pet=pet, care_from=pet, care_log=[])

    # A week from the wallet, to the last satoshi.
    play.play(ann)
    quib = game.current_quib(play.keeper(ann))
    before = paid_for()
    vault = garden.upkeep_vault.address
    held, evr, fund, shown = play.held(ann.address), node.evr(ann.address), play.held(play.pot), coin.fee_estimates(garden, ann.user)
    with at_clock():
        payment = quibs.pay_upkeep(garden, ann.user, 'week', 1)
    paid = world.confirm('quibloom_upkeep')
    check(payment.settled_at and paid_for() - before == 7, f'the quib is paid for {paid_for()} days')
    price = Decimal('2.5')
    # A part of the upkeep in the coin is destroyed (upkeep_burn_percent), the rest goes to the fund.
    burned = payment.coin_burned
    check(burned == coin._round_down(price * garden.rules['upkeep_burn_percent'] / 100, garden.units), f'{burned} was destroyed')
    check((play.held(ann.address), play.held(play.pot), node.evr(play.pot)) == (held - price, fund + price - burned, 0),
          'the coin did not go to the fund')
    check((evr - node.evr(ann.address) - paid.fee_evr, node.evr(vault)) == (Decimal('1.05'), Decimal('1.05')), 'the price is wrong')
    check_estimates(shown, upkeep=paid.fee_evr)

    # What was earned is another coin, so it can't pay for it.
    while play.earned(ann) < 4:
        play.play(ann)
    earned = play.earned(ann)
    with at_clock():
        refused('from your wallet', upkeep.pay_from_earned, garden, ann.user, 'day', 2)
    payout = play.collect(ann)
    world.confirm('quibloom_collect')
    check(payout.amount == earned, f'{payout.amount} was paid')
    play.check_payout(payout, ann)

    # The transfer to the wallet carries the stats. Someone else goes on from them, a month later.
    keep_well(ann, 0)
    shown = coin.fee_estimates(garden, ann.user)
    with at_clock():
        quibs.take_out(garden, ann.user)
    taken = world.confirm('quibloom_take_out')
    check_estimates(shown, take_out=taken.fee_evr)
    record = play.message_of(taken.txid)
    quib.refresh_from_db()
    check(record == quib.saved and check_stats(record, quib)[0] and record['asset'] == quib.asset, 'the stats are wrong')
    left = paid_for()
    world.send_asset(ann, bea, quib.asset, 1)
    world.mine()
    Play.clock += timedelta(days=30)
    with at_clock():
        quibs.bring_in(garden, bea.user, quib.asset)
    world.confirm('quibloom_bring_in')
    pet = play.keeper(bea).pet
    check(all(pet[key] == value for key, value in record['pet'].items() if key != 'last_time'), 'it is another pet')
    check(abs(paid_for() - left) < 0.001, 'what was paid does not count on')

    # Overdue: it cannot be taken out. But it stays while the fund cannot pay what its player earned.
    fund = play.held(play.pot)
    play.credit(bea, fund + 5)
    check(play.collect(bea).amount == fund, 'the fund was not emptied')
    world.confirm('quibloom_collect')
    keep_well(bea, paid_for() + 0.5)

    def leave():
        with at_clock():
            return quibs.leave_unpaid_quibs(garden)
    with at_clock():
        refused('upkeep is not paid', quibs.take_out, garden, bea.user)
    check((leave(), paid_for()) == (0, -0.5), 'it did not get its days to pay late')
    keep_well(bea, 1)
    check((leave(), paid_for(), play.held(play.pot)) == (0, 0, 0), 'it was not held while the fund was empty')
    check(quib.upkeep_log[-1][1] == 'held' and quib.status == 'playing', f'the log is {quib.upkeep_log}')
    with at_clock():
        quibs.pay_upkeep(garden, bea.user, 'day', 2)
    world.confirm('quibloom_upkeep')
    check((paid_for(), play.earned(bea), node.evr(vault)) == (2, 5, Decimal('1.45')), 'it was not saved')

    # With coins in the fund again, not paying ends it.
    coin.deposit(operator.user, garden, '10')
    world.confirm('quibloom_deposit')
    keep_well(bea, 3.5)
    check(leave() == 1 and paid_for() <= -1 and quib.left_reason == 'unpaid', 'it did not leave')
    evr = node.evr(bea.address)
    check(quibs.burn_departed(garden) == 1, 'it was not sent to be burned')
    burned = world.confirm('quibloom_burn')
    check(node.evr(bea.address) - evr == quibs.BURN_RESERVE - burned.fee_evr, 'the rest of the reserve did not come back')
    check(node.asset(play.burn, quib.asset) == 1, 'the asset was not burned')
    document = play.message_of(burned.txid)
    ok, findings = check_leaving(document)
    check(ok and document['reason'] == 'unpaid', f'the proof is not right: {findings}')
    document['upkeep_log'][1][5] = '0.01'
    check(not check_leaving(document)[0], 'another price was believed')
    check(coin.garden_stats(garden)['upkeep'] == Decimal('1.45'), 'the upkeep is not in the numbers')
    return paid.fee_evr, taken.fee_evr, burned.fee_evr, dividends_scene(world, play)


def dividends_scene(world, play):
    """The upkeep goes to whoever holds the coin, to the last satoshi. Returns the network fee."""
    from Chain.models import ChainAction
    from Quibloom import dividends, interest
    from Quibloom.models import Garden
    from Wallet.models import WalletAddress
    node, garden = world.node, play.garden
    vault = garden.upkeep_vault.address
    # As the update finds a game that was open already.
    Garden.objects.filter(pk=garden.pk).update(pays_dividends=True)
    # Someone without a wallet on this site, at an address of a script.
    outside = SimpleNamespace(address=node.rpc('decodescript', '51')['p2sh'])
    world.send_asset(world.operator, outside, garden.coin, 10000)
    world.mine()

    held = node.rpc('listaddressesbyasset', garden.coin)
    site = garden.upkeep_vault.wallet
    ours = set(WalletAddress.objects.filter(wallet=site, address__in=held).values_list('address', flat=True))
    check({play.pot} <= ours and play.burn in held, f'the scene has no coins of nobody: {held}')
    people = {address: Decimal(str(amount)) for address, amount in held.items() if address not in ours | {play.burn}}
    before = {address: node.evr(address) for address in [*held, vault]}
    check(dividends.pay_due(garden) == 1, 'the dividend was not sent')
    check(dividends.pay_due(garden) == 0, 'the dividend was sent twice')
    paid = world.confirm('quibloom_dividend')
    got = {address: node.evr(address) - before[address] for address in before}
    check(before[vault] == sum(amount for address, amount in got.items() if address != vault) + paid.fee_evr + node.evr(vault),
          'EVR appeared or disappeared')
    check(all(got[address] == 0 for address in ours | {play.burn} if address != vault), 'the site or nobody got a dividend')
    # Each address belongs to someone else here, so shares can be read address by address.
    divided, everything = garden.dividends.get(), sum(people.values())
    check(divided.holders == len(people), f'{divided.holders} of {len(people)} have a share')
    waiting = {}
    for address, amount in people.items():
        share = divided.total * amount / everything
        if share < Decimal('0.001'):
            # Too small to send, and still owed.
            waiting[address], share = share, 0
        check(abs(got[address] - share) < Decimal('0.0000001'), f'{address} got {got[address]} instead of {share}')
    check(waiting and got[outside.address] > 0, 'the scene has no share that is too small, or none for someone outside')
    owed = Decimal(dividends.owed(garden)) / 10 ** 8
    check(abs(owed - sum(waiting.values())) < Decimal('0.0000001') and node.evr(vault) >= owed, f'{owed} is owed')
    total = divided.total
    check(before[vault] - total < Decimal('0.05'), f'only {total} of {before[vault]} was paid')
    interest.look_at_funds(garden)
    free = Decimal(garden.interest_evr_left) / 10 ** 8
    check(not garden.pays_dividends and free == node.evr(vault) - owed, f'{free} is free for interest')
    check(ChainAction.objects.filter(kind='quibloom_dividend').count() == 1, 'there is more than one')
    return paid.fee_evr


def interest_scene(world):
    """A quib is a savings deposit: its interest comes out of both funds in one transaction, and never more than there is."""
    from Quibloom import coin, interest, quibs
    from Quibloom.models import Garden, Keeper
    from Wallet.rpc import TransactionRejected
    node, operator, gil = world.node, world.operator, world.make_user('gil')
    world.send_evr(operator, gil, Decimal(60))
    world.send_asset(operator, gil, 'APPLES', 20)
    world.mine()
    garden = coin.create_garden(
        operator.user, title='Savings bank', coin_choice='existing', coin='APPLES', deposit='30', options=values(
            per_catch='0.01', care_per_hour='0', grown_bonus='0', catches_per_day='10', upkeep_year='20', upkeep_coin_year='15',
            interest_evr_0='100', interest_coin_0='50',
            # All upkeep in the coin goes to the fund here, so that the interest can be counted in round numbers.
            upkeep_burn_percent='0',
        ),
    )
    world.confirm('quibloom_open')
    play = Play(world, coin.refresh_garden(garden))
    garden, vault = play.garden, garden.upkeep_vault.address
    quib = play.adopt(gil)
    play.act(gil, 'hatch', utc_offset=0)
    with at_clock():
        quibs.pay_upkeep(garden, gil.user, 'year', 1)
    world.confirm('quibloom_upkeep')
    check((node.evr(vault), play.held(play.pot)) == (20, 45), 'upkeep went elsewhere')
    check(interest.deposits(quib, garden) == {'evr': 25 * 10 ** 8, 'coin': 15 * 10 ** 8}, 'the deposit is wrong')

    def care(hours):
        for _hour in range(hours):
            pet = {**play.keeper(gil).pet, 'food': 100, 'rest': 100, 'joy': 100, 'clean': 100, 'care_left': 4 * 3600.0}
            Keeper.objects.filter(pk=play.keeper(gil).pk).update(pet=pet, care_from=pet, care_log=[], interest_points=0)
            Play.clock += timedelta(hours=1)
            play.state(gil)
    care(20)
    keeper = play.keeper(gil)
    evr, apples = Decimal(keeper.interest_evr) / 10 ** 8, Decimal(keeper.interest_coin) / 10 ** 8
    day = Decimal(20) / 24 / 365
    check(Decimal('0.93') < evr / (25 * day) <= 1 and Decimal('0.93') < apples / (15 * day / 2) <= 1, f'it earned {evr} and {apples}')

    before = [node.evr(gil.address), play.held(gil.address), node.evr(vault), play.held(play.pot)]
    apples = apples.quantize(Decimal(1).scaleb(-garden.units), 'ROUND_DOWN')
    with at_clock(), patch('Chain.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        refused('did not accept', coin.collect_interest, garden, gil.user)
    check(play.keeper(gil).interest_evr == keeper.interest_evr, 'a refusal took interest away')
    shown = coin.fee_estimates(garden, gil.user)
    with at_clock():
        payout = coin.collect_interest(garden, gil.user)
    paid = world.confirm('quibloom_interest')
    check((payout.evr, payout.coin) == (evr, apples) and apples > 0, f'{payout.evr} and {payout.coin} were paid')
    after = [node.evr(gil.address), play.held(gil.address), node.evr(vault), play.held(play.pot)]
    check([now - then for now, then in zip(after, before)] == [evr - paid.fee_evr, apples, -evr, -apples], 'EVR or coins appeared or disappeared')
    check_estimates(shown, interest=paid.fee_evr)

    # With almost nothing left to promise, it stops there.
    Garden.objects.filter(pk=garden.pk).update(interest_evr_left=1000)
    care(3)
    check(play.keeper(gil).interest_evr == 1000, 'more was promised than there is')
    interest.look_at_funds(garden)
    check(garden.interest_evr_left == node.evr(vault) * 10 ** 8 - 1000, 'the network was not read right')
    return paid.fee_evr


def at_clock():
    return patch('Quibloom.game.timezone.now', lambda: Play.clock)


def _last_care(play, account):
    from django.db import transaction
    from Quibloom import game, proof
    with transaction.atomic():
        return proof.seal_care(game.locked_keeper(play.garden, account.user))


def outage(play):
    """The site was off for ten days. Nobody loses a quib to that."""
    from Quibloom import quibs, uptime
    from Quibloom.models import Outage, Quib
    account = play.world.make_user('late')
    play.world.send_evr(play.world.operator, account, Decimal(20))
    play.world.mine()
    quib = play.adopt(account)
    play.act(account, 'hatch', utc_offset=0)
    with patch('Quibloom.game.timezone.now', lambda: Play.clock):
        uptime.beat(serving=True)
        Play.clock += timedelta(days=10)
        uptime.beat(serving=True)
        quibs.visit_absent(play.garden)
        check(Outage.objects.count() == 1, 'the outage was not noticed')
        quibs.burn_departed(play.garden)
    quib = Quib.objects.get(pk=quib.pk)
    check(quib.status == 'playing' and in_vault(play, quib.asset), 'a quib was lost to an outage')


def run(world):
    world.set_up_house()
    pip, kim = world.make_user('pip'), world.make_user('kim')
    # The clock of the pets is far ahead of the fund here, and these games are about exact amounts.
    with patch('Quibloom.fund.look'):
        (meadow, orchard, river), open_fee = open_games(world)
        (collect_fee, buy_fee), document = first_play(meadow, pip)
        fakes = forgeries(meadow, pip, document)
        troubles(meadow, pip)
        races(meadow, pip, kim)
        apples_fee, evr_fee = other_coins(orchard, river, pip, kim)
        served, join_fee = one_block(meadow, world.make_user('lou'))
        ordinary_coin(meadow)
        stats = everything_adds_up(meadow)
        quib_fees = quibs_as_assets(meadow)
        leaving_fee = leaving(world)
        upkeep_fees = upkeep_scene(world)
    with at_clock():
        move_fees = moving(world)
        reroll_fee = rerolling(world)
        interest_fee = interest_scene(world)
    more_fee = coin_supply(world, meadow, river)
    outage(meadow)
    check([world.node.evr(play.pot) for play in (meadow, orchard)] == [BAIT, BAIT], 'a game paid a fee')
    return (
        f'fees in EVR: open {open_fee}, collect {collect_fee} (APPLES {apples_fee}, EVR {evr_fee}), buy {buy_fee}, '
        f'collect that joins small payments {join_fee}; {fakes} forged proofs refused; {served} payouts fit in one block; '
        f'{stats["burned"].normalize():f} Spark burned; '
        f'quibs: make {quib_fees[0]} (said {quib_fees[1]}), take out {quib_fees[2]}, '
        f'bring in {quib_fees[3]}, burn {leaving_fee}; '
        f'upkeep {upkeep_fees[0]}, take out with stats {upkeep_fees[1]}, burn when unpaid {upkeep_fees[2]}, dividend {upkeep_fees[3]}; '
        f'to another game {move_fees[0]}, swap {move_fees[1]}, burn for a new one {reroll_fee}, collect interest {interest_fee}; '
        f'making more of a coin {more_fee}'
    )
