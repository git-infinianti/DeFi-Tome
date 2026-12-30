"""What is the same in every game. What an admin can choose is in options.py, with PRICES as defaults."""

PRICES = {
    'sun_drop': 5, 'moon_drop': 5, 'cloth': 6,
    'big_sun': 12, 'big_moon': 12, 'soft_brush': 14, 'spark_net': 8, 'night_timer': 40,
    'skip_hour': 250, 'skip_six': 1200, 'skip_day': 3000,
}
# Item id -> (name, what it does), in the words of the game.
ITEMS = {
    'sun_drop': ('Sun drop', 'Food. Helps your pet grow toward the sun.'),
    'moon_drop': ('Moon drop', 'Food. Helps your pet grow toward the moon.'),
    'cloth': ('Cleaning cloth', 'One wipe. Used up when you clean.'),
    'big_sun': ('Big sun drop', 'Very filling. Counts as two sun drops.'),
    'big_moon': ('Big moon drop', 'Very filling. Counts as two moon drops.'),
    'soft_brush': ('Soft brush', 'Cleans a lot. Counts as two cloths.'),
    'spark_net': ('Spark net', 'One round: a catch takes nearby lights too.'),
    'night_timer': ('Night timer', 'Light goes off at 10 at night, for 3 nights.'),
    'skip_hour': ('Skip 1 hour', '1 hour passes at once. Needs drop as usual.'),
    'skip_six': ('Skip 6 hours', '6 hours pass at once. Needs drop as usual.'),
    'skip_day': ('Skip 1 day', '1 day passes at once. Needs drop as usual.'),
}
STARTER = {'sun_drop': 4, 'moon_drop': 4, 'cloth': 3}
GIFT = {'sun_drop': 1, 'moon_drop': 1, 'cloth': 1}
SKIP_HOURS = {'skip_hour': 1, 'skip_six': 6, 'skip_day': 24}
BASIC_MAX = 20
BAG_MAX = 5

# How rare a quib is, from level 0 on. It decides the look, and the range of what a quib earns.
RARITIES = ('Common', 'Uncommon', 'Rare', 'Epic', 'Ultra rare')

# Care counts from this average of the four needs on. It also decides how a baby grows up.
GOOD_CARE = 40
# Supply suggested for a new coin.
SUPPLY = 1_000_000_000


def most(item):
    """How many of an item fit in the bag."""
    return BASIC_MAX if item in STARTER else BAG_MAX
