"""Chips in and out of a casino. The network is the small ledger of Quibloom's tests."""
from datetime import timedelta
from decimal import Decimal
from fractions import Fraction
from itertools import cycle
from unittest.mock import patch

from django.db.models import F
from django.utils import timezone

from Casino.limits import set_daily_cap, take_break
from Media.kubo_api import StorageUnavailable
from Frontier.house import pools
from Frontier.house.models import TokenPool
from Chain.actions import fail_action
from Chain.chain import EVR, Party, ChainError, to_sats
from Chain.models import ChainAction
from Quibloom.test_coin import APPLES, CID, FEE, CoinTestCase

from . import bank, counter, machines, options, play, proof, refill
from .games import BY_SLUG, GAMES
from .games.base import Result
from .models import House, Machine, Round, Transfer

CHIP = 'PRACTICE/CHIP'


class BankTestCase(CoinTestCase):
    """A casino of its own coin, with chips for 0.01 EVR."""

    def setUp(self):
        super().setUp()
        self.vaults = cycle(('pot', 'till'))
        for target, stand_in in {
            'Lucky.bank.spendable_outputs': self.outputs,
            'Lucky.bank.user_party': lambda user: Party({user.username: 'key'}, user.username),
            'Lucky.bank.user_addresses': lambda user: [user.username],
            'Lucky.bank.new_vault': lambda: self.address(f'casino-{next(self.vaults)}{House.objects.count() + 1}'),
            'Lucky.bank.store_asset_metadata': self.store,
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def store(self, document):
        if document.get('practice', {}).get('agreement') == 'casino chips':
            self.published['chips'] = document
            return 'chips'
        return super().store(document)

    def open_house(self, source=House.FROM_NEW, title='Night Garden', **values):
        settings = {key: values.pop(key) for key in list(values) if key in options.BY_KEY}
        house = bank.create_house(
            self.staff, title=title, source=source, options={**options.to_json(options.defaults()), 'machine_share': '0', **settings}, **values,
        )
        self.confirm()
        house = bank.refresh_house(house)
        self.assertEqual(house.status, House.STATUS_PAUSED, 'A new casino waits for a town.')
        return self.as_if_in_town(house) if self.opens_as_if_in_town else house

    # Casinos only open in a town. Most tests are about the casino itself, so theirs open as if an admin had joined it to one.
    # tests_district joins real towns.
    opens_as_if_in_town = True

    def as_if_in_town(self, house):
        """Open, as if an admin had joined it to a town."""
        House.objects.filter(pk=house.pk).update(status=House.STATUS_OPEN)
        house.refresh_from_db(fields=['status'])
        return house

    def confirm(self):
        ChainAction.objects.filter(status='sent').update(status='confirmed')
        bank.settle()

    def seat(self, house, user=None):
        return play.fresh(play.seat_of(house, user or self.anna))

    def give(self, house, chips, user=None):
        """Chips at a seat, bought for EVR."""
        user = user or self.anna
        self.ledger[user.username, EVR] = self.ledger.get((user.username, EVR), 0) + to_sats(chips)
        bank.buy(house, user, chips)
        self.confirm()

    def spin(self, house, bet=10, game='wheel', user=None, choice=''):
        machine = None
        if BY_SLUG[game].kind == 'slots':
            machine = house.machines.filter(game=game, status='open').first() or self.machine(house, game)
        choice = choice or ('calm' if game == 'wheel' else '')
        return play.start(house, self.seat(house, user), game, to_sats(bet), choice, 'a word', machine and machine.pk)

    def machine(self, house, game='lucky-lanterns', amount=None, **values):
        """A slot machine that is filled from the bank, to pay for the biggest win of a bet of 10 where nothing else is said."""
        house.refresh_from_db()
        amount = amount or min(BY_SLUG[game].exposure * 10, proof.coins(house.bank_sats) / 5)
        return machines.open_machine(self.staff, house, title=game, game=game, amount=amount, **values)

    def check_books(self, house):
        """The site never counts more than what lies at the addresses, nor less."""
        money = bank.check_money(house)
        for one in money['coins']:
            self.assertEqual(one['should'], one['pot'], one)
        self.assertEqual(money['till_should'], money['till'])
        for seat in house.seats.all():
            rounds = sum(paid - staked for paid, staked in [
                (one.paid_sats if one.pays_chips else 0, one.staked_sats) for one in seat.rounds.filter(book__transfer=None, book__is_closed=False)
            ])
            entries = sum(proof.open_entries(seat).filter(coin='').values_list('amount_sats', flat=True))
            self.assertEqual(seat.balance_sats, seat.carried_sats + rounds + entries)


class OpeningTests(BankTestCase):
    def test_a_new_coin_goes_to_the_bank(self):
        house = self.open_house()
        self.assertEqual((house.status, house.coin, house.coin_name, house.bank_sats), ('open', CHIP, 'Chip', to_sats(bank.SUPPLY)))
        self.assertEqual(self.published['chips']['practice']['rules_hash'], house.rules_hash)
        self.check_books(house)

    def test_failing_frees_the_name(self):
        house = bank.create_house(self.staff, title='Night Garden', source=House.FROM_NEW, options=options.to_json(options.defaults()))
        fail_action(house.open_action, 'no')
        house.refresh_from_db()
        self.assertEqual((house.status, house.bank_sats), ('failed', 0))
        # The network never made the coin.
        del self.units[CHIP]
        self.open_house()

    def test_bank_from_a_wallet_can_be_taken_out_while_paused(self):
        house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='500')
        with self.assertRaisesMessage(ChainError, 'Pause the casino first'):
            bank.withdraw(self.staff, house, '100')
        bank.set_paused(house, True)
        with self.assertRaisesMessage(ChainError, 'The bank has 500'):
            bank.withdraw(self.staff, house, '501')
        bank.withdraw(self.staff, house, '100')
        self.confirm()
        self.check_books(house)
        self.assertEqual(self.ledger['staff', APPLES], to_sats(600))

    def test_bank_of_a_new_coin_stays(self):
        house = self.open_house()
        bank.set_paused(house, True)
        with self.assertRaisesMessage(ChainError, 'only there to pay players'):
            bank.withdraw(self.staff, house, '100')

    def test_deposit_counts_once_it_is_in_a_block(self):
        house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='500')
        bank.deposit(self.staff, house, '50')
        house.refresh_from_db()
        self.assertEqual(house.bank_sats, to_sats(500))
        self.confirm()
        self.check_books(house)
        house.refresh_from_db()
        self.assertEqual(house.bank_sats, to_sats(550))


