"""Small, meaningful care benefits for every art trait, including scenes.

These are not reward/power multipliers. A fed, played-with, cleaned or rested
quib simply gains a little more from the same care, or makes a little less mess.
The active integer percentages are saved in care snapshots/logs, so changing the
catalogue or equipment cannot change the outcome of older proof entries.
"""
import hashlib
import re
from functools import lru_cache

from . import art

# A profile is a sparse mapping of these keys to integer percentage points.
# Version-one semantics are part of the care replay format: keep them stable.
RULE = 'trait-stat-1'
FOOD = 'food_gain'
JOY = 'joy_gain'
CLEAN = 'clean_gain'
REST = 'rest_gain'
MESS = 'play_mess_reduction'
STATS = (FOOD, JOY, CLEAN, REST, MESS)
CAP = 24
# At most nine individual traits at 3% and one scene at 5%.
TOTAL_CAP = 32
LABELS = {
    FOOD: 'Food restored by feeding',
    JOY: 'Joy gained by playing',
    CLEAN: 'Cleanliness restored by washing',
    REST: 'Rest recovered while sleeping in the dark',
    MESS: 'Less mess when playing',
}

# The environment is one of the quib's most noticeable permanent traits.
# Assign each published scene an intentional habitat affinity rather than leaving
# it to the generic fallback. New scenes should extend this named list before
# the catalogue is frozen. (Strength still follows the stable item fingerprint.)
SCENE_AFFINITY = {
    **dict.fromkeys(('meadow', 'orchard', 'mushrooms', 'candy', 'windmill_pasture', 'kitchen_window',
                     'sunflower_field', 'twilight_rice_terraces', 'rooftop_garden', 'seaweed_forest',
                     'sugar_cloud_valley', 'starship_greenhouse'), FOOD),
    **dict.fromkeys(('blossom', 'city', 'grid', 'autumn', 'harbour_morning', 'cobblestone_lane',
                     'festival_plaza', 'hologram_archive'), JOY),
    **dict.fromkeys(('beach', 'rain', 'snowfield', 'pond', 'crystals', 'reef', 'rainbow_falls',
                     'frosted_pines', 'lily_creek', 'crystal_waterfall_shrine', 'sunken_golden_city',
                     'polar_palace'), CLEAN),
    **dict.fromkeys(('night_garden', 'room', 'sunset_sea', 'lanterns', 'northern_lights', 'nebula', 'moon',
                     'birch_grove', 'cedar_hills', 'lavender_garden', 'enchanted_library', 'geode_cavern',
                     'obsidian_springs', 'ringworld_dusk'), REST),
    **dict.fromkeys(('dunes', 'volcano', 'storm', 'treasure', 'red_rock_canyon', 'thunder_observatory'), MESS),
}

# Some items have an obvious connection to care (an orchard to food, a warm
# bed to rest, a raincoat to cleanliness). These rules intentionally follow the
# item theme, not the item's rarity tier. New items can use the same vocabulary.
THEMES = {
    FOOD: ('food', 'hungry', 'fruit', 'apple', 'orchard', 'peach', 'cherry', 'mango', 'berry', 'blueberry',
           'watermelon', 'plum', 'pumpkin', 'lime', 'lemon', 'orange', 'tangerine', 'cocoa', 'butter', 'cream',
           'honey', 'candy', 'cake', 'lollipop', 'icecream', 'chef', 'egg', 'tea', 'teacup', 'pineapple',
           'acorn', 'bib', 'fishing', 'sprout', 'leaf', 'moss', 'fern', 'meadow', 'garden', 'mushroom',
           'vegetable', 'carrot', 'harvest', 'bread', 'basket', 'apron'),
    JOY: ('party', 'sport', 'balloon', 'bow', 'heart', 'cheer', 'music', 'headphones', 'jester', 'clown',
          'rainbow', 'butterfly', 'festival', 'carnival', 'daisy', 'flower', 'blossom', 'rose', 'rosy',
          'bright', 'star', 'flag', 'medal', 'camera', 'toy', 'kite', 'puzzle', 'bell', 'play', 'spark',
          'glow', 'neon', 'dance', 'city'),
    CLEAN: ('rain', 'water', 'pond', 'reef', 'sea', 'ocean', 'beach', 'lagoon', 'river', 'oasis', 'wash',
            'soap', 'brush', 'towel', 'snow', 'ice', 'frost', 'crystal', 'clear', 'sky', 'snorkel',
            'lifebuoy', 'swim', 'trident', 'aquatic', 'coral', 'bubbles', 'bubble', 'shower', 'falls'),
    REST: ('night', 'moon', 'sleep', 'rest', 'cosy', 'cozy', 'warm', 'lantern', 'lamp', 'bed', 'room',
           'nest', 'scarf', 'beanie', 'blanket', 'pillow', 'fog', 'dream', 'calm', 'midnight', 'sunset',
           'dusk', 'twilight', 'aurora', 'nebula', 'galaxy', 'silver', 'lilac', 'lavender', 'ghost',
           'hood', 'slippers'),
    MESS: ('armor', 'armour', 'robot', 'leather', 'helmet', 'knight', 'viking', 'miner', 'cape', 'shell',
           'denim', 'stone', 'slate', 'clay', 'sand', 'dune', 'mask', 'goggles', 'glasses', 'visor',
           'umbrella', 'bandana', 'patch', 'scale', 'stripes', 'obsidian', 'diamond', 'copper', 'gold',
           'metal', 'treasure', 'forest', 'lava', 'volcano', 'storm', 'thorn', 'protect', 'shield', 'rune'),
}

