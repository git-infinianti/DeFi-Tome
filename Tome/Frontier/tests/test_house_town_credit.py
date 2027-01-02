"""New town-credit guard against speculative prices, in a fake read-only network."""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth.models import User
from django.urls import reverse
from django.utils import timezone

from Chain.chain import ChainError, Output, to_sats
from Chain.models import ChainAction
from Frontier.house import lending, risk
from Frontier.house.models import LendingMarket, Loan, LoanPayment, PriceReport, PriceSource, TokenPool, TownPoolObservation
from Frontier.models import COIN, Land, Ware
from User.testing import confirm_password_recently

from .test_house_lending import LendingTestCase

D = Decimal
OBSERVE = risk.observe_pool


class TownCreditTests(LendingTestCase):
    def setUp(self):
        super().setUp()
        self.now = timezone.now().replace(microsecond=0)
        land = Land.objects.create(title='Credit town', pot=self.vault(), created_by=self.staff, status=Land.STATUS_OPEN)
        Ware.objects.create(land=land, unit=COIN, asset='TOWN', name='Town coin')
        self.prices['TOWN'] = D(1)
        self.pool = TokenPool.objects.create(
            coin_a='EVR', coin_b='TOWN', share_asset='PRACTICE/POOL_TOWN', vault=self.vault(),
            opened_by=self.staff, open_action=self.action('pool_open'),
        )
        self.reporters = [User.objects.create_user(f'reporter{n}') for n in range(3)]
        self.sources = []
        for n, person in enumerate(self.reporters):
            source = PriceSource.objects.create(
                name=person.username, reporter=person, channel_asset=f'PRACTICE~PRC_{n}', open_action=self.action('price_source'),
            )
            ChainAction.objects.filter(pk=source.open_action_id).update(updated_at=self.now - timedelta(days=2))
            self.sources.append(source)
            self.report(source, self.now - timedelta(hours=8), '1')
        self.observations(8)
        self.live_reserves = (D(20000), D(20000))
        self.patch('Frontier.house.risk.observe_pool', side_effect=lambda _pool: (1000, 'f' * 64, *self.live_reserves))
        self.patch('Frontier.house.risk.call', side_effect=lambda method, height: f'{height:064x}')
        self.patch('Frontier.house.risk.spendable_outputs', side_effect=lambda _addresses, coin: [
            Output('tx', 0, self.market.vault.address, coin, to_sats(self.balances.get(coin, 0)), 100),
        ])
        self.patch('Frontier.house.lending.coin_data', return_value={'name': 'TOWN', 'units': 8, 'reissuable': 0})
        self.patch('Chain.page.refresh_actions')

    def report(self, source, at, value, *, status=ChainAction.STATUS_CONFIRMED, confirmed_at=None):
        action = self.action('price_report', status)
        ChainAction.objects.filter(pk=action.pk).update(updated_at=confirmed_at or at)
        report = PriceReport.objects.create(
            source=source, coin='TOWN', price_evr=D(value), action=action, metadata_cid='cid',
            expires_at=at + timedelta(hours=24),
        )
        PriceReport.objects.filter(pk=report.pk).update(created_at=at)
        return report

    def observations(self, hours, evr=20000, coin=20000):
        self.pool.credit_observations.all().delete()
        for n in range(hours * 6 + 1):
            height = 100 + n
            TownPoolObservation.objects.create(
                pool=self.pool, observed_at=self.now - timedelta(hours=hours) + timedelta(minutes=n*10),
                block_hash=f'{height:064x}', height=height, evr_reserve=evr, town_reserve=coin,
            )

    def quote(self, amount='10', collateral='100'):
        return lending.quote_borrow(self.market, amount, 'TOWN', collateral)

    def town_market(self):
        self.balances['TOWN'] = D(1000)
        return LendingMarket.objects.create(coin='TOWN', receipt_asset='PRACTICE/LEND_TOWN', vault=self.vault(),
                                            opened_by=self.staff, open_action=self.action('lending_open'))

    def test_credit_uses_sustained_confirmed_lower_price_and_cap(self):
        protection = risk.assess('TOWN', now=self.now, live=False)
        self.assertEqual((protection.low, protection.high, protection.history_hours), (1, 1, 8))
        self.assertEqual(protection.unit_limit, D(2000))
        self.assertEqual(self.quote('15').borrow_limit, 30)
        with self.assertRaisesMessage(ChainError, 'at most 15 APPLES'):
            self.quote('16')
        self.live_reserves = (D(18000), D(20000))
        with self.assertRaisesMessage(ChainError, 'at most 13.5 APPLES'):
            self.quote('14')
        self.assertEqual(self.quote('13.5').collateral_value, D(90))
        # Existing adverse bound can restrict (not expand) the new protection.
        self.ranges['TOWN'] = (D('.8'), D('1'))
        with self.assertRaisesMessage(ChainError, 'at most 12 APPLES'):
            self.quote('13')
        self.live_reserves = (D(80000), D(20000))
        with self.assertRaisesMessage(ChainError, 'diverge'):
            self.quote()

    def test_borrowed_town_uses_the_high_side(self):
        market = self.town_market()
        self.live_reserves = (D(24000), D(20000))
        self.assertTrue(lending.quote_borrow(market, '25', 'EVR', '100').protected)
        with self.assertRaisesMessage(ChainError, 'at most 25 TOWN'):
            lending.quote_borrow(market, '26', 'EVR', '100')

    def test_twenty_four_hours_when_available_and_weighted_intervals(self):
        self.observations(25)
        for source in self.sources:
            # Three reporters renew simultaneously after the initial period.
            self.report(source, self.now - timedelta(hours=25), '1')
            self.report(source, self.now - timedelta(hours=12), '1.10')
        start = self.now - timedelta(hours=24)
        report = risk.report_history('TOWN', self.now, start)
        self.assertEqual((report.current, report.average), (D('1.10'), D('1.05')))
        proof = risk.assess('TOWN', now=self.now, live=False)
        self.assertEqual(proof.history_hours, 24)

    def test_duplicate_reporter_pending_report_and_recent_confirmation_pause_credit(self):
        self.sources[2].reporter = self.reporters[0]
        self.sources[2].save(update_fields=['reporter'])
        with self.assertRaisesMessage(ChainError, 'different confirmed price reporters'):
            self.quote()
        self.sources[2].reporter = self.reporters[2]
        self.sources[2].save(update_fields=['reporter'])
        PriceReport.objects.filter(source=self.sources[2]).delete()
        self.report(self.sources[2], self.now - timedelta(hours=8), '1', status=ChainAction.STATUS_SENT)
        with self.assertRaisesMessage(ChainError, 'different confirmed price reporters'):
            self.quote()
        self.report(self.sources[2], self.now - timedelta(hours=8), '1', confirmed_at=self.now - timedelta(hours=2))
        with self.assertRaisesMessage(ChainError, 'different confirmed price reporters'):
            self.quote()

    def test_inflated_price_or_liquidity_spike_cannot_expand_exposure_immediately(self):
        self.live_reserves = (D(40000), D(40000))
        self.assertEqual(risk.assess('TOWN', now=self.now).unit_limit, 2000)
        self.observations(8, 40000, 40000)
        self.assertEqual(risk.assess('TOWN', now=self.now).unit_limit, 4000)
        # Pool becomes inactive or empty: existing history cannot fund new credit.
        self.live_reserves = (D(0), D(0))
        with self.assertRaisesMessage(ChainError, 'current EVR pool is empty'):
            self.quote()

    def test_exposure_is_aggregated_across_borrowing_and_collateral_and_pending_closes(self):
        market = self.town_market()
        self.loan(market=market, principal=D(1000))
        close = self.action('repay', ChainAction.STATUS_SENT)
        closed = self.loan(collateral_coin='TOWN', collateral_amount=D(950), principal=0,
                           status=Loan.STATUS_REPAID, close_action=close)
        LoanPayment.objects.create(
            loan=closed, action=close, interest_paid=0, principal_paid=10,
            previous_unpaid_interest=0, previous_interest_from=self.now,
        )
        self.assertEqual(risk.exposure_left(risk.assess('TOWN', now=self.now)), 50)
        with self.assertRaisesMessage(ChainError, 'already locked'):
            self.quote('5', '100')
        ChainAction.objects.filter(pk=close.pk).update(status=ChainAction.STATUS_CONFIRMED)
        self.assertEqual(risk.exposure_left(risk.assess('TOWN', now=self.now)), 1000)
        self.assertTrue(self.quote('5', '100').protected)
        self.loan(market=market, principal=0, status=Loan.STATUS_REPAID, close_action=self.action('repay'))

    def test_reserve_stress_blocks_new_credit_but_not_repay_or_withdraw(self):
        self.loan(principal=D(5000))
        with self.assertRaisesMessage(ChainError, 'keep liquid reserves'):
            self.quote()
        # Missing pool observations cannot strand a legacy loan or savings.
        self.pool.credit_observations.all().delete()
        old = self.loan(collateral_coin='TOWN')
        action = lending.repay(self.user, old, everything=True)
        self.assertEqual(action.kind, 'repay')
        self.balances['PRACTICE/LEND_1'] = D(1)
        self.assertEqual(lending.withdraw(self.user, self.market, '1').kind, 'lend_withdraw')

    def test_credit_is_rechecked_at_record_without_a_broadcast(self):
        with patch('Frontier.house.risk.check_capacity', side_effect=[None, risk.CreditUnavailable('Depth changed')]) as check:
            with self.assertRaisesMessage(ChainError, 'Depth changed'):
                lending.borrow(self.user, self.market, '10', 'TOWN', '100')
        self.assertEqual(check.call_count, 2)
        self.assertFalse(Loan.objects.exists())
        self.submit.assert_not_called()

    def test_page_shows_risk_quote_and_paused_capacity_without_changing_swap_pairs(self):
        self.client.force_login(self.user)
        confirm_password_recently(self.client)
        form = {'market': self.market.pk, 'amount': '10', 'collateral_coin': 'TOWN', 'collateral_amount': '100', 'step': 'preview'}
        page = self.client.post(reverse('borrow_funds'), form)
        self.assertContains(page, 'Conservative collateral value')
        self.assertContains(page, '30% of conservatively valued collateral')
        self.assertContains(page, 'Confirmed observation window')
        self.pool.credit_observations.all().delete()
        self.town_market()
        page = self.client.get(reverse('lending_home'))
        self.assertContains(page, 'Indicative new town credit capacity')
        self.assertContains(page, 'more continuous observed reserve history')
        page = self.client.post(reverse('borrow_funds'), form)
        self.assertContains(page, 'New credit involving TOWN is paused')
        self.assertFalse(Loan.objects.exists())
        self.submit.assert_not_called()

    def test_observations_are_confirmed_and_reject_mempool_reserves(self):
        def node(method, *args):
            if method == 'getblockcount':
                return 1000
            if method in ('getbestblockhash', 'getblockhash'):
                return 'ab'*32
            if method == 'getaddressmempool':
                return []
            if method == 'getaddressutxos':
                asset = args[0].get('assetName', 'EVR')
                return [{'satoshis': to_sats(100 if asset == self.pool.share_asset else 20000), 'height': 999}]
            self.fail(method)
        with patch('Frontier.house.risk.call', side_effect=node):
            self.assertEqual(OBSERVE(self.pool)[-2:], (20000, 20000))
        with patch('Frontier.house.risk.call', side_effect=lambda method, *args: [{'satoshis': 1}] if method == 'getaddressmempool' else node(method, *args)):
            with self.assertRaisesMessage(ChainError, 'unsettled'):
                OBSERVE(self.pool)

    def test_scheduler_records_only_observed_depth_and_restarts_on_reorganization(self):
        self.pool.credit_observations.all().delete()
        self.assertEqual(risk.refresh_observations(now=self.now), 0)
        self.assertEqual(self.pool.credit_observations.count(), 1)
        # The previous height no longer has its stored hash. Do not carry its
        # history over to the reorganized chain.
        now = self.now + timedelta(minutes=10)
        self.assertEqual(risk.refresh_observations(now=now), 0)
        only = self.pool.credit_observations.get()
        self.assertEqual((only.observed_at, only.evr_reserve), (now, 20000))
        with patch('Frontier.house.risk.observe_pool', side_effect=ChainError('Pool unsettled')):
            self.assertEqual(risk.refresh_observations(now=now + timedelta(minutes=10)), 1)
        self.assertEqual(self.pool.credit_observations.count(), 1)

    def test_failed_town_is_not_a_currency_policy_record(self):
        Land.objects.filter(ware__asset='TOWN').update(status=Land.STATUS_FAILED)
        self.assertEqual(risk.town_coins(), set())
        self.assertFalse(self.quote().protected)

    def test_other_network_reports_and_pool_observations_cannot_back_local_credit(self):
        PriceSource.objects.filter(pk=self.sources[-1].pk).update(network_mode='mainnet')
        with self.assertRaisesMessage(ChainError, 'different confirmed price reporters'):
            self.quote()
        PriceSource.objects.filter(pk=self.sources[-1].pk).update(network_mode='testnet')
        TokenPool.objects.filter(pk=self.pool.pk).update(network_mode='mainnet')
        with self.assertRaisesMessage(ChainError, 'no confirmed direct EVR pool'):
            self.quote()