class ChipTests(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house()
        self.units[CHIP] = 0

    def test_buying(self):
        transfer = bank.buy(self.house, self.anna, 50)
        self.assertEqual((transfer.evr, self.seat(self.house).balance_sats), (Decimal('0.5'), 0))
        self.confirm()
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(50))
        self.assertEqual(self.ledger['casino-till1', EVR], to_sats('0.4'))
        self.confirm()
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(50))
        self.check_books(self.house)

    def test_a_purchase_that_never_happened(self):
        transfer = bank.buy(self.house, self.anna, 50)
        fail_action(transfer.action, 'no')
        self.house.refresh_from_db()
        self.assertEqual((self.seat(self.house).balance_sats, self.house.bank_sats), (0, to_sats(bank.SUPPLY)))

    def test_play_and_cash_out(self):
        self.give(self.house, 100)
        for _spin in range(30):
            if self.seat(self.house).balance_sats < to_sats(2):
                break
            self.spin(self.house, 2)
        self.check_books(self.house)
        left = self.seat(self.house).balance_sats
        transfer = bank.cash_out(self.house, self.anna)
        self.confirm()
        self.assertTrue(proof.check_proof(transfer.proof)[0])
        self.assertEqual(self.ledger['anna', CHIP], to_sats(transfer.amount))
        self.assertEqual(self.seat(self.house).balance_sats, left - to_sats(transfer.amount))
        self.assertLess(self.seat(self.house).balance_sats, to_sats(1))
        self.check_books(self.house)
        # What was paid out can come back.
        bank.bring(self.house, self.anna, transfer.amount)
        self.confirm()
        self.check_books(self.house)

    def test_changed_proofs_are_not_right(self):
        self.give(self.house, 100)
        for _spin in range(12):
            self.spin(self.house, 1)
        document = bank.cash_out(self.house, self.anna, 5).proof
        for change in (
            lambda fake: fake.update(end={CHIP: '1000'}, amount='1000'),
            lambda fake: fake['books'][0].update(word='another'),
            lambda fake: fake['books'][0].update(secret='00' * 32),
            lambda fake: fake['books'][0]['rounds'][0].__setitem__(4, 10 ** 12),
            lambda fake: fake.pop('books'),
        ):
            import copy
            fake = copy.deepcopy(document)
            change(fake)
            self.assertFalse(proof.check_proof(fake)[0])

    def test_a_cash_out_that_never_happened_can_be_made_again(self):
        self.give(self.house, 100)
        self.spin(self.house, 10)
        first = bank.cash_out(self.house, self.anna, 5)
        with self.assertRaisesMessage(ChainError, 'still on its way'):
            bank.cash_out(self.house, self.anna, 5)
        self.spin(self.house, 10)
        fail_action(first.action, 'no')
        self.ledger['casino-pot1', CHIP] += to_sats(5)
        self.ledger['anna', CHIP] -= to_sats(5)
        self.check_books(self.house)
        second = bank.cash_out(self.house, self.anna, 5)
        self.assertEqual(sum(len(book['rounds']) for book in second.proof['books']), 2)
        self.assertTrue(proof.check_proof(second.proof)[0])

    def test_running_empty_while_a_cash_out_is_on_its_way(self):
        self.give(self.house, 100)
        first = bank.cash_out(self.house, self.anna, 40)
        with patch.object(BY_SLUG['wheel'], 'play', return_value=Result(view={}, paid=Fraction(0))):
            self.spin(self.house, 60)
        # New chips arrive before anybody knows that the payment was lost.
        self.ledger['anna', EVR] = to_sats(10)
        second = bank.buy(self.house, self.anna, 10)
        ChainAction.objects.filter(pk=second.action_id).update(status='confirmed')
        bank.settle()
        fail_action(first.action, 'no')
        self.ledger['casino-pot1', CHIP] += to_sats(40)
        self.ledger['anna', CHIP] -= to_sats(40)
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(50))
        self.check_books(self.house)

    def test_what_does_not_fit_in_one_payment_stays_for_the_next(self):
        self.give(self.house, 100)
        with patch('Lucky.bank.fits_at_once', return_value=Decimal(60)):
            with self.assertRaisesMessage(ChainError, 'At most 60 fits'):
                bank.cash_out(self.house, self.anna, 61)
            self.assertEqual(bank.cash_out(self.house, self.anna).amount, 60)
            self.confirm()
            second = bank.cash_out(self.house, self.anna)
        self.assertEqual((second.amount, proof.check_proof(second.proof)[0]), (40, True))
        self.check_books(self.house)

    def test_ipfs_off(self):
        self.give(self.house, 100)
        with patch('Lucky.bank.store_asset_metadata', side_effect=StorageUnavailable), self.assertRaisesMessage(ChainError, 'still at your seat'):
            bank.cash_out(self.house, self.anna)
        self.assertEqual(self.seat(self.house).balance_sats, to_sats(100))

    def test_limits_and_breaks(self):
        self.ledger['anna', EVR] = to_sats(100)
        set_daily_cap(self.anna, Decimal(1))
        bank.buy(self.house, self.anna, 60)
        with self.assertRaisesMessage(ChainError, 'daily limit'):
            bank.buy(self.house, self.anna, 60)
        self.confirm()
        take_break(self.anna, 'day')
        with self.assertRaisesMessage(ChainError, 'taking a break'):
            bank.buy(self.house, self.anna, 10)
        with self.assertRaisesMessage(play.LuckyError, 'taking a break'):
            self.spin(self.house)
        bank.cash_out(self.house, self.anna)

    def test_paused(self):
        self.give(self.house, 100)
        bank.set_paused(self.house, True)
        # It is in no town (tests_district has one that is), so players are told that this is why.
        with self.assertRaisesMessage(play.LuckyError, 'in none'):
            self.spin(self.house)
        with self.assertRaisesMessage(ChainError, 'in none'):
            bank.buy(self.house, self.anna, 10)
        bank.cash_out(self.house, self.anna)
        with self.assertRaisesMessage(ChainError, 'Join it to a town'):
            bank.set_paused(self.house, False)
        self.house.refresh_from_db()
        self.assertEqual(self.house.status, House.STATUS_PAUSED)

    def test_evr_is_never_what_a_casino_pays(self):
        with self.assertRaisesMessage(ChainError, 'made on Evrmore'):
            self.open_house(House.FROM_WALLET, 'River', coin=EVR, deposit='200')

    def test_a_fifth_goes_to_the_admins_and_the_rest_is_the_jackpot(self):
        type(self.ben).objects.filter(pk=self.ben.pk).update(is_staff=True)
        before = self.ledger['staff', EVR]
        self.give(self.house, 50)
        self.assertEqual((self.ledger['staff', EVR] - before, self.ledger['casino-till1', EVR]), (to_sats('0.05'), to_sats('0.4')))
        self.check_books(self.house)
        with self.assertRaisesMessage(ChainError, 'at least 0.01 EVR'):
            bank.split_sale(Decimal('0.009'))

    def test_the_account_of_the_site_is_no_admin(self):
        site = type(self.ben).objects.create_user('system', is_staff=True)
        self.assertNotIn(site, bank.admins())
        self.assertEqual(bank.split_sale(Decimal(1)), {'staff': Decimal('0.2')})

    def test_the_jackpot(self):
        self.give(self.house, 1000)
        self.house.refresh_from_db()
        self.assertEqual(play.jackpot(self.house), to_sats(8))
        with patch('Lucky.play.hits_jackpot', return_value=True):
            round = self.spin(self.house, 1, 'lucky-lanterns')[0]
            again = self.spin(self.house, 1, 'lucky-lanterns')[0]
        self.assertEqual((round.jackpot_sats, again.jackpot_sats), (to_sats(8), 0))
        self.check_books(self.house)
        # A jackpot that the secrets don't give is found out.
        with self.assertRaisesMessage(ChainError, 'don\'t add up'):
            bank.cash_out(self.house, self.anna, coin=EVR)
        before = self.ledger['anna', EVR]
        with patch('Lucky.proof.hits_jackpot', return_value=True):
            transfer = bank.cash_out(self.house, self.anna, coin=EVR)
        self.assertEqual((transfer.amount, self.ledger['anna', EVR]), (8, before + to_sats(8) - to_sats(FEE)))
        self.confirm()
        self.check_books(self.house)

    def test_the_chance_of_the_jackpot_is_the_bet(self):
        hits = sum(proof.hits_jackpot('00', 'w', number, to_sats(10), 100) for number in range(4000))
        self.assertTrue(330 < hits < 470, hits)



