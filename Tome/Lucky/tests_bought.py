"""Only chips bought with EVR can win the jackpot. Farmed or brought in, chips play as usual without a chance at it."""
import copy
from decimal import Decimal
from fractions import Fraction
from unittest.mock import patch

from django.test import SimpleTestCase

from Practice.actions import fail_action
from Practice.chain import EVR, to_sats

from . import bank, bought, play, proof
from .games import BY_SLUG
from .games.base import Result
from .models import Round, Seat
from .tests_bank import CHIP, BankTestCase


def hits_with_tickets(secret, word, number, tickets, odds):
    """A jackpot draw that every spin with at least one chance wins, and no other."""
    return tickets > 0


class RuleTests(SimpleTestCase):
    def test_a_spin_uses_bought_chips_first(self):
        self.assertEqual((bought.counted(10, 4), bought.counted(10, 40), bought.counted(10, 0), bought.counted(10, -1)), (4, 10, 0, 0))

    def test_what_comes_back_counts_in_the_same_share(self):
        # Half of a bet of 10 was bought, and it paid 30: 15 of that counts.
        self.assertEqual(bought.after_spin(5, 10, 5, 30), 15)
        self.assertEqual(bought.after_spin(5, 10, 5, 30, pays_chips=False), 0)
        self.assertEqual(bought.after_spin(50, 10, 10, 0), 40)
        self.assertEqual(bought.won_back(0, 0, 30), 0)

    def test_never_more_than_the_chips(self):
        self.assertEqual((bought.capped(50, 20), bought.capped(5, 20), bought.capped(-3, 20)), (20, 5, 0))

    def test_a_player_who_only_buys_keeps_every_chip_counted(self):
        balance = held = 1000
        for paid in (0, 30, 0, 0, 7, 12, 0, 50):
            counted = bought.counted(10, held)
            held = bought.after_spin(held, 10, counted, paid)
            balance += paid - 10
            self.assertEqual(held, balance)


class BoughtCase(BankTestCase):
    def setUp(self):
        super().setUp()
        self.house = self.open_house()
        self.units[CHIP] = 0

    def bring(self, chips, user=None):
        """Chips from a wallet, the way coins farmed in Quibloom or sent from a town come in."""
        user = user or self.anna
        self.ledger[user.username, CHIP] = self.ledger.get((user.username, CHIP), 0) + to_sats(chips)
        bank.bring(self.house, user, chips)
        self.confirm()

    def counts(self, user=None):
        seat = self.seat(self.house, user)
        return seat.balance_sats, seat.bought_sats


