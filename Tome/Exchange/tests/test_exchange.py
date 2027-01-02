from datetime import timedelta
from decimal import Decimal
from importlib import import_module
from io import StringIO
from unittest.mock import patch

from django.apps import apps
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.db.models import Sum
from django.test import SimpleTestCase
from django.urls import reverse
from django.utils import timezone

from Casino import shared_games
from Casino.models import SharedGame
from Exchange import companies, earnings, fees, founding, notices, rules, trade, work
from Exchange.models import Company, Handover, Job, Notice, Payout, Purchase, Term, TradeFee
from Listings.models import MarketFillSettlement, OrderExecution, TradingPair
from Chain.actions import fail_action
from Chain.chain import EVR, Output, to_sats
from Chain.models import ChainAction
from Media.kubo_api import StorageUnavailable
from User.models import EmailVerification
from User.testing import confirm_password_recently
from Wallet.rpc import TransactionRejected

from .network import APPLES, TERMS, ExchangeCase


class FoundTests(ExchangeCase):
    def test_only_the_creator_can_start_a_company_and_the_market_stays_the_one_of_the_site(self):
        self.refuses('Only the creator', companies.found, self.anna, APPLES, 'Mine now', '', Company.FARM, TERMS)
        pair = TradingPair.objects.create(base_token=APPLES, quote_token=EVR, network_mode='testnet', last_price=3)
        company = self.found()
        self.assertEqual(earnings.market_of(company), pair)
        self.assertEqual(TradingPair.objects.filter(base_token=APPLES).count(), 1)
        self.refuses('has a company already', self.found)

    def test_a_coin_without_a_market_gets_one(self):
        company = self.found()
        self.assertEqual((earnings.market_of(company).base_token, earnings.market_of(company).quote_token), (APPLES, EVR))

    def test_the_site_suggests_a_price_for_lunch(self):
        self.assertEqual(self.found(lunch='').terms['lunch'], '1')

    def test_terms_are_checked(self):
        for name, value, why in (('fee', '3', 'from 0 to 2'), ('workers', '10', 'from 20'), ('lunch', '0', 'from 0.01'), ('days', '3.5', 'whole number'), ('fee', 'nan', 'from 0')):
            self.refuses(why, lambda changed=name, to=value: self.found(**{changed: to}))
        self.assertFalse(Company.objects.exists())

    def test_an_admin_can_start_one_for_a_coin_of_the_site(self):
        self.ledger['staff', 'APPLES!'] = 0
        self.refuses('Only the creator', self.found)
        self.address('holder')
        self.site.user.username = 'system'
        self.site.user.save()
        self.ledger['holder', 'APPLES!'] = to_sats(1)
        self.assertEqual(self.found().founder, self.staff)


class TownTests(ExchangeCase):
    """The coin of a town of Quib Frontier can be listed, as the company of that town."""

    def test_an_admin_lists_the_coin_of_a_town_and_the_company_names_the_town(self):
        land = self.open_town()
        coin = land.wares['coin'].asset
        self.site.user.username = 'system'
        self.site.user.save()
        self.reissuable.add(coin)
        # What the town wrote into its coin, read back from file storage.
        self.published.update({f'meta{number}': document for number, document in enumerate(self.metadata, 1)})
        self.refuses('Only the creator', companies.found, self.anna, coin, 'Harbour Works', '', Company.WORKSHOP, TERMS)
        self.assertIn(coin, companies.coins_to_found(self.staff))
        self.assertEqual(companies.towns_to_list([coin, APPLES]), {coin: 'Harbour Town'})
        company = companies.found(self.staff, coin, 'Harbour Works', 'Builds the harbour', Company.WORKSHOP, TERMS)
        self.confirm()
        self.assertEqual((company.town, company.manager), (land, self.staff))
        written = self.published[self.cids[coin]]['practice']['company']
        self.assertEqual(written['town'], {**written['town'], 'name': 'Harbour Town', 'pot': land.pot.address, 'rules_hash': land.rules_hash})
        # What lies in the town is nobody's share.
        self.assertNotIn(land.pot.address, earnings.shareholders(company))
        self.assertContains(self.client.get(reverse('exchange_company', args=[company.pk])), 'This is the company of the town')
        # A good of the town is not its coin.
        self.assertIsNone(companies.town_of(land.wares['berry'].asset))

    def test_a_coin_that_is_no_towns_has_no_town(self):
        self.assertIsNone(self.found().town)