class MachineCase(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house()
        self.units[CHIP] = 0
        self.give(self.house, 1000)
        self.start = self.ledger['staff', APPLES]

    def open(self, amount='600', **values):
        machine = machines.open_machine(self.staff, self.house, **{
            'title': 'Orchard', 'game': 'lucky-lanterns', 'coin': APPLES, 'amount': amount, 'min_bet': '1', 'max_bet': '10', 'rate': '0.5', **values,
        })
        self.confirm()
        bank.refresh_house(self.house)
        machine.refresh_from_db()
        return machine

    def play(self, machine, bet=1):
        return play.start(self.house, self.seat(self.house), machine.game, to_sats(bet), '', 'a word', machine.pk)[0]


class MachineTests(MachineCase):
    def test_a_casino_opens_with_one_of_each(self):
        house = self.open_house(title='Full', new_name='CHIPS', machine_share='5')
        self.assertEqual((house.machines.count(), {one.status for one in house.machines.all()}), (4, {'open'}))
        self.assertEqual(house.bank_sats, to_sats(bank.SUPPLY) * 8 // 10)
        self.check_books(house)

    def test_paying_another_coin(self):
        machine = self.open()
        self.assertEqual((machine.status, machine.owner), ('open', self.staff))
        # The biggest win is 300 times the bet, at half an apple each.
        self.assertEqual(play.highest_at(machine), to_sats(4))
        self.house.refresh_from_db()
        bank_before, staked, won = self.house.bank_sats, 0, 0
        for _spin in range(60):
            round = self.play(machine)
            staked, won = staked + round.staked_sats, won + round.paid_sats
        self.house.refresh_from_db()
        machine.refresh_from_db()
        purse = self.seat(self.house).purses.get()
        self.assertGreater(won, 0)
        self.assertEqual((purse.balance_sats, machine.pool_sats), (won, to_sats(600) - won))
        self.assertEqual((self.house.bank_sats + machine.trade_sats, machine.trade_sats > 0), (bank_before + staked, True))
        self.check_books(self.house)
        transfer = bank.cash_out(self.house, self.anna, coin=APPLES)
        self.assertEqual((transfer.proof['paid_coin'], proof.check_proof(transfer.proof)[0]), (APPLES, True))
        self.confirm()
        self.check_books(self.house)
        # The chips are next, and their proof goes on from there.
        self.play(machine)
        transfer = bank.cash_out(self.house, self.anna)
        self.assertTrue(proof.check_proof(transfer.proof)[0], proof.check_proof(transfer.proof))
        self.assertEqual(sum(len(book['rounds']) for book in transfer.proof['books']), 1)
        fail_action(transfer.action, 'no')
        self.assertEqual(self.seat(self.house).carried_sats, to_sats(transfer.proof['start'][CHIP]))

    def test_another_rate_is_not_right(self):
        machine = self.open()
        for _spin in range(60):
            self.play(machine)
        document = bank.cash_out(self.house, self.anna, coin=APPLES).proof
        for one in document['books'][0]['rounds']:
            one[6] = '1'
        self.assertFalse(proof.check_proof(document)[0])

    def test_it_closes_when_it_cant_pay_the_biggest_win(self):
        machine = self.open('150', max_bet='1')
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(5))):
            self.play(machine)
        machine.refresh_from_db()
        self.assertEqual((machine.status, machine.ran_empty, machine.pool_sats), ('closed', True, to_sats('147.5')))
        self.assertFalse(play.machines_of(self.house))
        with self.assertRaisesMessage(play.LuckyError, 'closed'):
            self.play(machine)
        # It waits to be refilled, until an admin closes it for good.
        self.assertFalse(list(machines.return_all()))
        machine = machines.close(machine)
        self.assertEqual([problem for _machine, problem in machines.return_all()], [''])
        self.assertEqual(self.ledger['staff', APPLES], self.start - to_sats('2.5'))
        self.check_books(self.house)
        self.confirm()
        # Filled again it opens with the same settings.
        machine.refresh_from_db()
        with self.assertRaisesMessage(ChainError, 'at least 150'):
            machines.fill(self.staff, self.house, machine, 20)
        machines.fill(self.staff, self.house, machine, 200)
        self.assertFalse(list(machines.return_all()))
        self.confirm()
        machine.refresh_from_db()
        self.assertEqual((machine.status, machine.pool_sats), ('open', to_sats(200)))
        self.check_books(self.house)

    def test_a_return_that_never_happened(self):
        machine = machines.close(self.open())
        action = machines.return_rest(self.house, machine)
        fail_action(action, 'no')
        machine.refresh_from_db()
        # The pool is full again, so there is nothing against playing on.
        self.assertEqual(machine.pool_sats, to_sats(600))

    def test_a_filling_that_never_happened_leaves_a_closed_machine_closed(self):
        machine = machines.close(self.open())
        chips = machines.close(self.machine(self.house, amount=3000))
        for user, one, amount, reason in (
            (self.ben, machine, 100, 'only they can fill it'), (self.staff, machine, 10 ** 6, 'you have'), (self.staff, chips, 10 ** 10, 'The bank has'),
        ):
            with self.assertRaisesMessage(ChainError, reason):
                machines.fill(user, self.house, one, amount)
            one.refresh_from_db()
            self.assertFalse(one.ran_empty)
        action = machines.fill(self.staff, self.house, machine, 100)
        machine.refresh_from_db()
        self.assertTrue(machine.ran_empty)
        fail_action(action, 'no')
        machine.refresh_from_db()
        self.assertEqual((machine.status, machine.ran_empty), ('closed', False))
        self.assertEqual([problem for _machine, problem in machines.return_all()], [''])

    def test_chips_of_the_bank_go_back_to_it(self):
        self.house.refresh_from_db()
        before = self.house.bank_sats
        machine = self.machine(self.house, amount=3000)
        round = self.play(machine, 5)
        machine.refresh_from_db()
        self.assertEqual(machine.pool_sats, to_sats(3000) + round.staked_sats - round.paid_sats)
        machines.close(machine)
        self.house.refresh_from_db()
        machine.refresh_from_db()
        self.assertEqual((self.house.bank_sats, machine.pool_sats), (before + round.staked_sats - round.paid_sats, 0))
        self.check_books(self.house)

    def test_new_settings_are_for_new_spins(self):
        machine = self.open()
        round = self.play(machine)
        machine = machines.set_terms(machine, min_bet='1', max_bet='2', rate='0.8')
        self.assertEqual((machine.past_terms[0]['terms']['rate'], round.rate), ('0.5', '0.5'))
        self.assertEqual(self.play(machine).rate, '0.8')
        with self.assertRaisesMessage(ChainError, 'at least 6000'):
            machines.set_terms(machine, min_bet='2', max_bet='2', rate='10')

    def test_what_is_refused(self):
        for values, reason in (
            ({'coin': EVR}, 'not EVR'), ({'game': 'wheel'}, 'one of the slot'), ({'amount': '100'}, 'at least 150'),
            ({'rate': '0'}, 'more than 0'), ({'rate': 'x'}, 'as a number'),
        ):
            with self.assertRaisesMessage(ChainError, reason):
                self.open(**values)
        machine = self.open()
        machines.set_paused(machine, True)
        with self.assertRaisesMessage(play.LuckyError, 'paused'):
            self.play(machine)

    def test_opening_that_never_happened(self):
        machine = machines.open_machine(self.staff, self.house, title='A', game='lucky-lanterns', coin=APPLES, amount=600, min_bet=1, max_bet=1)
        fail_action(Machine.objects.get().open_action, 'no')
        self.assertEqual((Machine.objects.get().status, Machine.objects.get().pool_sats, machine.title), ('failed', 0, 'A'))


