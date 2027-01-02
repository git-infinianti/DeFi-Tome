"""Token pools: the arithmetic, what is refused, and taking back what never happened."""
from contextlib import ExitStack
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from Tome.rpc_client import using_network_mode
from User.testing import confirm_password_recently
from Wallet.models import UserWallet, WalletAddress

from Frontier.house import pools
from Frontier.house.models import PoolEntry, TokenPool
from Frontier.house.pools import PoolState, quote_deposit, quote_remove, quote_swap
from Chain.actions import fail_action
from Chain.chain import AtomicTransaction, NodeUnavailable, Party, ChainError, vault_party
from Chain.models import ChainAction, MainAsset

D = Decimal
UNITS = {'EVR': 8, 'APPLES': 2, 'TICKETS': 0}


def make_state(reserve_a, reserve_b, shares_out, *, coins=('EVR', 'APPLES'), fee='0.30', user_shares='0'):
    return PoolState(
        pool=TokenPool(coin_a=coins[0], coin_b=coins[1], fee_percent=D(fee)),
        reserve_a=D(reserve_a), reserve_b=D(reserve_b), shares_out=D(shares_out), is_ready=True,
        units_a=UNITS[coins[0]], units_b=UNITS[coins[1]], user_shares=D(user_shares),
    )


class SwapMathTests(SimpleTestCase):
    def test_pays_by_the_formula_rounded_down(self):
        # 100 less 0.3% is 99.7, and 5000 * 99.7 / 1099.7 = 453.3054...
        quote = quote_swap(make_state(1000, 5000, 100), 'EVR', D(100))
        self.assertEqual((quote.coin_out, quote.receive), ('APPLES', D('453.30')))
        self.assertEqual(quote.min_receive, D('448.76'))
        self.assertEqual(quote.fee, D('0.3'))
        self.assertEqual(quote.impact, D('9.07'))

    def test_depth_target_scales_and_respects_amount_precision(self):
        small = make_state(10000, 20000, 100)
        big = make_state(100000, 200000, 100)
        self.assertLessEqual(quote_swap(small, 'EVR', small.depth_a).impact, D(2))
        self.assertGreater(quote_swap(small, 'EVR', small.depth_a + D('0.00000001')).impact, D(2))
        self.assertLessEqual(quote_swap(small, 'APPLES', small.depth_b).impact, D(2))
        self.assertAlmostEqual(big.depth_a, small.depth_a * 10, places=6)
        self.assertLess(abs(big.depth_b - small.depth_b * 10), D('0.1'))
        self.assertIsNone(make_state(0, 0, 0).depth_a)

    def test_the_pool_never_loses(self):
        for coins, amounts in ((('EVR', 'APPLES'), ('0.00012345', '3.33')), (('APPLES', 'TICKETS'), ('77.77', '3'))):
            for fee in ('0.05', '5'):
                a, b = D('1234.56'), D('789')
                for turn in range(40):
                    state = make_state(a, b, 100, coins=coins, fee=fee)
                    side = turn % 2
                    try:
                        quote = quote_swap(state, coins[side], D(amounts[side]) * (turn + 1))
                    except ChainError:
                        continue
                    before = a * b
                    a, b = (a + quote.amount, b - quote.receive) if side == 0 else (a - quote.receive, b + quote.amount)
                    self.assertGreater(a * b, before)

    def test_refuses_what_rounds_to_nothing(self):
        # The last one comes to 199 satoshis of EVR, which the network does not pass on.
        for reserve, coin, amount in ((1000, 'EVR', '0.00000001'), ('0.001', 'APPLES', '0.01'), (1, 'APPLES', '0.01')):
            with self.assertRaisesMessage(ChainError, 'too small'):
                quote_swap(make_state(reserve, 5000, 100), coin, D(amount))

    def test_the_least_is_never_nothing(self):
        quote = quote_swap(make_state(100, 10, 100, coins=('APPLES', 'TICKETS')), 'APPLES', D(12))
        self.assertEqual((quote.receive, quote.min_receive), (1, 1))

    def test_other_coins_are_refused(self):
        with self.assertRaisesMessage(ChainError, 'one of the two'):
            quote_swap(make_state(1000, 5000, 100), 'TICKETS', D(1))


