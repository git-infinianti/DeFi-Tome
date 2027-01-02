"""A town's discretionary chest spending cannot raid the next 30 days of essentials.

The forecast is an upper estimate at today's configured guard and scout wage
rates and the current local price of meals for active civic caretakers. Both
are variable costs, so it is recalculated for each new discretionary decision.
Previously earned guard wages and promised certificate interest already have
separate accounts; voted tax budgets and town bond obligations are separate
from the chest and are not counted again or disturbed by this rule.

No money is moved or created by the forecast. The calculation uses only the
town's replayable state, not another town, external prices or network data.
"""
from fractions import Fraction
from math import ceil

from . import clock
from .models import BERRY, Resident
from .turn import Turn, plain

DAYS = 30


def forecast(turn):
    """Satoshi forecast, including a distinct amount available to spend."""
    chest = turn.balance('chest')
    if not turn.rules.get('reserve_policy'):
        return {'enabled': False, 'chest': chest, 'guard': 0, 'scout': 0, 'civic': 0,
                'meal_unknown': False, 'required': 0, 'shortfall': 0, 'discretionary': chest}
    from . import civic, market, runes
    # Protect the full configured guard wage budget, not just the lower payout
    # that would result from the current number of guards. Add a bound for the
    # rune boost of current guards; no known accrued wage is touched.
    guards = Resident.objects.filter(land=turn.land, status=Resident.HERE, job=Resident.GUARD)
    boost = max((runes.boost(turn, resident, runes.GUARD) for resident in guards), default=0)
    guard = ceil(chest * Fraction(turn.rules['wage_percent']) * DAYS / 100 * Fraction(100 + boost, 100))
    scout = ceil(chest * Fraction(turn.rules['scout_percent']) * DAYS * 24 / (100 * turn.rules['scout_hours']))
    caretakers = civic.on_duty(turn, Resident.NURSE).count() if turn.rules['town_quibs'] else 0
    meals, unknown = 0, False
    if caretakers:
        needed = civic.meal(turn) * caretakers
        price = market.town_price(turn.land, BERRY, needed)
        unknown = price is None
        if price is not None:
            # Earmarked civic funds already cover some meals. Only the portion
            # that will draw on the chest belongs in the chest forecast.
            meals = max(0, price * DAYS - turn.balance(civic.FUND))
    required = guard + scout + meals
    if unknown:
        # No credible local price with an active caretaker: keep the whole
        # chest available for essentials instead of asserting a free surplus.
        required = max(chest, required)
    return {'enabled': True, 'chest': chest, 'guard': guard, 'scout': scout, 'civic': meals,
            'meal_unknown': unknown, 'required': required, 'shortfall': max(0, required - chest),
            'discretionary': max(0, chest - required)}


def discretionary(turn):
    """What can leave the chest for a NEW non-essential commitment right now."""
    return forecast(turn)['discretionary'] if turn.rules.get('reserve_policy') else turn.balance('chest')


def shown(land):
    """Read-only forecast in local coin units, safe for the public town page."""
    data = forecast(Turn(land, None, clock.now(land)))
    return {key: plain(value) if type(value) is int else value for key, value in data.items()}
