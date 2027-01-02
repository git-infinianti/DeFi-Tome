"""What kind of quib comes out of an egg: chance that the site cannot bend and anyone can repeat.

The site first shows a commitment, the fingerprint of a secret. Then the player adds a word.
Secret, word and asset name together decide everything, and once the quib is out of its egg
they can be read in its asset, so that check_draw() gives the same quib to everybody.
"""
import hashlib
import json
import re
import secrets
from itertools import combinations

from . import art, trait_stats
from .care import BABY_FORMS
from .rules import RARITIES

# Slots that every quib has, and those that only some have. The colour of clothes follows from the clothes.
ALWAYS = ('coat', 'eyes', 'scene')
SOMETIMES = ('pattern', 'hat', 'face', 'neck', 'held', 'back')
# The fewest and the most of SOMETIMES at each level.
HOW_MANY = ((1, 2), (1, 3), (2, 3), (2, 4), (3, 4))
# So that the quib itself can still be seen: at most two of these, and never both of FRONT.
ON_BODY, MOST_ON_BODY = ('face', 'neck', 'held', 'back'), 2
FRONT = ('face', 'neck')
# At most two of the most spectacular things, besides the coat and the place.
LOUD, MOST_LOUD = 4, 2
QUIET_SLOTS = ('coat', 'scene')
WHOLE = 1 << 256
BLOCK_CONFIRMATIONS = 6
BLOCK_FIELDS = {'network', 'tip_height', 'height', 'hash'}


def valid_block(block):
    """A canonical fingerprint of the confirmed Evrmore block fixed at offer time."""
    if not isinstance(block, dict) or set(block) != BLOCK_FIELDS:
        return False
    tip, height, fingerprint = block['tip_height'], block['height'], block['hash']
    return (
        block['network'] in ('mainnet', 'testnet')
        and type(tip) is int and type(height) is int and tip >= BLOCK_CONFIRMATIONS - 1
        and height == tip - BLOCK_CONFIRMATIONS + 1
        and isinstance(fingerprint, str) and re.fullmatch(r'[0-9a-f]{64}', fingerprint) is not None
        and fingerprint != '0' * 64
    )


def draw_seed(secret, word, asset, turn, block=None):
    """Keep the original seed unchanged for v1 and unmintable illustrations."""
    seed = f'{secret}:{word}:{asset}:{turn}'
    if block is None:
        return seed
    if not valid_block(block):
        raise ValueError('The block of the draw cannot be read.')
    return f"{seed}:evrmore-block-1:{block['network']}:{block['height']}:{block['hash']}"


def new_secret():
    return secrets.token_hex(32)


