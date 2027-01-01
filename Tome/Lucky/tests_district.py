"""A casino as the night district of a town: one coin, coins straight between the two, rent, and no bets on a loan.

The network is the small ledger of Quibloom's tests, which the town and the casino share.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.urls import reverse
from django.utils import timezone

from Frontier import night, wharf
from Frontier.models import COIN, Loan, Settler, Shipment
from Frontier.tests.network import NetworkCase
from Frontier.tests.test_open import MIXED
from Frontier.turn import take_turn
from Chain.actions import fail_action
from Chain.chain import EVR, ChainError, to_sats
from Chain.models import ChainAction
from Media.asset_metadata import StorageUnavailable
from Quibloom.test_coin import APPLES, CID

from . import bank, district, play
from .models import District, Entry, House, Transfer
from .tests_bank import BankTestCase


class DistrictCase(BankTestCase, NetworkCase):
    """Harbour Town pays in apples, and so does the casino Night Garden, whose bank staff filled from a wallet. It waits, paused,
    until it joins the town."""

    opens_as_if_in_town = False

    def setUp(self):
        super().setUp()
        self.land = self.open_town(wares=MIXED)
        self.give_wallet(self.staff, self.land, COIN, 3000)
        self.house = self.open_house(House.FROM_WALLET, coin=APPLES, deposit='2000')
        self.enterContext(patch('Lucky.district.store_asset_metadata', self.store))

    def confirm(self):
        ChainAction.objects.filter(status='sent').update(status='confirmed')
        bank.settle()
        wharf.settle()

    def join(self, rent='1'):
        return district.join(self.staff, self.house, self.land, rent)

    def in_town(self, user=None, unit=COIN):
        return NetworkCase.in_town(self, self.land, user or self.anna, unit)

    def chips(self, user=None):
        return self.seat(self.house, user).balance_sats


class JoiningTests(DistrictCase):
    def test_a_casino_joins_a_town_of_the_same_coin(self):
        self.assertEqual(district.candidates(self.house), [self.land])
        joined = self.join()
        self.assertEqual((joined.land, joined.rent_percent, district.of_land(self.land)), (self.land, Decimal('1'), joined))
        self.assertTrue(night.is_open(self.land))
        self.assertEqual(self.land.night.name, 'Night Garden')
        self.assertEqual(district.candidates(self.house), [])

    def test_the_coin_has_to_be_the_same(self):
        other = self.open_house(title='Chip Palace')
        self.assertIn('A night district uses the coin of its town', district.why_not(other, self.land))
        with self.assertRaisesMessage(ChainError, 'coin of its town'):
            district.join(self.staff, other, self.land, '1')

    def test_one_district_a_town(self):
        self.join()
        self.give_wallet(self.staff, self.land, COIN, 500)
        second = self.open_house(House.FROM_WALLET, title='Second Garden', coin=APPLES, deposit='500')
        with self.assertRaisesMessage(ChainError, 'already has a night district'):
            district.join(self.staff, second, self.land, '1')

    def test_the_rent_has_limits(self):
        for typed in ('-1', '6', 'x', '0.001'):
            with self.assertRaises(ChainError):
                self.join(typed)

    def test_leaving_and_coming_back(self):
        joined = self.join()
        district.leave(joined)
        self.assertIsNone(district.of_house(self.house))
        self.assertFalse(night.is_open(self.land))
        with self.assertRaisesMessage(ChainError, 'not the night district'):
            district.to_seat(self.house, self.anna, '1')
        again = self.join('2')
        self.assertEqual((again.pk, again.rent_percent, again.is_open), (joined.pk, Decimal('2'), True))


    def test_only_a_town_opens_a_casino(self):
        self.assertEqual(self.house.status, House.STATUS_PAUSED)
        with self.assertRaisesMessage(ChainError, 'in none'):
            bank.buy(self.house, self.anna, 10)
        with self.assertRaisesMessage(ChainError, 'Join it to a town'):
            bank.set_paused(self.house, False)
        self.join()
        self.house.refresh_from_db()
        self.assertEqual(self.house.status, House.STATUS_OPEN)
        self.give(self.house, 100)
        # Paused in its town, it says only that it is paused, and opens again.
        bank.set_paused(self.house, True)
        with self.assertRaisesMessage(play.LuckyError, 'This casino is paused'):
            self.spin(self.house)
        bank.set_paused(self.house, False)
        self.spin(self.house, bet=1)

    def test_a_casino_that_leaves_its_town_finishes_what_runs_and_pays_out(self):
        joined = self.join()
        self.give(self.house, 100)
        while True:
            open_round, _result = self.spin(self.house, 1, 'blackjack')
            if not open_round.is_done:
                break
        district.leave(joined)
        self.house.refresh_from_db()
        self.assertEqual(self.house.status, House.STATUS_PAUSED)
        with self.assertRaisesMessage(play.LuckyError, 'in none'):
            self.spin(self.house, bet=1)
        with self.assertRaisesMessage(ChainError, 'in none'):
            bank.buy(self.house, self.anna, 10)
        # The open round goes on to its end, and everything comes out.
        play.move(self.house, self.seat(self.house), open_round.pk, 1, 'double')
        open_round.refresh_from_db()
        self.assertTrue(open_round.is_done)
        bank.cash_out(self.house, self.anna)
        self.confirm()
        self.assertEqual(self.chips(), 0)
        self.check_books(self.house)


    def test_the_update_pauses_each_open_casino_in_no_town(self):
        from importlib import import_module

        from django.apps import apps
        self.join()
        self.as_if_in_town(self.open_house(title='Chip Palace'))
        import_module('Lucky.migrations.0007_casinos_in_towns').pause_those_without_a_town(apps, None)
        self.assertEqual(dict(House.objects.values_list('title', 'status')), {'Night Garden': 'open', 'Chip Palace': 'paused'})


class MovingTests(DistrictCase):
    def setUp(self):
        super().setUp()
        self.join()
        self.arrive(self.anna, self.land, COIN, 40)
        self.ledger['anna', EVR] = to_sats(5)
        self.payers.clear()

    def test_coins_go_from_town_to_the_seat_without_the_wallet(self):
        shipment = district.to_seat(self.house, self.anna, '12.5')
        self.assertEqual((shipment.kind, self.in_town()), (Shipment.OUT, Decimal('27.5')))
        self.assertEqual(self.held('anna', APPLES), 0)
        self.assertEqual(self.chips(), 0)
        self.confirm()
        self.assertEqual(self.chips(), to_sats('12.5'))
        # Brought, never bought: no EVR was paid for them, so they can't win the jackpot.
        transfer = Transfer.objects.get(action=shipment.action)
        self.assertEqual((transfer.kind, transfer.evr), (Transfer.KIND_BRING, 0))
        self.assertEqual(self.seat(self.house).entries.get().kind, Entry.KIND_BRING)
        self.assertEqual(self.seat(self.house).bought_sats, 0)
        self.assertEqual(self.payers, ['anna'])
        self.check_books(self.house)
        self.check_books_town()

    def test_and_back_into_town(self):
        district.to_seat(self.house, self.anna, '20')
        self.confirm()
        self.spin(self.house, bet=1)
        self.confirm()
        left = self.chips()
        transfer = district.to_town(self.house, self.anna)
        self.assertEqual((transfer.kind, self.chips()), (Transfer.KIND_CASH_OUT, 0))
        self.assertEqual(self.signed[transfer.action.txid].moves[0][1], self.land.pot.address)
        self.confirm()
        self.assertEqual(self.in_town(), Decimal(20) + Decimal(left) / 10 ** 8)
        self.assertEqual(self.held('anna', APPLES), 0)
        self.check_books(self.house)
        self.check_books_town()

    def test_a_payment_that_fails_gives_everything_back(self):
        shipment = district.to_seat(self.house, self.anna, '10')
        fail_action(shipment.action, 'no')
        self.confirm()
        self.assertEqual((self.in_town(), self.chips()), (Decimal(40), 0))
        district.to_seat(self.house, self.anna, '10')
        self.confirm()
        transfer = district.to_town(self.house, self.anna)
        fail_action(transfer.action, 'no')
        self.confirm()
        self.assertEqual((self.in_town(), self.chips()), (Decimal(30), to_sats(10)))

    def test_a_guarded_town_sends_only_to_the_player(self):
        type(self.land).objects.filter(pk=self.land.pk).update(pot_script='00')
        with self.assertRaisesMessage(ChainError, 'guarded town'):
            district.to_seat(self.house, self.anna, '5')

    def test_only_chips_and_town_goods_go_into_town(self):
        with self.assertRaisesMessage(ChainError, 'Only chips and the goods of the town'):
            district.to_town(self.house, self.anna, '1', coin=EVR)

    def check_books_town(self):
        NetworkCase.check_books(self, self.land)


class GoodsTests(DistrictCase):
    def test_a_machine_that_pays_a_good_of_the_town_goes_by_its_market(self):
        from fractions import Fraction
        from Frontier.tests.network import GEMS
        from . import refill
        self.assertIsNone(district.town_price(self.house, GEMS))
        self.join()
        with patch('Frontier.market.average', lambda land, good: Fraction(1, 4) if good == 'crystal' else None):
            self.assertEqual(district.town_price(self.house, GEMS), Decimal(4))
            self.assertEqual(refill.rate_for(self.house, GEMS), Decimal('3.92'))
            self.assertIsNone(district.town_price(self.house, APPLES))


class LoanTests(DistrictCase):
    def setUp(self):
        super().setUp()
        self.join()
        self.arrive(self.anna, self.land, COIN, 40)
        self.ledger['anna', EVR] = to_sats(5)
        district.to_seat(self.house, self.anna, '20')
        self.confirm()

    def borrow(self):
        settler = Settler.objects.get(land=self.land, user=self.anna)
        with take_turn(self.land, settler) as turn:
            return Loan.objects.create(land=self.land, settler=settler, began=turn.now)

    def test_no_bets_no_chips_and_no_buy_in_while_a_loan_runs(self):
        loan = self.borrow()
        with self.assertRaisesMessage(play.LuckyError, 'loan running in Harbour Town'):
            self.spin(self.house, bet=1)
        with self.assertRaisesMessage(ChainError, 'loan running'):
            district.to_seat(self.house, self.anna, '5')
        self.give_wallet(self.anna, self.land, COIN, 5)
        with self.assertRaisesMessage(ChainError, 'loan running'):
            bank.bring(self.house, self.anna, '5')
        # What is at the seat can always go home, to pay the loan.
        district.to_town(self.house, self.anna, '5')
        loan.status = Loan.PAID
        loan.save()
        self.confirm()
        self.spin(self.house, bet=1)

    def test_the_loan_of_somebody_else_counts_for_nothing(self):
        self.arrive(self.ben, self.land, COIN, 1)
        Loan.objects.create(land=self.land, settler=Settler.objects.get(land=self.land, user=self.ben))
        self.spin(self.house, bet=1)


class RentTests(DistrictCase):
    def setUp(self):
        super().setUp()
        self.joined = self.join('1')
        self.arrive(self.anna, self.land, COIN, 100)
        self.ledger['anna', EVR] = to_sats(5)
        district.to_seat(self.house, self.anna, '50')
        self.confirm()
        for _round in range(10):
            self.spin(self.house, bet=1)
        self.payers.clear()

    def test_the_bank_pays_a_part_of_the_bets_to_the_town(self):
        chest, bank_before = self.in_town('chest'), House.objects.get(pk=self.house.pk).bank_sats
        self.assertEqual(district.rent_due(self.joined)[0], to_sats('0.1'))
        action = district.pay_rent(self.house)
        self.assertEqual(House.objects.get(pk=self.house.pk).bank_sats, bank_before - to_sats('0.1'))
        # The admin who joined the casino to the town pays the network fee.
        self.assertEqual(self.payers, ['staff'])
        self.assertEqual(self.in_town(night.JAR), 0)
        self.confirm()
        self.assertEqual(self.in_town('dues:night'), Decimal('0.03'))
        self.assertEqual(self.in_town(night.JAR), Decimal('0.05'))
        self.assertEqual(self.in_town('chest') - chest, Decimal('0.02'))
        self.assertEqual(Transfer.objects.get(action=action).kind, Transfer.KIND_RENT)
        # Proof of game: the payment carries which rounds it is for, and the bets from which it follows.
        statement = self.stored[-1]
        *_rest, message, _expires = list(self.signed.values())[-1].moves[0]
        self.assertEqual((message, Transfer.objects.get(action=action).proof['statement'], Shipment.objects.get(action=action).statement_cid), (CID,) * 3)
        self.assertEqual((statement['night_rent'], statement['to'], statement['rent_percent']), (district.RENT_STATEMENT, self.land.pot.address, '1'))
        self.assertEqual((len(statement['rounds']), statement['bets'], statement['due'], statement['paid']), (10, '10', '0.1', '0.1'))
        self.assertEqual((statement['owed_before'], statement['owed_after']), ('0', '0'))
        self.assertEqual([number for number, _bet in statement['rounds']], sorted(number for number, _bet in statement['rounds']))
        self.check_books(self.house)
        NetworkCase.check_books(self, self.land)
        # Once a day, and only for new bets.
        self.assertIsNone(district.pay_rent(self.house))
        self.assertEqual(district.rent_due(District.objects.get(pk=self.joined.pk))[0], 0)

    def test_rent_waits_a_day(self):
        district.pay_rent(self.house)
        self.confirm()
        self.spin(self.house, bet=1)
        self.assertIsNone(district.pay_rent(self.house))
        Transfer.objects.filter(kind=Transfer.KIND_RENT).update(created_at=timezone.now() - timedelta(days=1, seconds=1))
        self.assertIsNotNone(district.pay_rent(self.house))

    def test_rent_that_fails_is_paid_the_next_time(self):
        bank_before = House.objects.get(pk=self.house.pk).bank_sats
        action = district.pay_rent(self.house)
        fail_action(action, 'no')
        self.assertEqual(House.objects.get(pk=self.house.pk).bank_sats, bank_before)
        self.assertEqual(district.rent_due(District.objects.get(pk=self.joined.pk))[0], to_sats('0.1'))
        self.assertIsNotNone(district.pay_rent(self.house))

    def test_no_rent_without_file_storage(self):
        """A rent without its proof is not paid. The next run pays it, for the same rounds."""
        with patch('Lucky.district.store_asset_metadata', side_effect=StorageUnavailable('off')):
            self.assertIsNone(district.pay_rent(self.house))
        self.assertEqual(district.rent_due(District.objects.get(pk=self.joined.pk))[0], to_sats('0.1'))
        self.assertIsNotNone(district.pay_rent(self.house))

    def test_no_rent_without_a_district_or_at_zero(self):
        district.set_rent(self.joined, '0')
        self.assertIsNone(district.pay_rent(self.house))
        district.set_rent(self.joined, '1')
        district.leave(self.joined)
        self.assertIsNone(district.pay_rent(self.house))


PASSWORD = 'a long password'


class PageTests(DistrictCase):
    """Through the pages, as a player and an admin would."""

    def setUp(self):
        super().setUp()
        for user in (self.anna, self.staff):
            user.set_password(PASSWORD)
            user.save()
        self.ledger['anna', EVR] = to_sats(5)

    def post(self, name, data, user):
        self.client.force_login(user)
        return self.client.post(reverse(name, args=[self.house.pk]), {'confirm_password': PASSWORD, **data}, follow=True)

    def test_an_admin_joins_the_casino_to_the_town(self):
        self.client.force_login(self.staff)
        page = self.client.get(reverse('lucky_manage_district', args=[self.house.pk]))
        self.assertContains(page, 'Harbour Town')
        self.assertContains(page, 'Make it the night district')
        self.assertContains(self.post('lucky_district_join', {'land': self.land.pk, 'rent': '0.75'}, self.staff), 'is now the night district of Harbour Town')
        self.assertEqual(district.of_house(self.house).rent_percent, Decimal('0.75'))
        self.assertContains(self.post('lucky_district_rent', {'rent': '1.5'}, self.staff), 'The rent is now 1.5 percent')
        self.assertContains(self.post('lucky_district_leave', {}, self.staff), 'is no longer the night district')
        self.assertIsNone(district.of_house(self.house))

    def test_players_can_not_manage_it(self):
        self.client.force_login(self.anna)
        self.assertRedirects(self.client.get(reverse('lucky_manage_district', args=[self.house.pk])), reverse('dec_poker_lobby'), fetch_redirect_response=False)

    def test_a_player_moves_coins_both_ways(self):
        self.join()
        self.arrive(self.anna, self.land, COIN, 30)
        self.client.force_login(self.anna)
        page = self.client.get(reverse('lucky_district', args=[self.house.pk]))
        self.assertContains(page, 'Night district of Harbour Town')
        self.assertContains(page, 'You have <strong>30</strong>', html=False)
        self.assertContains(self.post('lucky_district_to_seat', {'amount': '12'}, self.anna), 'is on its way to your seat')
        self.confirm()
        self.assertEqual(self.chips(), to_sats(12))
        self.assertContains(self.post('lucky_district_to_town', {'amount': '2', 'coin': APPLES}, self.anna), 'is on its way into town')
        self.confirm()
        self.assertEqual((self.chips(), self.in_town()), (to_sats(10), Decimal(20)))
        # The town shows the way there, and the casino the way back.
        self.assertContains(self.client.get(reverse('frontier_wharf', args=[self.land.pk])), 'Night district: Night Garden')
        self.assertContains(self.client.get(reverse('lucky_cashier', args=[self.house.pk])), reverse('lucky_district', args=[self.house.pk]))

    def test_the_town_in_the_arcade_leads_to_its_night_district(self):
        self.client.force_login(self.anna)
        self.assertNotContains(self.client.get(reverse('dec_poker_lobby')), reverse('lucky_district', args=[self.house.pk]))
        self.join()
        page = self.client.get(reverse('dec_poker_lobby'))
        self.assertContains(page, 'Night Garden is its night district')
        self.assertContains(page, reverse('lucky_district', args=[self.house.pk]))
        self.assertNotContains(page, 'cabinet-lucky')
        # From the casino, the way back leads to the town.
        page = self.client.get(reverse('lucky', args=[self.house.pk]))
        self.assertContains(page, f'href="{reverse("frontier", args=[self.land.pk])}">← Harbour Town')
        district.leave(district.of_house(self.house))
        self.assertContains(self.client.get(reverse('lucky', args=[self.house.pk])), 'only opens as the night district of a town')

    def test_without_a_district_the_page_sends_players_back(self):
        self.client.force_login(self.anna)
        self.assertRedirects(self.client.get(reverse('lucky_district', args=[self.house.pk])), reverse('lucky', args=[self.house.pk]), fetch_redirect_response=False)