class FoundingTests(ExchangeCase):
    """Starting a company costs a fee, and writes the company into the coin, which has to be one that more can be made of."""

    def test_a_coin_made_before_gets_the_company_in_its_metadata_and_the_site_gets_the_fee(self):
        self.cids[APPLES] = 'theirs'
        self.published['theirs'] = {'name': 'Apples', 'issuer': 'Staff', 'practice': {'agreement': 'game coin', 'supply': '1000'}}
        before = self.held('staff', EVR)
        company = companies.found(self.staff, APPLES, 'Apple Orchard', 'Food for pets', Company.FARM, TERMS)
        self.assertTrue(founding.setting_up(company))
        self.confirm()
        self.assertFalse(founding.setting_up(company))
        self.assertEqual(before - self.held('staff', EVR), Decimal('350.01'))
        self.assertEqual((self.held('treasury', EVR), self.supply.get(APPLES, 1000), self.held('staff', f'{APPLES}!')), (250, 1000, 1))
        metadata = self.published[self.cids[APPLES]]
        self.assertEqual((metadata['name'], metadata['issuer'], metadata['practice']['agreement'], metadata['practice']['supply']), ('Apples', 'Staff', 'game coin', '1000'))
        self.assertEqual(metadata['practice']['company']['name'], 'Apple Orchard')
        self.assertEqual(metadata['practice']['company']['vault'], company.vault.address)
        self.assertIn(APPLES, self.reissuable)
        action = ChainAction.objects.get(kind=founding.KIND)
        self.assertEqual((action.details['company'], action.details['metadata_before']), (company.pk, 'theirs'))

    def test_a_coin_whose_supply_is_fixed_can_have_no_company(self):
        self.reissuable.discard(APPLES)
        self.refuses('supply of APPLES is fixed for good', companies.found, self.staff, APPLES, 'Apple Orchard', '', Company.FARM, TERMS)
        self.assertEqual((Company.objects.count(), self.payers, ChainAction.objects.filter(kind=founding.KIND).count()), (0, [], 0))
        self.refuses('Nobody owns EVR', companies.found, self.staff, EVR, 'Apple Orchard', '', Company.FARM, TERMS)

    def test_details_that_cant_be_read_are_not_overwritten(self):
        self.cids[APPLES] = 'lost'
        with patch('Exchange.founding.fetch_metadata_json', side_effect=ValueError('off')):
            self.refuses('could not be read', self.found)
        with patch('Exchange.founding.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.cids[APPLES] = ''
            self.refuses('file storage (IPFS) is off', self.found)
        self.assertFalse(Company.objects.exists())

    def test_a_new_coin_from_scratch_is_all_the_founders(self):
        company = companies.found_new(self.anna, 'Cider', '5000', '2', 'Cider House', 'Pressed apples', Company.WORKSHOP, {**TERMS, 'lunch': ''})
        self.confirm()
        coin = 'PRACTICE/CIDER'
        self.assertEqual((company.coin, company.units, company.founder, company.manager), (coin, 2, self.anna, self.anna))
        self.assertEqual((self.held('anna', coin), self.held('anna', f'{coin}!'), self.held('anna', EVR)), (5000, 1, Decimal('149.99')))
        self.assertEqual((self.held('treasury', EVR), self.held('treasury', 'PRACTICE!')), (250, 1))
        self.assertIn(coin, self.reissuable)
        metadata = self.published[self.cids[coin]]
        self.assertEqual((metadata['name'], metadata['description'], metadata['symbol']), ('Cider House', 'Pressed apples', coin))
        self.assertEqual((metadata['practice']['supply'], metadata['practice']['more_can_be_made'], metadata['practice']['company']['trade']), ('5000', True, 'Building and crafts'))
        self.assertEqual(earnings.market_of(company).base_token, coin)
        self.assertTrue(companies.owns_coin(self.anna, coin))
        self.refuses('already exists', companies.found_new, self.ben, 'Cider', '10', '0', 'Other Cider', '', Company.FARM, TERMS)

    def test_what_a_new_coin_cant_be(self):
        for name, supply, units, why in (
            ('c', '10', '0', '2 to 13 letters'), ('CIDER__X', '10', '0', 'single underscores'), ('CIDER', '0', '0', 'number of coins'),
            ('CIDER', '10', '9', 'decimal places'), ('CIDER', '2.5', '0', 'number of coins'),
        ):
            self.refuses(why, companies.found_new, self.anna, name, supply, units, 'Cider House', '', Company.FARM, TERMS)
        self.refuses('Give the company a name', companies.found_new, self.anna, 'CIDER', '10', '0', 'x', '', Company.FARM, TERMS)
        self.ledger['ben', EVR] = to_sats(300)
        self.refuses('You need 350.01 EVR', companies.found_new, self.ben, 'CIDER', '10', '0', 'Cider House', '', Company.FARM, TERMS)
        self.assertEqual((Company.objects.count(), ChainAction.objects.filter(kind=founding.KIND).count()), (0, 0))

    def test_confirmed_root_cannot_be_claimed_as_company_stock(self):
        self.units['PRACTICE'] = 0
        self.ledger['staff', 'PRACTICE'] = to_sats(100)
        self.ledger['staff', 'PRACTICE!'] = to_sats(1)
        self.reissuable.add('PRACTICE')
        self.assertNotIn('PRACTICE', companies.coins_to_found(self.staff))
        self.assertFalse(companies.may_found(self.staff, 'PRACTICE'))
        self.refuses('currency of the Counting House', companies.found, self.staff, 'PRACTICE', 'Root Company', '', Company.FARM, TERMS)
        self.assertEqual((Company.objects.count(), self.held('staff', 'PRACTICE'), self.held('treasury', 'PRACTICE')), (0, 100, 0))

    def test_counting_house_fee_never_applies_to_independent_company(self):
        self.ledger['staff', 'PRACTICE'] = 0
        with self.settings(ROOT_SERVICE_FEE_TESTNET=50):
            self.found()
        self.assertEqual((self.held('treasury', 'PRACTICE'), self.held('treasury', EVR)), (0, 250))

    def test_the_fee_and_where_it_goes_are_settings(self):
        with self.settings(EXCHANGE_FOUNDING_FEE_EVR=Decimal('40'), EXCHANGE_FOUNDING_FEE_ADDRESS_TESTNET='fees'):
            self.found()
        self.assertEqual((self.held('fees', EVR), self.held('treasury', EVR)), (40, 0))

    def test_a_refused_start_takes_the_company_back(self):
        self.answers = [TransactionRejected('no')]
        self.refuses('did not accept', companies.found_new, self.anna, 'CIDER', '10', '0', 'Cider House', '', Company.FARM, TERMS)
        self.assertEqual((Company.objects.count(), Term.objects.count(), self.held('anna', EVR)), (0, 0, 500))
        company = companies.found(self.staff, APPLES, 'Apple Orchard', '', Company.FARM, TERMS)
        fail_action(ChainAction.objects.get(kind=founding.KIND, details__company=company.pk), 'lost')
        self.assertFalse(Company.objects.filter(pk=company.pk).exists())
        self.found()

    def test_a_refused_start_after_something_happened_closes_the_company(self):
        quib = self.grown()
        company = companies.found(self.staff, APPLES, 'Apple Orchard', '', Company.FARM, TERMS)
        work.start(self.anna, company, quib.pk, Job.WORK)
        fail_action(ChainAction.objects.get(kind=founding.KIND, details__company=company.pk), 'lost')
        company.refresh_from_db()
        self.assertEqual((company.status, company.term), (Company.CLOSED, None))

    def test_founding_costs_are_shown_with_the_wallet_balance(self):
        self.client.force_login(self.staff)
        with self.settings(EXCHANGE_FOUNDING_FEE_EVR=Decimal('0')):
            page = self.client.get(reverse('exchange_found'))
        self.assertContains(page, '<strong>0 test EVR</strong> founding fee')
        self.assertContains(page, '<strong>100 test EVR</strong> that Evrmore burns for a new coin')
        self.assertContains(page, '<strong>100 test EVR</strong> to write the details')
        self.assertContains(page, 'You have 1,000 test EVR.')
        with patch('Exchange.founding.tolls_work', return_value=True), self.settings(EXCHANGE_FOUNDING_FEE_EVR=Decimal('250.5')):
            page = self.client.get(reverse('exchange_found'))
        self.assertContains(page, '<strong>250.5 test EVR</strong> founding fee')
        self.assertContains(page, '<strong>1 test EVR</strong> to write the details')

    def test_the_page(self):
        self.reissuable.discard(APPLES)
        self.client.force_login(self.staff)
        page = self.client.get(reverse('exchange_found'))
        self.assertContains(page, 'founding fee')
        self.assertContains(page, 'their supply is fixed for good')
        self.client.force_login(self.anna)
        confirm_password_recently(self.client)
        response = self.client.post(reverse('exchange_found'), {
            'kind': 'new', 'coin_name': 'cider', 'supply': '100', 'units': '0', 'title': 'Cider House', 'trade': Company.FARM, **TERMS,
        })
        company = Company.objects.get(coin='PRACTICE/CIDER')
        self.assertRedirects(response, reverse('exchange_company', args=[company.pk]), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse('exchange_company', args=[company.pk])), 'This company is starting')
        self.confirm()
        self.assertEqual(self.client.get(reverse('exchange_company', args=[company.pk])).status_code, 200)


