"""Ways to take what is not theirs that people will try, across the parts of a town."""
from unittest.mock import patch

from django.test import Client
from django.urls import reverse

from Frontier import market, watch, wharf
from Frontier.clock import DAY, HOUR
from Frontier.models import COIN, CRYSTAL, GOODS, Loan
from Frontier.testing import SATS, TownCase
from Frontier.turn import TownError, take_turn


class PriceTests(TownCase):
    def trade(self, player, side, amount):
        return float(self.do(player, 'trade', good=CRYSTAL, side=side, amount=str(amount), least='0.00000001')['result']['get'])

    def pump(self, days):
        """Buy most of the crystals, let that price stand, and borrow all that the lodge gives. Returns what that made."""
        ann, before = self.player(coin=133_000), 133_000
        got = self.trade(ann, 'buy', 133_000)
        self.wait(days * DAY)
        most = int(market.in_stall(self.land, CRYSTAL) * 50 // 100 / SATS)
        self.do(ann, 'borrow', goods={CRYSTAL: str(most)}, amount=self.do(ann, 'loan_quote', goods={CRYSTAL: str(most)})['result']['most'])
        # What was sold goes to the loan first, so this is what a second account could do at best.
        borrowed = self.has(ann) / SATS
        self.do(ann, 'repay', loan=Loan.objects.get().pk, all=True)
        self.trade(ann, 'sell', got - most)
        return self.has(ann) / SATS + borrowed - before

    def test_pushing_up_a_price_for_an_hour_or_days_pays_nothing(self):
        self.assertLess(self.pump(1 / 24), 0)

    def test_nor_for_two_days(self):
        self.assertLess(self.pump(2), 0)

    def test_the_slow_price(self):
        ann = self.player(coin=100_000, crystal=100_000)
        self.trade(ann, 'buy', 100_000)
        self.wait(HOUR)
        self.assertLess(watch.safe_price(self.land, CRYSTAL), 0.26)
        self.wait(5 * DAY)
        self.assertLess(watch.safe_price(self.land, CRYSTAL), 0.4)
        self.trade(ann, 'sell', 100_000)
        self.wait(2 * HOUR)
        self.assertLessEqual(watch.safe_price(self.land, CRYSTAL), market.average(self.land, CRYSTAL))

    def test_a_rival_cant_push_a_good_loan_into_trouble_in_an_hour(self):
        ann, bob = self.player(crystal=60_000), self.player(coin=20_000, crystal=40_000)
        loan = self.do(ann, 'borrow', goods={CRYSTAL: '60000'}, amount='7400')['result']['loan']
        self.wait(DAY)
        self.trade(bob, 'sell', 40_000)
        self.wait(HOUR)
        with self.assertRaisesMessage(TownError, 'not in trouble'):
            self.do(bob, 'pay_off', loan=loan, amount='5000')
        self.wait(DAY)
        self.do(bob, 'pay_off', loan=loan, amount='5000')

    def test_many_trades_stay_short(self):
        ann = self.player(coin=10_000)
        for _ in range(60):
            self.trade(ann, 'buy', 10)
            self.time += 120
        before = market.average(self.land, CRYSTAL, over=DAY)
        stall = market.Stall.objects.get(land=self.land, good=CRYSTAL)
        self.assertLess(len(stall.samples), 45)
        self.assertAlmostEqual(float(before), float(market.average(self.land, CRYSTAL)), places=2)

    def test_three_friends_cant_take_the_bonds_of_honest_scouts(self):
        honest, friends = [self.player(coin=10) for _ in range(2)], [self.player(coin=10) for _ in range(3)]
        self.wait(4 * HOUR - self.time % (4 * HOUR) + 60)
        for player, times in [(one, 1) for one in honest] + [(one, 1.14) for one in friends]:
            prices = {good: str(round(float(market.average(self.land, good)) * (times if good == CRYSTAL else 1), 6)) for good in GOODS}
            self.do(player, 'scout', resident=self.quib(player).pk, prices=prices)
        self.wait(4 * HOUR)
        self.assertEqual([self.has(one) >= 10 * SATS for one in honest], [True, True])


class ClockTests(TownCase):
    def test_a_clock_that_is_behind_keeps_the_order(self):
        ann = self.player(coin=100)
        self.do(ann, 'save', amount='10')
        self.time -= 45
        self.give(ann, coin=5)
        self.time += DAY
        with take_turn(self.land, ann) as turn:
            document, _last = wharf._statement(turn, self.land.wares[COIN], SATS, 'address')
        self.assertTrue(wharf.check_statement(document)[0])

    def test_visitors_share_a_look(self):
        browser, url = Client(), reverse('frontier_state', args=[self.land.pk])
        self.assertTrue(browser.get(url).json()['ok'])
        with patch('Frontier.play.look') as look:
            self.assertTrue(browser.get(url).json()['ok'])
        look.assert_not_called()
