from fractions import Fraction
from math import ceil
from unittest.mock import patch

from Frontier import certificates, civic, clock, guilds, market, options, treasury_reserve, wharf
from Frontier.models import BERRY, COIN, Event
from Frontier.testing import SATS, TownCase
from Frontier.turn import take_turn


class TownReserveTests(TownCase):
    CHOSEN = {'reserve_policy': True, 'wage_percent': '5', 'scout_percent': '0', 'town_buys': '1'}

    def test_new_policy_and_historical_replay_default(self):
        self.assertTrue(options.read({})['reserve_policy'])
        self.assertFalse(options.from_json({})['reserve_policy'])

    def test_large_projected_wages_block_new_discretionary_spending(self):
        with take_turn(self.land) as turn:
            chest = turn.balance('chest')
            estimate = treasury_reserve.forecast(turn)
            self.assertEqual(estimate['required'], ceil(chest * Fraction(5 * 30, 100)))
            self.assertEqual(estimate['discretionary'], 0)
            self.assertEqual(guilds._budget(turn), 0)
            self.assertEqual(market.reward(turn, BERRY, 10 * SATS), 0)
            self.assertEqual(certificates._left(turn), 0)
        self.wait(clock.HOUR)
        self.assertFalse(Event.objects.filter(land=self.land, kind='town_bought').exists())
        # Essential base guard wages continue to be reserved despite the shortfall.
        player = self.player(coin=10)
        quib = self.quib(player)
        self.do(player, 'guard', resident=quib.pk)
        self.wait(clock.DAY)
        self.assertGreater(self.has('wages'), 0)

    def test_real_surplus_available_without_double_counting(self):
        town = self.open_land(wage_percent='0.1', scout_percent='0.01', scout_hours=4, town_buys=1)
        with take_turn(town) as turn:
            chest = turn.balance('chest')
            estimate = treasury_reserve.forecast(turn)
            self.assertEqual(estimate['guard'], ceil(chest * Fraction(3, 100)))
            self.assertEqual(estimate['scout'], ceil(chest * Fraction(18, 1000)))
            self.assertEqual(estimate['discretionary'], chest - estimate['required'])
            self.assertGreater(certificates._left(turn), 0)
        self.wait(clock.HOUR, land=town)
        self.assertTrue(Event.objects.filter(land=town, kind='town_bought').exists())
        self.assertEqual(treasury_reserve.shown(town)['enabled'], True)

    def test_current_civic_food_uses_local_price_less_earmarked_fund(self):
        town = self.open_land(town_quibs=True, civic_fund='1')
        with take_turn(town) as turn, patch.object(civic, 'on_duty') as duty, \
                patch.object(civic, 'meal', return_value=5 * SATS), patch.object(market, 'town_price') as price:
            duty.return_value.count.return_value = 2
            price.return_value = 1000 * SATS
            projected = treasury_reserve.forecast(turn)
            price.assert_called_once_with(town, BERRY, 10 * SATS)
            self.assertEqual(projected['civic'], max(0, 30 * 1000 * SATS - turn.balance(civic.FUND)))
            price.return_value = None
            projected = treasury_reserve.forecast(turn)
            self.assertTrue(projected['meal_unknown'])
            self.assertEqual(projected['discretionary'], 0)

    def test_historical_unprotected_town_keeps_existing_economy(self):
        town = self.open_land(reserve_policy=False)
        with take_turn(town) as turn:
            self.assertEqual(treasury_reserve.discretionary(turn), turn.balance('chest'))
            self.assertGreater(certificates._left(turn), 0)
        self.wait(clock.HOUR, land=town)
        self.assertTrue(Event.objects.filter(land=town, kind='town_bought').exists())

    def test_large_real_funding_scales_reserve_and_available_surplus(self):
        town = self.open_land(wage_percent='0.1', scout_percent='0.01', scout_hours=4)
        with take_turn(town) as turn:
            before = treasury_reserve.forecast(turn)
        data = {'shipment': 987654, 'unit': COIN, 'sats': before['chest'] * 9, 'txid': 'a' * 64}
        with take_turn(town, deed=('come_in', data)) as turn:
            wharf._come_in(turn, data)
        with take_turn(town) as turn:
            after = treasury_reserve.forecast(turn)
        self.assertEqual(after['chest'], before['chest'] * 10)
        self.assertAlmostEqual(after['required'], before['required'] * 10, delta=20)
        self.assertAlmostEqual(after['discretionary'], before['discretionary'] * 10, delta=20)
