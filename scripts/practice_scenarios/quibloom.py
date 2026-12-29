"""Quibloom: three games at once, each with its own coin, and a proof of game with every payment.

Rounds are really played, with a clock that only the scenario moves, and proofs are read back
from the payments on the node.
"""
import copy
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from io import StringIO
from unittest.mock import patch

import requests
from e2e_regtest import REAL_POST, check

from .pools import PoolCheck

SETUP_COST = 100
SUPPLY = 1_000_000_000


class Play:
    """One game as its players and the node see it."""

    # Always ahead of the real time, so that nothing else moves the pets.
    clock = datetime.now(timezone.utc).replace(hour=12, minute=0, second=0, microsecond=0) + timedelta(days=1)

    def __init__(self, world, garden):
        from Practice.chain import practice_network
        from Quibloom import coin
        from Wallet.rpc import _resolve_burn_address
        self.world, self.node, self.coin, self.garden = world, world.node, coin, garden
        self.name, self.pot = garden.coin, garden.pot.address
        with practice_network():
            self.burn = _resolve_burn_address('global_burn_address')

    def held(self, address):
        return self.node.evr(address) if self.name == 'EVR' else self.node.asset(address, self.name)

    def act(self, account, action, **data):
        from Quibloom import game
        with patch('Quibloom.game.timezone.now', lambda: Play.clock):
            return game.act(self.garden, account.user, action, data)[1]

    def play(self, account):
        """Play one real round, and look after the pet. Returns what the site made of the round."""
        from Quibloom.care import EGG
        from Quibloom.game import GameError
        from Quibloom.test_round import play
        if self.keeper(account).pet['stage'] == EGG:
            self.act(account, 'hatch', utc_offset=0)
        for _hour in range(48):
            Play.clock += timedelta(hours=1)
            try:
                drawn = self.act(account, 'round_start', width=328, height=500)['round']
                break
            except GameError as exc:
                check('asleep' in str(exc) or 'happy' in str(exc), f'no round: {exc}')
        played = play(drawn['seed'], drawn['width'], drawn['height'], drawn['net'], every=20)
        Play.clock += timedelta(seconds=played.clock / 60)
        result = self.act(account, 'round_end', taps=played.taps, end=played.clock)['round_result']
        check(result['score'] == played.score > 0, f'the site counted {result} for a score of {played.score}')
        return result

    def credit(self, account, amount):
        """Earned coins without a real round, for what is only about sending them."""
        from Practice.chain import to_sats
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
        outputs = self.node.rpc('getrawtransaction', payout.action.txid, True)['vout']
        scripts = [output['scriptPubKey'] for output in outputs]
        if self.name == 'EVR':
            notes = [script['hex'][4:] for script in scripts if script['type'] == 'nulldata']
            check(len(notes) == 1, f'the payment has {len(notes)} notes')
            return next(self.world.ipfs.json(cid) for cid in self.world.ipfs.files if cid_digest(cid) == notes[0])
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
    from Practice.chain import PracticeError
    from Quibloom.game import GameError
    try:
        function(*args, **kwargs)
    except (PracticeError, GameError) as exc:
        check(reason in str(exc), f'refused with "{exc}", expected "{reason}"')
    else:
        check(False, f'this was not refused: {reason}')


def values(**changes):
    from Quibloom import options
    return {**options.to_json(options.defaults()), 'catches_per_day': '100000', **changes}