class DepositMathTests(SimpleTestCase):
    def test_the_first_deposit_sets_the_price(self):
        quote = quote_deposit(make_state(0, 0, 0), D(3), D(7))
        self.assertEqual((quote.amount_a, quote.amount_b, quote.shares, quote.min_shares), (3, 7, 100, 100))
        with self.assertRaisesMessage(ChainError, 'both coins'):
            quote_deposit(make_state(0, 0, 0), D(3))

    def test_nobody_pays_for_more_than_their_shares(self):
        """Someone can leave one tiny share and make it worth a lot, so that rounding costs the next person."""
        quote = quote_deposit(make_state(100, 500, '0.00000001'), D(150))
        self.assertEqual((quote.amount_a, quote.amount_b, quote.shares), (100, 500, D('0.00000001')))

    def test_one_amount_is_enough(self):
        for amounts in ((D(10), None), (None, D(50))):
            quote = quote_deposit(make_state(1000, 5000, 200), *amounts)
            self.assertEqual((quote.amount_a, quote.amount_b, quote.shares), (10, 50, 2))
        with self.assertRaisesMessage(ChainError, 'one of the coins'):
            quote_deposit(make_state(1000, 5000, 200))

    def test_two_amounts_are_limits(self):
        quote = quote_deposit(make_state(1000, 5000, 200), D(10), D(20))
        self.assertEqual((quote.amount_a, quote.amount_b), (4, 20))
        self.assertEqual(quote.max_b, 20)

    def test_whole_coins_lead_so_nobody_overpays(self):
        state = make_state(3000, 70, 100, coins=('APPLES', 'TICKETS'))
        quote = quote_deposit(state, D(1000))
        self.assertEqual((quote.amount_a, quote.amount_b), (D('985.72'), 23))
        with self.assertRaisesMessage(ChainError, 'at least 1 TICKETS'):
            quote_deposit(state, D(5))

    def test_holders_never_lose_and_the_same_numbers_can_be_confirmed(self):
        for a, b, out, given in (
            ('1234.56789012', '777.77', '100', '3.3'), ('0.5', '900000', '99.99999999', '0.123'),
            ('987654.321', '12.34', '33.3', '5000'),
        ):
            state = make_state(a, b, out)
            quote = quote_deposit(state, D(given))
            self.assertLessEqual(quote.amount_a, D(given))
            for reserve, paid in ((state.reserve_a, quote.amount_a), (state.reserve_b, quote.amount_b)):
                self.assertGreaterEqual((reserve + paid) * state.shares_out, reserve * (state.shares_out + quote.shares))
            again = quote_deposit(state, quote.max_a, quote.max_b)
            self.assertEqual((again.amount_a, again.amount_b, again.shares), (quote.amount_a, quote.amount_b, quote.shares))


class RemoveMathTests(SimpleTestCase):
    def test_pays_a_part_of_both_rounded_down(self):
        quote = quote_remove(make_state(100, D('10.01'), 3), D(1))
        self.assertEqual((quote.amount_a, quote.amount_b), (D('33.33333333'), D('3.33')))
        self.assertEqual((quote.min_a, quote.min_b), (D('32.99999999'), D('3.29')))

    def test_the_last_shares_take_everything(self):
        quote = quote_remove(make_state('0.12345678', '9.99', '33.33333333'), D('33.33333333'))
        self.assertEqual((quote.amount_a, quote.amount_b), (D('0.12345678'), D('9.99')))

    def test_refusals(self):
        state = make_state(100, 10, 100, coins=('APPLES', 'TICKETS'))
        with self.assertRaisesMessage(ChainError, 'too small'):
            quote_remove(state, D('9.9'))
        with self.assertRaisesMessage(ChainError, 'that many'):
            quote_remove(state, D(101))


class InputTests(SimpleTestCase):
    def test_pairs_have_one_order(self):
        self.assertEqual(pools.order_pair('APPLES', 'EVR'), ('EVR', 'APPLES'))
        self.assertEqual(pools.order_pair('TICKETS', 'APPLES'), ('APPLES', 'TICKETS'))
        with self.assertRaises(ChainError):
            pools.order_pair('EVR', 'EVR')

    def test_fees(self):
        self.assertEqual(pools.read_fee('0.05'), D('0.05'))
        self.assertEqual(pools.read_fee(' 5 '), D(5))
        for value in ('0.04', '5.01', '0.123', 'NaN', 'Infinity', '', None, '-1', '1e30'):
            with self.assertRaises(ChainError, msg=value):
                pools.read_fee(value)