def commitment(secret, *, block=None):
    if block is None:
        return hashlib.sha256(secret.encode('ascii')).hexdigest()
    if not valid_block(block):
        raise ValueError('The block of the draw cannot be read.')
    # Publicly showing this fingerprint before the word binds the exact block
    # as well as the secret. Different networks/heights cannot be substituted.
    text = json.dumps({'secret': secret, 'block': block}, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return hashlib.sha256(f'quibloom-block-commitment-1:{text}'.encode('ascii')).hexdigest()


def asset_codes(commitment):
    """What can come after #QUIB- in the name: the pieces of the commitment, the first one that is free."""
    return [commitment[start:start + 8].upper() for start in range(0, 64, 8)]


def chances(values):
    """Percent for each level, common first, from the options of a game."""
    rarer = [values[key] for key in ('chance_uncommon', 'chance_rare', 'chance_epic', 'chance_ultra')]
    return [100 - sum(rarer), *rarer]


def chances_of(quib):
    """What a quib is drawn with, in percent for each level: that of its game, or its level for certain when it was won.

    An egg of two grown quibs leans toward their levels (family_chances).
    """
    if quib.won_level is not None:
        return [100 if level == quib.won_level else 0 for level in range(len(RARITIES))]
    if quib.parent_a_id:
        return family_chances(chances(quib.home.rules), [parent.rarity for parent in quib.parents])
    return chances(quib.home.rules)


# The rule of family_chances, which the metadata of an egg names, so that a later rule never changes an old check.
FAMILY_RULE = 'family-1'


def family_chances(base, parent_levels):
    """The chances of an egg of two quibs: each level above common is a quarter more likely for each parent at it or above.

    Two epic parents make uncommon, rare and epic quibs half again as likely, and leave ultra rare as it is. Two common
    parents change nothing. Nothing is ever certain, and common takes what is left. Should the rarer levels come to more
    than 100, the rarest keep theirs first. Rounded down, in whole percent.
    """
    raised = [base[level] * (4 + sum(parent >= level for parent in parent_levels)) // 4 for level in range(1, len(base))]
    left = 100
    for index in reversed(range(len(raised))):
        raised[index] = min(raised[index], left)
        left -= raised[index]
    return [100 - sum(raised), *raised]


def draw(secret, word, asset, chances, turn=0, *, version=art.CATALOGUE_VERSION, block=None, illustration=False):
    """Returns (rarity, traits). turn: how many times before the drawn look was already taken.

    Version 2 minting requires a pinned block. Without it, v2 can be illustrated
    for the catalogue but the result cannot pass a mint proof.
    """
    if version == 1 and block is not None:
        raise ValueError('The original catalogue used no block.')
    if version >= 2 and block is None and not illustration:
        raise ValueError('A version 2 draw requires a confirmed block.')
    chance = _Chance(draw_seed(secret, word, asset, turn, block))
    level = _level(chance.below(100), chances)
    traits = dict.fromkeys(('kind', *art.SLOTS), '')
    traits['kind'] = chance.pick(BABY_FORMS)
    # One thing is of exactly this level. Everything else can be of any level up to it.
    special = chance.pick([slot for slot in ALWAYS + SOMETIMES if _items(slot, level, level, version)])
    fewest, most = HOW_MANY[level]
    room = fewest + chance.below(most - fewest + 1)
    worn = [special] if special in SOMETIMES else []
    while len(worn) < room:
        worn.append(chance.pick([slot for slot in SOMETIMES if slot not in worn and _fits([*worn, slot])]))
    loud = 0
    # The special thing first, so that the others leave it its place.
    for slot in (special, *(slot for slot in ALWAYS + SOMETIMES if slot != special and slot in (*ALWAYS, *worn))):
        highest = min(level, LOUD - 1) if loud == MOST_LOUD and slot not in QUIET_SLOTS else level
        item = chance.pick(_items(slot, level if slot == special else 0, highest, version))
        traits[slot] = item['id']
        loud += item['level'] == LOUD and slot not in QUIET_SLOTS
    if art.takes_colour(traits, version):
        traits['hat_colour'] = chance.pick(_items('hat_colour', 0, level, version))['id']
    return level, traits


def _fits(worn):
    return sum(slot in ON_BODY for slot in worn) <= MOST_ON_BODY and not all(slot in worn for slot in FRONT)


def looks_key(traits, *, version=art.CATALOGUE_VERSION):
    """Fingerprint of what can be seen. No two quibs may have the same."""
    seen = {slot: value for slot, value in traits.items() if value}
    if not art.takes_colour(traits, version):
        seen.pop('hat_colour', None)
    return hashlib.sha256(json.dumps(seen, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def count(level, *, version=art.CATALOGUE_VERSION):
    """How many different looks there are at a level."""
    return _count(level, level, version) - (_count(level, level - 1, version) if level else 0)


def _count(level, highest, version):
    """Looks with as many things as at `level`, when nothing is of a level above `highest`."""
    colours = len(_items('hat_colour', 0, level, version))
    fewest, most = HOW_MANY[level]
    total = 0
    for number in range(fewest, most + 1):
        for worn in combinations(SOMETIMES, number):
            if _fits(worn):
                every, plain = (_choices(('eyes', *worn), highest, only_plain, version) for only_plain in (False, True))
                total += plain + (every - plain) * colours
    for slot in QUIET_SLOTS:
        total *= len(_items(slot, 0, highest, version))
    return total * len(BABY_FORMS)


def _choices(slots, highest, only_plain, version):
    """How many ways there are to fill all these slots, or to do so without anything that takes a colour."""
    # By how many loud things there are.
    ways = [1] + [0] * MOST_LOUD
    for slot in slots:
        items = [item for item in _items(slot, 0, highest, version) if not (only_plain and _takes_colour(slot, item, version))]
        loud = sum(item['level'] == LOUD for item in items)
        ways = [ways[n] * (len(items) - loud) + (ways[n - 1] * loud if n else 0) for n in range(MOST_LOUD + 1)]
    return sum(ways)


def _takes_colour(slot, item, version):
    return art.takes_colour({slot: item['id']}, version)


def _items(slot, lowest, highest, version):
    return [item for item in art.catalogue(version)[slot] if lowest <= item['level'] <= highest]


def _level(number, chances):
    for level, chance in enumerate(chances):
        if number < chance:
            return level
        number -= chance
    raise ValueError('The chances do not add up to 100.')


class _Chance:
    """An endless row of random numbers that follow from a text."""

    def __init__(self, text):
        self.text = text
        self.n = 0

    def below(self, size):
        """A whole number from 0 to size - 1, each just as likely."""
        while True:
            number = int(hashlib.sha256(f'{self.text}:{self.n}'.encode()).hexdigest(), 16)
            self.n += 1
            # The last, incomplete stretch would favour small numbers.
            if number < WHOLE - WHOLE % size:
                return number % size

    def pick(self, choices):
        return choices[self.below(len(choices))]


# Checking

def check_draw(record, asset):
    """Repeat the draw that is written in an asset. record: the "quibloom" part of its metadata.

    Returns (whether all is right, [(what, detail, whether it is right)]).
    """
    findings = []
    checks = [('Fixed beforehand', _check_commitment), ('Name', _check_name), ('Chances', _check_chances), ('Look', _check_look)]
    if isinstance(record, dict) and 'family' in record:
        checks.insert(3, ('Family', _check_family))
    for label, check in checks:
        try:
            detail, ok = check(record, asset)
        except Exception:  # Anyone can write anything in an asset.
            detail, ok = 'This part cannot be read.', False
        findings.append((label, detail, ok))
    return all(ok for _label, _detail, ok in findings), findings


def _check_commitment(record, asset):
    block = record.get('block')
    if commitment(record['draw']['secret'], block=block) != record['draw']['commitment']:
        return 'The secret or block is not the one that was fixed before the player chose a word.', False
    if block is not None:
        return 'The secret and confirmed Evrmore block fit the fingerprint shown before the player chose a word.', True
    return 'The secret fits the fingerprint that was shown before the player chose a word.', True


def _check_name(record, asset):
    """The name is part of the draw, so the site must not be free to pick it."""
    code = asset.split('#QUIB-', 1)[1]
    names = asset_codes(record['draw']['commitment'])
    if code not in names:
        return 'The name of the asset does not come from that fingerprint, so it could have been picked for its look.', False
    if code == names[0]:
        return 'The name of the asset is the start of that fingerprint, so it was fixed beforehand too.', True
    return (
        f'The name of the asset is part {names.index(code) + 1} of that fingerprint. '
        'That is only right when the names from the parts before it were already taken.'
    ), True


def _check_chances(record, asset):
    chances = record['chances']
    fair = len(chances) == len(RARITIES) and all(type(n) is int and n >= 0 for n in chances) and sum(chances) == 100
    if not fair:
        return 'The chances do not add up to 100.', False
    return ', '.join(f'{name} {chance}%' for name, chance in zip(RARITIES, chances)) + '.', True


def _check_family(record, asset):
    """An egg of two quibs: its chances must follow from those of its game and the levels of its parents."""
    family = record['family']
    if family['rule'] != FAMILY_RULE:
        return f'It was drawn under a rule for families that this site does not know ({family["rule"]}).', False
    parents, levels = family['parents'], family['parent_levels']
    if len(parents) != 2 or len(set(parents)) != 2 or any('#QUIB-' not in parent for parent in parents):
        return 'An egg has two different quibs as its parents.', False
    if family_chances(family['base_chances'], levels) != record['chances']:
        return 'The chances do not follow from those of its game and the levels of its parents.', False
    names = ' and '.join(f'{parent} ({RARITIES[level].lower()})' for parent, level in zip(parents, levels))
    return f'Its parents are {names}, which gives the chances above.', True


def _check_look(record, asset):
    version = art.version_for_hash(record['catalogue_hash'])
    if version is None:
        return 'It was drawn from lists of things to wear that are not known here, so it cannot be repeated here.', False
    if 'catalogue_version' in record and (type(record['catalogue_version']) is not int or record['catalogue_version'] != version):
        return 'Its catalogue version does not match the fingerprint.', False
    turn = record['draw']['turn']
    if type(turn) is not int or turn < 0:
        return 'This part cannot be read.', False
    block = record.get('block')
    if (version >= 2 and not valid_block(block)) or (version == 1 and block is not None):
        return 'Its confirmed block is missing, invalid, or belongs to another draw format.', False
    rarity, traits = draw(record['draw']['secret'], record['draw']['word'], asset, record['chances'], turn,
                          version=version, block=block)
    if (rarity, traits) != (record['rarity'], record['traits']) or type(record['rarity']) is not int:
        return 'Drawn again, it gives another quib.', False
    # The expanded catalogue mints permanent, meaningful care stats with every
    # look. Old metadata predates stats and remains valid without these fields.
    if version >= 2 or 'trait_stats' in record or 'trait_stat_rule' in record:
        recorded_stats = record.get('trait_stats')
        if (record.get('trait_stat_rule') != trait_stats.RULE
                or not trait_stats.valid(recorded_stats)
                or recorded_stats != trait_stats.profile(traits, version=version)):
            return 'Its permanent stats do not follow from its drawn traits and stat rule.', False
    again = f' It took {turn + 1} draws, because the looks before were already taken.' if turn else ''
    return f'Drawn again, it gives the same {RARITIES[rarity].lower()} quib.{again}', True
