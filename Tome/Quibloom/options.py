"""What an admin chooses when creating a game.

An admin can change an option later, like a central bank changes its rates (rule_changes.py): every change is written in
the money record first, and proofs check each reward with the rules it was earned under. An option marked fixed only
decides how a game starts, so changing it later would mean nothing.

Defaults are those of Quibloom 0.6.0, for a coin of which a player earns about a hundred a day.
Amounts of the coin or of EVR are Decimal in Python and strings in the database.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from . import rules

COIN, EVR, WHOLE, PERCENT, YES_NO, CHOICE = 'coin', 'evr', 'whole', 'percent', 'yes_no', 'choice'
# What upkeep is paid in, stored next to the options. Games from before it was EVR have no such key.
UPKEEP_IN = 'upkeep_in'
# The network refuses to send a tiny amount of EVR.
LEAST_EVR = Decimal('0.001')


@dataclass(frozen=True)
class Option:
    key: str
    group: str
    label: str
    kind: str
    default: object
    low: object = 0
    high: object = 1_000_000
    help: str = ''
    # For games from before there was this option, when that is not the default.
    missing: object = None
    # Decimal places of a percentage. One that has them is a Decimal, like an amount.
    places: int = 0
    # What can be chosen: value -> how it is called.
    choices: tuple = ()
    # It only decides how a game or town starts, so an admin can't change it later.
    fixed: bool = False

    @property
    def is_decimal(self):
        return self.kind in (COIN, EVR) or self.places > 0


REWARDS, POWER, DAMPING, SHOP, PET, QUIBS, UPKEEP, INTEREST, FAMILIES = (
    'Rewards', 'Earning power', 'Damping', 'Shop', 'Pet', 'Quibs', 'Upkeep', 'Interest', 'Families and retirement',
)
# Level -> the least and the most that its quibs earn, in percent of the rewards.
POWERS = {
    'common': (50, 70), 'uncommon': (60, 110), 'rare': (100, 200), 'epic': (150, 300), 'ultra': (250, 500),
}
POWER_LABELS = {
    'common': 'A common quib', 'uncommon': 'An uncommon quib', 'rare': 'A rare quib', 'epic': 'An epic quib',
    'ultra': 'An ultra rare quib',
}

OPTIONS = (
    Option('care_per_hour', REWARDS, 'Good care, per hour', COIN, Decimal(2),
           help='All of it while the four needs average 100, half at 50, and nothing below 40.'),
    Option('care_hours', REWARDS, 'Hours that care earns after the last time', WHOLE, 4, 1, 24, missing=0,
           help='Counted from when the player last fed, cleaned or played with their quib. After that it earns nothing until they do so again.'),
    Option('per_catch', REWARDS, 'Each light caught in a round', COIN, Decimal(1),
           help='A golden light counts as three.'),
    Option('catches_per_day', REWARDS, 'Lights that count per player and day', WHOLE, 200, 0, 100_000,
           help='Catches above this are for fun only.'),
    Option('grown_bonus', REWARDS, 'When a baby grows up after good care', COIN, Decimal(100)),
    Option('min_collect', REWARDS, 'Smallest amount to collect', COIN, Decimal(10), Decimal('0.00000001')),
    *(Option(f'power_{side}_{level}', POWER, f'{POWER_LABELS[level]} earns at {text}', PERCENT, POWERS[level][n], 1, 1000, missing=100)
      for level in POWERS for n, (side, text) in enumerate((('low', 'least'), ('high', 'most')))),
    Option('damp_after', DAMPING, 'Earned per player and day before rewards go down', COIN, Decimal(50), Decimal('0.00000001'),
           missing=Decimal(0), help='Counted before the earning power of the quib. Each time that a player earned so much, rewards take another step down. They start over at midnight UTC.'),
    Option('damp_percent', DAMPING, 'How much less each step pays', PERCENT, 20, 0, 100, missing=0,
           help='With 20, rewards pay 100%, then 80%, then 64%, and so on. 0 turns this off.'),
    Option('fund_days', DAMPING, 'Slow rewards when the fund lasts fewer days than', WHOLE, 7, 1, 365, missing=0,
           help='All rewards then shrink together, by as much as it takes to last that long.'),
    *(Option(f'price_{item}', SHOP, rules.ITEMS[item][0], COIN, Decimal(price), Decimal('0.00000001'),
             help=rules.ITEMS[item][1]) for item, price in rules.PRICES.items()),
    Option('burn_percent', SHOP, 'Part of each purchase that is destroyed', PERCENT, Decimal(0), 0, 100, places=2,
           help='The rest goes back to the reward fund. With 0, all of it does.'),
    Option('daily_gift', PET, 'Free drops and a cloth every day', YES_NO, True),
    Option('needs_speed', PET, 'How fast needs drop', PERCENT, 100, 25, 400, help='100 is the normal speed.'),
    Option('grow_hours', PET, 'Hours until a baby grows up', WHOLE, 72, 1, 720),
    Option('leave_hours', PET, 'Hours of neglect before a pet leaves', WHOLE, 24, 2, 240,
           help='The clock runs while two or more needs are empty. The pet then leaves for good, and its asset is destroyed.'),
    Option('chance_uncommon', QUIBS, 'Chance of an uncommon quib', PERCENT, 25, 0, 100,
           help='All other quibs are common. How rare a quib is decides its look and what it can earn.'),
    Option('chance_rare', QUIBS, 'Chance of a rare quib', PERCENT, 13, 0, 100),
    Option('chance_epic', QUIBS, 'Chance of an epic quib', PERCENT, 6, 0, 100),
    Option('chance_ultra', QUIBS, 'Chance of an ultra rare quib', PERCENT, 1, 0, 100),
    *(Option(f'upkeep_{period}', UPKEEP, label, EVR, Decimal(price), help=text, missing=Decimal(0))
      for period, label, price, text in (
          ('day', 'To keep a quib for a day', '0.1', '0 means that this is not offered.'),
          ('week', 'For a week', '0.6', ''), ('month', 'For 30 days', '2.2', ''), ('year', 'For 365 days', '24', ''),
      )),
    *(Option(f'upkeep_coin_{period}', UPKEEP, f'On top of that, {label}', COIN, Decimal(price), missing=Decimal(0), help=text)
      for period, label, price, text in (
          ('day', 'for a day', '10', 'In the coin of the game, paid together with the EVR. 0 means EVR only.'),
          ('week', 'for a week', '60', ''), ('month', 'for 30 days', '220', ''), ('year', 'for 365 days', '2400', ''),
      )),
    Option('upkeep_burn_percent', UPKEEP, 'Part of the upkeep in the coin that is destroyed', PERCENT, Decimal(25), 0, 100, places=2,
           missing=Decimal(0), help='Destroyed for good, to make up for coins that are made. The rest goes to the reward fund.'),
    Option('upkeep_first_days', UPKEEP, 'Days included with a new quib', WHOLE, 3, 0, 30, help='Counted from when it hatches.'),
    Option('upkeep_grace_days', UPKEEP, 'Days to pay late', WHOLE, 3, 1, 30,
           help='A quib that is still not paid for after these leaves for good, and its asset is destroyed.'),
    *(Option(f'interest_{kind}_{days}', INTEREST, f'{name}, {when}', PERCENT, Decimal(rate), 0, 100, places=2)
      for kind, name in (('evr', 'EVR a year'), ('coin', 'Coin of the game a year'))
      for days, when, rate in (
          (0, 'from the start', '4.5'), (90, 'after 90 days of good care', '5.2'),
          (180, 'after 180 days', '6'), (365, 'after 365 days', '7.5'),
      )),
    # Games from before there were families have none, and no retirement: their rules stay as they were opened.
    Option('families', FAMILIES, 'Two grown quibs can have an egg', YES_NO, True, missing=False,
           help='Both parents are named in the metadata of the egg. See families.py.'),
    Option('family_evr', FAMILIES, 'An egg costs, in EVR', EVR, Decimal(15), Decimal('0.001'), missing=Decimal(0),
           help='Goes to the interest fund, like upkeep. On top of it Evrmore destroys 5 EVR for making the asset.'),
    Option('family_coin', FAMILIES, 'And in the coin of the game', COIN, Decimal(1000), missing=Decimal(0),
           help='Part of it is destroyed, the rest goes to the reward fund.'),
    Option('family_burn_percent', FAMILIES, 'Part of the coin that is destroyed', PERCENT, Decimal(50), 0, 100, places=2,
           missing=Decimal(0)),
    Option('family_rest_days', FAMILIES, 'Days a parent rests before its next egg', WHOLE, 30, 1, 365, missing=30),
    Option('family_eggs_most', FAMILIES, 'Eggs a quib can have in its life', WHOLE, 3, 1, 20, missing=3,
           help='Each egg that the two parents already had doubles the price of the next.'),
    Option('retire_days', FAMILIES, 'Days after it was made that a grown quib can retire', WHOLE, 365, 0, 3650, missing=0,
           help='It then becomes a keepsake that earns nothing, or is destroyed for a small reward. 0 means that quibs of this game never retire.'),
    Option('retire_reward', FAMILIES, 'Reward for destroying a retired quib', COIN, Decimal(200), missing=Decimal(0),
           help='Paid from the reward fund, and less while rewards are slowed to make the fund last.'),
    # Like a bank's rates with a central bank's. Games from before it keep the rates above (missing = no).
    Option('interest_follows_reference', INTEREST, 'Interest follows the Quibery rate', YES_NO, True, missing=False, fixed=True,
           help='The Quibery rate is set by the site\'s admins, like a central bank\'s rate. Interest is then the Quibery rate plus the '
                'margins below, never below 0, for each kind of interest that the rates above offer (a rate of 0 there still means none).'),
    *(Option(f'interest_margin_{days}', INTEREST, f'Over the Quibery rate, {when}', PERCENT, Decimal(margin), Decimal(-50), 100, places=2,
             help='With the Quibery rate at 4%, the defaults give the same rates as above.' if days == 0 else '')
      for days, when, margin in (
          (0, 'from the start', '0.5'), (90, 'after 90 days of good care', '1.2'),
          (180, 'after 180 days', '2'), (365, 'after 365 days', '3.5'),
      )),
)
BY_KEY = {option.key: option for option in OPTIONS}


class OptionError(ValueError):
    """The message is shown to the admin."""


def defaults():
    return {**{option.key: option.default for option in OPTIONS}, UPKEEP_IN: 'EVR'}


def read(values, units):
    """Options typed into the form (key -> text), checked. units: decimal places of the coin."""
    chosen = {option.key: _read_one(option, values.get(option.key), units) for option in OPTIONS}
    chosen[UPKEEP_IN] = 'EVR'
    if sum(chosen[option.key] for option in OPTIONS if option.group == QUIBS) > 100:
        raise OptionError('Quibs: the four chances cannot be more than 100 together.')
    for level in POWERS:
        if chosen[f'power_low_{level}'] > chosen[f'power_high_{level}']:
            raise OptionError(f'{BY_KEY[f"power_high_{level}"].label}: this cannot be less than the least.')
    if not any(chosen[option.key] > 0 for option in OPTIONS if option.group == UPKEEP and option.kind == EVR):
        raise OptionError('Upkeep: set a price for at least one of day, week, month or year.')
    if chosen['families'] and not chosen['family_coin'] > 0:
        raise OptionError(f'{BY_KEY["family_coin"].label}: an egg has to cost something in the coin too, or new quibs flood the game.')
    return chosen


def _read_one(option, value, units):
    if option.kind == YES_NO:
        return value in (True, 'on', '1', 'true')
    if option.kind == CHOICE:
        if value not in dict(option.choices):
            raise OptionError(f'{option.label}: choose one of these.')
        return value
    try:
        number = Decimal(str(value if value is not None else '').strip())
    except InvalidOperation:
        raise OptionError(f'{option.label}: enter a number.') from None
    if not number.is_finite() or not option.low <= number <= option.high:
        raise OptionError(f'{option.label}: enter a number from {option.low:f} to {option.high:,}.'
                          if isinstance(option.low, Decimal) else
                          f'{option.label}: enter a number from {option.low} to {option.high:,}.')
    if option.places:
        if number != round(number, option.places):
            raise OptionError(f'{option.label}: use at most {option.places} decimal places.')
        # 2.50 and 2.5 are the same rule, so they are stored the same.
        return Decimal(f'{number.normalize():f}')
    if option.kind == EVR:
        units = 8
        if 0 < number < LEAST_EVR:
            raise OptionError(f'{option.label}: ask for at least {LEAST_EVR} EVR, or 0 to leave it out.')
    elif option.kind != COIN:
        if number != int(number):
            raise OptionError(f'{option.label}: enter a whole number.')
        return int(number)
    if number != round(number, units):
        raise OptionError(
            f'{option.label}: this coin only comes in whole numbers.' if units == 0
            else f'{option.label}: {"EVR" if option.kind == EVR else "this coin"} has at most {units} decimal places.'
        )
    return number


def for_evr(values):
    """The options of a game whose coin is EVR: there is one price for upkeep then, and one kind of interest."""
    return {key: Decimal(0) if key.startswith(('upkeep_coin_', 'interest_coin_')) else value for key, value in values.items()}


def to_json(values):
    return {key: f'{value:f}' if isinstance(value, Decimal) else value for key, value in values.items()}


def from_json(stored):
    """Stored options. An older game can miss some, and have others that are gone."""
    chosen = {
        option.key: stored.get(option.key, option.default if option.missing is None else option.missing)
        for option in OPTIONS
    }
    values = {
        option.key: Decimal(chosen[option.key]) if option.is_decimal else chosen[option.key] for option in OPTIONS
    }
    return {**values, UPKEEP_IN: stored.get(UPKEEP_IN, 'coin')}
