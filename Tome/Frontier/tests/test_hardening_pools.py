"""Hardening the Counting House pools: attacks and edge cases on deposits, swaps, giving back and fees.

Most of these pass already and stay as guards. The ones about EVR left under 546 satoshis in a vault are about a real hole:
such a pool transaction is refused by the node every time, so it has to be refused in words before it is built.
"""
import random
from decimal import Decimal

from django.test import SimpleTestCase

from Chain.chain import DUST, ChainError, to_amount, to_sats
from Frontier.house.pools import quote_deposit, quote_remove, quote_swap, share_value

from .test_house_pools import make_state

D = Decimal


def _apply_swap(state_args, quote, side):
    a, b, out = state_args
    if side == 0:
        return a + quote.amount, b - quote.receive, out
    return a - quote.receive, b + quote.amount, out


class DustLeftInTheVaultTests(SimpleTestCase):
    def test_a_swap_may_not_leave_dust_evr_in_the_vault(self):
        # 0.00001 EVR is 1000 satoshis. Swapping a lot of APPLES in would leave only a few hundred behind.
        state = make_state('0.00001', 1, 100)
        with self.assertRaisesMessage(ChainError, 'too little EVR'):
            quote_swap(state, 'APPLES', D(5))

    def test_a_swap_that_leaves_enough_is_fine(self):
        state = make_state('0.00002', 1, 100)
        quote = quote_swap(state, 'APPLES', D('0.5'))
        self.assertGreaterEqual(to_sats(state.reserve_a - quote.receive), DUST)

    def test_giving_back_part_may_not_leave_dust_evr_in_the_vault(self):
        # 1200 satoshis of EVR: giving back 60 of 100 shares pays 720 and leaves 480, under dust.
        state = make_state('0.000012', 10, 100)
        with self.assertRaisesMessage(ChainError, 'too little EVR'):
            quote_remove(state, D(60))

    def test_giving_back_everything_is_always_possible(self):
        state = make_state('0.000012', 10, 100)
        quote = quote_remove(state, D(100))
        self.assertEqual((quote.amount_a, quote.amount_b), (D('0.000012'), D(10)))


class FirstDepositorTests(SimpleTestCase):
    """The well-known attack: put in almost nothing first, then send coins straight to the vault to make one share dear."""

    def test_sending_coins_to_the_vault_does_not_rob_the_next_depositor(self):
        # The attacker's first deposit: 546 satoshis and 0.01 APPLES, for 100 shares.
        first = quote_deposit(make_state(0, 0, 0), to_amount(DUST), D('0.01'))
        a, b, out = first.amount_a, first.amount_b, first.shares
        # Then they give the vault a lot, without taking shares.
        a, b = a + D(1_000_000), b + D(1_000_000)
        for put_in in (D('1'), D('1234.56789'), D('99999.5')):
            quote = quote_deposit(make_state(a, b, out), amount_a=put_in)
            after = make_state(a + quote.amount_a, b + quote.amount_b, out + quote.shares)
            back = quote_remove(after, quote.shares)
            # What they can take back at once is at most one step of each coin short of what they put in.
            self.assertGreaterEqual(back.amount_a, quote.amount_a - D('0.00000002'))
            self.assertGreaterEqual(back.amount_b, quote.amount_b - D('0.02'))
            self.assertLessEqual(back.amount_a, quote.amount_a)
            self.assertLessEqual(back.amount_b, quote.amount_b)

    def test_a_deposit_too_small_for_one_share_step_is_refused(self):
        with self.assertRaisesMessage(ChainError, 'too small'):
            quote_deposit(make_state(D(10) ** 9, D(10) ** 9, D('0.00000001')), amount_a=D('0.00000001'))


class NobodyGainsFromRoundingTests(SimpleTestCase):
    def test_in_and_out_again_never_pays(self):
        rng = random.Random(7)
        for _ in range(300):
            a, b = D(rng.randint(10**4, 10**12)) / 10**8, D(rng.randint(100, 10**9)) / 100
            state = make_state(a, b, 100, fee=str(rng.choice(('0.05', '0.30', '5'))))
            try:
                quote = quote_deposit(state, amount_a=D(rng.randint(600, 10**10)) / 10**8)
                back = quote_remove(make_state(a + quote.amount_a, b + quote.amount_b, 100 + quote.shares), quote.shares)
            except ChainError:
                continue
            self.assertLessEqual(back.amount_a, quote.amount_a)
            self.assertLessEqual(back.amount_b, quote.amount_b)

    def test_a_swap_there_and_back_never_pays(self):
        rng = random.Random(11)
        for _ in range(300):
            args = (D(rng.randint(10**5, 10**12)) / 10**8, D(rng.randint(100, 10**9)) / 100, D(100))
            paid = D(rng.randint(10**3, 10**10)) / 10**8
            try:
                there = quote_swap(make_state(*args), 'EVR', paid)
                args = _apply_swap(args, there, 0)
                back = quote_swap(make_state(*args), 'APPLES', there.receive)
            except ChainError:
                continue
            self.assertLess(back.receive, paid)

    def test_splitting_a_swap_does_not_dodge_the_fee(self):
        """Many small swaps in a row pay out no more than one swap of the same total."""
        args = (D(1000), D(5000), D(100))
        whole = quote_swap(make_state(*args), 'EVR', D(50)).receive
        got = D(0)
        for _ in range(500):
            quote = quote_swap(make_state(*args), 'EVR', D('0.1'))
            args = _apply_swap(args, quote, 0)
            got += quote.receive
        self.assertLessEqual(got, whole)

    def test_fees_only_ever_make_a_share_worth_more(self):
        args = (D(1000), D(5000), D(100))
        value = share_value(*args)
        for turn in range(200):
            side = turn % 2
            quote = quote_swap(make_state(*args), ('EVR', 'APPLES')[side], D('3.7') if side == 0 else D('17.3'))
            args = _apply_swap(args, quote, side)
            now = share_value(*args)
            self.assertGreaterEqual(now, value)
            value = now