class FeeTests(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.company = self.found()
        self.pair = earnings.market_of(self.company)

    def vault(self, coin=EVR):
        return self.held(self.company.vault.address, coin)

    def test_a_buyer_pays_the_fee_on_top_and_the_seller_gets_the_full_price(self):
        self.offer(self.staff, 'sell', '2', '10')
        before = self.held('staff', EVR), self.held('anna', EVR)
        done = trade.trade(self.anna, self.company, 'buy', '10')
        self.assertEqual((done.filled_quantity, done.fees), (10, Decimal('0.2')))
        self.assertEqual((self.held('staff', EVR) - before[0], before[1] - self.held('anna', EVR), self.vault()), (20, Decimal('20.2'), Decimal('0.2')))
        self.assertEqual(TradeFee.objects.get().settlement, MarketFillSettlement.objects.get())
        self.assertEqual(fees.earned(self.company.term), to_sats('0.2'))

    def test_a_seller_who_takes_an_order_pays_out_of_what_they_get(self):
        self.offer(self.anna, 'buy', '2', '10')
        before = self.held('staff', EVR), self.held('anna', EVR)
        trade.trade(self.staff, self.company, 'sell', '10')
        self.assertEqual((self.held('staff', EVR) - before[0], before[1] - self.held('anna', EVR)), (Decimal('19.8'), 20))

    def test_the_market_page_and_the_game_are_the_same_market(self):
        self.offer(self.staff, 'sell', '2', '10')
        self.client.force_login(self.anna)
        confirm_password_recently(self.client)
        self.client.post(reverse('place_market_order'), {'pair_id': self.pair.pk, 'side': 'buy', 'quantity': '4'})
        self.client.post(reverse('exchange_trade', args=[self.company.pk]), {'side': 'buy', 'quantity': '6'})
        self.assertEqual(list(OrderExecution.objects.values_list('trading_pair', flat=True)), [self.pair.pk] * 2)
        self.assertEqual((self.held('anna', APPLES), self.vault()), (10, Decimal('0.2')))
        self.assertContains(self.client.get(reverse('dex_orderbook', args=[self.pair.pair_slug])), 'is the quib company behind')

    def test_tiny_trades_and_companies_without_a_fee(self):
        self.offer(self.staff, 'sell', '0.01', '10')
        trade.trade(self.anna, self.company, 'buy', '10')
        self.assertFalse(TradeFee.objects.exists())
        Company.objects.update(terms={**TERMS, 'fee': '0'})
        self.offer(self.staff, 'sell', '2', '10')
        trade.trade(self.anna, self.company, 'buy', '10')
        self.assertEqual((TradeFee.objects.count(), self.vault()), (0, 0))

    def test_the_basket_buys_the_same_amount_of_each_and_keeps_to_the_budget(self):
        self.units['PEARS'] = 0
        self.add('staff', EVR, to_sats(1000))  # for two more founding fees
        self.ledger['staff', 'PEARS!'], self.ledger['staff', 'PEARS'] = to_sats(1), to_sats(50)
        self.reissuable.add('PEARS')
        pears = self.found('PEARS', 'Pear Lab')
        self.units['PLUMS'] = 0
        self.ledger['staff', 'PLUMS!'] = to_sats(1)
        self.reissuable.add('PLUMS')
        self.found('PLUMS', 'Plum Post')
        self.offer(self.staff, 'sell', '2', '4')
        self.offer(self.staff, 'sell', '3', '100')
        self.offer(self.staff, 'sell', '4', '50', 'PEARS')
        before = self.held('anna', EVR)
        found = trade.buy_basket(self.anna, '60')
        spent = before - self.held('anna', EVR)
        rows = {one.company.coin: one for one in found.slices}
        self.assertEqual((rows['PEARS'].got, rows['PEARS'].paid, pears.coin), (4, Decimal('16.16'), 'PEARS'))
        self.assertEqual(rows[APPLES].got, Decimal('7.93'))
        self.assertIn('Nobody sells', rows['PLUMS'].problem)
        self.assertEqual(spent, sum(one.paid for one in found.slices))
        self.assertLessEqual(rows[APPLES].paid, 20)
        self.refuses('at least', trade.basket, self.anna, '0.1')


class EarningsTests(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.ledger['staff', APPLES] = to_sats(1000)
        self.company = self.found()
        self.pair = earnings.market_of(self.company)

    def trade_a_lot(self, evr=100):
        self.offer(self.staff, 'sell', '1', evr)
        trade.trade(self.anna, self.company, 'buy', evr)

    def test_holders_and_workers_share_what_trades_brought(self):
        quib = self.grown(self.ben)
        work.start(self.ben, self.company, quib.pk, Job.WORK)
        Job.objects.update(counted_at=timezone.now() - timedelta(hours=5))
        Term.objects.update(started_at=timezone.now() - timedelta(hours=6))
        self.trade_a_lot(200)
        self.look(self.company)
        before = {name: self.held(name, EVR) for name in ('staff', 'anna', 'ben')}
        term = self.end_term(self.company)
        got = {name: self.held(name, EVR) - amount for name, amount in before.items()}
        vault = self.held(self.company.vault.address, EVR)
        self.assertGreater(got['ben'], Decimal('0.7'))
        self.assertAlmostEqual(got['staff'] / got['anna'], 4, 4)
        self.assertAlmostEqual(got['ben'] / sum(got.values()), Decimal('0.4'), 4)
        self.assertGreaterEqual(vault, 0)
        self.assertLess(vault, Decimal('0.1'))
        self.assertFalse(Payout.objects.filter(action=None).exists())
        self.assertEqual((term.result['trades'], term.result['fees'], self.company.term.number), (1, str(to_sats(2)), 2))
        # A second time on the same day does nothing.
        earnings.refresh(self.company)
        self.assertEqual({name: self.held(name, EVR) - before[name] for name in before}, got)

    def test_a_payment_that_fails_is_owed_again_and_never_paid_twice(self):
        self.trade_a_lot()
        self.end_term(self.company)
        action = ChainAction.objects.get(kind='exchange_payout')
        total = Payout.objects.aggregate(sum=Sum('sats'))['sum']
        fail_action(action, 'gone')
        self.assertEqual(earnings.owed(self.company, EVR), total)

    def test_a_company_that_earned_nothing_pays_nothing(self):
        term = self.end_term(self.company)
        self.assertEqual((term.payouts.count(), self.payers, self.company.term.number), (0, [], 2))

    def test_shareholders_vote_for_growth_and_the_company_buys_on_the_market(self):
        self.trade_a_lot(200)
        self.refuses('Only shareholders', companies.vote, self.ben, self.company, '100', None)
        companies.vote(self.staff, self.company, '100', None)
        companies.vote(self.anna, self.company, '100', None)
        # Three people have to trade before there is a usual price.
        self.ledger['ben', APPLES] = to_sats(50)
        companies.vote(self.ben, self.company, '100', None)
        for _once in range(2):
            self.offer(self.ben, 'sell', '1', '5')
            trade.trade(self.anna, self.company, 'buy', '5')
        self.offer(self.staff, 'sell', '0.9', '5')  # the founder can't sell to the company
        self.offer(self.ben, 'sell', '5', '5')  # far above the usual price
        self.offer(self.ben, 'sell', '1', '1')
        before = self.held('ben', EVR)
        self.end_term(self.company)
        purchase = Purchase.objects.get()
        # Ben had about 4% of the coins, so he may sell the company about 4% of what growth had, and no more.
        share = earnings.fair_shares(self.company)
        self.assertLess(share[self.ben.pk], earnings.LEAST_PURCHASE)
        self.assertEqual((purchase.settlement.seller, self.held('ben', EVR) - before), (self.ben, Decimal(purchase.evr_sats) / 10 ** 8))
        self.assertLess(purchase.evr_sats, to_sats('0.1'))
        self.assertEqual(self.held(self.company.vault.address, APPLES), Decimal(purchase.evr_sats) / 10 ** 8)
        self.assertEqual(OrderExecution.objects.filter(trading_pair=self.pair).count(), 4)
        self.assertGreater(self.company.growth_sats, 0)
        self.assertFalse(earnings.grow(self.company))

    def test_a_made_up_price_pays_a_cheat_no_more_than_their_part(self):
        """Known since PR 120: in the first week, accounts of one person traded three times more among themselves than everybody else, at 100 times the price, and sold to growth."""
        self.trade_a_lot(200)
        companies.vote(self.anna, self.company, '100', None)
        cheats = [self.ben, *(User.objects.create_user(name) for name in ('cara', 'dan'))]
        for one in cheats[1:]:
            self.wallet_for(one)
        for one in cheats:
            self.ledger[one.username, APPLES], self.ledger[one.username, EVR] = to_sats(2), to_sats(900)
        for round_ in range(9):
            seller, buyer = cheats[round_ % 3], cheats[(round_ + 1) % 3]
            self.offer(seller, 'sell', '100', '1')
            trade.trade(buyer, self.company, 'buy', '1')
        self.assertGreater(earnings.usual_price(self.company), 50)
        self.offer(self.ben, 'sell', '104', '1')
        self.look(self.company)
        self.end_term(self.company)
        paid = sum(one.evr_sats for one in Purchase.objects.all())
        held = sum(int(sats) for sats in self.company.company_terms.exclude(ended_at=None).first().held.values())
        theirs = sum(int(self.company.company_terms.exclude(ended_at=None).first().held.get(one.username, 0)) for one in cheats)
        # All three together had about 0.6% of the coins, so that is all they could take of what growth had.
        self.assertLessEqual(paid, (self.company.growth_sats + paid) * theirs // held + 3 * to_sats('0.03'))
        self.assertLess(paid, to_sats('0.2'))

    def test_coins_that_did_not_vote_count_for_the_dividend_and_growth_keeps_what_it_did_not_spend(self):
        self.trade_a_lot(200)
        companies.vote(self.anna, self.company, '100', None)
        term = self.end_term(self.company)
        self.assertEqual(term.result['growth_percent'], 20)
        kept = self.company.growth_sats
        self.assertGreater(kept, 0)
        self.trade_a_lot(100)
        self.end_term(self.company)
        self.assertGreater(self.company.growth_sats, kept)
        # Nobody wants growth any more, so it goes to the shareholders.
        companies.vote(self.anna, self.company, '0', None)
        kept = self.company.growth_sats
        term = self.end_term(self.company)
        self.assertEqual(self.company.growth_sats, 0)
        self.assertGreater(int(term.result['evr']['holder']), kept * 9 // 10)

    def test_coins_made_at_the_end_change_little(self):
        self.ledger['ben', APPLES] = to_sats(1000)
        self.trade_a_lot(200)
        for _once in range(9):
            self.look(self.company)
        self.add('ben', APPLES, to_sats(1_000_000_000))
        self.look(self.company)
        term = self.end_term(self.company)
        paid = {one.address: one.sats for one in term.payouts.filter(coin=EVR)}
        self.assertLess(paid['ben'] / sum(paid.values()), 0.56)

    def test_looks_from_before_the_update_count_the_same(self):
        Term.objects.update(looks=2, held={'staff': '300', 'anna': '100'})
        import_module('Exchange.migrations.0002_looks_as_parts').turn(apps, None)
        term = Term.objects.get()
        self.assertEqual(term.held, {'staff': str(rules.LOOK * 3 // 2), 'anna': str(rules.LOOK // 2)})
        self.assertEqual(term.seen, {'hands': '400', 'part': str(rules.LOOK * 2)})

    def test_tiny_trades_say_nothing_about_the_price(self):
        self.ledger['ben', APPLES] = to_sats(50)
        for seller, buyer in ((self.staff, self.anna), (self.ben, self.anna), (self.staff, self.ben)):
            self.offer(seller, 'sell', '1', '5')
            trade.trade(buyer, self.company, 'buy', '5')
        for _once in range(4):
            self.offer(self.staff, 'sell', '10', '0.01')
            trade.trade(self.anna, self.company, 'buy', '0.01')
        self.assertEqual(earnings.usual_price(self.company), 1)
        self.end_term(self.company)
        # From one earnings day to the next it rises by at most half.
        OrderExecution.objects.update(price=100)
        self.assertEqual(earnings.usual_price(self.company), Decimal('1.5'))

    def test_putting_small_pieces_together_ends(self):
        piece = Output('a', 0, self.company.vault.address, EVR, to_sats('0.01'))
        dust = Output('b', 0, self.company.vault.address, EVR, 546)
        with patch('Exchange.earnings.perform') as sent:
            with patch('Exchange.earnings.spendable_outputs', lambda *_args: [piece] * 50 + [dust] * 95):
                self.assertFalse(earnings.tidy(self.company))
            with patch('Exchange.earnings.spendable_outputs', lambda *_args: [piece] * 95 + [dust] * 95):
                self.assertTrue(earnings.tidy(self.company))
        sent.assert_called_once()

    def test_lunch_and_research(self):
        quib = self.grown()
        self.ledger['anna', APPLES] = to_sats(20)
        job = work.start(self.anna, self.company, quib.pk, Job.WORK)
        self.refuses('already doing that', work.start, self.anna, self.company, quib.pk, Job.WORK)
        self.refuses('price of lunch', work.buy_lunch, self.anna, job.pk, '3')
        work.buy_lunch(self.anna, job.pk, '10')
        self.refuses('already had lunch', work.buy_lunch, self.anna, job.pk, '10')
        self.assertEqual(self.held(self.company.vault.address, APPLES), 10)
        work.start(self.anna, self.company, quib.pk, Job.RESEARCH)
        self.assertEqual(Job.objects.filter(ended_at=None).get().kind, Job.RESEARCH)
        Job.objects.filter(ended_at=None).update(counted_at=timezone.now() - timedelta(days=20))
        Term.objects.update(started_at=timezone.now() - timedelta(days=20))
        self.assertGreater(work.researched(self.anna, self.company.term), 72 * 3600)
        # Gone from the wallet, gone from the job.
        self.ledger['anna', quib.asset] = 0
        self.look(self.company)
        self.assertFalse(Job.objects.filter(ended_at=None).exists())

    def test_the_last_earnings_day_closes_the_company(self):
        self.trade_a_lot()
        self.refuses('Only the founder', companies.close_down, self.anna, self.company)
        companies.close_down(self.staff, self.company)
        self.end_term(self.company)
        self.assertEqual((self.company.status, self.company.term, Payout.objects.filter(action=None).count()), ('closed', None, 0))
        self.assertIsNone(fees.company_of(self.pair))
        self.assertTrue(TradingPair.objects.get(pk=self.pair.pk).is_active)
        self.assertEqual(self.found().title, 'Apple Orchard')


class ControlTests(ExchangeCase):
    def setUp(self):
        super().setUp()
        self.ledger['staff', APPLES], self.ledger['anna', APPLES] = to_sats(1000), 0
        self.company = self.found()

    def give(self, amount, to='anna'):
        self.add('staff', APPLES, -to_sats(amount))
        self.add(to, APPLES, to_sats(amount))

    def take_over(self):
        self.give(700)
        self.look(self.company)
        self.end_term(self.company)

    def test_coming_close_and_taking_over_are_told_once_and_by_email(self):
        self.staff.email = 'staff@example.com'
        self.staff.save()
        EmailVerification.objects.update_or_create(user=self.staff, defaults={'is_verified': True})
        self.give(450, 'burn')
        self.give(300)
        self.look(self.company)
        self.look(self.company)
        self.assertIn('54.54% of the coins', Notice.objects.get(user=self.staff, key='most-1').text)
        self.assertEqual(Notice.objects.filter(user=self.staff).count(), 1)
        self.assertEqual((notices.send_mails(), notices.send_mails(), len(mail.outbox)), (1, 0, 1))
        self.assertIn('Apple Orchard', mail.outbox[0].subject)

    def test_close_to_half(self):
        self.ledger['ben', APPLES] = to_sats(200)
        self.give(750)
        self.ledger['staff', APPLES], self.ledger['anna', APPLES] = to_sats(300), to_sats(450)
        self.look(self.company)
        self.assertIn('With more than half', Notice.objects.get(user=self.staff, key='close-1').text)
        self.assertFalse(Notice.objects.filter(user=self.anna).exists())

    def test_the_majority_runs_the_company_but_does_not_get_the_coin(self):
        self.take_over()
        self.assertEqual((self.company.manager, self.company.founder), (self.anna, self.staff))
        self.assertTrue(Notice.objects.filter(user=self.staff, key='control-2').exists())
        self.refuses('Only whoever runs', companies.change, self.staff, self.company, '', TERMS)
        companies.change(self.anna, self.company, 'Better', {**TERMS, 'fee': '2'})
        self.company.refresh_from_db()
        self.assertEqual((self.company.terms['fee'], self.company.next_terms['fee']), ('1', '2'))
        self.end_term(self.company)
        self.assertEqual((self.company.terms['fee'], self.company.next_terms), ('2', {}))
        self.assertEqual(self.held('staff', 'APPLES!'), 1)
        self.refuses('Only whoever has the administrator token', companies.make_more, self.anna, self._reissuable(), '5', APPLES)
        # Selling brings the founder back.
        self.ledger['anna', APPLES] = 0
        self.look(self.company)
        self.end_term(self.company)
        self.assertEqual(self.company.manager, self.staff)

    def test_terms_of_somebody_who_lost_the_company_never_start(self):
        self.take_over()
        companies.change(self.anna, self.company, '', {**TERMS, 'fee': '0', 'days': '30'})
        self.ledger['anna', APPLES] = 0
        self.look(self.company)
        self.end_term(self.company)
        self.assertEqual((self.company.manager, self.company.terms, self.company.next_terms), (self.staff, TERMS, {}))
        self.assertLess(self.company.term.ends_at - timezone.now(), timedelta(days=8))

    def test_a_few_coins_do_not_run_a_company_whose_coins_lie_in_games(self):
        self.address('casino')
        self.ledger['casino', APPLES] = to_sats(5000)
        self.take_over()
        self.assertEqual((self.company.manager, self.company.largest['has_most']), (self.staff, False))

    def test_a_taken_over_company_cant_be_closed_to_start_again(self):
        """Known since PR 120: the founder closed a company that somebody else ran, and started a new one for the same coin."""
        self.take_over()
        self.refuses('Somebody else runs this company', companies.close_down, self.staff, self.company)
        # Giving it back does not hand the founder a way to close it while the majority still has the coins.
        companies.step_down(self.anna, self.company)
        self.company.refresh_from_db()
        self.refuses('more than half of the coins', companies.close_down, self.staff, self.company)
        self.assertEqual(Company.objects.get(pk=self.company.pk).status, Company.OPEN)

    def test_a_new_company_for_a_coin_that_is_mostly_somebody_elses_is_theirs_to_run(self):
        """Even if a company closed before somebody had half, starting again does not take it from them."""
        companies.close_down(self.staff, self.company)
        self.give(700)
        self.end_term(self.company)
        self.assertEqual(self.company.status, Company.CLOSED)
        again = self.found(title='Apple Orchard Again')
        self.assertEqual((again.founder, again.manager), (self.staff, self.anna))
        self.assertTrue(Notice.objects.filter(user=self.anna, company=again, key='control-1').exists())
        self.refuses('Somebody else runs this company', companies.close_down, self.staff, again)

    def test_the_founder_closes_a_company_nobody_else_has(self):
        self.give(300)
        self.look(self.company)
        companies.close_down(self.staff, self.company)
        self.assertEqual(Company.objects.get(pk=self.company.pk).status, Company.CLOSING)

    def _reissuable(self):
        self.reissuable.add(APPLES)
        return self.company

    def test_giving_the_company_back(self):
        self.take_over()
        self.refuses('Only somebody who took', companies.step_down, self.staff, self.company)
        companies.step_down(self.anna, self.company)
        self.look(self.company)
        self.end_term(self.company)
        self.assertEqual(self.company.manager, self.staff)
        companies.step_up(self.anna, self.company)
        self.look(self.company)
        self.end_term(self.company)
        self.assertEqual(self.company.manager, self.anna)

    def test_the_creator_can_hand_the_coin_over(self):
        self.refuses('Somebody else has the most', companies.hand_over, self.staff, self.company, 'anna', APPLES)
        self.take_over()
        self.refuses('Only the founder', companies.hand_over, self.anna, self.company, 'anna', APPLES)
        self.refuses('Type APPLES', companies.hand_over, self.staff, self.company, 'anna', 'yes')
        self.refuses('Somebody else has the most', companies.hand_over, self.staff, self.company, 'ben', APPLES)
        action = companies.hand_over(self.staff, self.company, 'anna', 'apples')
        self.company.refresh_from_db()
        self.assertEqual((self.company.founder, self.held('anna', 'APPLES!'), self.held('staff', 'APPLES!')), (self.anna, 1, 0))
        fail_action(action, 'gone')
        self.company.refresh_from_db()
        self.assertEqual((self.company.founder, self.company.manager, Handover.objects.count()), (self.staff, self.staff, 0))

    def test_a_new_owner_of_the_token_can_claim_the_company(self):
        self.refuses('Only whoever has the administrator token', companies.claim, self.ben, self.company)
        self.ledger['staff', 'APPLES!'], self.ledger['ben', 'APPLES!'] = 0, to_sats(1)
        self.client.force_login(self.ben)
        self.assertContains(self.client.get(reverse('exchange_run', args=[self.company.pk])), 'Become the founder')
        companies.claim(self.ben, self.company)
        self.company.refresh_from_db()
        self.assertEqual((self.company.founder, self.company.manager), (self.ben, self.ben))
        self.assertTrue(Notice.objects.filter(user=self.staff, is_urgent=True).exists())

    def test_making_more_tells_the_shareholders(self):
        self.give(100)
        # Its owner fixed the supply for good after the company started.
        self.reissuable.discard(APPLES)
        self.refuses('supply is fixed', companies.make_more, self.staff, self.company, '5', APPLES)
        self._reissuable()
        self.refuses('Type APPLES', companies.make_more, self.staff, self.company, '5', '')
        before = self.held('staff', APPLES)
        companies.make_more(self.staff, self.company, '500', APPLES)
        self.assertEqual((self.held('staff', APPLES) - before, self.supply[APPLES]), (500, 1500))
        self.assertIn('50% on top', Notice.objects.get(user=self.anna).text)
        self.assertFalse(Notice.objects.filter(user=self.staff, key__startswith='more').exists())
        self.refuses('being made right now', companies.make_more, self.staff, self.company, '5', APPLES)


class PageTests(ExchangeCase):
    def test_every_page_opens_for_everybody_who_may_see_it(self):
        self.client.force_login(self.anna)
        self.assertContains(self.client.get(reverse('exchange')), 'No company is open yet')
        self.client.logout()
        company = self.found()
        quib = self.grown()
        self.ledger['anna', APPLES] = to_sats(5000)
        self.offer(self.staff, 'sell', '2', '10')
        for user in (None, self.anna, self.staff):
            self.client.logout()
            if user:
                self.client.force_login(user)
            for name, args in (('exchange', []), ('exchange_how', []), ('exchange_company', [company.pk])):
                response = self.client.get(reverse(name, args=args))
                self.assertEqual(response.status_code, 200, name)
        self.client.force_login(self.anna)
        self.assertContains(self.client.get(reverse('exchange_company', args=[company.pk])), 'Work here')
        self.assertContains(self.client.get(reverse('exchange_basket'), {'evr': '10'}), 'Buy all of these')
        self.assertRedirects(self.client.get(reverse('exchange_run', args=[company.pk])), reverse('exchange_company', args=[company.pk]))
        self.assertContains(self.client.get(reverse('exchange_found')), 'You have no coin for this yet')
        self.assertContains(self.client.get(reverse('exchange_fall', args=[company.pk])), 'Nobody lends')
        self.client.post(reverse('exchange_job', args=[company.pk]), {'quib': quib.pk, 'kind': 'work'})
        page = self.client.get(reverse('exchange_company', args=[company.pk]))
        self.assertContains(page, 'Lunch for 10')
        trade.trade(self.anna, company, 'buy', '1')
        self.assertContains(self.client.get(reverse('exchange')), '2 test EVR')
        self.client.post(reverse('exchange_vote', args=[company.pk]), {'growth': '50', 'chief': quib.pk})
        self.assertEqual(company.ballots.get().growth_percent, 50)
        self.look(company)
        self.end_term(company)
        self.assertContains(self.client.get(reverse('exchange_run', args=[company.pk])), 'Give the company back')
        self.client.force_login(self.staff)
        self.assertContains(self.client.get(reverse('exchange_run', args=[company.pk])), 'Hand the coin over')
        self.assertContains(self.client.get(reverse('exchange')), 'was taken over')
        notice = Notice.objects.filter(user=self.staff, seen_at=None).first()
        self.client.post(reverse('exchange_notice', args=[notice.pk]))
        notice.refresh_from_db()
        self.assertTrue(notice.seen_at)
        self.client.force_login(self.anna)
        self.assertEqual(self.client.post(reverse('exchange_notice', args=[notice.pk])).status_code, 404)

    def test_handing_over_and_making_more_ask_for_the_password_each_time(self):
        company = self.found()
        self.client.force_login(self.staff)
        confirm_password_recently(self.client)
        for name in ('exchange_more', 'exchange_hand_over'):
            response = self.client.post(reverse(name, args=[company.pk]), {'amount': '1', 'typed': APPLES, 'address': 'anna'})
            self.assertTemplateUsed(response, 'site/confirm_password.html')

    def test_the_arcade_and_the_regular_job(self):
        company = self.found()
        self.client.force_login(self.anna)
        page = self.client.get(reverse('dec_poker_lobby'))
        self.assertContains(page, 'id="exchange-games"')
        Term.objects.filter(company=company).update(ends_at=timezone.now())
        out = StringIO()
        call_command('refresh_exchange', stdout=out)
        self.assertIn('1 companies are up to date, 0 emails sent, 0 problems', out.getvalue())
        self.assertEqual(company.term.number, 2)

    def test_other_copies_hear_about_companies_in_a_note_of_their_own(self):
        company = self.found()
        row = shared_games._own_companies('testnet')
        self.assertEqual(row, [['exchange', company.pk, 'Apple Orchard', APPLES, APPLES]])
        self.assertEqual(shared_games._kinds_of({'tags': [['t', shared_games.COMPANY_TOPIC]]}), [SharedGame.EXCHANGE])
        self.assertNotIn(SharedGame.EXCHANGE, shared_games._kinds_of({'tags': [['t', shared_games.TOPIC]]}))


class RulesTests(SimpleTestCase):
    def test_parts_never_add_up_to_more(self):
        parts = rules.share_out(1000, {'a': 1, 'b': 1, 'c': 1}, step=10)
        self.assertEqual(parts, {'a': 330, 'b': 330, 'c': 330})
        self.assertEqual((rules.share_out(0, {'a': 1}), rules.share_out(5, {})), ({}, {}))

    def test_seasons_follow_real_prices(self):
        self.assertEqual([rules.season([Decimal(one)]) for one in ('1.05', '0.95', '1.04')] + [rules.season([])], ['bull', 'bear', 'calm', 'calm'])

    def test_one_company_does_not_turn_the_season(self):
        self.assertEqual(rules.season([Decimal(1)] * 2 + [Decimal(100)]), 'calm')

    def test_a_lunch_nobody_priced_is_cheap(self):
        self.assertEqual([rules.suggested_lunch(price, units) for price, units in (
            (None, 0), (Decimal(1), 8), (Decimal(1), 0), (Decimal('0.0003'), 2), (Decimal('0.00000001'), 8))], ['1', '0.05', '1', '200', '1000000'])

    def test_a_clue_is_around_the_truth_and_stays_the_same(self):
        term = Term(pk=5)
        self.assertIsNone(rules.clue(term, 1, 3600, 1000))
        for hours, off in ((5, 60), (30, 30), (80, 10)):
            low, high = rules.clue(term, 1, hours * 3600, 100_000)
            self.assertTrue(low <= 100_000 <= high)
            self.assertEqual(high - low, 1000 * off)
            self.assertEqual((low, high), rules.clue(term, 1, hours * 3600, 100_000))