def open_games(world):
    """A new coin, an existing coin with decimals, and EVR, opened by the operator within one block."""
    from django.core.management import call_command
    from Quibloom import coin
    from Quibloom.models import Garden
    node, operator = world.node, world.operator
    before = node.evr(operator.address), node.asset(operator.address, 'APPLES')
    meadow = coin.create_garden(operator.user, title='Meadow', coin_choice='new', options=values())
    orchard = coin.create_garden(
        operator.user, title='Orchard', coin_choice='existing', coin='APPLES', deposit='300.25', options=values(
            care_per_hour='1.5', per_catch='0.25', min_collect='1', burn_percent='25', price_cloth='0.75',
            free_fees_per_day='5', needs_speed='50',
        ),
    )
    river = coin.create_garden(
        operator.user, title='River', coin_choice='existing', coin='EVR', deposit='20', options=values(
            care_per_hour='0.01', per_catch='0.0125', min_collect='0.05', burn_percent='100', price_cloth='0.03',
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
    check((data['units'], data['reissuable']) == (0, 0), f'the coin is wrong: {data}')
    terms = world.ipfs.json(data['ipfs_hash'])['practice']
    check((terms['fund'], terms['rules_hash']) == (meadow.pot.address, meadow.rules_hash), f'the terms are {terms}')
    plays = [Play(world, garden) for garden in (meadow, orchard, river)]
    check([play.held(play.pot) for play in plays] == [SUPPLY, Decimal('300.25'), 20], 'the funds are wrong')
    return plays, fees[0]


def free_play(play, pip):
    """A player who never had any EVR plays, collects and buys."""
    world, node = play.world, play.node
    play.play(pip)
    play.play(pip)
    earned = play.earned(pip)
    refused('has no test EVR left', play.collect, pip)
    check(play.earned(pip) == earned, 'a refused collect took something')
    play.coin.fund_fees(world.operator.user, play.garden, '5')
    collected = play.collect(pip)
    check(collected.fee_paid_by_game and collected.amount == earned, f'{collected.amount} was paid, not {earned}')
    # Spends the coins before they are in a block.
    bought = play.buy(pip, sun_drop=1, cloth=1)
    check(bought.delivered_at and (bought.total, bought.burned) == (11, 5), f'the order is {bought.__dict__}')
    world.confirm('quibloom_buy')
    check(play.held(pip.address) == earned - 11, f'the player has {play.held(pip.address)}')
    check(play.held(play.burn) == 5 and play.held(play.pot) == SUPPLY - earned + 6, 'the burn or the fund is wrong')
    fees = collected.action.fee_evr, bought.action.fee_evr
    check(node.evr(play.pot) == 5 - sum(fees), 'the fund did not pay exactly the two fees')
    check(node.evr(pip.address) == 0, 'the player needed EVR')
    document = play.check_payout(collected, pip)
    check({'round', 'care'} <= {entry['kind'] for entry in document['entries']}, 'the proof does not hold what was done')
    return fees, document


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
    orchard.coin.fund_fees(world.operator.user, orchard.garden, '1')
    paid = []
    for play, account in ((orchard, pip), (orchard, kim), (river, pip)):
        result = play.play(account)
        before, fund = play.held(account.address), play.held(play.pot)
        payout = play.collect(account)
        world.confirm('quibloom_collect')
        check(payout.amount >= Decimal(result['earned']) > 0, 'the round was not paid')
        check(play.held(account.address) - before == payout.amount, 'the payment is not exact')
        spent = payout.action.fee_evr if play is river else 0
        check(fund - play.held(play.pot) == payout.amount + spent, 'the fund is wrong')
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
        check([new - old for old, new in zip(before, after)] == [-total, burned, total - burned - spent],
              f'buying in {play.garden} moved {before} to {after}')
    refused('You have earned 0 so far', orchard.collect, world.seller)

    # A payment that needs everything the EVR fund has still leaves the fee.
    river.credit(kim, 100)
    payout = river.collect(kim)
    world.confirm('quibloom_collect')
    check(payout.fee_paid_by_game and node.evr(kim.address) == payout.amount, 'the last EVR was not paid')
    check(node.evr(river.pot) < Decimal('0.02'), f'{node.evr(river.pot)} EVR stayed behind')
    river.coin.deposit(world.operator.user, river.garden, '3')
    river.coin.set_paused(river.garden, True)
    refused('is paused', river.buy, pip, cloth=1)
    check(river.collect(kim).amount > 2, 'a paused game did not pay')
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
    from Practice.actions import refresh_actions
    from Wallet.rpc import TransactionRejected
    world, coin = play.world, play.coin

    def settle():
        with patch('Practice.actions.STILL_SENDING', timedelta(minutes=-1)):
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
    with patch('Practice.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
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
    from Practice.chain import AtomicTransaction, PracticeError
    world = play.world

    def collect(_attempt):
        try:
            return play.collect(pip).amount
        except PracticeError:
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
    from Practice.chain import PracticeError
    world, garden = play.world, play.garden
    play.coin.fund_fees(world.operator.user, garden, '20')
    before, served = play.held(lou.address), 0
    allowed = garden.rules['free_fees_per_day']
    garden.rules['free_fees_per_day'] = 1000
    # A game reads its options once, so the player's row has to come with this one.
    from Quibloom import game
    locked = game.locked_keeper

    def generous(some_garden, user):
        keeper = locked(some_garden, user)
        keeper.garden = garden
        return keeper
    with patch('Quibloom.game.locked_keeper', generous):
        while served < 400:
            play.credit(lou, 10)
            try:
                play.collect(lou)
            except PracticeError as exc:
                check('since the last block' in str(exc), f'unexpected refusal: {exc}')
                break
            served += 1
        check(play.earned(lou) == 10, 'the refused coins were not given back')
        world.mine()
        play.collect(lou)
    garden.rules['free_fees_per_day'] = allowed
    world.confirm('quibloom_collect')
    check(play.held(lou.address) - before == (served + 1) * 10, 'the payments do not add up')
    pieces = world.node.rpc('getaddressutxos', {'addresses': [lou.address], 'assetName': play.name})
    check(len(pieces) < play.coin.JOIN_PIECES, f'the coins are still in {len(pieces)} pieces')
    play.credit(lou, 10)
    refused('for you today', play.collect, lou)
    return served, max(payout.action.fee_evr for payout in play.keeper(lou).payouts.all())


def ordinary_coin(play):
    """Spark in a token pool against EVR, bought there, spent in the game, sent on, and used for another game."""
    from Practice.models import TokenPool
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
    from Practice.models import ChainAction
    holders = play.node.rpc('listaddressesbyasset', play.name)
    stats = play.coin.garden_stats(play.garden)
    check(not ChainAction.objects.filter(kind__startswith='quibloom', status='sending').exists(), 'something is still open')
    check(stats['pot'] == holders[play.pot] and stats['burned'] == holders[play.burn], f'the numbers are {stats}')
    check(stats['supply'] == sum(holders.values()) == SUPPLY, 'Spark appeared or vanished')
    returned = sum(order.total - order.burned for keeper in play.garden.keepers.all()
                   for order in keeper.orders.filter(action__status='confirmed'))
    check(stats['pot'] == SUPPLY - stats['paid_out'] + returned, f'the fund does not follow from the payments: {stats}')
    check(stats['fee_evr'] == play.node.evr(play.pot), 'the fee money is wrong')
    return stats


def run(world):
    world.set_up_practice()
    pip, kim = world.make_user('pip'), world.make_user('kim')
    (meadow, orchard, river), open_fee = open_games(world)
    (collect_fee, buy_fee), document = free_play(meadow, pip)
    fakes = forgeries(meadow, pip, document)
    troubles(meadow, pip)
    races(meadow, pip, kim)
    check(world.node.evr(pip.address) == world.node.evr(kim.address) == 0, 'a player needed EVR')
    apples_fee, evr_fee = other_coins(orchard, river, pip, kim)
    served, join_fee = one_block(meadow, world.make_user('lou'))
    ordinary_coin(meadow)
    stats = everything_adds_up(meadow)
    return (
        f'fees in EVR: open {open_fee}, collect {collect_fee} (APPLES {apples_fee}, EVR {evr_fee}), buy {buy_fee}, '
        f'collect that joins small payments {join_fee}; {fakes} forged proofs refused; {served} payouts fit in one block; '
        f'{stats["burned"].normalize():f} Spark burned'
    )