class PoolTestCase(TestCase):
    """The network is a dictionary of balances. Transactions are applied to it when they are sent."""

    def setUp(self):
        self.anna, self.ben = (User.objects.create_user(name, password='x') for name in ('anna', 'ben'))
        wallet = UserWallet.objects.create(user=self.anna, name='anna', entropy='00' * 16, passphrase='')
        self.vault = WalletAddress.objects.create(
            wallet=wallet, network_mode='testnet', address='nVault', wif='k', account=0, index=9, is_change=False,
        )
        done = self.action('pool_open', status=ChainAction.STATUS_CONFIRMED)
        self.issuer = MainAsset.objects.create(root_name='ROOT', treasury=self.vault, action=done)
        self.pool = TokenPool.objects.create(
            coin_a='EVR', coin_b='APPLES', share_asset='ROOT/POOL_1', vault=self.vault, opened_by=self.anna,
            open_action=done,
        )
        self.balances = {('nVault', 'ROOT/POOL_1'): D(pools.SHARE_SUPPLY)}
        for name in ('anna', 'ben'):
            self.balances[name, 'EVR'] = self.balances[name, 'APPLES'] = D(10_000)
            self.balances[name, 'ROOT'] = D(10)
        self.refuse = False
        stack = ExitStack()
        self.addCleanup(stack.close)
        for target, replacement in {
            'Frontier.house.pools.balance': self.balance,
            'Frontier.house.pool_views.balance': self.balance,
            'Frontier.house.pools.outstanding': lambda asset, vault: pools.SHARE_SUPPLY - self.balance(vault, asset),
            'Frontier.house.pools.coin_units': lambda coin: UNITS[coin],
            'Chain.chain.coin_units': lambda coin: UNITS[coin],
            'Frontier.house.pools.confirmations': lambda txid: None,
            'Frontier.house.pools.user_party': lambda user: Party(keys={user.username: 'k'}, change=user.username),
            'Frontier.house.pools.user_addresses': lambda user: [user.username],
            'Frontier.house.pool_views.user_addresses': lambda user: [user.username],
            'Chain.actions.confirmations': lambda txid: 0,
            'Chain.actions.submit_signed_transaction': self.submit,
        }.items():
            stack.enter_context(patch(target, replacement))
        stack.enter_context(patch.object(AtomicTransaction, 'build', autospec=True, side_effect=self.build))

    def action(self, kind, user=None, **fields):
        return ChainAction.objects.create(
            user=user or self.anna, kind=kind, txid=f'{ChainAction.objects.count():064d}', **fields,
        )

    def balance(self, addresses, coin):
        addresses = [addresses] if isinstance(addresses, str) else addresses
        return sum((self.balances.get((address, coin), D(0)) for address in addresses), D(0))

    def build(self, transaction):
        self.waiting = transaction
        return {'signed': 'signed', 'txid': f'{ChainAction.objects.count():064d}', 'fee': D(0)}

    def submit(self, signed):
        if self.refuse:
            raise RuntimeError('txn-mempool-conflict')
        for sender, to, coin, sats, _message, _expires in self.waiting.moves:
            amount = D(sats) / 100_000_000
            self.balances[sender.change, coin] = self.balances.get((sender.change, coin), D(0)) - amount
            self.balances[to, coin] = self.balances.get((to, coin), D(0)) + amount

    def deposit(self, user, a, b=None, min_shares='0.00000001'):
        return pools.deposit(user, self.pool, D(a), b and D(b), D(min_shares))

    def entry(self, user):
        return PoolEntry.objects.filter(pool=self.pool, user=user).values_list('share_value', flat=True).first()


class PoolNetworkTests(PoolTestCase):
    def test_real_and_test_pools_never_meet(self):
        self.assertEqual(pools.get_pool(self.pool.pk), self.pool)
        with using_network_mode('mainnet'):
            with self.assertRaises(ChainError):
                pools.get_pool(self.pool.pk)
            self.assertEqual(pools.list_pools(), [])
            self.assertIsNone(pools.pool_price('APPLES'))
            with self.assertRaisesMessage(ChainError, 'another network'):
                vault_party(self.vault)
            # The same pair can have a pool on each network.
            real = TokenPool.objects.create(
                coin_a='EVR', coin_b='APPLES', share_asset='ROOT/POOL_2', vault=self.vault, opened_by=self.anna,
                open_action=self.pool.open_action,
            )
        self.assertEqual(real.network_mode, 'mainnet')
        self.assertEqual(TokenPool.objects.here().get(), self.pool)


