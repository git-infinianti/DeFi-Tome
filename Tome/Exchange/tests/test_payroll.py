from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from Chain.chain import EVR, Party, to_sats
from Chain.models import ChainAction, MainAsset
from Exchange import companies, earnings, payroll, work
from Exchange.models import Company, Job, Payout, Term, WageFunding
from Exchange.tests.network import APPLES, TERMS, ExchangeCase
from Wallet.rpc import TransactionRejected


ROOT = 'PRACTICE'


class CompanyPayrollTests(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.ledger['staff', APPLES] = to_sats(1000)
        self.ledger['staff', ROOT] = to_sats(100)
        self.units[ROOT] = 0
        self.company = self.found(weekly_payroll='7')
        for key, value in {
            'user_party': lambda user: Party({user.username: 'key'}, user.username),
            'new_vault': lambda: self.address(f'payroll{next(self.addresses)}'),
            'spendable_outputs': self.outputs,
        }.items():
            patcher = patch('Exchange.payroll.' + key, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def start(self, user):
        quib = self.grown(user)
        work.start(user, self.company, quib.pk, Job.WORK)
        Job.objects.filter(company=self.company).update(counted_at=timezone.now() - timedelta(hours=5))
        Term.objects.filter(company=self.company, ended_at=None).update(started_at=timezone.now() - timedelta(hours=6))

    def fund(self, amount='10', evr='1', confirm=True):
        action = payroll.fund(self.staff, self.company, amount, evr)
        self.company.refresh_from_db()
        if confirm:
            self.confirm()
        return action

    def test_actual_confirmed_deposit_pays_only_workers_once(self):
        self.start(self.ben)
        MainAsset.objects.all().delete()
        self.assertEqual(payroll.shown(self.company)['coin'], APPLES)
        self.fund(confirm=False)
        self.assertEqual(self.held('staff', ROOT), 100)
        self.assertEqual(self.held('staff', APPLES), 990)
        self.assertEqual(self.held(self.company.payroll_vault.address, APPLES), 10)
        self.assertNotEqual(self.company.payroll_vault.address, self.company.vault.address)
        term = self.end_term(self.company)
        self.assertFalse(term.payouts.filter(payroll=True).exists())
        self.assertEqual(self.held('ben', APPLES), 0)
        self.confirm()
        Job.objects.filter(company=self.company).update(counted_at=timezone.now() - timedelta(hours=5))
        Term.objects.filter(company=self.company, ended_at=None).update(started_at=timezone.now() - timedelta(hours=6))
        term = self.end_term(self.company)
        row = term.payouts.get(payroll=True, kind=Payout.WORKER)
        self.assertEqual((row.coin, row.address, row.sats), (APPLES, 'ben', to_sats('2.33')))
        self.assertEqual(self.held('ben', APPLES), Decimal('2.33'))
        self.assertEqual(self.held(self.company.payroll_vault.address, APPLES), Decimal('7.67'))
        earnings.refresh(self.company)
        self.confirm()
        earnings.refresh(self.company)
        self.assertEqual(self.held('ben', APPLES), Decimal('2.33'))

    def test_whole_units_weighted_and_failed_payout_can_retry(self):
        self.start(self.ben)
        self.fund('7')
        self.answers = [TransactionRejected('no')]
        term = self.end_term(self.company)
        self.assertEqual(term.payouts.get(payroll=True).action_id, None)
        self.assertEqual(self.held('ben', APPLES), 0)
        earnings.refresh(self.company)
        self.assertEqual(self.held('ben', APPLES), Decimal('1.63'))
        earnings.refresh(self.company)
        self.confirm()
        earnings.refresh(self.company)
        self.assertEqual(self.held('ben', APPLES), Decimal('1.63'))
        self.assertEqual(payroll._split(to_sats(7), {'anna': 3, 'ben': 1}, to_sats(1)),
                         {'anna': to_sats(5), 'ben': to_sats(2)})

    def test_only_manager_and_exact_denomination_and_password(self):
        self.refuses('Only whoever', payroll.fund, self.anna, self.company, '1', '1')
        self.refuses('decimal places', payroll.fund, self.staff, self.company, '1.001', '1')
        self.refuses('Choose', payroll.fund, self.staff, self.company, '0', '0')
        self.company.network_mode = 'mainnet'
        self.refuses('different Evrmore network', payroll.fund, self.staff, self.company, '1', '1')
        self.company.refresh_from_db()
        self.client.force_login(self.staff)
        response = self.client.post(reverse('exchange_fund_wages', args=[self.company.pk]), {'amount': '1', 'fee_reserve': '1'})
        self.assertTemplateUsed(response, 'site/confirm_password.html')
        self.assertFalse(WageFunding.objects.exists())

    def test_final_day_waits_for_fees_then_returns_funding(self):
        self.fund('5', '0')
        companies.close_down(self.staff, self.company)
        self.assertIsNone(self.end_term(self.company))
        self.assertEqual(self.company.status, Company.CLOSING)
        self.refuses('cannot take new', payroll.fund, self.staff, self.company, '1', '1')
        self.fund('0', '1')
        self.end_term(self.company)
        self.assertEqual(self.company.status, Company.CLOSED)
        self.assertEqual(self.held('staff', APPLES), 1000)
        for _ in range(6):
            self.confirm()
            earnings.refresh(self.company)
            self.company.refresh_from_db()
        self.assertTrue(self.company.payroll_closed)
        self.assertEqual(self.held(self.company.payroll_vault.address, APPLES), 0)
        self.assertLess(self.held(self.company.payroll_vault.address, EVR), Decimal('.02'))
        self.assertFalse(Payout.objects.filter(payroll=True, action=None).exists())

    def test_failed_funding_never_counts(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('no', payroll.fund, self.staff, self.company, '1', '1')
        self.company.refresh_from_db()
        self.assertEqual(payroll.shown(self.company)['available'], 0)
        self.assertFalse(WageFunding.objects.filter(action__status=ChainAction.STATUS_CONFIRMED).exists())

    def test_existing_root_stock_and_payroll_stay_separate(self):
        # A historical company once used ROOT itself as stock. Its old vault,
        # ordinary wages and shareholders remain separate from new funded wages.
        Company.objects.filter(pk=self.company.pk).update(coin=ROOT, units=0)
        self.company.refresh_from_db()
        self.ledger[self.company.vault.address, ROOT] = to_sats(10)
        self.ledger[self.company.vault.address, EVR] = to_sats(3)
        self.start(self.ben)
        self.fund('5')
        term = self.end_term(self.company)
        self.assertEqual(term.payouts.filter(payroll=True, kind=Payout.WORKER).get().sats, to_sats(1))
        self.assertFalse(term.payouts.filter(payroll=True, kind=Payout.HOLDER).exists())
        self.assertTrue(term.payouts.filter(payroll=False, coin=EVR).exists())
        self.assertEqual(self.held(self.company.payroll_vault.address, ROOT), 4)
        self.assertEqual(earnings.owed(self.company, ROOT), 0)

    def test_manager_change_does_not_gift_unused_fees_to_founder(self):
        self.fund('2', '1')
        Company.objects.filter(pk=self.company.pk).update(manager=self.anna)
        self.company.refresh_from_db()
        self.ledger['anna', APPLES] = to_sats(5)
        payroll.fund(self.anna, self.company, '3', '3')
        self.confirm()
        Company.objects.filter(pk=self.company.pk).update(manager=self.staff)
        self.company.refresh_from_db()
        companies.close_down(self.staff, self.company)
        self.end_term(self.company)
        for _ in range(6):
            self.confirm()
            earnings.refresh(self.company)
            self.company.refresh_from_db()
        self.assertTrue(self.company.payroll_closed)
        self.assertEqual(self.held('anna', APPLES), 5)
        self.assertEqual(self.held('staff', APPLES), 1000)
        returns = {one.address: one.sats for one in Payout.objects.filter(payroll=True, coin=EVR)}
        self.assertAlmostEqual(Decimal(returns['anna']) / returns['staff'], 3, places=4)

    def test_remote_wallet_cannot_open_payroll(self):
        with patch('Exchange.payroll.user_party', return_value=Party({'remote': None}, 'remote')):
            self.refuses('wallet controlled by this site', payroll.fund, self.staff, self.company, '1', '1')
        self.company.refresh_from_db()
        self.assertIsNone(self.company.payroll_vault_id)

    def test_town_company_funds_its_own_currency_not_root(self):
        land = self.open_town()
        town_coin = land.wares['coin'].asset
        self.site.user.username = 'system'
        self.site.user.save()
        self.reissuable.add(town_coin)
        self.published.update({f'meta{n}': doc for n, doc in enumerate(self.metadata, 1)})
        self.ledger['staff', EVR] = to_sats(1000)
        self.company = self.found(town_coin, title='Harbour Works', weekly_payroll='7')
        self.assertEqual(self.company.town_id, land.pk)
        self.assertNotEqual(town_coin, ROOT)
        self.assertEqual(payroll.shown(self.company)['coin'], town_coin)
        self.ledger['staff', town_coin] = to_sats(10)
        self.start(self.ben)
        self.fund('5')
        self.assertEqual(self.company.payroll_coin, town_coin)
        self.assertEqual(self.held('staff', ROOT), 100)
        self.assertEqual(self.held('staff', town_coin), 5)
        self.assertNotEqual(self.company.payroll_vault.address, self.company.vault.address)
        term = self.end_term(self.company)
        row = term.payouts.get(payroll=True, kind=Payout.WORKER)
        self.assertEqual((row.coin, row.address, row.sats), (town_coin, 'ben', to_sats('1.16')))
        self.assertEqual(self.held('ben', town_coin), Decimal('1.16'))
        self.assertEqual(self.held('ben', ROOT), 0)
        self.client.force_login(self.staff)
        page = self.client.get(reverse('exchange_company', args=[self.company.pk]))
        self.assertContains(page, f'Workers can earn {town_coin}, the currency of {land.title},')
        prompt = self.client.post(reverse('exchange_fund_wages', args=[self.company.pk]), {'amount': '1', 'fee_reserve': '1'})
        self.assertTemplateUsed(prompt, 'site/confirm_password.html')
        self.assertContains(prompt, f"Contribute 1 {town_coin.rsplit('/', 1)[-1]}")
        self.assertContains(prompt, town_coin)

    def test_town_payroll_refuses_wrong_asset_or_changed_units(self):
        land = self.open_town()
        Company.objects.filter(pk=self.company.pk).update(town=land)
        self.company.refresh_from_db()
        self.refuses('does not match', payroll.fund, self.staff, self.company, '1', '1')
        Company.objects.filter(pk=self.company.pk).update(town=None)
        self.company.refresh_from_db()
        self.fund('1')
        self.units[APPLES] = 3
        self.refuses('different currency or denomination', payroll.fund, self.staff, self.company, '1', '1')
        self.assertEqual(self.company.payroll_units, 2)

    def test_legacy_pinned_payroll_currency_is_never_rewritten(self):
        # Historical in-flight payments use the currency actually funded, even
        # if the company now has a different currency policy.
        self.start(self.ben)
        Company.objects.filter(pk=self.company.pk).update(coin=ROOT, units=0)
        self.company.refresh_from_db()
        self.fund('5', confirm=False)
        Company.objects.filter(pk=self.company.pk).update(coin=APPLES, units=2)
        self.company.refresh_from_db()
        self.refuses('different currency or denomination', payroll.fund, self.staff, self.company, '1', '1')
        self.fund('0', '1')
        term = self.end_term(self.company)
        self.assertEqual(term.payouts.get(payroll=True).coin, ROOT)
        self.assertEqual(self.held('ben', ROOT), 1)
        self.assertEqual(self.company.payroll_coin, ROOT)

    def test_budget_paces_wages_and_preserves_reserve(self):
        self.start(self.ben)
        self.fund('30')
        before = payroll.shown(self.company)
        self.assertEqual((before['weekly_budget'], before['reserve_target'], before['runway_days']), (7, 30, '30'))
        self.assertFalse(before['growth_blocked'])
        term = self.end_term(self.company)
        self.assertEqual(term.payouts.get(payroll=True).sats, to_sats(7))
        self.confirm()
        self.assertEqual(payroll.shown(self.company)['available'], 23)
        self.assertTrue(payroll.shown(self.company)['growth_blocked'])
        Company.objects.filter(pk=self.company.pk).update(growth_sats=to_sats(10))
        self.company.refresh_from_db()
        with patch('Exchange.earnings.usual_price') as price:
            self.assertFalse(earnings.grow(self.company))
            price.assert_not_called()
        self.assertEqual(self.company.growth_sats, to_sats(10))
        self.fund('7')
        self.assertTrue(payroll.can_grow(self.company))

    def test_unconfigured_budget_no_new_wages_and_prompt(self):
        Company.objects.filter(pk=self.company.pk).update(terms=TERMS)
        self.company.refresh_from_db()
        self.start(self.ben)
        self.fund('30')
        self.assertTrue(payroll.can_grow(self.company))
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('exchange_company', args=[self.company.pk])), 'Choose a weekly budget')
        term = self.end_term(self.company)
        self.assertFalse(term.payouts.filter(payroll=True, kind=Payout.WORKER).exists())
        self.assertEqual(payroll.shown(self.company)['available'], 30)

    def test_terms_apply_after_earnings_day_and_prorate(self):
        self.start(self.ben)
        self.fund('60')
        companies.change(self.staff, self.company, '', {**TERMS, 'weekly_payroll': '14', 'days': '3'})
        self.company.refresh_from_db()
        self.assertEqual(payroll.shown(self.company)['next_weekly_budget'], 14)
        term = self.end_term(self.company)
        self.assertEqual(term.payouts.get(payroll=True).sats, to_sats(7))
        self.confirm()
        self.company.refresh_from_db()
        self.assertEqual(payroll.shown(self.company)['weekly_budget'], 14)
        self.assertEqual(payroll.shown(self.company)['term_budget'], 6)
        self.assertEqual(payroll._allocation(to_sats(14), 3, to_sats(60), to_sats('.01')), to_sats(6))
        self.refuses('decimal places', companies.change, self.staff, self.company, '', {**TERMS, 'weekly_payroll': '1.001'})

    def test_fee_shortage_keeps_earned_wage_reserved(self):
        self.start(self.ben)
        self.fund('30', '0')
        term = self.end_term(self.company)
        row = term.payouts.get(payroll=True, kind=Payout.WORKER)
        self.assertEqual(row.sats, to_sats(7))
        self.assertIsNone(row.action_id)
        self.assertFalse(payroll.can_grow(self.company))
        self.assertEqual(payroll.shown(self.company)['owed'], 7)
        self.fund('0', '1')
        earnings.refresh(self.company)
        self.confirm()
        self.assertEqual(self.held('ben', APPLES), 7)
        row.refresh_from_db()
        self.assertEqual(row.action.status, ChainAction.STATUS_CONFIRMED)

    def test_final_capped_wage_and_unused_contributions_refunded(self):
        self.start(self.ben)
        self.fund('30')
        companies.close_down(self.staff, self.company)
        term = self.end_term(self.company)
        self.assertEqual(term.payouts.get(payroll=True, kind=Payout.WORKER).sats, to_sats(7))
        self.assertEqual(term.payouts.get(payroll=True, kind=Payout.REFUND, coin=APPLES).sats, to_sats(23))
        for _ in range(6):
            self.confirm()
            earnings.refresh(self.company)
            self.company.refresh_from_db()
        self.assertEqual(self.held('ben', APPLES), 7)
        self.assertEqual(self.held('staff', APPLES), 993)
        self.assertTrue(self.company.payroll_closed)

    def test_town_season_uses_its_own_market_only(self):
        town = self.open_town()
        Company.objects.filter(pk=self.company.pk).update(town=town)
        self.company.refresh_from_db()
        with patch('Exchange.earnings.season_now', return_value=Term.BULL) as global_season, \
                patch('Exchange.earnings.traded', side_effect=[[(Decimal('1'), Decimal('1'), 1, 2)], [(Decimal('2'), Decimal('1'), 1, 2)]]) as traded:
            self.assertEqual(earnings.company_season(self.company, timezone.now()), Term.BEAR)
            self.assertEqual([row.args[0].pk for row in traded.call_args_list], [self.company.pk] * 2)
            global_season.assert_not_called()
        Company.objects.filter(pk=self.company.pk).update(town=None)
        self.company.refresh_from_db()
        with patch('Exchange.earnings.season_now', return_value=Term.BULL):
            self.assertEqual(earnings.company_season(self.company, timezone.now()), Term.BULL)
