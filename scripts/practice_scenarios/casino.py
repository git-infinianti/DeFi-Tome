"""The casino: chips for EVR, rounds, slot machines with pools of their own, the jackpot, refills and trophies.

Rounds are really played. The scenario only knows the secrets, so it can pick a word that leads to the result it needs.
What moved is read from the transactions on the node, and after every block the books of every casino are compared with
what lies at its addresses. At the end every payment is taken apart to see who paid its network fee.
"""
import copy
import random
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from types import SimpleNamespace
from unittest.mock import patch

from e2e_regtest import MODE, check

from .pools import PoolCheck, expected_swap
from .quibloom import connection_breaks

SUPPLY = 1_000_000_000
SETUP_COST, TROPHY_COST = 100, 5
SMALLEST = Decimal('0.00000001')
APPLES, TICKETS = 'APPLES', 'TICKETS'
# EVR that lies at the address of every casino. It must still be there at the end.
BAIT = 1


class Casinos:
    """All casinos as their players, their admins and the node see them."""

    def __init__(self, world):
        self.world, self.node, self.blocks = world, world.node, 0
        self.accounts = {account.address: account for account in (world.operator, world.seller, world.buyer)}
        # So that a run can be repeated.
        self.random = random.Random(7)

    def person(self, name, evr=0, staff=False):
        from Casino.limits import confirm_adult
        account = self.world.make_user(name, staff=staff)
        self.accounts[account.address] = account
        confirm_adult(account.user)
        if evr:
            self.world.send_evr(self.world.operator, account, Decimal(evr))
            self.world.mine()
        return account

    def held(self, address, coin):
        return self.node.evr(address) if coin == 'EVR' else self.node.asset(address, coin)

    def houses(self):
        from Lucky.models import House
        return House.objects.here().exclude(status__in=('failed', 'setting_up'))

    # ---------- Blocks ----------

    def block(self, on_its_way=None):
        """Mine, do what the regular job does, and compare the books. on_its_way: (house, coin, amount) that the pot still has."""
        from Lucky import bank, trophies
        from Lucky.models import House
        from Practice.actions import refresh_actions
        self.world.mine()
        self.blocks += 1
        refresh_actions(limit=1000)
        for _twice in range(2):
            bank.settle()
        trophies.settle()
        for house in House.objects.here().filter(status='setting_up'):
            bank.refresh_house(house)
        for house in self.houses():
            bank.refresh_house(house)
            self.check_money(house, on_its_way)

    def check_money(self, house, on_its_way=None):
        """What the site counts is what the node has, for every coin and for the jackpot."""
        from Lucky import bank, proof
        money = bank.check_money(house)
        for one in money['coins']:
            extra = on_its_way[2] if on_its_way and on_its_way[:2] == (house, one['coin']) else 0
            on_node = self.held(house.pot.address, one['coin'])
            check(one['should'] + extra == one['pot'] == on_node, f'{house}: {one}, and the node has {on_node}')
        till = self.node.evr(house.till.address) if house.till else 0
        check(money['till_should'] == money['till'] == till, f'the jackpot of {house} is {till}, not {money["till_should"]}')
        # Everything that the pot has belongs to somebody, but for the tokens with which more things of a coin could be made.
        made = house.machines.filter(open_action__summary__contains='with the new coin').values_list('coin', flat=True)
        known = {one['coin'] for one in money['coins']} | {f'{coin}!' for coin in (house.coin, *made)}
        there = {coin for coin, amount in (self.node.rpc('listassetbalancesbyaddress', house.pot.address) or {}).items() if amount}
        check(there <= known, f'{house} has {there - known}, which nobody counts')
        for seat in house.seats.all():
            rounds = seat.rounds.filter(book__transfer=None, book__is_closed=False)
            won = sum((one.paid_sats if one.pays_chips else 0) - one.staked_sats for one in rounds)
            other = sum(proof.open_entries(seat).filter(coin='').values_list('amount_sats', flat=True))
            check(seat.balance_sats == seat.carried_sats + won + other,
                  f'the chips of {seat}, {seat.balance_sats}, are not {seat.carried_sats} and {won} from rounds and {other} from elsewhere')

    def snapshot(self):
        """Everything that is counted, to see that something refused changed nothing."""
        from Lucky.models import Machine, Purse, Seat
        return [
            list(self.houses().values_list('pk', 'bank_sats', 'till_sats', 'status')),
            list(Machine.objects.exclude(status='failed').order_by('pk').values_list(
                'pk', 'pool_sats', 'trade_sats', 'sale_sats', 'status', 'ran_empty')),
            list(Seat.objects.order_by('pk').values_list('pk', 'balance_sats', 'carried_sats').exclude(balance_sats=0, carried_sats=0)),
            list(Purse.objects.order_by('pk').values_list('pk', 'balance_sats', 'carried_sats')),
        ]

    def rejected(self, function, *args, **kwargs):
        """The network says no to a payment. Everything is as before."""
        from Wallet.rpc import TransactionRejected
        before = self.snapshot()
        with patch('Practice.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
            refused('did not accept', function, *args, **kwargs)
        check(self.snapshot() == before, f'a rejected {function.__name__} changed {before} to {self.snapshot()}')

    # ---------- Playing ----------

    def seat(self, house, account):
        from Lucky import play
        return play.fresh(play.seat_of(house, account.user))

    def chips(self, house, account):
        from Lucky.proof import coins
        return coins(self.seat(house, account).balance_sats)

    def purse(self, house, account, coin):
        from Lucky.proof import coins
        return coins(sum(self.seat(house, account).purses.filter(coin=coin).values_list('balance_sats', flat=True)))

    def play(self, house, account, slug, bet, choice='', word='lantern', machine=None):
        """One whole round, with moves by chance."""
        from Lucky import play
        from Practice.chain import to_sats
        seat = self.seat(house, account)
        round, result = play.start(house, seat, slug, to_sats(bet), choice, word, machine and machine.pk)
        while not round.is_done:
            move = self.random.choice(result.can)
            if move == 'turn':
                move = self.random.choice([field for field in range(25) if field not in round.moves[1:]])
            elif move == 'hold':
                move = sorted(self.random.sample(range(5), self.random.randrange(6)))
            try:
                round, result = play.move(house, seat, round.pk, len(round.moves), move)
            except play.LuckyError as exc:
                check('enough chips' in str(exc), f'{slug} refused {move}: {exc}')
        return round

    def word_for(self, house, account, slug, is_wanted, choice=''):
        """Begin with a new secret, and find a word with which the first round comes out as wanted."""
        from Lucky import play
        from Lucky.games import BY_SLUG
        from Lucky.games.fair import Draw
        book = play.reveal(house, self.seat(house, account))
        for number in range(100_000):
            if is_wanted(BY_SLUG[slug].play(Draw(book.secret, f'try {number}', 1), [choice])):
                return f'try {number}'
        check(False, f'no word was found for {slug}')

    # ---------- Reading payments ----------

    def transaction(self, txid):
        return self.node.rpc('getrawtransaction', txid, True)

    def paid_to(self, txid):
        """{address: EVR} of one transaction."""
        paid = defaultdict(Decimal)
        for output in self.transaction(txid)['vout']:
            for address in output['scriptPubKey'].get('addresses') or ['']:
                paid[address] += Decimal(output['value'])
        return paid

    def proof_on_the_node(self, transfer):
        """The proof that a payment points to, found with nothing but the transaction."""
        from Quibloom.coin import cid_digest
        scripts = [output['scriptPubKey'] for output in self.transaction(transfer.action.txid)['vout']]
        if transfer.coin == 'EVR':
            notes = [script['hex'] for script in scripts if script['type'] == 'nulldata']
            check(notes == [f'6a20{cid_digest(transfer.proof_cid)}'], f'the notes are {notes}')
            return next(self.world.ipfs.json(cid) for cid in self.world.ipfs.files if cid_digest(cid) == notes[0][4:])
        messages = [script['asset']['message'] for script in scripts if script.get('asset', {}).get('message')]
        check(messages == [transfer.proof_cid], f'the payment carries {messages}, not {transfer.proof_cid}')
        return self.world.ipfs.json(messages[0])

    def check_proof(self, transfer, account):
        """The proof on the node is right, and is about this payment."""
        from Lucky.proof import check_proof
        document = self.proof_on_the_node(transfer)
        is_right, findings = check_proof(document)
        check(is_right and document == transfer.proof, f'the proof is not right: {findings}')
        about = document['to'], document['paid_coin'], Decimal(document['amount'])
        check(about == (account.address, transfer.coin, transfer.amount), f'the proof is about {about}')
        return document

    def cash_out(self, house, account, amount=None, coin=None):
        """Move something to the wallet, wait for the block, and check it on the node. Returns the Transfer."""
        from Lucky import bank
        coin = coin or house.coin
        before, evr = self.held(account.address, coin), self.node.evr(account.address)
        transfer = bank.cash_out(house, account.user, amount, coin)
        self.block()
        spent = 0 if coin == 'EVR' else evr - self.node.evr(account.address)
        came = self.held(account.address, coin) - before + (transfer.action.fee_evr if coin == 'EVR' else 0)
        check((came, spent) == (transfer.amount, 0 if coin == 'EVR' else transfer.action.fee_evr),
              f'{came} {coin} came for a fee of {spent}, expected {transfer.amount} and {transfer.action.fee_evr}')
        self.check_proof(transfer, account)
        return transfer

    def buy(self, house, account, amount):
        from Lucky import bank
        before = self.chips(house, account)
        transfer = bank.buy(house, account.user, amount)
        self.block()
        now = self.chips(house, account)
        check(now - before == amount, f'{amount} chips were bought, and {account.user} has {now} after {before}: {transfer.action.status}')
        return transfer


def refused(reason, function, *args, **kwargs):
    from Lucky.play import LuckyError
    from Practice.chain import PracticeError
    try:
        function(*args, **kwargs)
    except (PracticeError, LuckyError) as exc:
        check(reason in str(exc), f'refused with "{exc}", expected "{reason}"')
    else:
        check(False, f'this was not refused: {reason}')


def values(**changes):
    from Lucky import options
    return {**options.to_json(options.defaults()), **changes}


# ---------- Opening ----------

def open_casinos(all_):
    """One with a new coin and one with coins of a wallet within one block, then one from the fund of a Quibloom game."""
    from Lucky import bank
    from Lucky.models import House
    from Quibloom import coin as quibloom, options as garden_options
    world, node, operator = all_.world, all_.node, all_.world.operator
    all_.rejected(bank.create_house, operator.user, title='Lantern House', source='new', options=values())
    before = node.evr(operator.address), node.asset(operator.address, APPLES)
    night = bank.create_house(operator.user, title='Lantern House', source='new', options=values(jackpot_odds='1000'))
    orchard = bank.create_house(operator.user, title='Orchard', source='existing', coin=APPLES, deposit='10000.25', options=values(
        min_bet='0.01', max_bet='10', chip_price='0.01234567', risk_percent='5', machine_share='0'))
    refused('already is a casino', bank.create_house, operator.user, title='orchard', source='new', options=values())
    refused('being set up', bank.buy, night, operator.user, 10)
    all_.block()
    night.refresh_from_db()
    orchard.refresh_from_db()
    fees = night.open_action.fee_evr, orchard.open_action.fee_evr
    check(before[0] - node.evr(operator.address) == SETUP_COST + sum(fees), 'opening cost something else')
    check(before[1] - node.asset(operator.address, APPLES) == Decimal('10000.25'), 'the deposit is wrong')
    check((night.status, orchard.status) == ('open', 'open'), 'the casinos did not open')

    data = node.rpc('getassetdata', night.coin)
    check((data['amount'], data['units'], data['reissuable']) == (SUPPLY, 0, 0), f'the coin is wrong: {data}')
    terms = world.ipfs.json(data['ipfs_hash'])['practice']
    check((terms['bank'], terms['jackpot'], terms['rules_hash']) == (night.pot.address, night.till.address, night.rules_hash),
          f'the terms are {terms}')
    check(node.asset(night.pot.address, night.coin) == SUPPLY, 'the coins are not in the pot')
    machines = list(night.machines.all())
    check([(one.status, one.pool_sats) for one in machines] == [('open', SUPPLY // 20 * 10 ** 8)] * 4, f'the first machines are {machines}')
    check(night.bank_sats == SUPPLY // 5 * 4 * 10 ** 8, 'the bank did not fill the machines')

    garden = quibloom.create_garden(operator.user, title='Dew meadow', coin_choice='new', new_name='DEW',
                                    options=garden_options.to_json(garden_options.defaults()))
    world.confirm('quibloom_open')
    quibloom.require_open(garden)
    refused('At most 250000000', bank.create_house, operator.user, title='Dew House', source='garden', garden=garden,
            deposit='250000001', options=values())
    dew = bank.create_house(operator.user, title='Dew House', source='garden', garden=garden, deposit='250000000', options=values(chip_price='0'))
    all_.block()
    dew.refresh_from_db()
    check((dew.status, dew.till, node.asset(dew.pot.address, dew.coin)) == ('open', None, SUPPLY // 4), f'{dew} is {dew.status}')
    check(node.asset(garden.pot.address, dew.coin) == SUPPLY // 4 * 3, 'the fund of the game is wrong')
    refused('doesn\'t sell', bank.buy, dew, operator.user, 10)
    bank.set_paused(dew, True)
    refused('can\'t be taken out', bank.withdraw, operator.user, dew, 1)
    bank.set_paused(dew, False)
    for house in all_.houses():
        world.send_evr(operator, SimpleNamespace(address=house.pot.address), Decimal(BAIT))
        world.mine()
    check(House.objects.filter(status='failed').count() == 1, 'the refused opening is not marked')
    return night, orchard, dew, fees


# ---------- Chips in ----------

def buying(all_, night, orchard, pip, kim, chief):
    """A fifth goes to the admins, the rest to the jackpot, and the chips count once they are in a block."""
    from Lucky import bank
    node, operator = all_.node, all_.world.operator
    admins = {operator.address, chief.address}
    paid = []
    for house, account, amount, evr in (
        (night, pip, Decimal(5000), Decimal(50)), (night, kim, Decimal(333), Decimal('3.33')),
        (orchard, pip, Decimal('81.01'), (Decimal('81.01') * Decimal('0.01234567')).quantize(SMALLEST, ROUND_UP)),
    ):
        all_.rejected(bank.buy, house, account.user, amount)
        addresses = [operator.address, chief.address, house.till.address, account.address]
        before, chips = [node.evr(address) for address in addresses], all_.chips(house, account)
        transfer = bank.buy(house, account.user, amount)
        bank.settle()
        check(all_.chips(house, account) == chips, 'the chips were there before the block')
        all_.block()
        check(all_.chips(house, account) == chips + amount, 'the chips were not there once after the block')
        each = (evr / 10).quantize(SMALLEST, ROUND_DOWN)
        moved = [node.evr(address) - old for address, old in zip(addresses, before)]
        check(moved == [each, each, evr - 2 * each, -evr - transfer.action.fee_evr], f'{evr} EVR moved as {moved}')
        there = all_.paid_to(transfer.action.txid)
        check(set(there) == {*addresses} and [there[address] for address in admins] == [each, each], f'the payment went to {dict(there)}')
        paid.append(transfer)
    refused('at least 0.01 EVR', bank.buy, orchard, pip.user, '0.5')
    return paid[0].action.fee_evr


def bringing(all_, orchard, pip):
    from Lucky import bank
    all_.world.send_asset(all_.world.operator, pip, APPLES, Decimal('200'))
    all_.block()
    all_.rejected(bank.bring, orchard, pip.user, '150.5')
    before, evr = all_.chips(orchard, pip), all_.node.evr(pip.address)
    transfer = bank.bring(orchard, pip.user, '150.5')
    bank.settle()
    check(all_.chips(orchard, pip) == before, 'the coins counted before the block')
    all_.block()
    check(all_.chips(orchard, pip) == before + Decimal('150.5'), 'the coins did not count once')
    check(all_.node.asset(pip.address, APPLES) == Decimal('49.5'), 'the wallet is wrong')
    check(evr - all_.node.evr(pip.address) == transfer.action.fee_evr, 'bringing cost more than the fee')
    refused('you have 49.5', bank.bring, orchard, pip.user, '50')
    return transfer.action.fee_evr


# ---------- Playing and moving to the wallet ----------

def rounds(all_, night, orchard, dew, pip, kim):
    """Every game, with every choice."""
    from Lucky.games import GAMES
    from Lucky.models import Round
    from Practice.models import ChainAction
    sent = ChainAction.objects.count()
    for house, account, bet, times in ((night, pip, 5, 6), (orchard, pip, '0.05', 1), (night, kim, 1, 1)):
        for game in GAMES:
            if game.kind == 'slots' and house is orchard:
                continue
            for number in range(times):
                choice = game.choices[number % len(game.choices)][0] if game.choices else ''
                machine = house.machines.get(game=game.slug) if game.kind == 'slots' else None
                all_.play(house, account, game.slug, bet, choice, machine=machine)
    check(ChainAction.objects.count() == sent, 'a round made a payment')
    all_.block()
    counted = Round.objects.filter(is_done=True)
    check(set(counted.values_list('game', flat=True)) == {game.slug for game in GAMES}, 'a game was not played')
    return counted.count()


def cashing_out(all_, night, orchard, pip):
    """A part, then the rest, then nothing. What is brought back can be played with again."""
    from Lucky import bank
    from Lucky.proof import check_proof
    from Media.kubo_api import StorageUnavailable
    all_.rejected(bank.cash_out, night, pip.user, 100)
    with patch('Lucky.bank.store_asset_metadata', side_effect=StorageUnavailable('off')):
        refused('still at your seat', bank.cash_out, night, pip.user)
    left = all_.chips(night, pip)
    first = bank.cash_out(night, pip.user, 100)
    refused('still on its way', bank.cash_out, night, pip.user, 100)
    all_.play(night, pip, 'wheel', 1, 'calm')
    all_.block()
    document = all_.check_proof(first, pip)
    check(sum(len(book['rounds']) for book in document['books']) == 78, 'the proof does not hold all rounds')
    check(all_.node.asset(pip.address, night.coin) == 100, 'the chips are not in the wallet')
    check(Decimal(document['end'][night.coin]) == left, 'the proof ends with another balance')
    for change in (
        lambda fake: fake.update(amount=str(left + 1)),
        lambda fake: fake['books'][0].update(word='another'),
        lambda fake: fake['books'][0]['rounds'][0].__setitem__(4, 10 ** 12),
        lambda fake: fake['books'][0]['rounds'].pop(),
        lambda fake: fake['other'][0].update(amount='6000'),
    ):
        fake = copy.deepcopy(document)
        change(fake)
        check(not check_proof(fake)[0], 'a changed proof was believed')

    second = all_.cash_out(night, pip)
    check(Decimal(second.proof['start'][night.coin]) == left - 100, 'the second proof does not go on from the first')
    # Baccarat and others pay parts of a chip, and the coin only comes whole.
    check(0 <= all_.chips(night, pip) < 1, f'{all_.chips(night, pip)} chips stayed')
    refused('nothing of that here', bank.cash_out, night, pip.user)
    all_.cash_out(orchard, pip)
    check(all_.chips(orchard, pip) < Decimal('0.01'), 'not all APPLES were moved')
    bank.bring(night, pip.user, second.amount)
    all_.block()
    check(all_.chips(night, pip) >= second.amount, 'the chips did not come back')
    return first.action.fee_evr, second.action.fee_evr


def one_block(all_, night, pip, kim):
    """Two players at once, and one who is overtaken after signing. The network refuses that one, and it is tried again."""
    from django.db import connection
    from Lucky import bank
    from Practice.chain import AtomicTransaction

    def go(account):
        try:
            return bank.cash_out(night, account.user, 7)
        finally:
            connection.close()

    def both(send):
        before = [all_.node.asset(account.address, night.coin) for account in (pip, kim)]
        transfers = send()
        height = all_.node.rpc('getblockcount')
        all_.block()
        check(all_.node.rpc('getblockcount') == height + 1, 'more than one block')
        for transfer, account, old in zip(transfers, (pip, kim), before):
            check(all_.node.confirmations(transfer.action.txid) == 1, 'a payment is not in the block')
            check(all_.node.asset(account.address, night.coin) == old + 7, 'a player was not paid once')
            all_.check_proof(transfer, account)

    both(lambda: [go(pip), go(kim)])
    with ThreadPoolExecutor(2) as threads:
        both(lambda: list(threads.map(go, (pip, kim))))

    build, turns = AtomicTransaction.build, []

    def overtaken(transaction):
        signed = build(transaction)
        if not turns:
            turns.append(True)
            turns.append(bank.cash_out(night, kim.user, 7))
        return signed

    def overtaking():
        with patch.object(AtomicTransaction, 'build', overtaken):
            return [bank.cash_out(night, pip.user, 7), turns[1]]
    both(overtaking)
    from Practice.models import ChainAction
    states = list(ChainAction.objects.filter(user=pip.user, kind='lucky_cash_out').order_by('-id').values_list('status', flat=True)[:2])
    check(states == ['confirmed', 'failed'], f'the network did not refuse the first attempt: {states}')


def lost(all_, night, max_):
    """A payment that never reached the network, while the player goes on and runs empty. It is taken back in the end."""
    from Lucky import bank
    from Practice.actions import refresh_actions
    all_.buy(night, max_, 100)
    all_.cash_out(night, max_, 30)
    with connection_breaks(arrives=False):
        transfer = bank.cash_out(night, max_.user, 40)
    check(transfer.action.status == 'sending', f'the payment is {transfer.action.status}')
    word = all_.word_for(night, max_, 'wheel', lambda result: not result.paid, 'wild')
    all_.play(night, max_, 'wheel', 30, 'wild', word)
    check(all_.chips(night, max_) == 0, 'the player still has chips')
    # Pays with the EVR that the lost payment wanted to spend, so that one can never happen any more.
    bank.bring(night, max_.user, 20)
    all_.block(on_its_way=(night, night.coin, 40))
    with patch('Practice.actions.STILL_SENDING', timedelta(minutes=-1)):
        refresh_actions(max_.user)
    transfer.action.refresh_from_db()
    check(transfer.action.status == 'failed', f'the lost payment is {transfer.action.status}')
    all_.check_money(night)
    check(all_.chips(night, max_) == 60, f'{all_.chips(night, max_)} chips are there, not 40 and 20')
    # The same, but the payment arrived and only its answer was lost.
    with connection_breaks(arrives=True):
        transfer = bank.cash_out(night, max_.user)
    all_.block()
    check(all_.node.confirmations(transfer.action.txid) == 1, 'the payment did not arrive')
    all_.check_proof(transfer, max_)
    check(all_.node.asset(max_.address, night.coin) == 70, 'the player does not have 10 and 60 chips')


# ---------- Slot machines that pay other coins ----------

def open_machine(all_, house, **what):
    from Lucky import machines
    operator = all_.world.operator
    coin, amount = what['coin'], Decimal(what['amount'])
    all_.rejected(machines.open_machine, operator.user, house, **what)
    before, evr = all_.node.asset(operator.address, coin), all_.node.evr(operator.address)
    machine = machines.open_machine(operator.user, house, **what)
    check(machine.status == 'setting_up', 'the machine opened before the block')
    all_.block()
    machine.refresh_from_db()
    check((machine.status, machine.owner) == ('open', operator.user), f'the machine is {machine.status}')
    check(before - all_.node.asset(operator.address, coin) == amount, 'the pool was not filled from the wallet')
    check(evr - all_.node.evr(operator.address) == machine.open_action.fee_evr, 'filling cost more than the fee')
    return machine


def win(all_, house, account, machine, bet, least=1):
    """A win on a machine, of so many times the bet or more."""
    word = all_.word_for(house, account, machine.game, lambda result: least <= result.paid <= 20)
    round = all_.play(house, account, machine.game, bet, word=word, machine=machine)
    check(round.paid_sats > 0, 'the word did not win')
    machine.refresh_from_db()
    return round


def other_coin(all_, night, kim, chief):
    """Wins in APPLES go to the wallet, and what is left when it closes goes back to the admin."""
    from Lucky import machines
    from Lucky.proof import coins
    node, operator = all_.node, all_.world.operator
    machine = open_machine(all_, night, title='Apple tree', game='lucky-lanterns', coin=APPLES, amount='2000', min_bet='1', max_bet='10', rate='0.25')
    won = coins(sum(win(all_, night, kim, machine, 3).paid_sats for _time in range(3)))
    for _spin in range(10):
        won += coins(all_.play(night, kim, machine.game, 2, machine=machine).paid_sats)
    machine.refresh_from_db()
    check(coins(machine.pool_sats) == 2000 - won and all_.purse(night, kim, APPLES) == won, 'the win did not come from the pool')
    transfer = all_.cash_out(night, kim, coin=APPLES)
    check(transfer.amount == won.quantize(Decimal('0.01'), ROUND_DOWN), f'{transfer.amount} of {won} was moved')
    check(any(len(one) == 7 and one[5:] == [APPLES, '0.25'] for book in transfer.proof['books'] for one in book['rounds']),
          'the proof does not tell of the other coin')

    machines.close(machine)
    machine.refresh_from_db()
    # A refusal must not wake a machine that an admin closed.
    refused('only they can fill it', machines.fill, chief.user, night, machine, 100)
    refused('you have', machines.fill, operator.user, night, machine, 1_000_000)
    all_.rejected(machines.fill, operator.user, night, machine, 100)
    rest = machines.rest_of(machine)
    all_.rejected(machines.return_rest, night, machine)
    before, evr = node.asset(operator.address, APPLES), node.evr(operator.address)
    check([problem for _machine, problem in machines.return_all()] == [''], 'nothing went back')
    check(not list(machines.return_all()), 'it went back twice')
    all_.block()
    machine.refresh_from_db()
    action = machine.transfers.get(kind='empty', action__status='confirmed').action
    check(node.asset(operator.address, APPLES) - before == rest and rest > 0, 'the rest did not come back exactly')
    check(evr - node.evr(operator.address) == action.fee_evr, 'the admin did not pay exactly the fee')
    check(machine.status == 'closed' and coins(machine.pool_sats) < Decimal('0.01'), f'{machine.pool_sats} is still in the machine')

    # Filled again it opens again, once that is in a block.
    machines.fill(operator.user, night, machine, 700)
    machine.refresh_from_db()
    check(machine.status == 'closed', 'it opened before the block')
    all_.block()
    machine.refresh_from_db()
    check((machine.status, coins(machine.pool_sats) // 1) == ('open', 700), f'the filled machine is {machine.status}')
    machines.close(machine)
    list(machines.return_all())
    all_.block()
    return won, transfer.action.fee_evr


def refilling(all_, night, kim):
    """Bets are traded for prizes in a real pool, at its price, and the admin of the machine pays the fee."""
    from Lucky import bank, refill
    from Lucky.models import Transfer
    from Lucky.proof import coins
    from Practice.actions import refresh_actions
    from Practice.models import TokenPool
    world, node, operator = all_.world, all_.node, all_.world.operator
    # An admin buys chips like anybody else, and gets a tenth back as one of the two.
    before = node.evr(operator.address)
    bought = all_.buy(night, operator, 50_000)
    check(before - node.evr(operator.address) == 450 + bought.action.fee_evr, 'the admin paid something else')
    all_.cash_out(night, operator)
    world.post(operator, 'open_pool', {'first': night.coin, 'second': APPLES, 'fee': '0.30', 'step': 'confirm'}, expect='is being opened')
    world.confirm('pool_open')
    pool = PoolCheck(world, TokenPool.objects.select_related('vault').get(coin_a=APPLES, coin_b=night.coin), (2, 0))
    world.post(operator, 'liquidity', pool.quote(operator, 'liquidity', action='add', amount_a='20000', amount_b='40000'), expect='Put ')
    world.confirm('pool_deposit')
    check(pool.reserves() == (20000, 40000), f'the pool holds {pool.reserves()}')
    rate = refill.rate_for(night, APPLES)
    check(rate == Decimal('0.4885'), f'the rate is {rate}')

    machine = open_machine(all_, night, title='Orchard lights', game='tide-pool', coin=APPLES, amount='6000', min_bet='1', max_bet='10',
                           rate='0.48', follows_price=True)
    all_.buy(night, kim, 2000)
    trades = Transfer.objects.filter(kind='trade')
    paid = []

    def bets_up_to(chips):
        while coins(machine.trade_sats) < chips:
            all_.play(night, kim, machine.game, 10, machine=machine)
            machine.refresh_from_db()
            check(machine.pool_sats < machine.target_sats and machine.status == 'open', 'the machine is not waiting for more')

    for number, chips in enumerate((150, 450)):
        # Bets are only kept for trades while prizes are missing.
        while machine.target_sats - machine.pool_sats < 300 * 10 ** 8:
            win(all_, night, kim, machine, 10, least=5)
        bets_up_to(chips)
        all_.rejected(lambda: raising(refill.run()))
        if number:
            # Somebody swaps in the same block. The trade goes by the price after that.
            world.post(world.seller, 'swap', pool.quote(world.seller, 'swap', coin=APPLES, amount='100'), expect='Swapped')
            refresh_actions(limit=1000)
        with_swap = state_of(pool)
        pot = [node.asset(night.pot.address, coin) for coin in (night.coin, APPLES)]
        evr, held, waiting = node.evr(operator.address), coins(machine.pool_sats), coins(machine.trade_sats)
        amount = min(waiting, with_swap[1] / 100).quantize(Decimal(1), ROUND_DOWN)
        got = expected_swap(with_swap[1], with_swap[0], amount, 30, 2)
        raising(refill.run())
        trade = trades.exclude(action__status='failed').first()
        check((trade.amount, trade.got) == (amount, got), f'{trade.amount} chips brought {trade.got}, expected {amount} and {got}')
        raising(refill.run())
        check(trades.exclude(action__status='failed').count() == number + 1, 'it traded again before the block')
        machine.refresh_from_db()
        check((coins(machine.pool_sats), coins(machine.trade_sats)) == (held, waiting - amount), 'the prizes counted before the block')
        all_.block()
        machine.refresh_from_db()
        check(coins(machine.pool_sats) == held + got, 'the prizes did not arrive once')
        moved = [node.asset(night.pot.address, coin) - old for coin, old in zip((night.coin, APPLES), pot)]
        check(moved == [-amount, got], f'the pot moved by {moved}')
        check(pool.reserves() == (with_swap[0] - got, with_swap[1] + amount) == state_of(pool), f'the pool holds {pool.reserves()}')
        check(evr - node.evr(operator.address) == trade.action.fee_evr, 'the admin did not pay exactly the fee')
        paid.append((amount, got, trade.action.fee_evr))
    # The pool still works for everyone else.
    world.post(world.seller, 'swap', pool.quote(world.seller, 'swap', coin=APPLES, amount='10'), expect='Swapped')
    all_.block()
    machine.refresh_from_db()
    check(machine.terms['rate'] == '0.48', 'the rate moved without a reason')
    all_.cash_out(night, kim, coin=APPLES)
    return paid


def raising(looked_after):
    """Run the regular job, and stop at the first problem."""
    from Practice.chain import PracticeError
    for machine, problem in looked_after:
        if problem:
            raise PracticeError(problem)


def state_of(pool):
    from Practice.pools import load_state
    state = load_state(pool.pool)
    return state.reserve_a, state.reserve_b


def counter_scene(all_, night, kim):
    """Nobody sells TICKETS, so the machine does. They only come whole, but wins and prices do not."""
    from Lucky import counter, machines, refill
    from Lucky.proof import coins
    machine = open_machine(all_, night, title='Ticket booth', game='lucky-lanterns', coin=TICKETS, amount='200', min_bet='1', max_bet='5', rate='0.1')
    raising(refill.run())
    machine.refresh_from_db()
    check((coins(machine.pool_sats), coins(machine.sale_sats)) == (100, 100), f'{machine.sale_sats} is for sale')
    check(counter.buy(night, kim.user, machine, 5) == Decimal('52.5'), 'the price is wrong')
    machine.refresh_from_db()
    check(counter.sell(night, kim.user, machine, 1) == Decimal('9.5'), 'it bought for another price')
    won = coins(win(all_, night, kim, machine, 3, least=2).paid_sats)
    all_.block()
    transfer = all_.cash_out(night, kim, coin=TICKETS)
    check(transfer.amount == (4 + won) // 1, f'{transfer.amount} of {4 + won} was moved')
    before = all_.node.asset(all_.world.operator.address, TICKETS)
    machines.close(machine)
    raising(machines.return_all())
    all_.block()
    # 200 less the four that were bought and what was won.
    back = all_.node.asset(all_.world.operator.address, TICKETS) - before
    check(back == (196 - won) // 1, f'{back} tickets came back')
    return won


def new_coin_scene(all_, night, kim):
    """A coin that is made for a machine, won there, and sent to the admin when the machine closes."""
    from Lucky import machines
    from Lucky.proof import coins
    world, node, operator = all_.world, all_.node, all_.world.operator
    what = {'title': 'Glow worms', 'game': 'lucky-lanterns', 'min_bet': '1', 'max_bet': '10', 'rate': '1.5',
            'new_coin': {'name': 'glow', 'supply': '50000', 'units': 2}}
    all_.rejected(machines.open_machine, operator.user, night, **what)
    evr = node.evr(operator.address)
    machine = machines.open_machine(operator.user, night, **what)
    all_.block()
    machine.refresh_from_db()
    check((machine.status, machine.coin_name, coins(machine.pool_sats)) == ('open', 'Glow', 50000), f'the machine is {machine.status}')
    check(evr - node.evr(operator.address) == SETUP_COST + machine.open_action.fee_evr, 'the coin cost something else')
    data = node.rpc('getassetdata', machine.coin)
    check((data['amount'], data['units'], data['reissuable']) == (50000, 2, 0), f'the coin is wrong: {data}')
    terms = world.ipfs.json(data['ipfs_hash'])['practice']
    check((terms['machine'], terms['bank'], terms['supply']) == ('Glow worms', night.pot.address, '50000'), f'the terms are {terms}')
    check(node.asset(night.pot.address, machine.coin) == 50000, 'the coins are not in the pot')
    refused('already exists', machines.open_machine, operator.user, night, **what)
    won = coins(win(all_, night, kim, machine, 3, least=2).paid_sats)
    transfer = all_.cash_out(night, kim, coin=machine.coin)
    check(transfer.amount == won, f'{transfer.amount} of {won} was moved')
    machines.close(machine)
    raising(machines.return_all())
    all_.block()
    check(node.asset(operator.address, machine.coin) == 50000 - won, 'the rest did not go to the admin')


# ---------- The jackpot ----------

def jackpot(all_, night, kim, purchases=120):
    """With odds of 1,000, a bet of 1,000 chips always wins it. It was filled by more payments than fit in one."""
    from Lucky import bank, play
    from Lucky.proof import coins
    # Someone may have won one by chance already.
    for seat in night.seats.filter(purses__coin='EVR', purses__balance_sats__gt=0).select_related('user'):
        account = next(one for one in all_.accounts.values() if one.user == seat.user)
        all_.cash_out(night, account, coin='EVR')
    for number in range(purchases):
        bank.buy(night, kim.user, 10)
        if number % 20 == 19:
            all_.block()
    all_.block()
    all_.buy(night, kim, 5000)
    night.refresh_from_db()
    pieces = len(all_.node.rpc('getaddressutxos', {'addresses': [night.till.address]}))
    check(pieces > 100, f'the jackpot lies in only {pieces} pieces')
    whole = all_.node.evr(night.till.address)
    check(coins(play.jackpot(night)) == whole, 'the jackpot is not what lies at its address')
    machine = night.machines.get(game='night-garden')
    round = all_.play(night, kim, machine.game, 1000, machine=machine)
    again = all_.play(night, kim, machine.game, 1000, machine=machine)
    check((coins(round.jackpot_sats), again.jackpot_sats) == (whole, 0), f'the jackpot paid {round.jackpot_sats}, then {again.jackpot_sats}')
    check(all_.purse(night, kim, 'EVR') == whole, 'the jackpot is not at the seat')
    all_.rejected(bank.cash_out, night, kim.user, coin='EVR')
    # As much as fits in one payment.
    parts = [all_.cash_out(night, kim, coin='EVR')]
    check(whole * Decimal('0.9') < parts[0].amount < whole, f'{parts[0].amount} of {whole} was paid at once')
    # The next jackpot starts while the rest of this one waits.
    all_.buy(night, kim, 1000)
    night.refresh_from_db()
    check(coins(night.till_sats) == 8, 'the next jackpot did not start')
    parts.append(all_.cash_out(night, kim, '0.5', 'EVR'))
    check(parts[-1].amount == Decimal('0.5'), 'not the part that was asked for')
    while all_.purse(night, kim, 'EVR'):
        parts.append(all_.cash_out(night, kim, coin='EVR'))
        check(len(parts) < 6, 'the jackpot does not come out')
    check(sum(part.amount for part in parts) == whole, 'the whole jackpot was not paid')
    check(all_.node.evr(night.till.address) == 8, 'the next jackpot was touched')
    check(sum(len(book['jackpots']) for part in parts for book in part.proof['books']) == 2, 'the proofs do not tell of the jackpot')
    return whole, pieces, [part.action.fee_evr for part in parts]


# ---------- The bank ----------

def bank_scene(all_, orchard, pip):
    from Lucky import bank
    from Lucky.proof import coins
    node, operator = all_.node, all_.world.operator

    def held():
        orchard.refresh_from_db()
        return coins(orchard.bank_sats)
    all_.buy(orchard, pip, 100)
    all_.rejected(bank.deposit, operator.user, orchard, '500.5')
    start = held()
    bank.deposit(operator.user, orchard, '500.5')
    bank.settle()
    check(held() == start, 'the deposit counted before the block')
    all_.block()
    check(held() == start + Decimal('500.5'), 'the deposit did not count once')
    refused('Pause the casino first', bank.withdraw, operator.user, orchard, 1)
    bank.set_paused(orchard, True)
    refused('paused', all_.play, orchard, pip, 'wheel', 1, 'calm')
    refused('paused', bank.buy, orchard, pip.user, 100)
    refused('paused', bank.bring, orchard, pip.user, 1)
    refused('nobody is playing for', bank.withdraw, operator.user, orchard, held() // 1 + 1)
    all_.rejected(bank.withdraw, operator.user, orchard, '1000.25')
    before, evr = node.asset(operator.address, APPLES), node.evr(operator.address)
    action = bank.withdraw(operator.user, orchard, '1000.25')
    # A player still gets out, within the same block.
    all_.cash_out(orchard, pip)
    check(node.asset(operator.address, APPLES) - before == Decimal('1000.25'), 'the withdrawal is not exact')
    check(evr - node.evr(operator.address) == action.fee_evr, 'the admin did not pay exactly the fee')
    everything = held().quantize(Decimal('0.01'), ROUND_DOWN)
    bank.withdraw(operator.user, orchard, everything)
    all_.block()
    check(held() < Decimal('0.01'), 'the bank is not empty')
    bank.set_paused(orchard, False)
    refused('too low', all_.play, orchard, pip, 'wheel', '0.01', 'calm')
    bank.deposit(operator.user, orchard, '100')
    all_.block()


# ---------- Trophies ----------

def trophy_scene(all_, night, pip):
    """A rare round is made into an asset, which carries all that is needed to play it again."""
    from Lucky import trophies
    from Lucky.models import Trophy
    machine = night.machines.get(game='lucky-lanterns', coin=night.coin)
    word = all_.word_for(night, pip, machine.game, lambda result: result.trophy)
    round = all_.play(night, pip, machine.game, 1, word=word, machine=machine)
    trophy = Trophy.objects.get(round=round)
    before, estimate = all_.node.evr(pip.address), trophies.cost(night, pip.user)
    from Wallet.rpc import TransactionRejected
    with patch('Practice.actions.submit_signed_transaction', side_effect=TransactionRejected('no')):
        refused('did not accept', trophies.mint, night, trophy, pip.user)
    trophy.refresh_from_db()
    check(trophy.status == 'won', 'a refused trophy cannot be made again')
    trophy = trophies.mint(night, trophy, pip.user)
    all_.block()
    trophy.refresh_from_db()
    spent = before - all_.node.evr(pip.address)
    check(trophy.status == 'made' and all_.node.asset(pip.address, trophy.asset) == 1, f'the trophy is {trophy.status}')
    check(spent == TROPHY_COST + trophy.action.fee_evr <= estimate['total'], f'it cost {spent}, and {estimate} was shown')
    is_right, findings = trophies.check_asset(night, trophy)
    check(is_right, f'the trophy on the node is not right: {findings}')
    refused('made already', trophies.mint, night, trophy, pip.user)
    return trophy.action.fee_evr


# ---------- Who paid ----------

def audit(all_):
    """Take every payment apart. Fees come from the wallet of who sent it, and the jackpot only moves for sales and winners."""
    from Lucky.models import House, Transfer
    from Practice.chain import to_sats
    from Practice.models import ChainAction
    admins = 2
    cache, count = {}, Counter()

    def spent_output(item):
        if item['txid'] not in cache:
            cache[item['txid']] = all_.transaction(item['txid'])
        output = cache[item['txid']]['vout'][item['vout']]
        return output['scriptPubKey']['addresses'][0], to_sats(output['value'])
    tills = {house.till.address for house in House.objects.select_related('till') if house.till}
    pots = {house.pot.address for house in House.objects.select_related('pot')}
    wallets = {account.user.pk: account.address for account in all_.accounts.values()}
    actions = ChainAction.objects.filter(kind__startswith='lucky_')
    check(not actions.filter(status__in=('sending', 'sent')).exists(), 'something is still open')
    for action in actions.filter(status='confirmed'):
        change, payers = defaultdict(int), set()
        decoded = all_.transaction(action.txid)
        for item in decoded['vin']:
            address, sats = spent_output(item)
            change[address] -= sats
            if sats:
                payers.add(address)
        for output in decoded['vout']:
            for address in output['scriptPubKey'].get('addresses') or []:
                change[address] += to_sats(output['value'])
        fee, payer = -sum(change.values()), wallets[action.user_id]
        check(fee == to_sats(action.fee_evr) > 0, f'{action.kind} cost {fee}, and the site says {action.fee_evr}')
        check(payers - tills == {payer}, f'{action.kind} was paid by {payers}, not by {payer}')
        check(not any(change[pot] for pot in pots), f'EVR of a pot moved in {action.kind}')
        transfer = Transfer.objects.select_related('house__till').filter(action=action).first()
        price = to_sats(transfer.evr) if transfer else 0
        won = to_sats(transfer.amount) if transfer and transfer.coin == 'EVR' else 0
        expected = {'lucky_buy': price - price // (5 * admins) * admins, 'lucky_cash_out': -won}.get(action.kind, 0)
        moved = {till: change[till] for till in tills if change[till]}
        check(moved == ({transfer.house.till.address: expected} if expected else {}), f'{action.kind} moved the jackpot by {moved}')
        if payer != all_.world.operator.address:
            cost = TROPHY_COST * 10 ** 8 if action.kind == 'lucky_trophy' else 0
            check(change[payer] == won - price - cost - fee, f'{action.kind} took {change[payer]} from the wallet')
        count[action.kind.removeprefix('lucky_')] += 1
    for action in actions.filter(status='failed'):
        from Practice.chain import confirmations
        check(confirmations(action.txid) is None, f'{action} failed, but the network has it')
    check(all(all_.node.evr(house.pot.address) == BAIT for house in all_.houses()), 'a casino paid a fee')
    for house in all_.houses():
        holders = all_.node.rpc('listaddressesbyasset', house.coin)
        if house.source == 'new':
            check(sum(holders.values()) == SUPPLY, 'chips appeared or vanished')
    return count


def run(world):
    from Tome.rpc_client import using_network_mode
    world.set_up_practice()
    with using_network_mode(MODE):
        all_ = Casinos(world)
        from Casino.limits import confirm_adult
        confirm_adult(world.operator.user)
        chief = all_.person('chief', staff=True)
        pip, kim, max_ = (all_.person(name, evr) for name, evr in (('pipa', 200), ('kimo', 300), ('maxi', 20)))
        night, orchard, dew, open_fees = open_casinos(all_)
        buy_fee = buying(all_, night, orchard, pip, kim, chief)
        bring_fee = bringing(all_, orchard, pip)
        played = rounds(all_, night, orchard, dew, pip, kim)
        out_fees = cashing_out(all_, night, orchard, pip)
        one_block(all_, night, pip, kim)
        lost(all_, night, max_)
        won, apples_fee = other_coin(all_, night, kim, chief)
        trades = refilling(all_, night, kim)
        counter_scene(all_, night, kim)
        new_coin_scene(all_, night, kim)
        whole, pieces, jackpot_fees = jackpot(all_, night, kim)
        bank_scene(all_, orchard, pip)
        trophy_fee = trophy_scene(all_, night, pip)
        payments = audit(all_)
    return (
        f'fees in EVR: open {open_fees[0]}, buy {buy_fee}, bring {bring_fee}, move to the wallet {out_fees[0]} (all {out_fees[1]}, '
        f'APPLES {apples_fee}, jackpot {", ".join(map(str, jackpot_fees))}), trophy {trophy_fee}; {played} rounds over all games; '
        f'{won.normalize():f} APPLES won; trades {"; ".join(f"{a} chips for {g} APPLES, fee {f}" for a, g, f in trades)}; '
        f'a jackpot of {whole.normalize():f} EVR from {pieces} pieces; books right after {all_.blocks} blocks; '
        f'payments checked: {", ".join(f"{count} {kind}" for kind, count in sorted(payments.items()))}'
    )