# Where a theme is less obvious, choose once from plausible effects for that
# slot by a stable fingerprint (never Python's process-dependent hash()).
FALLBACK = {
    'coat': (FOOD, CLEAN, REST, MESS),
    'pattern': (JOY, REST, MESS),
    'eyes': (FOOD, JOY, REST),
    'hat': (FOOD, JOY, REST, MESS),
    'hat_colour': STATS,
    'face': (FOOD, JOY, MESS),
    'neck': (FOOD, JOY, REST, MESS),
    'held': STATS,
    'back': (JOY, REST, MESS),
    'scene': STATS,
}


def item_profile(slot, item):
    """One catalogue entry's stat contribution, for the permanent trait details UI."""
    if slot not in FALLBACK or not isinstance(item, dict) or not isinstance(item.get('id'), str):
        return {}
    stat, strength = _item_effect(slot, item['id'], str(item.get('name', '')))
    return {stat: strength}


@lru_cache(maxsize=2048)
def _item_effect(slot, key, name):
    tokens = re.findall(r'[a-z]+', (' '.join((key, name))).lower())
    # Prefer the theme with the most word matches. Prefixes handle compounds
    # (`nightcap`, `raincoat`) as well as natural plurals (`flowers`).
    matches = {stat: sum(any(word.startswith(theme) for theme in words) for word in set(tokens))
               for stat, words in THEMES.items()}
    fingerprint = hashlib.sha256(f'{RULE}:{slot}:{key}'.encode()).digest()
    strongest = max(matches.values())
    candidates = [stat for stat in STATS if matches[stat] == strongest] if strongest else FALLBACK[slot]
    stat = SCENE_AFFINITY.get(key) if slot == 'scene' else None
    stat = stat or candidates[fingerprint[0] % len(candidates)]
    # The site rewards individual play, not purchasing rarer art. Magnitude is
    # independent of rarity; environments matter slightly more than one garment.
    strength = (4 if slot == 'scene' else 2) + fingerprint[1] % 2
    return stat, strength


def profile(traits, *, version=None):
    """The active bonuses from a quib's generated traits, regardless of its age."""
    if not isinstance(traits, dict):
        return {}
    lookup = {} if version is None else {'version': version}
    result = {}
    for slot in art.SLOTS:
        if slot == 'hat_colour' and not art.takes_colour(traits, **lookup):
            continue  # a colour with no garment to colour has no effect
        item = art.item(traits, slot, **lookup)
        for stat, amount in item_profile(slot, item).items():
            result[stat] = min(CAP, result.get(stat, 0) + amount)
    return result


def valid(value):
    """Strict format validation for a server-written trait change in a proof."""
    return isinstance(value, dict) and all(
        stat in STATS and type(amount) is int and 0 < amount <= CAP
        for stat, amount in value.items()
    ) and sum(value.values()) <= TOTAL_CAP


def saved(value):
    """An absent/malformed old snapshot has no benefits; never unbounded ones."""
    return dict(value) if valid(value) else {}


def describe(value):
    """Readable effect summary, in stable stat order; shown on a hatched Quib’s page."""
    value = saved(value)
    return [f'{LABELS[stat]}: {value[stat]}%' if stat == MESS else f'{LABELS[stat]}: +{value[stat]}%'
            for stat in STATS if stat in value]