class PoolServiceTests(PoolTestCase):
    def test_every_change_spends_both_coins(self):
        """Otherwise two transactions worked out from the same amounts could both happen."""
        def spent():
            return {coin for sender, _to, coin, *_rest in self.waiting.moves if sender.change == 'nVault'}
        self.deposit(self.anna, 1000, 5000)
        self.assertEqual(spent(), {'ROOT/POOL_1'})
        self.deposit(self.ben, 100)
        self.assertEqual(spent(), {'EVR', 'APPLES', 'ROOT/POOL_1'})
        for coin in ('EVR', 'APPLES'):
            pools.swap(self.ben, self.pool, coin, D(10), D(1))
            self.assertEqual(spent(), {'EVR', 'APPLES'})
        pools.remove(self.ben, self.pool, D(1), D(1), D(1))
        self.assertEqual(spent(), {'EVR', 'APPLES'})

    def test_limits_are_kept(self):
        self.deposit(self.anna, 1000, 5000)
        before = dict(self.balances)
        for change in (
            lambda: pools.swap(self.ben, self.pool, 'EVR', D(100), D('453.31')),
            lambda: pools.remove(self.anna, self.pool, D(10), D('100.1'), D(1)),
            lambda: pools.remove(self.anna, self.pool, D(10), D(1), D('500.01')),
            lambda: self.deposit(self.ben, 100, min_shares='10.00000001'),
        ):
            with self.assertRaisesMessage(ChainError, 'The pool changed'):
                change()
        with self.assertRaisesMessage(ChainError, 'You have 100 shares'):
            pools.remove(self.anna, self.pool, D(101), D(1), D(1))
        self.assertEqual(self.balances, before)

    def test_a_change_while_building_is_noticed(self):
        self.deposit(self.anna, 1000, 5000)
        build = pools.PoolTransaction(Party({'ben': 'k'}, 'ben'), pools.load_state(self.pool))
        self.balances['nVault', 'EVR'] += 1
        with self.assertRaisesMessage(ChainError, 'just ahead of you'):
            build.build()

    def test_an_empty_or_new_pool(self):
        with self.assertRaisesMessage(ChainError, 'pool is empty'):
            pools.swap(self.ben, self.pool, 'EVR', D(1), D(1))
        ChainAction.objects.update(status=ChainAction.STATUS_SENT)
        self.pool.refresh_from_db()
        self.assertFalse(pools.list_pools()[0].is_ready)
        with self.assertRaisesMessage(ChainError, 'still being opened'):
            self.deposit(self.anna, 1, 1)
        self.assertIsNone(pools.pool_price('APPLES'))

    def test_price(self):
        self.deposit(self.anna, 1000, 5000)
        self.assertEqual(pools.pool_price('APPLES'), D('0.2'))
        self.assertEqual(pools.pool_price('EVR'), 1)
        self.assertIsNone(pools.pool_price('TICKETS'))

    def test_fees_leave_the_deposit(self):
        self.deposit(self.anna, 1000, 5000)
        self.deposit(self.ben, 1000)
        started = self.entry(self.anna)
        self.assertFalse(pools.list_fees(self.anna)[0].shares)
        pools.swap(self.ben, self.pool, 'EVR', D(1000), D(1))
        state = pools.load_state(self.pool, self.anna)
        fees = pools.fees_for(self.anna, state)
        self.assertEqual(state.user_shares, 100)
        pools.claim(self.anna, self.pool, fees.quote.min_a, fees.quote.min_b)
        left = pools.load_state(self.pool, self.anna)
        self.assertGreaterEqual(left.user_shares * left.share_value, 100 * started)
        self.assertAlmostEqual(left.user_shares * left.share_value, 100 * started, 2)
        self.assertAlmostEqual(self.entry(self.anna), state.share_value, 10)
        self.assertIsNone(pools.fees_for(self.anna, left).quote)
        # The other holder's fees are still there.
        self.assertIsNotNone(pools.list_fees(self.ben)[0].quote)

    def test_more_coins_do_not_count_as_fees(self):
        self.deposit(self.anna, 1000, 5000)
        pools.swap(self.ben, self.pool, 'EVR', D(1000), D(1))
        before = pools.list_fees(self.anna)[0]
        self.deposit(self.anna, 2000)
        after = pools.list_fees(self.anna)[0]
        self.assertAlmostEqual(before.earned_a, after.earned_a, 4)

    def test_given_shares_start_counting_now(self):
        self.deposit(self.anna, 1000, 5000)
        pools.swap(self.ben, self.pool, 'EVR', D(1000), D(1))
        self.balances['anna', 'ROOT/POOL_1'] -= 40
        self.balances['ben', 'ROOT/POOL_1'] = D(40)
        self.assertFalse(pools.list_fees(self.ben)[0].shares)
        with self.assertRaisesMessage(ChainError, 'no fees'):
            pools.claim(self.ben, self.pool, D(1), D(1))

    def test_taking_everything_out_forgets_the_entry(self):
        self.deposit(self.anna, 1000, 5000)
        pools.remove(self.anna, self.pool, D(40), D(1), D(1))
        self.assertIsNotNone(self.entry(self.anna))
        action = pools.remove(self.anna, self.pool, D(60), D(1), D(1))
        self.assertIsNone(self.entry(self.anna))
        self.assertEqual(self.balance('nVault', 'EVR'), 0)
        fail_action(action, 'gone')
        self.assertIsNotNone(self.entry(self.anna))