class CountingTests(BoughtCase):
    def test_only_a_purchase_counts_as_bought(self):
        self.give(self.house, 100)
        self.bring(40)
        self.assertEqual(self.counts(), (to_sats(140), to_sats(100)))
        self.check_books(self.house)

    def test_farmed_chips_have_no_chance_at_the_jackpot(self):
        self.give(self.house, 1000, self.ben)
        self.bring(100)
        self.house.refresh_from_db()
        self.assertEqual(play.jackpot(self.house), to_sats(8))
        with patch('Lucky.play.hits_jackpot', side_effect=hits_with_tickets):
            round = self.spin(self.house, 5, 'lucky-lanterns')[0]
        self.assertEqual((round.bought_sats, round.jackpot_sats), (0, None))
        self.house.refresh_from_db()
        self.assertEqual(self.house.till_sats, to_sats(8))
        self.check_books(self.house)

    def test_bought_chips_can_win_it(self):
        self.give(self.house, 1000)
        self.bring(100)
        with patch('Lucky.play.hits_jackpot', side_effect=hits_with_tickets) as hits:
            round = self.spin(self.house, 5, 'lucky-lanterns')[0]
        self.assertEqual(hits.call_args.args[3], to_sats(5))
        self.assertEqual((round.bought_sats, round.jackpot_sats), (to_sats(5), to_sats(8)))

    def test_a_bet_of_both_has_as_many_chances_as_bought_chips(self):
        self.give(self.house, 3)
        self.bring(100)
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(0))):
            round = self.spin(self.house, 10, 'lucky-lanterns')[0]
        self.assertEqual(round.bought_sats, to_sats(3))
        self.assertEqual(self.counts(), (to_sats(93), 0))

    def test_a_win_with_bought_chips_counts_as_bought(self):
        self.give(self.house, 4)
        self.bring(10)
        # Half of a bet of 8 is bought, and it pays 2 times the bet: half of the 16 counts as bought.
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(2))):
            round = self.spin(self.house, 8, 'lucky-lanterns')[0]
        self.assertEqual(round.bought_sats, to_sats(4))
        self.assertEqual(self.counts(), (to_sats(22), to_sats(8)))
        # All of a bet of 5 is bought, and it pays 3 times: all 15 count.
        with patch.object(BY_SLUG['lucky-lanterns'], 'play', return_value=Result(view={}, paid=Fraction(3))):
            self.spin(self.house, 5, 'lucky-lanterns')
        self.assertEqual(self.counts(), (to_sats(32), to_sats(18)))
        self.check_books(self.house)

    def test_chips_that_leave_take_the_others_first(self):
        self.give(self.house, 50)
        self.bring(50)
        # A round at a table that is lost.
        with patch.object(BY_SLUG['wheel'], 'play', return_value=Result(view={}, paid=Fraction(0))):
            self.spin(self.house, 30)
        self.assertEqual(self.counts(), (to_sats(70), to_sats(50)))
        with patch.object(BY_SLUG['wheel'], 'play', return_value=Result(view={}, paid=Fraction(0))):
            self.spin(self.house, 40)
        self.assertEqual(self.counts(), (to_sats(30), to_sats(30)))
        # Winning at a table brings no bought chips.
        with patch.object(BY_SLUG['wheel'], 'play', return_value=Result(view={}, paid=Fraction(2))):
            self.spin(self.house, 10)
        self.assertEqual(self.counts(), (to_sats(40), to_sats(30)))

    def test_never_more_bought_chips_than_chips(self):
        self.give(self.house, 20)
        seat = self.seat(self.house)
        seat.bought_sats = to_sats(500)
        seat.save()
        self.assertEqual(self.counts(), (to_sats(20), to_sats(20)))
        seat.balance_sats = to_sats(5)
        play.save(seat, 'balance_sats')
        self.assertEqual(Seat.objects.get(pk=seat.pk).bought_sats, to_sats(5))

    def test_a_machine_that_pays_another_coin_gives_no_bought_chips_back(self):
        self.give(self.house, 100)
        seat = self.seat(self.house)
        round = Round(seat=seat, bet_sats=to_sats(10), machine=None)
        with patch.object(Round, 'pays_chips', False):
            play._apply_bought(seat, round, to_sats(30))
        self.assertEqual((round.bought_sats, seat.bought_sats), (to_sats(10), to_sats(90)))


class PaymentTests(BoughtCase):
    def test_a_payment_takes_the_other_chips_first(self):
        self.give(self.house, 50)
        self.bring(50)
        transfer = bank.cash_out(self.house, self.anna, 60)
        self.assertEqual(self.counts(), (to_sats(40), to_sats(40)))
        self.assertEqual(transfer.proof['bought'], {'start': '0', 'end': '50'})
        self.assertEqual(self.seat(self.house).carried_bought_sats, to_sats(40))
        self.assertEqual(proof.bought_taken(transfer.proof), to_sats(10))

    def test_a_payment_that_failed_gives_its_bought_chips_back(self):
        self.give(self.house, 50)
        self.bring(50)
        transfer = bank.cash_out(self.house, self.anna, 60)
        fail_action(transfer.action, 'no')
        self.ledger['casino-pot1', CHIP] += to_sats(60)
        self.ledger['anna', CHIP] -= to_sats(60)
        seat = self.seat(self.house)
        self.assertEqual((seat.balance_sats, seat.bought_sats, seat.carried_bought_sats), (to_sats(100), to_sats(50), 0))
        self.check_books(self.house)
        again = bank.cash_out(self.house, self.anna, 60)
        self.assertTrue(proof.check_proof(again.proof)[0])

    def test_paying_out_evr_leaves_the_chips(self):
        self.give(self.house, 1000)
        with patch('Lucky.play.hits_jackpot', return_value=True), patch('Lucky.proof.hits_jackpot', return_value=True):
            self.spin(self.house, 1, 'lucky-lanterns')
            transfer = bank.cash_out(self.house, self.anna, coin=EVR)
        self.assertEqual(proof.bought_taken(transfer.proof), 0)
        self.assertEqual(self.counts()[1], self.counts()[0])


