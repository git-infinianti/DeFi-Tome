"""Lending rules, without a node. scripts/e2e_chain.py checks the transactions themselves."""
from datetime import timedelta
from decimal import Decimal
from itertools import count
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from hdwallet.entropies import BIP39Entropy

from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress
from Wallet.rpc import BroadcastUncertain, TransactionRejected

from Frontier.house import lending
from Frontier.house.models import LendingMarket, Loan
from Chain.actions import fail_action
from Chain.chain import NodeUnavailable, Party, ChainError
from Chain.models import ChainAction, MainAsset
from Chain.page import coin_choices

UNITS = {'APPLES': 2, 'TICKETS': 0, 'EVR': 8}
# Before the tests replace it.
RECENT_RANGE = lending._recent_range


class LendingTestCase(TestCase):
    """A market with 1000 APPLES in the pot, where every balance is a number in self.balances."""

    def setUp(self):
        User = get_user_model()
        self.staff = User.objects.create_user('staff', is_staff=True)
        self.user = User.objects.create_user('ann')
        self.numbers = count(1)
        self.wallet = UserWallet.objects.create(
            user=self.staff, name='site', entropy=BIP39Entropy.generate(128), passphrase='',
        )
        self.issuer = MainAsset.objects.create(root_name='PRACTICE', treasury=self.vault())
        self.market = LendingMarket.objects.create(
            coin='APPLES', receipt_asset='PRACTICE/LEND_1', vault=self.vault(),
            opened_by=self.staff, open_action=self.action('lending_open'),
        )
        self.market.refresh_from_db()
        self.balances = {'APPLES': Decimal(1000), 'PRACTICE/LEND_1': Decimal(0)}
        self.outstanding = Decimal(1000)
        self.prices = {'APPLES': Decimal(2), 'EVR': Decimal(1)}
        self.moves = []
        test = self

        class Recorder(lending.AtomicTransaction):
            def move(self, _sender, address, coin, amount, *_rest):
                test.moves.append((address, coin, Decimal(amount)))

            def build(self):
                return {'signed': '00', 'txid': f'{next(test.numbers):064x}', 'fee': Decimal('0.01')}

        self.submit = self.patch('Chain.actions.submit_signed_transaction')
        self.patch('Chain.actions.assert_broadcast_allowed')
        self.patch('Chain.chain.coin_data', side_effect=lambda coin: {'name': coin, 'units': UNITS.get(coin, 8)})
        self.patch('Frontier.house.lending.AtomicTransaction', Recorder)
        self.patch('Frontier.house.lending.balance', side_effect=lambda _addresses, coin: self.balances.get(coin, Decimal(0)))
        self.patch('Frontier.house.lending.outstanding', side_effect=lambda *_args: self.outstanding)
        self.patch('Frontier.house.lending.user_party', side_effect=lambda user: Party(keys={}, change=f'{user} address'))
        self.patch('Frontier.house.lending.holds', side_effect=lambda *_args: self.holds_ticket)
        self.patch('Frontier.house.lending._price', side_effect=self.price)
        self.ranges = {}
        self.patch('Frontier.house.lending._price_range', side_effect=lambda coin, market=None: self.ranges.get(coin) or (self.price(coin),) * 2)
        # The lowest and highest price during the wait before paying off a loan.
        self.recent = {}
        self.patch('Frontier.house.lending._recent_range', side_effect=lambda coin, market=None: self.recent.get(coin) or (self.price(coin),) * 2)
        self.patch('Frontier.house.lending.new_vault', side_effect=self.vault)
        self.patch('Frontier.house.lending.publish_metadata', return_value='Qm')
        self.patch('Frontier.house.lending.new_name', side_effect=lambda _issuer, pattern: 'PRACTICE' + pattern.format(next(self.numbers)))
        self.patch('Frontier.house.lending._resolve_burn_address', return_value='burned')
        self.patch('Frontier.house.lending.call', return_value={'holder address': 1})
        self.holds_ticket = True

    def patch(self, target, *args, **kwargs):
        patcher = patch(target, *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def price(self, coin, market=None):
        if coin not in self.prices:
            raise ChainError(f'No price for {coin}.')
        return self.prices[coin]

    def vault(self):
        number = next(self.numbers)
        return WalletAddress.objects.create(
            wallet=self.wallet, network_mode='testnet', address=f'vault{number}', wif='', account=0, index=number,
        )

    def action(self, kind, status=ChainAction.STATUS_CONFIRMED):
        return ChainAction.objects.create(user=self.staff, kind=kind, txid=f'{next(self.numbers):064x}', status=status)

    def loan(self, **changes):
        return Loan.objects.create(**{
            'market': self.market, 'borrower': self.user, 'ticket_asset': f'PRACTICE#LOAN-{next(self.numbers)}',
            'escrow': self.vault(), 'collateral_coin': 'EVR', 'collateral_amount': Decimal(400),
            'principal': Decimal(100), 'rate': Decimal(10), 'interest_from': timezone.now().replace(microsecond=0),
            'open_action': self.action('borrow'), **changes,
        })

    def refuses(self, text, function, *args, **kwargs):
        with self.assertRaisesMessage(ChainError, text):
            function(*args, **kwargs)
        self.assertEqual(self.moves, [])


class RateTests(LendingTestCase):
    def test_the_rate_climbs_faster_when_little_is_left(self):
        for use, rate in ((0, 2), (40, 4), (80, 6), (90, Decimal('43.5')), (100, 81), (120, 81)):
            self.assertEqual(lending.rate_at(self.market, Decimal(use) / 100), rate, use)

    def test_interest_is_rounded_up_to_what_the_coin_can_express(self):
        now = timezone.now()
        loan = self.loan(interest_from=now - timedelta(days=365))
        self.assertEqual(lending.interest_due(loan, 2, now), 10)
        loan.interest_from = now - timedelta(seconds=1)
        self.assertEqual(lending.interest_due(loan, 8, now), Decimal('0.00000032'))
        self.assertEqual(lending.interest_due(loan, 2, now), Decimal('0.01'))
        loan.interest_from = now + timedelta(minutes=1)
        self.assertEqual(lending.interest_due(loan, 2, now), 0)

    def test_loans_and_interest_count_in_the_value_of_receipts(self):
        self.loan(interest_from=timezone.now() - timedelta(days=365))
        state = lending.market_state(self.market)
        self.assertEqual((state.cash, state.lent, state.total), (1000, 110, 1110))
        self.assertEqual(state.share_price, Decimal('1.11'))
        # 100 lent at 10% a year, shared by a pot of 1110.
        self.assertEqual(state.savings_rate, Decimal(1000) / 1110)

    def test_ended_and_failed_loans_do_not_count(self):
        for status in (Loan.STATUS_REPAID, Loan.STATUS_LIQUIDATED, Loan.STATUS_FAILED):
            self.loan(status=status)
        self.assertEqual(lending.market_state(self.market).lent, 0)

    def test_a_market_that_is_not_in_a_block_has_no_numbers(self):
        ChainAction.objects.filter(pk=self.market.open_action_id).update(status='sent')
        self.assertFalse(lending.list_markets(self.user)[0].is_ready)


class DepositTests(LendingTestCase):
    def test_receipts_are_rounded_down(self):
        self.outstanding = Decimal(300)
        lending.deposit(self.user, self.market, '10')
        self.assertEqual(self.moves, [
            (self.market.vault.address, 'APPLES', 10), ('ann address', 'PRACTICE/LEND_1', 3),
        ])
        self.outstanding = Decimal('333.33333333')
        self.assertEqual(lending.quote_deposit(self.market, '10')[2], Decimal('3.33333333'))

    def test_the_first_deposit_sets_the_value(self):
        self.outstanding = Decimal(0)
        self.refuses('at least 1 APPLES', lending.deposit, self.user, self.market, '0.99')
        # What earlier savers left behind goes to the next one.
        self.assertEqual(lending.quote_deposit(self.market, '1')[2], 1)

    def test_a_deposit_that_rounding_would_eat_is_refused(self):
        self.outstanding = Decimal('0.00000001')
        self.refuses('too little', lending.deposit, self.user, self.market, '999')
        self.refuses('too little', lending.deposit, self.user, self.market, '1500')

    def test_fewer_receipts_than_agreed_is_refused(self):
        self.refuses('fewer', lending.deposit, self.user, self.market, '10', min_receipts=Decimal('10.1'))

    def test_a_closed_market_takes_nothing_new(self):
        self.market.is_open = False
        self.refuses('closed', lending.deposit, self.user, self.market, '10')
        self.refuses('closed', lending.borrow, self.user, self.market, '10', 'EVR', '100')

    def test_amounts_must_fit_the_coin(self):
        for amount in ('', 'x', 'nan', '-1', '0', '1.001'):
            self.refuses('', lending.deposit, self.user, self.market, amount)


class WithdrawTests(LendingTestCase):
    def setUp(self):
        super().setUp()
        self.balances['PRACTICE/LEND_1'] = Decimal(200)

    def test_receipts_are_rounded_up(self):
        self.outstanding = Decimal('333.33333333')
        lending.withdraw(self.user, self.market, '1')
        self.assertEqual(self.moves, [
            (self.market.vault.address, 'PRACTICE/LEND_1', Decimal('0.33333334')), ('ann address', 'APPLES', 1),
        ])

    def test_everything_uses_all_receipts_and_rounds_the_coins_down(self):
        self.outstanding = Decimal(300)
        lending.withdraw(self.user, self.market, None, everything=True)
        self.assertEqual(self.moves, [
            (self.market.vault.address, 'PRACTICE/LEND_1', 200), ('ann address', 'APPLES', Decimal('666.66')),
        ])

    def test_more_than_your_part_or_the_pot_is_refused(self):
        self.refuses('at most 200 APPLES', lending.withdraw, self.user, self.market, '200.01')
        self.loan(principal=Decimal(900))
        self.balances['APPLES'] = Decimal(100)
        self.refuses('Only 100 APPLES is in the pot', lending.withdraw, self.user, self.market, None, everything=True)
        self.balances['PRACTICE/LEND_1'] = Decimal(0)
        self.refuses('no APPLES receipt coins', lending.withdraw, self.user, self.market, '1')

    def test_nothing_is_priced_while_a_loan_may_or_may_not_exist(self):
        self.loan(open_action=self.action('borrow', status='sending'))
        self.patch('Frontier.house.lending.refresh_actions')
        self.refuses('still being checked', lending.withdraw, self.user, self.market, '1')


class BorrowTests(LendingTestCase):
    def borrow(self, amount='100', collateral='400', **options):
        return lending.borrow(self.user, self.market, amount, 'EVR', collateral, **options)

    def test_a_loan_moves_everything_at_once(self):
        action = self.borrow()
        loan = Loan.objects.get(open_action=action)
        self.assertEqual(self.moves[:2], [(loan.escrow.address, 'EVR', 400), ('ann address', 'APPLES', 100)])
        # A tenth lent out, counting this loan: 2% + an eighth of 4%.
        self.assertEqual((loan.rate, loan.principal, loan.status), (Decimal('2.5'), 100, 'active'))

    def test_a_price_that_just_changed_can_not_empty_the_pot(self):
        """The least favourable prices of the last day decide, on both sides of the loan."""
        lending.quote_borrow(self.market, '100', 'EVR', '400')
        self.ranges = {'APPLES': (Decimal(2), Decimal(4))}
        with self.assertRaisesMessage(ChainError, 'at most 60 APPLES'):
            lending.quote_borrow(self.market, '100', 'EVR', '400')
        self.ranges = {'EVR': (Decimal('0.5'), Decimal(1))}
        with self.assertRaisesMessage(ChainError, 'at most 60 APPLES'):
            lending.quote_borrow(self.market, '100', 'EVR', '400')

    def test_the_limit_is_exact(self):
        self.borrow('120', '400')
        self.moves.clear()
        self.refuses('at most 120 APPLES', self.borrow, '120.01', '400')

    def test_refusals(self):
        self.refuses('more than you agreed to', self.borrow, max_rate=Decimal('2.49'))
        self.refuses('Only 1,000 APPLES is left', self.borrow, '1001', '4000')
        self.refuses('a different coin', lending.borrow, self.user, self.market, '1', 'APPLES', '10')
        self.refuses('No price for TICKETS', lending.borrow, self.user, self.market, '1', 'TICKETS', '10')
        self.refuses('EVR or an ordinary coin', lending.borrow, self.user, self.market, '1', 'A#B', '1')

    def test_a_coin_that_its_creator_can_make_more_of_is_no_security(self):
        self.prices['PEARS'] = Decimal(1)
        data = self.patch('Frontier.house.lending.coin_data', return_value={'name': 'PEARS', 'reissuable': 1})
        self.patch('Chain.chain.coin_units', return_value=8)
        self.refuses('can make more of it', lending.borrow, self.user, self.market, '1', 'PEARS', '100')
        # The site has the administrator token itself, or nobody can make more.
        type(self.wallet.user).objects.filter(pk=self.wallet.user_id).update(username='system')
        self.patch('Frontier.house.lending.call', return_value={self.vault().address: 1})
        self.assertEqual(lending.quote_borrow(self.market, '1', 'PEARS', '100').collateral_coin, 'PEARS')
        self.patch('Frontier.house.lending.call', return_value={'holder address': 1})
        data.return_value['reissuable'] = 0
        self.assertEqual(lending.quote_borrow(self.market, '1', 'PEARS', '100').collateral_coin, 'PEARS')

    def test_a_refused_loan_does_not_count(self):
        self.submit.side_effect = TransactionRejected('no')
        with self.assertRaises(ChainError):
            self.borrow()
        self.assertEqual(Loan.objects.get().status, Loan.STATUS_FAILED)

    def test_an_unknown_outcome_keeps_the_loan(self):
        self.submit.side_effect = BroadcastUncertain('maybe')
        self.assertEqual(self.borrow().status, 'sending')
        self.assertEqual(Loan.objects.get().status, Loan.STATUS_ACTIVE)


class RepayTests(LendingTestCase):
    def setUp(self):
        super().setUp()
        self.start = timezone.now().replace(microsecond=0) - timedelta(days=365)
        self.debt = self.loan(interest_from=self.start)

    def state(self):
        self.debt.refresh_from_db()
        return self.debt.principal, self.debt.unpaid_interest, self.debt.status

    def test_interest_is_paid_first_and_the_ticket_is_shown(self):
        lending.repay(self.user, self.debt, '4')
        self.assertEqual(self.moves, [
            (self.market.vault.address, 'APPLES', 4), (self.debt.escrow.address, 'EVR', 400),
            ('ann address', self.debt.ticket_asset, 1),
        ])
        self.assertEqual(self.state()[0], 100)
        self.assertAlmostEqual(self.state()[1], 6, places=1)
        lending.repay(self.user, self.debt, '56.01')
        self.assertAlmostEqual(self.state()[0], 50, places=1)
        self.assertEqual(self.state()[1], 0)

    def test_paying_everything_returns_the_collateral_and_destroys_the_ticket(self):
        action = lending.repay(self.user, self.debt, '5000')
        self.assertLess(self.moves[0][2], Decimal('110.02'))
        self.assertEqual(self.moves[1:], [('ann address', 'EVR', 400), ('burned', self.debt.ticket_asset, 1)])
        self.assertEqual(self.state(), (0, 0, 'repaid'))
        self.assertEqual(self.debt.close_action, action)
        self.moves.clear()
        self.refuses('already ended', lending.repay, self.user, self.debt, '1')

    def test_only_the_ticket_counts(self):
        self.holds_ticket = False
        self.refuses('does not have this loan ticket', lending.repay, self.user, self.debt, everything=True)
        self.holds_ticket = True
        lending.repay(self.staff, self.debt, everything=True)
        self.assertEqual(self.moves[1][0], 'staff address')

    def test_a_loan_that_is_not_in_a_block_must_wait(self):
        ChainAction.objects.filter(pk=self.debt.open_action_id).update(status='sent')
        self.refuses('waiting for the next block', lending.repay, self.user, self.debt, '1')

    def test_a_refused_repayment_is_taken_back(self):
        self.submit.side_effect = TransactionRejected('no')
        for options in ({'amount': '50'}, {'everything': True}):
            with self.assertRaises(ChainError):
                lending.repay(self.user, self.debt, **options)
            self.assertEqual(self.state(), (100, 0, 'active'))
            self.assertEqual((self.debt.interest_from, self.debt.close_action), (self.start, None))

    def test_repayments_can_fail_in_any_order(self):
        for order in ((0, 1, 2), (2, 1, 0), (1, 0, 2)):
            actions = [
                lending.repay(self.user, self.debt, '4'), lending.repay(self.user, self.debt, '50'),
                lending.repay(self.user, self.debt, everything=True),
            ]
            for index in order:
                fail_action(actions[index], 'lost')
            self.assertEqual(self.state(), (100, 0, 'active'), order)
            self.assertEqual(self.debt.interest_from, self.start)

    def test_a_loan_that_changed_meanwhile_is_left_alone(self):
        with patch('Frontier.house.lending.interest_due', side_effect=self._change_and_answer):
            with self.assertRaisesMessage(ChainError, 'just changed'):
                lending.repay(self.user, self.debt, '50')
        self.assertEqual(self.state()[0], 90)
        self.submit.assert_not_called()
        self.assertFalse(ChainAction.objects.filter(kind='repay').exists())

    def _change_and_answer(self, *_args):
        Loan.objects.filter(pk=self.debt.pk).update(principal=90)
        return Decimal(1)


class LiquidationTests(LendingTestCase):
    def setUp(self):
        super().setUp()
        # 100 APPLES are 200 EVR, so the loan is unsafe below 266.67 EVR.
        self.debt = self.loan(collateral_amount=Decimal(266))

    def test_a_loan_at_the_limit_is_safe(self):
        Loan.objects.update(collateral_amount=Decimal(400) * 2 / 3 + 1)
        self.refuses('safe again', lending.liquidate, self.user, self.debt)
        self.assertEqual(lending.unsafe_loans(), [])

    def test_the_buyer_gets_a_reward_and_the_ticket_holder_the_rest(self):
        self.assertEqual([state.loan for state in lending.unsafe_loans()], [self.debt])
        action = lending.liquidate(self.staff, self.debt)
        self.assertEqual(self.moves, [
            (self.market.vault.address, 'APPLES', 100), ('staff address', 'EVR', 220), ('holder address', 'EVR', 46),
        ])
        self.debt.refresh_from_db()
        self.assertEqual((self.debt.status, self.debt.close_action), ('liquidated', action))
        fail_action(action, 'lost')
        self.debt.refresh_from_db()
        self.assertEqual((self.debt.status, self.debt.close_action), ('active', None))

    def test_the_reward_is_never_more_than_what_is_locked_up(self):
        Loan.objects.update(collateral_amount=Decimal(210))
        terms = lending.quote_liquidation(self.debt)
        self.assertEqual((terms.receive, terms.rest), (210, 0))
        self.refuses('less than you agreed to', lending.liquidate, self.staff, self.debt, min_receive=211)

    def test_a_loan_the_locked_coins_no_longer_cover_can_still_be_paid_off(self):
        # 150 EVR locked up for 200 EVR of debt. Without the reward they are worth 68.18 APPLES, rounded up.
        Loan.objects.update(collateral_amount=Decimal(150))
        terms = lending.quote_liquidation(self.debt)
        self.assertEqual((terms.debt, terms.pay, terms.shortfall, terms.receive, terms.rest), (100, Decimal('68.19'), Decimal('31.81'), 150, 0))
        action = lending.liquidate(self.staff, self.debt)
        self.assertEqual(self.moves, [(self.market.vault.address, 'APPLES', Decimal('68.19')), ('staff address', 'EVR', 150)])
        self.assertIn('all that was locked up for a loan of 100', action.summary)
        self.debt.refresh_from_db()
        self.assertEqual((self.debt.status, self.debt.shortfall), ('liquidated', Decimal('31.81')))
        # The pot no longer counts what nobody will pay back.
        self.assertEqual(lending.market_state(self.market).lent, 0)
        fail_action(action, 'lost')
        self.debt.refresh_from_db()
        self.assertEqual((self.debt.status, self.debt.shortfall, self.debt.close_action), ('active', 0, None))

    def test_the_payment_never_exceeds_the_debt(self):
        # Just below the reward: the lenders get everything back.
        Loan.objects.update(collateral_amount=Decimal('219.99'))
        terms = lending.quote_liquidation(self.debt)
        self.assertEqual((terms.pay, terms.shortfall, terms.receive), (Decimal('100'), 0, Decimal('219.99')))

    def test_one_wrong_price_can_not_take_the_locked_coins(self):
        # Unsafe at 2 EVR, but APPLES were at 1.5 during the wait: 150 EVR of debt against 199.50 allowed.
        self.recent['APPLES'] = (Decimal('1.5'), Decimal(2))
        with self.settings(COUNTING_HOUSE_LIQUIDATION_WAIT_MINUTES=60):
            self.refuses('not at every price of the last 60 minutes', lending.liquidate, self.staff, self.debt)
        self.assertEqual([state.loan for state in lending.unsafe_loans()], [self.debt])

    def test_the_prices_of_the_wait_count_for_the_borrower(self):
        # Unsafe at 1.9 as well. The buyer gets 100 APPLES at 1.9 plus 10%, and the rest goes back.
        Loan.objects.update(collateral_amount=Decimal(240))
        self.recent['APPLES'] = (Decimal('1.9'), Decimal('2.2'))
        lending.liquidate(self.staff, self.debt)
        self.assertEqual(self.moves, [
            (self.market.vault.address, 'APPLES', 100), ('staff address', 'EVR', 209), ('holder address', 'EVR', 31),
        ])

    def test_the_wait_reads_the_prices_since_its_start(self):
        with patch('Frontier.house.prices.price_range', return_value=(Decimal(1), Decimal(3))) as price_range:
            # Without a wait, the price now.
            self.assertEqual(RECENT_RANGE('APPLES', self.market), (2, 2))
            self.assertEqual(price_range.call_count, 0)
            with self.settings(COUNTING_HOUSE_LIQUIDATION_WAIT_MINUTES=30):
                self.assertEqual(RECENT_RANGE('APPLES', self.market), (1, 3))
        since = price_range.call_args.kwargs['since']
        self.assertAlmostEqual((timezone.now() - since).total_seconds(), 1800, delta=5)

    def test_a_lost_ticket_leaves_the_rest_to_the_borrower(self):
        site = self.market.vault.address
        with patch('Frontier.house.lending.call', return_value={'burned': 1, site: 1}):
            self.assertEqual(lending._rest_address(self.debt), 'ann address')

    def test_without_a_price_nothing_is_sold(self):
        del self.prices['APPLES']
        self.assertEqual(lending.unsafe_loans(), [])
        self.refuses('No price for APPLES', lending.liquidate, self.staff, self.debt)


class OpenMarketTests(LendingTestCase):
    values = {
        'base_rate': '2', 'optimal_use': '80', 'slope_low': '4', 'slope_high': '75',
        'borrow_limit': '60', 'liquidation_limit': '75', 'liquidation_bonus': '10',
    }

    def test_settings_are_checked(self):
        for change, text in (
            ({'base_rate': 'x'}, 'must be a number'), ({'optimal_use': '100'}, 'from 1 to 99'),
            ({'base_rate': 'nan'}, 'from 0 to 100'), ({'base_rate': '1.234'}, '2 decimal places'),
            ({'borrow_limit': '75'}, 'must be lower'), ({'liquidation_bonus': '34'}, 'reward is too high'),
        ):
            self.refuses(text, lending.read_settings, {**self.values, **change})

    def test_one_market_per_coin_and_undo(self):
        self.refuses('already be lent', lending.open_market, self.staff, 'APPLES', self.values)
        self.refuses('Only the people', lending.open_market, self.user, 'TICKETS', self.values)
        with patch.object(lending.AtomicTransaction, 'issue_asset'):
            action = lending.open_market(self.staff, 'tickets', self.values)
        self.assertEqual(LendingMarket.objects.get(coin='TICKETS').borrow_limit, 60)
        self.assertEqual(self.moves, [(self.issuer.treasury.address, 'PRACTICE', Decimal(1))])
        fail_action(action, 'lost')
        self.assertFalse(LendingMarket.objects.filter(coin='TICKETS').exists())


class PageTests(LendingTestCase):
    pages = ('lending_home', 'deposit_funds', 'borrow_funds', 'manage_positions')

    def log_in(self, user):
        self.client.force_login(user)
        confirm_password_recently(self.client)

    def test_pages_work_without_a_node(self):
        self.log_in(self.staff)
        self.patch('Frontier.house.lending.balance', side_effect=NodeUnavailable('The node is off.'))
        self.patch('Frontier.house.lending.call', side_effect=NodeUnavailable('The node is off.'))
        for page in self.pages:
            response = self.client.get(reverse(page))
            self.assertContains(response, 'The node is off.', msg_prefix=page)
        self.assertEqual(self.client.get(reverse('open_lending_market')).status_code, 200)

    def test_the_coin_to_lend_is_picked_from_a_menu(self):
        self.log_in(self.staff)
        held = {'EVR': 5, 'APPLES': 3, 'FRUIT/PEAR': 2, 'PRACTICE/LEND_1': 1}
        self.patch('Chain.page.held_coins', return_value=[(coin, Decimal(amount)) for coin, amount in held.items()])
        self.patch('Chain.page.suggested_coins', return_value=['APPLES', 'PLUM', 'PRACTICE/POOL_2'])
        page = self.client.get(reverse('open_lending_market'))
        # APPLES has a pot already, and receipts and pool shares are not coins to lend.
        self.assertEqual(page.context['coins'], {'mine': [('EVR', 5), ('FRUIT/PEAR', 2)], 'others': ['PRACTICE', 'PLUM']})
        self.assertContains(page, '<select name="coin"')
        self.assertContains(page, 'PEAR, you have 2')

        page = self.client.post(reverse('open_lending_market'), {'step': 'confirm', 'coin': 'FRUIT/PEAR', 'base_rate': 'x'})
        self.assertContains(page, 'title="FRUIT/PEAR" selected')

    def test_a_menu_offers_evr_and_no_coin_twice(self):
        self.patch('Chain.page.held_coins', return_value=[('PLUM', Decimal(1))])
        self.patch('Chain.page.suggested_coins', return_value=['PLUM'])
        self.assertEqual(coin_choices(self.staff), {'mine': [('PLUM', 1)], 'others': ['PRACTICE', 'EVR']})
        self.assertEqual(coin_choices(self.staff, skip={'EVR'}, chosen='FIG')['others'], ['PRACTICE', 'FIG'])

    def test_pages_show_a_missing_price(self):
        self.log_in(self.user)
        self.prices.clear()
        self.assertContains(self.client.get(reverse('lending_home')), 'No current price')
        loan = self.loan()
        with (
            patch('Frontier.house.lending.user_addresses', return_value=['a']),
            patch('Frontier.house.lending.call', return_value={loan.ticket_asset: 1}),
        ):
            response = self.client.get(reverse('manage_positions'))
        self.assertContains(response, loan.ticket_asset)
        self.assertContains(response, 'No current price')

    def test_who_can_open_what(self):
        self.assertEqual(self.client.get(reverse('lending_home')).status_code, 200)
        for page in ('deposit_funds', 'borrow_funds', 'manage_positions', 'open_lending_market'):
            self.assertEqual(self.client.get(reverse(page)).status_code, 302, page)
        self.log_in(self.user)
        self.assertEqual(self.client.get(reverse('open_lending_market')).status_code, 302)
        for page in ('repay_loan', 'withdraw_deposit'):
            self.assertEqual(self.client.get(reverse(page)).status_code, 405, page)

    def test_sending_needs_the_password(self):
        self.client.force_login(self.user)
        for page in ('deposit_funds', 'borrow_funds', 'repay_loan', 'withdraw_deposit'):
            response = self.client.post(reverse(page), {'step': 'confirm'})
            self.assertTemplateUsed(response, 'site/confirm_password.html')
        response = self.client.post(reverse('liquidate_loan', args=[self.loan().pk]), {'step': 'confirm'})
        self.assertTemplateUsed(response, 'site/confirm_password.html')
        self.assertEqual(self.moves, [])

    def test_a_confirmation_without_its_limit_is_refused(self):
        self.log_in(self.user)
        self.client.post(reverse('deposit_funds'), {'market': self.market.pk, 'amount': '5', 'step': 'confirm'})
        self.client.post(reverse('borrow_funds'), {
            'market': self.market.pk, 'amount': '5', 'collateral_coin': 'EVR', 'collateral_amount': '100',
            'step': 'confirm', 'max_rate': 'nan',
        })
        self.assertEqual(self.moves, [])

    def test_the_quote_carries_what_was_agreed(self):
        self.log_in(self.user)
        response = self.client.post(reverse('borrow_funds'), {
            'market': self.market.pk, 'amount': '100', 'collateral_coin': 'EVR', 'collateral_amount': '400',
        })
        self.assertContains(response, 'name="max_rate" value="2.50"')
        response = self.client.post(reverse('deposit_funds'), {'market': self.market.pk, 'amount': '100'})
        self.assertContains(response, 'name="min_receipts" value="99.90000000"')
        response = self.client.post(reverse('deposit_funds'), {'market': 'x', 'amount': '100'})
        self.assertContains(response, 'Choose a coin.')