class UndoTests(PoolTestCase):
    def test_a_refused_deposit_leaves_no_entry(self):
        self.refuse = True
        with self.assertRaisesMessage(ChainError, 'just ahead of you'):
            self.deposit(self.anna, 1000, 5000)
        self.assertIsNone(self.entry(self.anna))
        self.assertEqual(ChainAction.objects.first().status, ChainAction.STATUS_FAILED)

    def test_undo_restores_the_value_before(self):
        self.deposit(self.anna, 1000, 5000)
        started = self.entry(self.anna)
        pools.swap(self.ben, self.pool, 'EVR', D(1000), D(1))
        action = pools.claim(self.anna, self.pool, D(1), D(1))
        self.assertNotEqual(self.entry(self.anna), started)
        fail_action(action, 'gone')
        self.assertEqual(self.entry(self.anna), started)

    def test_undo_of_two_in_a_row(self):
        self.deposit(self.anna, 1000, 5000)
        started = self.entry(self.anna)
        pools.swap(self.ben, self.pool, 'EVR', D(1000), D(1))
        first = pools.claim(self.anna, self.pool, D(1), D(1))
        second = self.deposit(self.anna, 100)
        for action in (first, second):
            action.refresh_from_db()
            fail_action(action, 'gone')
            second.refresh_from_db()
        self.assertEqual(self.entry(self.anna), started)

    def test_a_pool_that_was_never_opened(self):
        with (
            patch('Frontier.house.pools.require_issuer', return_value=self.issuer),
            patch('Frontier.house.pools.treasury_party', return_value=Party({'nVault': 'k'}, 'nVault')),
            patch('Frontier.house.pools.normalize_coin', side_effect=str),
            patch('Frontier.house.pools.new_name', return_value='ROOT/POOL_2'),
            patch('Frontier.house.pools.new_vault', return_value=self.vault),
            patch('Frontier.house.pools.publish_metadata', return_value='Qm') as metadata,
        ):
            with self.assertRaisesMessage(ChainError, 'already is a pool'):
                pools.open_pool(self.anna, 'APPLES', 'EVR')
            pool = pools.open_pool(self.anna, 'TICKETS', 'EVR', '1')
        self.assertEqual((pool.coin_a, pool.coin_b, pool.fee_percent), ('EVR', 'TICKETS', 1))
        self.assertEqual(metadata.call_args.kwargs['terms']['vault'], 'nVault')
        self.assertEqual((self.balance('anna', 'ROOT'), self.balance('nVault', 'ROOT')), (9, 1))
        fail_action(pool.open_action, 'gone')
        self.assertFalse(TokenPool.objects.filter(pk=pool.pk).exists())


