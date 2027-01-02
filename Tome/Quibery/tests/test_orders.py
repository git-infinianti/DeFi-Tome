"""The order board finds real chances, and never more than the clerks can see."""
from datetime import timedelta
from decimal import Decimal
from types import SimpleNamespace as Thing
from unittest.mock import patch

from django.test import TestCase
from django.utils import timezone

from Chain.chain import EVR, NodeUnavailable
from Quibery import ledger, orders, rules

DAY = '2027-01-01'


def pool(pk, coin, evr, coins, fee_coins=0):
    state = Thing(
        pool=Thing(pk=pk, coin_a=EVR, coin_b=coin, elsewhere=None), has_coins=True, is_ready=True,
        reserve_a=Decimal(evr), reserve_b=Decimal(coins), price=Decimal(evr) / Decimal(coins), price_b=Decimal(coins) / Decimal(evr),
    )
    return state


class Board(TestCase):
    def setUp(self):
        from django.contrib.auth import get_user_model
        self.user = get_user_model().objects.create_user('anna')
        self.pools = [pool(1, 'APPLES', 50, 100), pool(2, 'PEARS', 1000, 1000)]
        self.reports = {'APPLES': [Thing(price_evr=Decimal('0.6'), source_id=9, expires_at=timezone.now() + timedelta(hours=1))],
                        'PEARS': [Thing(price_evr=Decimal('1.01'), source_id=9, expires_at=timezone.now() + timedelta(hours=20))]}
        self.ties = {'APPLES': ('town', 'Harbour Town'), 'PLUMS': ('company', 'Plum Works')}
        for target, stand_in in {
            'Quibery.orders.ties': lambda: self.ties,
            'Frontier.house.pools.list_pools': lambda user=None: self.pools,
            'Frontier.house.pools.list_fees': lambda user: [],
            'Frontier.house.prices.live_reports': lambda coin=None: self.reports,
            'Frontier.house.prices.active_source': lambda user: Thing(pk=9),
            'Frontier.house.prices.suggested_coins': lambda: ['APPLES', 'PEARS'],
            'Frontier.house.lending.held_loans': lambda user: [],
            'Frontier.house.lending.unsafe_loans': lambda: [],
            'Frontier.house.lending.list_markets': lambda user=None: [],
            'Frontier.house.savings.certificates_of': lambda user: [],
            'Frontier.house.savings.list_desks': lambda: [],
        }.items():
            patcher = patch(target, stand_in)
            patcher.start()
            self.addCleanup(patcher.stop)

    def vault(self, **skills):
        vault = rules.Vault()
        for desk, works in skills.items():
            vault.clerks[desk] = rules.Clerk(desk, f'Q#QUIB-{desk}', 0, works)
        return vault

    def test_without_clerks_there_are_no_orders(self):
        self.assertEqual(orders.board(self.user, self.vault(), DAY), ([], []))

    def test_the_teller_finds_a_pool_out_of_line_with_the_reported_price(self):
        found, problems = orders.board(self.user, self.vault(teller=0), DAY)
        self.assertEqual(problems, [])
        self.assertEqual([one.id for one in found], [f'gap:1:{DAY}'])
        order = found[0]
        self.assertEqual((order.tie, order.tie_name, order.match), ('town', 'Harbour Town', {'pool': 1}))
        # 0.5 EVR in the pool against 0.6 reported: cheap, so buy.
        self.assertIn('Buy', order.title)
        self.assertIn('coin of the town Harbour Town', order.why)

    def test_the_keeper_finds_thin_pools_and_coins_of_towns_and_companies_without_one(self):
        found, _problems = orders.board(self.user, self.vault(keeper=40), DAY)
        self.assertEqual(sorted(one.id for one in found), [f'open:PLUMS:{DAY}', f'thin:1:{DAY}'])

    def test_shared_currency_order_links_to_the_actual_pair(self):
        self.ties['DEFITOME'] = ('shared', 'DEFITOME')
        found, _problems = orders.board(self.user, self.vault(keeper=100), DAY)
        order = next(one for one in found if one.id == f'open:DEFITOME:{DAY}')
        self.assertIn('currency of the Counting House', order.why)
        self.assertIn('first=EVR&second=DEFITOME', order.url)
        self.assertIn('additional Counting House service charge', order.earns)
        self.assertEqual(order.shown()['tie'], '')

    def test_skill_decides_how_many_orders_a_desk_finds(self):
        self.assertEqual(len(orders.board(self.user, self.vault(keeper=0), DAY)[0]), 1)

    def test_the_appraiser_renews_prices_that_run_out_soon(self):
        found, _problems = orders.board(self.user, self.vault(appraiser=100), DAY)
        self.assertEqual([one.id for one in found], [f'report:APPLES:{DAY}'])

    def test_a_desk_that_can_not_reach_the_network_says_so_and_the_others_go_on(self):
        with patch('Frontier.house.pools.list_pools', side_effect=NodeUnavailable('The network did not answer.')):
            found, problems = orders.board(self.user, self.vault(teller=0, appraiser=0), DAY)
        self.assertEqual([one.kind for one in found], ['report'])
        self.assertEqual(problems, ['Teller: The network did not answer.'])

    def test_the_board_is_the_same_all_day(self):
        self.pools += [pool(3 + n, f'C{n}', 50, 100) for n in range(6)]
        self.reports.update({f'C{n}': self.reports['APPLES'] for n in range(6)})
        first = [one.id for one in orders.board(self.user, self.vault(teller=15), DAY)[0]]
        self.assertEqual(first, [one.id for one in orders.board(self.user, self.vault(teller=15), DAY)[0]])
        self.assertEqual(len(first), 3)


class QuiberyRate(TestCase):
    def test_the_rate_is_weighted_by_what_is_lent_out(self):
        markets = [Thing(is_ready=True, lent=Decimal(300), borrow_rate=Decimal(4)), Thing(is_ready=True, lent=Decimal(100), borrow_rate=Decimal(8)),
                   Thing(is_ready=False, lent=Decimal(999), borrow_rate=Decimal(50))]
        self.assertEqual(ledger.market_rate(markets), Decimal('5.00'))
        self.assertIsNone(ledger.market_rate([]))
