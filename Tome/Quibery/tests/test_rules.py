"""The rules of the Quibery, which are plain functions of a record."""
from django.test import SimpleTestCase

from Quibery import rules
from Quibery.record import check, hash_of

T0 = 1_767_225_600  # 2026-01-01 00:00 UTC
DAY = 86_400


def work(kind, day=0, n=[0], **details):
    n[0] += 1
    at = T0 + day * DAY + n[0]
    return ('work', {'txid': f'{n[0]:064x}', 'kind': kind, 'day': f'2026-01-{day + 1:02d}', 'at': at, 'details': details})


class Counting(SimpleTestCase):
    def test_work_counts_at_most_three_times_a_desk_a_day(self):
        vault = rules.replay([('open', {'rules': 1}), *[work('pool_swap') for _ in range(5)], work('pool_deposit')])
        self.assertEqual((vault.works, vault.days, vault.desks), (4, 1, 2))
        self.assertEqual(len(vault.txids), 6)

    def test_taking_coins_out_of_a_pool_takes_back_the_work_of_putting_them_in(self):
        vault = rules.replay([work('pool_deposit'), work('pool_remove'), work('pool_deposit', day=1)])
        self.assertEqual((vault.works, vault.days), (1, 1))

    def test_a_clerk_learns_only_from_work_at_its_desk_while_it_sits_there(self):
        entries = [work('pool_swap'), ('seat', {'desk': 'teller', 'quib': 'Q#QUIB-1', 'at': T0}), work('pool_swap'),
                   work('lend'), ('unseat', {'desk': 'teller', 'quib': 'Q#QUIB-1', 'at': T0}), work('pool_swap')]
        vault = rules.replay(entries)
        self.assertEqual(vault.clerks, {})
        vault = rules.replay(entries[:4])
        self.assertEqual(vault.clerks['teller'].works, 1)

    def test_unknown_entries_are_skipped(self):
        self.assertEqual(rules.replay([('later', {}), work('pool_swap')]).works, 1)


class Ranks(SimpleTestCase):
    def entries(self, days, desks=rules.DESKS, per_day=3, orders=0):
        kinds = {rules.TELLER: 'pool_swap', rules.KEEPER: 'pool_deposit', rules.LENDER: 'lend', rules.SAVER: 'savings_buy',
                 rules.APPRAISER: 'price_report'}
        found = []
        for day in range(days):
            for desk in desks:
                found += [work(kinds[desk], day) for _ in range(per_day)]
        for number in range(orders):
            found.append(('take', {'order': f'o{number}', 'desk': 'teller', 'kind': 'gap', 'finish': ['pool_swap'], 'day': '2026-01-01', 'at': 0}))
            found.append(('done', {'order': f'o{number}', 'txid': 'x'}))
        return found

    def test_everybody_starts_as_a_counter_hand(self):
        vault = rules.replay([])
        self.assertEqual(vault.rank.name, 'Counter hand')
        self.assertEqual(vault.missing(rules.RANKS[1]), ['8 more pieces of work', '3 more days of work', '2 more desks worked at', '2 more orders done'])

    def test_a_rank_needs_days_as_well_as_work(self):
        # Fifteen pieces of work in one day are not three days.
        self.assertEqual(rules.replay(self.entries(1, orders=2)).rank.number, 0)
        self.assertEqual(rules.replay(self.entries(3, desks=('teller', 'keeper'), per_day=2, orders=2)).rank.name, 'Teller')

    def test_treasurer_takes_ten_days_at_four_desks(self):
        self.assertEqual(rules.replay(self.entries(9, orders=10)).rank.number, 1)
        self.assertEqual(rules.replay(self.entries(10, desks=rules.DESKS[:4], orders=10)).rank.name, 'Treasurer')

    def test_master_of_coin_also_needs_savings_cashed_in_and_a_loan_closed(self):
        entries = self.entries(30, orders=30)
        vault = rules.replay(entries)
        self.assertEqual(vault.rank.number, 2)
        self.assertEqual(vault.missing(rules.RANKS[3]), ['a savings certificate cashed in when it was due', 'a loan paid back or settled'])
        vault = rules.replay([*entries, work('savings_redeem', 40), work('repay', 40)])
        self.assertEqual(vault.rank.name, 'Master of Coin')

    def test_skill(self):
        self.assertEqual([rules.skill_of(n) for n in (0, 4, 5, 15, 39, 40, 100, 500)], [0, 0, 1, 2, 2, 3, 4, 4])
        self.assertEqual((rules.next_skill(7), rules.next_skill(100)), (15, None))


class Orders(SimpleTestCase):
    def taken(self, **match):
        return rules.Taken('gap:7:2026-01-01', 'teller', 'gap', ('pool_swap',), match, '2026-01-01', T0)

    def test_an_order_is_finished_by_the_right_kind_in_the_right_pool_within_two_days(self):
        self.assertTrue(rules.finishes(self.taken(pool=7), {'kind': 'pool_swap', 'at': T0 + 5, 'details': {'pool': 7}}))
        self.assertFalse(rules.finishes(self.taken(pool=7), {'kind': 'pool_swap', 'at': T0 + 5, 'details': {'pool': 8}}))
        self.assertFalse(rules.finishes(self.taken(pool=7), {'kind': 'pool_deposit', 'at': T0 + 5, 'details': {'pool': 7}}))
        self.assertFalse(rules.finishes(self.taken(), {'kind': 'pool_swap', 'at': T0 - 5}))
        self.assertFalse(rules.finishes(self.taken(), {'kind': 'pool_swap', 'at': T0 + 3 * DAY}))

    def test_a_dropped_order_is_gone_and_a_done_one_stays(self):
        take = ('take', {'order': 'a', 'desk': 'teller', 'kind': 'gap', 'finish': ['pool_swap'], 'day': 'd', 'at': 0})
        self.assertEqual(rules.replay([take, ('drop', {'order': 'a'})]).taken, {})
        vault = rules.replay([take, ('done', {'order': 'a', 'txid': 't'}), ('drop', {'order': 'a'})])
        self.assertEqual(vault.orders_done, 1)

    def test_skill_finds_more_orders_and_warns_sooner(self):
        clerk = rules.Clerk('lender', 'Q', 0, works=40)
        self.assertEqual((rules.orders_per_desk(None), rules.orders_per_desk(clerk)), (0, 4))
        self.assertAlmostEqual(rules.loan_warning(clerk), 1.25)


class Record(SimpleTestCase):
    def test_the_chain_of_hashes_shows_any_change(self):
        entries, before = [], ''
        for number, (kind, data) in enumerate([('open', {'rules': 1}), work('pool_swap')], start=1):
            digest = hash_of(before, number, kind, data)
            entries.append({'number': number, 'kind': kind, 'data': data, 'before': before, 'hash': digest})
            before = digest
        self.assertTrue(check(entries))
        entries[1]['data'] = {**entries[1]['data'], 'kind': 'liquidate'}
        self.assertFalse(check(entries))
        self.assertFalse(check(entries[1:]))