class PageTests(PoolTestCase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.anna)

    def post(self, name, **data):
        return self.client.post(reverse(name), {'pool': self.pool.pk, **data})

    def confirm_quote(self, response):
        confirm_password_recently(self.client)
        quote = response.context['quote']
        return self.client.post(quote['action'], {**quote['fields'], 'step': 'confirm'}, follow=True)

    def test_from_deposit_to_taking_out(self):
        response = self.post('liquidity', step='preview', action='add', amount_a='1000', amount_b='5000')
        self.assertContains(response, '1 APPLES = 0.2 EVR')
        self.assertEqual(self.balance('anna', 'EVR'), 10_000)
        self.assertContains(self.confirm_quote(response), 'Put 1000 EVR and 5000 APPLES into a pool.')
        response = self.post('swap', step='preview', coin='EVR', amount='100')
        self.assertContains(response, '453.3 APPLES')
        self.assertContains(self.confirm_quote(response), 'Swapped 100 EVR for 453.3 APPLES')
        self.assertContains(self.confirm_quote(self.post('claim_fees', step='preview')), 'Collected fees of')
        response = self.post('liquidity', step='preview', action='remove', everything='1')
        self.assertContains(self.confirm_quote(response), 'Took out')
        self.assertEqual(self.balance('nVault', 'EVR'), 0)

    def test_direct_currency_pair_swaps_without_intermediary(self):
        self.pool.coin_a, self.pool.coin_b = 'APPLES', 'TICKETS'
        self.pool.save(update_fields=['coin_a', 'coin_b'])
        for user in ('anna', 'ben'):
            self.balances[user, 'TICKETS'] = D(10000)
        self.deposit(self.anna, 1000, 5000)
        self.client.force_login(self.ben)
        page = self.client.get(reverse('swap'), {'give': 'TICKETS', 'receive': 'APPLES'})
        self.assertEqual(page.context['selected'].pool.pk, self.pool.pk)
        self.assertContains(page, '<option value="TICKETS" selected>', html=False)
        wrong = self.client.get(reverse('swap'), {'give': 'TICKETS', 'receive': 'UNRELATED'})
        self.assertIsNone(wrong.context['selected'])
        self.assertContains(wrong, 'No funded direct pool')
        self.assertContains(wrong, 'first=TICKETS&amp;second=UNRELATED')
        before = {coin: self.balance('ben', coin) for coin in ('TICKETS', 'APPLES', 'ROOT', 'EVR')}
        quote = self.client.post(reverse('swap'), {'pool': self.pool.pk, 'step': 'preview', 'coin': 'TICKETS', 'amount': '100'})
        self.assertEqual(quote.context['quote']['assets'], ('TICKETS', 'APPLES'))
        self.assertContains(self.confirm_quote(quote), 'Swapped 100 TICKETS')
        self.assertEqual(self.balance('ben', 'TICKETS'), before['TICKETS'] - 100)
        self.assertGreater(self.balance('ben', 'APPLES'), before['APPLES'])
        self.assertEqual(self.balance('ben', 'ROOT'), before['ROOT'])
        self.assertEqual(self.balance('ben', 'EVR'), before['EVR'])  # fake builder's network fee is zero

    def test_sending_asks_for_the_password(self):
        response = self.post('liquidity', step='confirm', action='add', amount_a='1', amount_b='1', min_shares='100')
        self.assertTemplateUsed(response, 'site/confirm_password.html')
        self.assertFalse(ChainAction.objects.filter(kind='pool_deposit').exists())

    def test_strange_input_is_refused_politely(self):
        self.deposit(self.ben, 1000, 5000)
        confirm_password_recently(self.client)
        for name, data in (
            ('swap', {'coin': 'EVR', 'amount': '1'}), ('swap', {'coin': 'NOPE', 'amount': '1', 'min_receive': '1'}),
            ('swap', {'pool': 'x', 'coin': 'EVR', 'amount': '1'}), ('swap', {'pool': '999'}),
            ('liquidity', {'action': 'add', 'amount_a': '1'}), ('liquidity', {'action': 'remove', 'shares': '1'}),
            ('claim_fees', {}),
        ):
            for step in ('preview', 'confirm'):
                response = self.client.post(reverse(name), {'pool': self.pool.pk, 'step': step, **data}, follow=True)
                self.assertEqual(response.status_code, 200)
        self.assertFalse(ChainAction.objects.exclude(kind__in=('pool_open', 'pool_deposit')).exists())

    def test_visitors_see_the_overview_and_must_sign_in_for_the_rest(self):
        self.client.logout()
        self.assertContains(self.client.get(reverse('counting_house')), 'What is a token pool?')
        for name in ('open_pool', 'swap', 'liquidity', 'claim_fees'):
            for method in (self.client.get, self.client.post):
                self.assertEqual(method(reverse(name)).status_code, 302)

    def test_pages_without_a_node(self):
        problem = NodeUnavailable('The Evrmore test network did not answer (getblockcount).')
        with patch('Frontier.house.pools.balance', side_effect=problem):
            for name in ('counting_house', 'swap', 'liquidity', 'claim_fees'):
                self.assertContains(self.client.get(reverse(name)), "can't be reached")
            self.assertContains(self.post('swap', step='preview', coin='EVR', amount='1'), "can't be reached")