class RefillTests(MachineCase):
    """Machines that keep themselves filled."""

    def test_chips_flow_between_the_pool_and_the_bank(self):
        machine = self.machine(self.house, amount=3000)
        self.house.refresh_from_db()
        machine.house = self.house
        before = self.house.bank_sats
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(200))):
            self.play(machine, 10)
        machine.refresh_from_db()
        self.house.refresh_from_db()
        # It was below half, so the bank filled it up.
        self.assertEqual((machine.pool_sats, self.house.bank_sats), (to_sats(3000), before - to_sats(1990)))
        self.assertEqual(machine.refilled['sats'], to_sats(1990))
        self.check_books(self.house)
        Machine.objects.filter(pk=machine.pk).update(pool_sats=to_sats(4600))
        House.objects.filter(pk=self.house.pk).update(bank_sats=F('bank_sats') - to_sats(1600))
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(0))):
            self.play(machine, 10)
        machine.refresh_from_db()
        self.assertEqual(machine.pool_sats, to_sats(3000))
        self.check_books(self.house)

    def test_the_bank_helps_only_so_much_a_day(self):
        machine = self.machine(self.house, amount=3000)
        Machine.objects.filter(pk=machine.pk).update(
            pool_sats=to_sats(300), refilled={'day': timezone.now().date().isoformat(), 'sats': to_sats(6000)}, terms={**machine.terms, 'min_bet': '1'})
        House.objects.filter(pk=self.house.pk).update(bank_sats=F('bank_sats') + to_sats(2700))
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(5))):
            self.play(machine, 1)
        machine.refresh_from_db()
        self.assertEqual((machine.status, machine.ran_empty), ('closed', True))
        list(refill.run())
        machine.refresh_from_db()
        self.assertEqual(machine.status, 'closed')
        # On the next day it opens again by itself.
        Machine.objects.filter(pk=machine.pk).update(refilled={'day': '2020-01-01', 'sats': to_sats(6000)})
        list(refill.run())
        machine.refresh_from_db()
        self.assertEqual((machine.status, machine.pool_sats), ('open', to_sats(3000)))
        self.check_books(self.house)

    def market(self, chips=100000, apples=50000):
        """A pool of chips and apples, at half an apple for a chip."""
        action = ChainAction.objects.create(user=self.staff, kind='pool_open', status='confirmed', txid='00' * 32)
        pool = TokenPool.objects.create(
            coin_a=APPLES, coin_b=CHIP, fee_percent=Decimal('0.3'), share_asset='PRACTICE/LP', vault=self.address('market'), opened_by=self.staff,
            open_action=action,
        )
        self.ledger['market', APPLES], self.ledger['market', CHIP] = to_sats(apples), to_sats(chips)
        def state(pool, user=None):
            return pools.PoolState(pool=pool, reserve_a=Decimal(self.ledger['market', APPLES]) / 10**8, reserve_b=Decimal(self.ledger['market', CHIP]) / 10**8,
                                   units_a=2, units_b=0, shares_out=Decimal(1), is_ready=True)
        patcher = patch('Frontier.house.pools.load_state', state)
        patcher.start()
        self.addCleanup(patcher.stop)
        return pool

    def test_bets_are_traded_for_prizes(self):
        self.market()
        self.assertEqual(refill.rate_for(self.house, APPLES), Decimal('0.4885'))
        machine = self.open(rate='0.48', follows_price=True)
        Machine.objects.filter(pk=machine.pk).update(pool_sats=to_sats(400))
        self.ledger['casino-pot1', APPLES] -= to_sats(200)
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(0))):
            for _spin in range(100):
                self.play(machine, 2)
        fee_before = self.ledger['staff', EVR]
        self.assertEqual([problem for _machine, problem in refill.run()], [''])
        self.assertEqual(self.ledger['staff', EVR], fee_before - to_sats(FEE))
        trade = Transfer.objects.get(kind='trade')
        self.assertEqual(trade.amount, 200)
        self.assertTrue(Decimal(99) < trade.got < Decimal(100))
        # One at a time.
        list(refill.run())
        self.assertEqual(Transfer.objects.filter(kind='trade').count(), 1)
        self.confirm()
        machine.refresh_from_db()
        self.assertEqual((machine.trade_sats, machine.pool_sats), (0, to_sats(400 + trade.got)))
        self.check_books(self.house)

    def test_a_bent_price_stops_the_trade(self):
        self.market(apples=40000)
        machine = self.open(rate='0.49', follows_price=True)
        Machine.objects.filter(pk=machine.pk).update(trade_sats=to_sats(100), pool_sats=to_sats(400))
        list(refill.run())
        self.assertFalse(Transfer.objects.filter(kind='trade').exists())
        machine.refresh_from_db()
        # The prizes only move a step a day.
        self.assertEqual(machine.terms['rate'], '0.4655')

    def test_the_counter_where_nobody_sells_the_coin(self):
        machine = self.open(rate='0.5')
        list(refill.run())
        machine.refresh_from_db()
        # A machine of 600 needs 150 for the biggest win of the smallest bet, so half can go.
        self.assertEqual((machine.pool_sats, machine.sale_sats), (to_sats(300), to_sats(300)))
        list(refill.run())
        self.assertEqual(counter.buy(self.house, self.anna, machine, 100), 210)
        self.check_books(self.house)
        machine.refresh_from_db()
        self.assertEqual((machine.sale_sats, machine.trade_sats), (to_sats(200), to_sats(210)))
        with self.assertRaisesMessage(ChainError, 'for sale right now'):
            counter.buy(self.house, self.anna, machine, 201)
        self.assertEqual(counter.sell(self.house, self.anna, machine, 100), 190)
        with self.assertRaisesMessage(ChainError, 'You have 0'):
            counter.sell(self.house, self.anna, machine, 1)
        self.check_books(self.house)
        transfer = bank.cash_out(self.house, self.anna, 5)
        self.assertTrue(proof.check_proof(transfer.proof)[0])
        # What is for sale pays prizes again when the rest runs low.
        machine.refresh_from_db()
        Machine.objects.filter(pk=machine.pk).update(pool_sats=to_sats(150), sale_sats=machine.sale_sats + machine.pool_sats - to_sats(150))
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(5))):
            self.play(machine)
        machine.refresh_from_db()
        self.assertEqual((machine.status, machine.sale_sats, machine.pool_sats), ('open', 0, to_sats('597.5')))
        self.check_books(self.house)

    def test_a_trade_that_never_happened(self):
        self.market()
        machine = self.open(rate='0.49')
        Machine.objects.filter(pk=machine.pk).update(trade_sats=to_sats(100), pool_sats=to_sats(400))
        self.add('casino-pot1', CHIP, to_sats(100))
        list(refill.run())
        fail_action(Transfer.objects.get(kind='trade').action, 'no')
        machine.refresh_from_db()
        self.assertEqual((machine.trade_sats, machine.pool_sats), (to_sats(100), to_sats(400)))

    def test_a_trade_that_never_happened_after_the_machine_was_closed(self):
        self.market()
        machine = self.open(rate='0.49')
        Machine.objects.filter(pk=machine.pk).update(trade_sats=to_sats(100), pool_sats=to_sats(400))
        self.add('casino-pot1', CHIP, to_sats(100))
        list(refill.run())
        machine.refresh_from_db()
        machines.close(machine)
        self.house.refresh_from_db()
        before = self.house.bank_sats
        fail_action(Transfer.objects.get(kind='trade').action, 'no')
        machine.refresh_from_db()
        self.house.refresh_from_db()
        self.assertEqual((machine.trade_sats, self.house.bank_sats), (0, before + to_sats(100)))