class ProofTests(BoughtCase):
    def played(self, tables=False):
        """Spins with bought and farmed chips. Without rounds at tables no bought chip is lost any other way, so the count is exact."""
        self.give(self.house, 100)
        self.bring(100)
        for _spin in range(12):
            self.spin(self.house, 5, 'lucky-lanterns')
            if tables:
                self.spin(self.house, 5)
        return bank.cash_out(self.house, self.anna, 5).proof

    def test_a_proof_tells_the_chances_of_each_spin(self):
        document = self.played(tables=True)
        is_right, findings = proof.check_proof(document)
        self.assertTrue(is_right, findings)
        self.assertIn('Jackpot chips', [label for label, _detail, _ok in findings])
        chances = [sats for book in document['books'] for _number, sats in book['bought']]
        self.assertEqual(sum(chances), sum(Round.objects.values_list('bought_sats', flat=True)))
        self.assertTrue(chances)

    def test_more_chances_than_were_bought_are_found_out(self):
        document = self.played()
        for change in (
            # No spin more than its bet, and no round that wasn't played.
            lambda fake: fake['books'][0]['bought'].__setitem__(0, [fake['books'][0]['bought'][0][0], to_sats(6)]),
            # Chances that were never bought.
            lambda fake: fake['bought'].update(end=str(Decimal(fake['bought']['end']) + 1)),
            lambda fake: fake['other'].__setitem__(0, {**fake['other'][0], 'kind': 'bring'}),
            lambda fake: fake['books'][0]['bought'].append([99, 1]),
        ):
            fake = copy.deepcopy(document)
            change(fake)
            self.assertFalse(proof.check_proof(fake)[0], change)

    def test_a_proof_from_before_the_rule_counts_every_chip(self):
        document = self.played()
        old = copy.deepcopy(document)
        old.pop('bought')
        for book in old['books']:
            book.pop('bought')
        # The secrets decide the same jackpots either way here, because none was hit.
        self.assertTrue(proof.check_proof(old)[0])
        with patch('Lucky.proof.hits_jackpot', side_effect=lambda secret, word, number, tickets, odds: tickets == to_sats(5)) as hits:
            proof.check_proof(old)
        self.assertTrue(all(call.args[3] == to_sats(5) for call in hits.call_args_list))

    def test_the_page_tells_how_many_chips_count(self):
        self.give(self.house, 30)
        self.bring(20)
        self.client.force_login(self.anna)
        from django.urls import reverse
        self.assertContains(self.client.get(reverse('lucky_coin', args=[self.house.pk])), '<strong>30</strong> of your 50 Chip were bought with')
        self.assertContains(self.client.get(reverse('lucky_cashier', args=[self.house.pk])), '30 of them were bought with')


class ShownTests(BoughtCase):
    def test_the_answer_of_a_spin_tells_its_chances(self):
        from .api import round_answer
        self.give(self.house, 1000)
        round, result = self.spin(self.house, 5, 'lucky-lanterns')
        self.assertEqual(round_answer(round, result)['bought'], '5')
        self.assertEqual(Decimal(round_answer(round, result)['bought']), Decimal(5))


class TableChanceTests(BoughtCase):
    played = ProofTests.played

    def test_a_table_round_has_no_chances(self):
        document = self.played(tables=True)
        fake = copy.deepcopy(document)
        table = next(number for number, one in enumerate(fake['books'][0]['rounds'], start=1) if one[0] == 'wheel')
        fake['books'][0]['bought'].append([table, 1])
        self.assertFalse(proof.check_proof(fake)[0])