class PlayTests(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='1000', min_bet='0.01', max_bet='10', risk_percent='1')
        self.give(self.house, 100)

    def test_bets_that_are_refused(self):
        for bet, reason in ((0, 'not a bet'), ('0.001', 'not a bet'), (11, 'The highest bet'), (5, 'The highest bet')):
            with self.assertRaisesMessage(play.LuckyError, reason):
                self.spin(self.house, bet)
        with self.assertRaisesMessage(play.LuckyError, 'enough chips'):
            self.spin(self.house, 1, 'blackjack', self.ben)
        with self.assertRaisesMessage(play.LuckyError, 'word of your own'):
            play.start(self.house, self.seat(self.house), 'blackjack', to_sats(1), '', ' ')
        self.assertFalse(Round.objects.exists())

    def test_the_bank_only_takes_what_it_can_pay(self):
        # 1% of the 900 that are left is 9, and blackjack can lose 4 times the bet.
        self.house.refresh_from_db()
        self.assertEqual(play.highest_bet(self.house, BY_SLUG['blackjack']), to_sats('2.25'))
        House.objects.update(bank_sats=to_sats('3'))
        self.house.refresh_from_db()
        self.assertEqual(play.highest_bet(self.house, BY_SLUG['scratch']), 0)
        with self.assertRaisesMessage(play.LuckyError, 'too low'):
            self.spin(self.house, '0.01', 'scratch')

    def test_an_open_round_waits_and_counts_a_move_once(self):
        while True:
            round, result = self.spin(self.house, 1, 'blackjack')
            if not round.is_done:
                break
        with self.assertRaisesMessage(play.LuckyError, 'Finish your last round'):
            self.spin(self.house, '0.01')
        with self.assertRaisesMessage(ChainError, 'Finish your round'):
            bank.cash_out(self.house, self.anna)
        self.assertGreater(play.at_risk(self.house), 0)
        seat = self.seat(self.house)
        play.move(self.house, seat, round.pk, 1, 'double')
        with self.assertRaisesMessage(play.LuckyError, 'moved on'):
            play.move(self.house, seat, round.pk, 1, 'double')
        round.refresh_from_db()
        self.assertEqual((round.is_done, round.staked_sats, play.at_risk(self.house)), (True, to_sats(2), 0))
        self.check_books(self.house)

    def test_every_game_keeps_the_books_right(self):
        self.add(self.staff.username, APPLES, to_sats(9000))
        bank.deposit(self.staff, self.house, '9000')
        self.confirm()
        self.house.refresh_from_db()
        for game in GAMES:
            for number in range(6):
                choice = game.choices[number % len(game.choices)][0] if game.choices else ''
                self.spin(self.house, '0.01', game.slug, choice=choice)
                play.finish_abandoned(timezone.now() + timedelta(days=1))
        self.check_books(self.house)
        self.assertTrue(proof.check_proof(bank.cash_out(self.house, self.anna).proof)[0])

    def test_a_secret_is_shown_only_when_its_book_ends(self):
        self.spin(self.house, '0.01')
        seat = self.seat(self.house)
        old = play.open_book(seat)
        new = play.reveal(self.house, seat)
        old.refresh_from_db()
        self.assertTrue(old.revealed_at)
        self.assertNotEqual(old.commitment, new.commitment)
        self.assertEqual(new.word, '')

    def test_a_seat_that_ran_empty_starts_over(self):
        self.spin(self.house, '0.01')
        seat = self.seat(self.house)
        # As if the rest was lost.
        House.objects.filter(pk=self.house.pk).update(bank_sats=F('bank_sats') + seat.balance_sats)
        type(seat).objects.filter(pk=seat.pk).update(balance_sats=0, bought_sats=0)
        self.give(self.house, 10)
        self.check_books(self.house)
        self.assertEqual(bank.cash_out(self.house, self.anna).proof['books'], [])
