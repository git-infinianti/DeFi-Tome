"""Artisans and runes: a player funds an artisan with EVR, it buys goods from other players, and makes a rune of them.

A rune makes a quib better at one job, and wears out while it is used. So there are always new buyers, and a town is never full of them.

Who gets the EVR: whoever brings the goods. The artisan offers all of it for what it needs, at the price that this comes to, and the
investor can add more when nobody comes. The town and the site keep nothing. Whoever brings their own goods to their own artisan has
their own EVR back, so the odds go by the goods that were used and never by the EVR.

What comes out is drawn like an expedition (voyages.py): from a word, which is the SHA-256 of all that the result depends on, and from
the hash of a block that nobody has mined when the work starts. See outcome() and mended().

What keeps a rune from being too much: a quib has one to three places for them, two runes for the same job don't fit on one quib, and
the best one gives 30%. They have no effect in any game with bets.
"""
from decimal import ROUND_UP, Decimal
from fractions import Fraction
from hashlib import sha256
from typing import NamedTuple

from Quibloom.rules import RARITIES

from . import market, residents
from .clock import HOUR
from .models import BERRY, COIN, CRYSTAL, EVR, GOODS, TIMBER, Artisan, BoardOffer, Craft, Loan, Repair, Resident, Rune
from .options import COIN as AMOUNT, EVR as EVR_AMOUNT, YES_NO, Option
from .turn import SATS, TownError, plain, read_number, read_sats

GROUP = 'Artisans and runes'
OPTIONS = (
    *(Option(f'rune_{good}', GROUP, f'{name} for a small rune', AMOUNT, Decimal(amount), Decimal('0.00000001'), help=text) for good, name, amount, text in (
        (BERRY, 'Berries', 50, 'A good one takes twice as much and a grand one four times. Repairs take a part of it.'), (TIMBER, 'Timber', 20, ''),
        (CRYSTAL, 'Crystal', 5, ''),
    )),
    Option('rune_least_evr', GROUP, 'Least EVR to fund a small rune', EVR_AMOUNT, Decimal(1), Decimal('0.01'),
           help='All of it goes to the players who bring the goods. A good one takes at least twice as much and a grand one four times.'),
    # Towns from before it kept the price of the last owner, until the new one changed it.
    Option('rune_owner_price', GROUP, 'A new owner sets their own repair price', YES_NO, True, missing=False,
           help='When a quib is sold or leaves town, it stops repairing for others until whoever has it then sets a price.'),
)

HARVEST, HASTE, SHELTER, GUARD, VOYAGE, CRAFT, TRADE = 'harvest', 'haste', 'shelter', 'guard', 'voyage', 'craft', 'trade'
# (name, what it does at a boost of {n} percent). SHELTER counts three times, because storms are rare, and TRADE because fees are small.
KINDS = {
    HARVEST: ('Harvest', 'Brings home {n}% more from each trip.'),
    HASTE: ('Haste', 'Is {n}% faster on each trip, with the same haul.'),
    SHELTER: ('Shelter', 'Loses {n}% less of its haul in a storm.'),
    GUARD: ('Guard', 'Gets {n}% more wages on guard.'),
    VOYAGE: ('Voyage', 'Counts as {n}% stronger on a ship, which makes the trip safer.'),
    CRAFT: ('Craft', 'Makes better runes: {n}% of the chance of each level goes to the next one.'),
    TRADE: ('Trade', 'You pay {n}% less in fees at the stalls while it rests.'),
}
# The list that the record of a town means where it says nothing: runes that were started before TRADE came. Never change it.
FIRST_KINDS = (HARVEST, HASTE, SHELTER, GUARD, VOYAGE, CRAFT)
# What play.act() writes into the record beside what a player asked for. A new kind goes to the end of KINDS, and counts from then on.
ADDS = {'rune_deliver': {'kinds': len(KINDS)}}
TIMES = {SHELTER: 3, TRADE: 3}
# How much of the coins of a stall a trade has to move to wear a rune of Trade by an hour: one of so many parts.
TRADE_WEAR = 1000
STORM_WEAR = 8 * HOUR  # what one storm takes out of a rune of Shelter


class Level(NamedTuple):
    boost: int  # percent
    lasts: int  # seconds of work
    repair: int  # goods for a repair from nothing, in percent of those for a small rune
    join: int  # goods to join two of these into one of the next level, in the same way


LEVELS = (
    Level(6, 240 * HOUR, 50, 25), Level(10, 300 * HOUR, 100, 50), Level(15, 400 * HOUR, 250, 100), Level(22, 540 * HOUR, 500, 200),
    Level(30, 720 * HOUR, 1000, 0),
)
TOP = len(LEVELS) - 1


class Size(NamedTuple):
    name: str
    times: int  # as many goods as a small one
    hours: int
    odds: tuple  # the chance of each level in hundredths of a percent
    teaches: int


SIZES = {
    'small': Size('Small rune', 1, 2, (6000, 2800, 900, 250, 50), 1),
    'good': Size('Good rune', 2, 4, (3500, 3800, 1900, 650, 150), 2),
    'grand': Size('Grand rune', 4, 8, (1000, 3400, 3400, 1700, 500), 4),
}
FULL = 10_000

# How many runes a quib can use, by its rarity.
PLACES = (1, 1, 2, 2, 3)
# (experience, name). Each step moves BY_RANK percent of the chance of each level to the next one.
RANKS = ((0, 'Apprentice'), (10, 'Journeyman'), (30, 'Expert'), (80, 'Master'), (200, 'Grandmaster'))
BY_RANK, MOST_BY_POWER = 4, 10

# Repairs. An artisan of the rank that a rune has as level does it well 75 times in 100, and each step up or down is worth 15.
FAIR_CHANCE, STEP, LEAST_CHANCE, MOST_CHANCE = 75, 15, 10, 95
# How much less a rune holds after a repair, in percent of what a new one does.
LOSS_BY_MAKER, LOSS, LOSS_WHEN_POOR = 5, 10, 30
# Below this it can't be repaired any more, and a repair needs at least so much to do. In percent of a new one, and of what it holds.
TOO_WORN, LEAST_TO_DO = 30, 25
# The lucky accident of the maker, in percent, and one more for each rank.
ACCIDENT = 3
# What it adds to a rune of the highest level, in percent of a new one.
ACCIDENT_AT_TOP = 25

MOST_RUNES, SHOWN, LOG = 200, 40, 6


# ---------- What comes out ----------

def shifted(odds, percent):
    """The chances when so many percent of each level go to the next one."""
    odds = list(odds)
    for level in range(len(odds) - 2, -1, -1):
        moved = odds[level] * percent // 100
        odds[level] -= moved
        odds[level + 1] += moved
    return odds


def _numbers(secret, word):
    """Whole numbers from the SHA-256 of 'secret:word': twelve of its 64 hex digits for each."""
    digits = sha256(f'{secret}:{word}'.encode()).hexdigest()
    return [int(digits[at:at + 12], 16) for at in range(0, 48, 12)]


def outcome(secret, word, odds, kinds=tuple(KINDS)):
    """(level, kind, second kind or '') of a new rune. Anybody can work it out again from what is shown.

    The first number modulo 10000 goes through the chances from the lowest level up. The second picks the kind from the list, and the third
    one of the others in the same order, for the highest level only.
    """
    rolled, second, third, _rest = _numbers(secret, word)
    rolled, level = rolled % FULL, 0
    while rolled >= odds[level]:
        rolled -= odds[level]
        level += 1
    kind = kinds[second % len(kinds)]
    return level, kind, _other(kind, third, kinds) if level == TOP else ''


def _other(kind, number, kinds=tuple(KINDS)):
    others = [one for one in kinds if one != kind]
    return others[number % len(others)]


def mended(secret, word, good, better):
    """How a repair went: below `better` out of 100 the accident, below `good` it went well, else not."""
    rolled = _numbers(secret, word)[0] % 100
    return Repair.BETTER if rolled < better else Repair.GOOD if rolled < good else Repair.POOR


# ---------- What a rune does ----------

def _worn(turn):
    """resident id -> the runes that it uses now. Looked up once in a turn, until something changes."""
    if getattr(turn, 'worn_runes', None) is None:
        turn.worn_runes = {}
        for one in Rune.objects.filter(land=turn.land, on__isnull=False).select_related('on').order_by('id'):
            turn.worn_runes.setdefault(one.on_id, []).append(one)
    return turn.worn_runes


def _changed(turn):
    turn.worn_runes = None


def boost(turn, resident, kind):
    """What the runes of a quib add to a job, in percent."""
    return sum(LEVELS[one.level].boost for one in _worn(turn).get(resident.pk, ()) if one.left and kind in (one.kind, one.second))


def wear(turn, resident, kind, seconds):
    """A quib used its rune for this long. One that is used up comes off."""
    for one in list(_worn(turn).get(resident.pk, ())):
        if not one.left or kind not in (one.kind, one.second):
            continue
        one.left = max(0, one.left - int(seconds))
        if not one.left:
            one.on = None
            if one.full * 100 < TOO_WORN * LEVELS[one.level].lasts:
                one.status = Rune.BROKEN
            _changed(turn)
        one.save(update_fields=['left', 'on', 'status'])


def covered(turn, resident, kind, seconds):
    """The part of some seconds of work that its rune still lasts for, as a Fraction."""
    left = max((one.left for one in _worn(turn).get(resident.pk, ()) if kind in (one.kind, one.second)), default=0)
    return Fraction(min(left, seconds), seconds) if seconds else Fraction(1)


def power(turn, resident):
    """How strong a quib counts on a ship."""
    return resident.power * (100 + boost(turn, resident, VOYAGE)) // 100


def storm_part(turn, resident):
    """The part of the damage of a storm that this quib still takes, as a Fraction."""
    return 1 - Fraction(min(100, TIMES[SHELTER] * boost(turn, resident, SHELTER)), 100)


def haggler(turn):
    """The resting quib of the player whose rune saves them most at the stalls, or None."""
    if turn.settler is None:
        return None
    found = [
        one.on for runes in _worn(turn).values() for one in runes
        if one.settler_id == turn.settler.pk and one.left and TRADE in (one.kind, one.second)
        and one.on.status == Resident.HERE and not one.on.job and one.on.hold in ('', Resident.PLEDGED)
    ]
    return max(found, key=lambda one: (boost(turn, one, TRADE), -one.pk), default=None)


def fee_part(turn, resident):
    """The part of a fee at the stalls that is still paid, as a Fraction. The last trade of a rune has all of it too."""
    return 1 - Fraction(TIMES[TRADE] * boost(turn, resident, TRADE), 100) if resident else Fraction(1)


def has_haggled(turn, resident, moved, holds):
    """moved: the coins that changed hands. holds: those in the stall before."""
    wear(turn, resident, TRADE, -(-moved * HOUR * TRADE_WEAR // holds))


def hand_on(turn, rune, target):
    """To another player."""
    check_bag(target)
    rune.settler = target
    rune.save(update_fields=['settler'])


def take_all_off(turn, resident):
    """When a quib leaves town or gets another owner, its runes stay with the player that they belong to. resident: it, or its number.

    Its price for repairs was set by the owner it had, so it works for nobody else until the next one sets one (rune_owner_price).
    """
    if Rune.objects.filter(on=resident).update(on=None):
        _changed(turn)
    if turn.rules['rune_owner_price']:
        quib = Resident.objects.filter(pk=getattr(resident, 'pk', resident)).values('quib')
        Artisan.objects.filter(land=turn.land, quib__in=quib, repair_price__isnull=False).update(repair_price=None)


# ---------- Runes of a player ----------

def _rune(turn, data, key='rune'):
    """A rune of the player that lies in town and is used by nobody else."""
    number = read_number(data.get(key), 'Choose a rune.')
    found = Rune.objects.filter(land=turn.land, settler=turn.settler, status=Rune.HERE, pk=number).select_related('on', 'maker').first()
    if found is None:
        raise TownError('That rune is not in your bag.')
    return found


def free_rune(turn, data, key='rune'):
    found = _rune(turn, data, key)
    if found.on_id:
        raise TownError('One of your quibs uses this rune. Take it off first.')
    return found


def places(resident):
    return PLACES[resident.quib.rarity] if resident.quib_id else 0


def _check_not_rented(resident):
    """A quib that works for somebody else for a while keeps the runes that it came with."""
    if resident.hold == 'rented':
        raise TownError('This quib is rented. Its runes stay as they are until it goes back.')


def put_on(turn, data):
    rune, resident = free_rune(turn, data), residents.mine_idle(turn, data)
    if resident.is_helper:
        raise TownError('The town helper can\'t use runes. A quib of your own can.')
    _check_not_rented(resident)
    if not rune.left:
        raise TownError('This rune is worn out. Let an artisan repair it first.')
    has = _worn(turn).get(resident.pk, [])
    if len(has) >= places(resident):
        raise TownError(f'This quib has room for {places(resident)} rune{"" if places(resident) == 1 else "s"}. Take one off first.')
    mine = {rune.kind, rune.second} - {''}
    if any(mine & {one.kind, one.second} for one in has):
        raise TownError('This quib already has a rune for the same job. Two of them don\'t add up.')
    rune.on = resident
    rune.save(update_fields=['on'])
    _changed(turn)
    turn.note('rune_on', rune=rune.pk, resident=resident.pk)


def take_off(turn, data):
    rune = _rune(turn, data)
    if rune.on is None:
        raise TownError('No quib uses this rune.')
    _check_not_rented(rune.on)
    if rune.on.job:
        raise TownError('This quib is at work with it. Wait until it is back.')
    rune.on = None
    rune.save(update_fields=['on'])
    _changed(turn)
    turn.note('rune_off_quib', rune=rune.pk)


def _goods(turn, percent):
    """Good -> satoshis: so many percent of what a small rune takes, rounded up."""
    return {good: -(-int(turn.rules[f'rune_{good}'] * SATS) * Fraction(percent) // 100) for good in GOODS}


def join(turn, data):
    """Two runes of a level become one of the next. The first one decides what for."""
    first, second = free_rune(turn, data), free_rune(turn, data, 'other')
    if first.pk == second.pk or first.level != second.level:
        raise TownError('Choose two runes of the same rarity.')
    if first.level == TOP:
        raise TownError('There is nothing above this rarity.')
    for good, sats in _goods(turn, LEVELS[first.level].join).items():
        turn.move(turn.me, 'wild', good, sats)
    old, level = LEVELS[first.level].lasts, first.level + 1
    # As new as the two are on average.
    left = LEVELS[level].lasts * min(2 * old, first.left + second.left) // (2 * old)
    full = LEVELS[level].lasts * min(2 * old, first.full + second.full) // (2 * old)
    kind = first.kind
    made = Rune.objects.create(
        land=turn.land, settler=turn.settler, kind=kind, second=(second.kind if second.kind != kind else _other(kind, 0)) if level == TOP else '',
        level=level, left=left, full=full, repairs=max(first.repairs, second.repairs), maker=first.maker, made_at=turn.now,
    )
    for one in (first, second):
        one.status = Rune.JOINED
        one.save(update_fields=['status'])
    turn.note('rune_merge', rune=made.pk, of=[first.pk, second.pk])
    return {'rune': show_rune(turn, made)}


# ---------- Artisans ----------

def _artisan(turn, resident):
    """Without saving a new one."""
    return Artisan.objects.filter(land=turn.land, quib=resident.quib_id).first() or Artisan(land=turn.land, quib_id=resident.quib_id)


def rank_of(artisan):
    return max(number for number, (least, _name) in enumerate(RANKS) if artisan.experience >= least)


def bonus_of(turn, resident, artisan):
    """How many percent of the chance of each level go to the next one, for this artisan."""
    return BY_RANK * rank_of(artisan) + min(MOST_BY_POWER, resident.power // 5000) + boost(turn, resident, CRAFT)


def _learn(turn, resident, amount):
    artisan = _artisan(turn, resident)
    before, artisan.experience = rank_of(artisan), artisan.experience + amount
    artisan.save()
    return rank_of(artisan) > before


def _need_draw(turn):
    if turn.draws.tip is None:
        raise TownError('The Evrmore network can\'t be reached right now, and it draws how this turns out. Try again in a moment.')


def _begin(turn, work, lasts, lines):
    """Fixes everything that the result depends on."""
    work.began, work.due, work.draw_height = turn.now, turn.now + lasts, turn.draws.next
    work.facts = '\n'.join(lines)
    work.word = sha256(work.facts.encode()).hexdigest()


def _size(data):
    size = data.get('size')
    if not isinstance(size, str) or size not in SIZES:
        raise TownError('Choose how grand the rune should be.')
    return size


def _least_evr(turn, size):
    return int(turn.rules['rune_least_evr'] * SATS) * SIZES[size].times


def _value_of(land, good):
    return market.spot(land, good) or 0


def _split(turn, sats, needs):
    """How much EVR each good that is missing brings: by what it is worth at the stalls, so that no part is hard to get."""
    worth = {good: need * _value_of(turn.land, good) for good, need in needs.items() if need}
    if not all(worth.values()):
        worth = {good: Fraction(1) for good in worth}
    total, pays = sum(worth.values()), {}
    for good, part in worth.items():
        pays[good] = int(sats * Fraction(part) / Fraction(total))
    last = max(pays, key=pays.get)
    pays[last] += sats - sum(pays.values())
    return pays


def fund(turn, data):
    """The angel investor: EVR for an artisan, which then buys the goods for a rune."""
    from .voyages import _check_player
    size, sats = _size(data), read_sats(data.get('evr'), 'The funding')
    if sats < _least_evr(turn, size):
        raise TownError(f'A {SIZES[size].name.lower()} takes at least {plain(_least_evr(turn, size))} EVR.')
    # A draw that costs something: whoever takes a break from betting takes one from this too.
    _check_player(turn)
    resident = residents.mine_idle(turn, data)
    if resident.is_helper:
        raise TownError('The town helper can only gather. Artisans are grown quibs of your own.')
    check_bag(turn.settler)
    needs = {good: need * SIZES[size].times for good, need in _goods(turn, 100).items()}
    craft = Craft.objects.create(
        land=turn.land, settler=turn.settler, resident=resident, size=size, needs=needs, pays=_split(turn, sats, needs), funded=sats, opened_at=turn.now)
    turn.move(turn.me, craft.owner, EVR, sats)
    residents.give_job(turn, resident, Resident.CRAFT, craft=craft.pk, size=size)
    turn.note('rune_fund', craft=craft.pk, resident=resident.pk, size=size)
    return {'craft': craft.pk}


def check_bag(settler):
    """Refuses more runes than a screen can show."""
    if settler.runes.exclude(status__in=(Rune.BROKEN, Rune.JOINED)).count() >= MOST_RUNES:
        raise TownError(f'{MOST_RUNES} runes are the most that one player can have. Sell or join some first.')


def _craft(turn, data, mine=False):
    number = read_number(data.get('craft'), 'Choose an artisan.')
    found = Craft.objects.filter(land=turn.land, pk=number).select_related('settler', 'resident__quib').first()
    if found is None or mine and found.settler_id != turn.settler.pk:
        raise TownError('That is not an artisan that you fund.' if mine else 'There is no such artisan.')
    if found.status != Craft.FUNDED:
        raise TownError('This artisan has all it needs.' if found.status == Craft.WORKING else 'This artisan is done already.')
    return found


def add_funds(turn, data):
    """Offer more for the goods that are still missing."""
    craft, sats = _craft(turn, data, mine=True), read_sats(data.get('evr'), 'The funding')
    turn.move(turn.me, craft.owner, EVR, sats)
    for good, more in _split(turn, sats, craft.needs).items():
        craft.pays[good] += more
    craft.funded += sats
    craft.save(update_fields=['pays', 'funded'])
    turn.note('rune_add', craft=craft.pk)


def call_off(turn, data):
    """The EVR that was not spent and the goods that were bought go to the investor."""
    _end_craft(turn, _craft(turn, data, mine=True))


def _end_craft(turn, craft):
    for unit in (EVR, *GOODS):
        turn.move(craft.owner, craft.settler.owner, unit, turn.balance(craft.owner, unit))
    craft.status = Craft.OFF
    craft.save(update_fields=['status'])
    _set_free(turn, craft)
    turn.note('rune_off', settler=craft.settler, craft=craft.pk)


def _set_free(turn, work):
    """The artisan is idle again, whoever it belongs to by now."""
    resident = Resident.objects.get(pk=work.resident_id)
    job, key = (Resident.CRAFT, 'craft') if isinstance(work, Craft) else (Resident.REPAIR, 'repair')
    if resident.job == job and resident.job_data.get(key) == work.pk:
        residents.end_job(resident, turn.now)


def end_early(turn, resident):
    """For lodge.py, when a quib goes on sale: an artisan that still buys goods stops. One at work finishes, and the investor gets the rune."""
    for craft in Craft.objects.filter(resident=resident, status=Craft.FUNDED).select_related('settler'):
        _end_craft(turn, craft)


def deliver(turn, data):
    """Goods for the EVR of an artisan. Anybody can, also the investor. least: the EVR that the player saw for it."""
    craft, good = _craft(turn, data), data.get('good')
    missing = craft.needs.get(good, 0) if isinstance(good, str) else 0
    if not missing:
        raise TownError('It has enough of that.')
    sats = min(missing, read_sats(data.get('amount')))
    gets = craft.pays[good] * sats // missing
    if 'least' in data and gets < read_sats(data['least']):
        raise TownError('Somebody was faster, and it needs less now. Look again.')
    turn.move(turn.me, craft.owner, good, sats)
    turn.move(craft.owner, turn.me, EVR, gets)
    craft.needs[good] -= sats
    craft.pays[good] -= gets
    turn.note('rune_deliver', craft=craft.pk, good=good, evr=plain(gets))
    has_all = not any(craft.needs.values())
    if has_all:
        _need_draw(turn)
        _start(turn, craft, list(KINDS)[:data.get('kinds', len(FIRST_KINDS))])
    craft.save()
    return {'evr': plain(gets), 'amount': plain(sats), 'started': has_all}


def _start(turn, craft, kinds):
    for good in GOODS:
        # It is used up, and grows again in the wild.
        turn.move(craft.owner, 'wild', good, turn.balance(craft.owner, good))
    size, resident = SIZES[craft.size], craft.resident
    artisan = _artisan(turn, resident)
    craft.odds = shifted(size.odds, bonus_of(turn, resident, artisan))
    craft.status = Craft.WORKING
    _begin(turn, craft, size.hours * HOUR, (
        f'rune {craft.pk} by {resident.quib.asset}, started at {turn.now}', f'size {craft.size}, experience {artisan.experience}',
        f'chances {" ".join(map(str, craft.odds))}', f'kinds {" ".join(kinds)}',
    ))
    wear(turn, resident, CRAFT, size.hours * HOUR)
    resident.job_began, resident.job_ends = craft.began, craft.due
    resident.save(update_fields=['job_began', 'job_ends'])
    turn.note('rune_start', settler=craft.settler, craft=craft.pk, word=craft.word)


def _finish_craft(turn, craft):
    kinds = craft.facts.splitlines()[-1].split()[1:]
    level, kind, second = outcome(craft.secret, craft.word, craft.odds, kinds)
    craft.rune = Rune.objects.create(
        land=turn.land, settler=craft.settler, kind=kind, second=second, level=level, left=LEVELS[level].lasts, full=LEVELS[level].lasts,
        maker=craft.resident.quib, made_at=craft.due)
    craft.status = Craft.DONE
    craft.save()
    has_risen = _learn(turn, craft.resident, SIZES[craft.size].teaches)
    _set_free(turn, craft)
    turn.note('rune_made', settler=craft.settler, craft=craft.pk, rune=craft.rune.pk, level=level, helps=kind, risen=has_risen)


# ---------- Repairs ----------

def chance_of(rune, resident, artisan):
    """(good, better) in percent for this artisan and this rune."""
    if rune.maker_id == resident.quib_id:
        return 100, ACCIDENT + rank_of(artisan)
    return max(LEAST_CHANCE, min(MOST_CHANCE, FAIR_CHANCE + STEP * (rank_of(artisan) - rune.level))), 0


def why_not_repaired(rune):
    """Why a rune can't be repaired now, or ''."""
    if rune.full * 100 < TOO_WORN * LEVELS[rune.level].lasts:
        return 'It was repaired so often that nobody can do it again.'
    if (rune.full - rune.left) * 100 < LEAST_TO_DO * rune.full:
        return f'It is still too good for that. An artisan needs at least {LEAST_TO_DO}% to repair.'
    return ''


def _repair_goods(turn, rune):
    """Less for a rune that is only partly worn."""
    return _goods(turn, LEVELS[rune.level].repair * Fraction(rune.full - rune.left, rune.full))


def _repair_time(rune):
    return (rune.level + 1) * HOUR


def _hired(turn, data):
    """(resident, artisan, price) of the artisan that a player wants: their own, or one that works for others."""
    number = read_number(data.get('resident'), 'Choose an artisan.')
    found = Resident.objects.filter(land=turn.land, pk=number, status=Resident.HERE, quib__isnull=False).select_related('quib', 'settler').first()
    if found is None:
        raise TownError('That artisan is not in town.')
    if found.hold == Resident.RENTED:
        raise TownError('This quib is rented. It makes and repairs nothing until it goes back.')
    artisan = _artisan(turn, found)
    is_mine = found.settler_id == turn.settler.pk
    if not is_mine and artisan.repair_price is None:
        raise TownError('That artisan does not work for others.')
    if found.job or found.hold == Resident.FOR_SALE:
        raise TownError('That artisan is busy right now. Choose another one, or try again later.')
    return found, artisan, 0 if is_mine else artisan.repair_price


def repair(turn, data):
    """most: the price that the player saw."""
    rune, (resident, artisan, price) = free_rune(turn, data), _hired(turn, data)
    if problem := why_not_repaired(rune):
        raise TownError(problem)
    if price and price > read_sats(data.get('most'), 'The price'):
        raise TownError(f'This artisan asks for {plain(price)} {turn.land.wares[COIN].name} now. Look again.')
    _need_draw(turn)
    for good, sats in _repair_goods(turn, rune).items():
        turn.move(turn.me, 'wild', good, sats)
    if price:
        turn.move(turn.me, resident.settler.owner, COIN, price)
        turn.earn(resident.settler, price, income=True)
    good, better = chance_of(rune, resident, artisan)
    made = Repair(
        land=turn.land, rune=rune, settler=turn.settler, resident=resident, is_maker=rune.maker_id == resident.quib_id, good=good, better=better, price=price)
    # Its number is part of what is drawn from.
    made.save()
    _begin(turn, made, _repair_time(rune), (
        f'repair {made.pk} of rune {rune.pk} by {resident.quib.asset}, started at {turn.now}', f'experience {artisan.experience}',
        f'chances better {better}, good {good}',
    ))
    made.save()
    rune.status = Rune.IN_REPAIR
    rune.save(update_fields=['status'])
    residents.give_job(turn, resident, Resident.REPAIR, made.due, repair=made.pk)
    turn.note('rune_repair', repair=made.pk, rune=rune.pk, resident=resident.pk, player=resident.settler_id, word=made.word)
    return {'repair': made.pk, 'lasts': _repair_time(rune)}


def _finish_repair(turn, made):
    rune, new = made.rune, LEVELS[made.rune.level].lasts
    made.result, made.status = mended(made.secret, made.word, made.good, made.better), Repair.DONE
    if made.result == Repair.POOR:
        # Only half of what was missing, and it holds much less from now on.
        rune.full = max(0, rune.full - new * LOSS_WHEN_POOR // 100)
        rune.left = min(rune.full, rune.left + (rune.full - rune.left) // 2) if rune.full > rune.left else rune.full
    else:
        rune.full -= new * (LOSS_BY_MAKER if made.is_maker else LOSS) // 100
        if made.result == Repair.BETTER and rune.level == TOP:
            rune.full = rune.full + new * (LOSS_BY_MAKER + ACCIDENT_AT_TOP) // 100
        elif made.result == Repair.BETTER:
            rune.level += 1
            rune.full = LEVELS[rune.level].lasts
            if rune.level == TOP:
                rune.second = _other(rune.kind, _numbers(made.secret, made.word)[1], FIRST_KINDS)
        rune.left = rune.full
    rune.repairs += 1
    rune.status = Rune.HERE if rune.left else Rune.BROKEN
    rune.save()
    made.save()
    _learn(turn, made.resident, 1)
    _set_free(turn, made)
    turn.note('rune_repaired', settler=made.settler, repair=made.pk, rune=rune.pk, result=made.result, level=rune.level)


def offer_repairs(turn, data):
    """Let an artisan work for others, at a price in coins, or not any more without one."""
    resident = residents.mine(turn, data)
    if resident.is_helper:
        raise TownError('The town helper can only gather.')
    if resident.hold == Resident.RENTED:
        raise TownError('You only rent this quib. Its owner decides who it works for.')
    artisan, typed = _artisan(turn, resident), data.get('price')
    artisan.repair_price = None if typed in (None, '') else read_sats(typed, 'The price')
    artisan.save()
    turn.note('rune_price', resident=resident.pk)


def look(turn, data):
    """All about one rune of the player: what a repair takes, and what each artisan can do for it. Changes nothing."""
    rune = _rune(turn, data)
    others = Resident.objects.filter(
        land=turn.land, status=Resident.HERE, quib__isnull=False, job=Resident.IDLE).exclude(hold__in=(Resident.FOR_SALE, Resident.RENTED)).select_related('quib')
    known = {one.quib_id: one for one in Artisan.objects.filter(land=turn.land)}
    found = []
    for one in others:
        artisan, is_mine = known.get(one.quib_id) or Artisan(land=turn.land, quib_id=one.quib_id), one.settler_id == turn.settler.pk
        if not is_mine and artisan.repair_price is None:
            continue
        good, better = chance_of(rune, one, artisan)
        found.append({
            'resident': one.pk, 'name': residents.name_of(one), 'form': residents.form_of(one), 'is_mine': is_mine, 'player': one.settler_id,
            'rank': RANKS[rank_of(artisan)][1], 'is_maker': rune.maker_id == one.quib_id, 'good': good, 'better': better,
            'price': '0' if is_mine else plain(artisan.repair_price),
        })
    found.sort(key=lambda one: (-one['good'], Decimal(one['price']), one['resident']))
    return {
        'rune': show_rune(turn, rune), 'why_not': why_not_repaired(rune), 'lasts': _repair_time(rune), 'artisans': found[:SHOWN],
        'goods': {good: plain(sats) for good, sats in _repair_goods(turn, rune).items()},
        'join': None if rune.level == TOP else {good: plain(sats) for good, sats in _goods(turn, LEVELS[rune.level].join).items()},
        'after': {'maker': 100 - LOSS_BY_MAKER, 'good': 100 - LOSS, 'poor': 100 - LOSS_WHEN_POOR},
    }


ACTIONS = {
    'rune_fund': fund, 'rune_add': add_funds, 'rune_call_off': call_off, 'rune_deliver': deliver, 'rune_on': put_on, 'rune_off': take_off,
    'rune_join': join, 'rune_repair': repair, 'rune_price': offer_repairs, 'rune_look': look,
}


# ---------- What time does ----------

def tick(turn):
    for model, finish in ((Craft, _finish_craft), (Repair, _finish_repair)):
        working = model.objects.filter(land=turn.land, status=model.WORKING)
        # The block is known long before the work is over. Written down at once, so that nobody has to ask for it again.
        for one in working.filter(secret='', draw_height__in=list(turn.draws.blocks)) if turn.draws.blocks else ():
            one.secret = turn.draws.blocks[one.draw_height]
            one.save(update_fields=['secret'])
        for one in working.filter(due__lte=turn.now).exclude(secret='').select_related('settler', 'resident__quib').order_by('due', 'id'):
            finish(turn, one)


# ---------- What the screen shows ----------

def kind_text(kind, level):
    return KINDS[kind][1].format(n=LEVELS[level].boost * TIMES.get(kind, 1))


def name_of(rune):
    """'Rare Harvest rune', or 'Ultra Harvest and Guard rune'."""
    both = [KINDS[kind][0] for kind in (rune.kind, rune.second) if kind]
    return f'{RARITIES[rune.level]} {" and ".join(both)} rune'


def is_new(rune):
    """As it was made. Only such a rune can go to a wallet, so what its asset says is always true."""
    return rune.left == rune.full == LEVELS[rune.level].lasts and not rune.repairs


def _hours(seconds):
    return round(seconds / HOUR, 1)


def show_rune(turn, rune):
    return {
        'id': rune.pk, 'name': name_of(rune), 'kind': rune.kind, 'second': rune.second, 'level': rune.level, 'rarity': RARITIES[rune.level],
        'does': [kind_text(kind, rune.level) for kind in (rune.kind, rune.second) if kind],
        'left': _hours(rune.left), 'full': _hours(rune.full), 'new': _hours(LEVELS[rune.level].lasts), 'is_new': is_new(rune),
        'on': rune.on_id, 'status': rune.status, 'repairs': rune.repairs,
    }


def _show_price(turn, craft):
    """What an artisan still pays, for each good that is missing."""
    return {good: {'missing': plain(craft.needs[good]), 'evr': plain(craft.pays[good])} for good in GOODS if craft.needs.get(good)}


def _show_craft(turn, craft):
    return {
        'id': craft.pk, 'resident': craft.resident_id, 'name': residents.name_of(craft.resident), 'form': residents.form_of(craft.resident),
        'size': craft.size, 'size_name': SIZES[craft.size].name, 'status': craft.status, 'player': craft.settler_id,
        'is_mine': bool(turn.settler) and craft.settler_id == turn.settler.pk, 'wants': _show_price(turn, craft), 'funded': plain(craft.funded),
        'left': None if craft.due is None else max(0, craft.due - turn.now), 'lasts': SIZES[craft.size].hours * HOUR,
    }


def _show_done(turn, craft):
    return {
        **_show_craft(turn, craft), 'rune': show_rune(turn, craft.rune), 'ago': turn.now - craft.due, 'odds': _percents(craft.odds),
        'block': craft.draw_height, 'secret': craft.secret, 'word': craft.word, 'facts': craft.facts,
    }


def _show_repair(turn, one):
    return {
        'id': one.pk, 'rune': show_rune(turn, one.rune), 'name': residents.name_of(one.resident), 'form': residents.form_of(one.resident),
        'status': one.status, 'left': max(0, one.due - turn.now), 'lasts': one.due - one.began, 'ago': max(0, turn.now - one.due), 'good': one.good,
        'better': one.better, 'is_maker': one.is_maker, 'result': one.result, 'block': one.draw_height, 'secret': one.secret if one.result else '',
        'word': one.word, 'facts': one.facts,
    }


def _percents(odds):
    return [one / 100 for one in odds]


def _show_artisan(turn, resident):
    artisan = _artisan(turn, resident)
    rank, bonus = rank_of(artisan), bonus_of(turn, resident, artisan)
    return {
        'resident': resident.pk, 'rank': RANKS[rank][1], 'experience': artisan.experience,
        'next': RANKS[rank + 1][0] if rank + 1 < len(RANKS) else None, 'bonus': bonus, 'places': places(resident),
        'odds': {size: _percents(shifted(one.odds, bonus)) for size, one in SIZES.items()},
        'price': None if artisan.repair_price is None else plain(artisan.repair_price),
    }


def _last_price(turn, size):
    """What investors paid for the last few of a size, as a hint. None before the first."""
    found = list(Craft.objects.filter(
        land=turn.land, size=size, status__in=(Craft.WORKING, Craft.DONE)).order_by('-began', '-id').values_list('funded', flat=True)[:5])
    return plain(int((Decimal(sorted(found)[len(found) // 2]) / SATS).quantize(Decimal('0.01'), ROUND_UP) * SATS)) if found else None


def state(turn):
    """
    kinds     kind -> {name, does: a sentence for each level}
    levels    [{name, boost, hours}]
    sizes     [{key, name, hours, needs, least, last, odds}]. last: what investors paid lately. odds: without any bonus
    wanted    artisans that buy goods, of all players
    mine      null, or {runes, artisans, crafts, repairs, last, last_repairs, break, owes}
    """
    crafts = Craft.objects.filter(land=turn.land).select_related('resident__quib', 'rune')
    wanted = [*crafts.filter(status=Craft.FUNDED)[:SHOWN]]
    return {
        'kinds': {kind: {'name': name, 'does': [kind_text(kind, level) for level in range(len(LEVELS))]} for kind, (name, _text) in KINDS.items()},
        'levels': [{'name': RARITIES[number], 'boost': one.boost, 'hours': one.lasts // HOUR} for number, one in enumerate(LEVELS)],
        'sizes': [{
            'key': key, 'name': one.name, 'hours': one.hours, 'needs': {good: plain(sats * one.times) for good, sats in _goods(turn, 100).items()},
            'least': plain(_least_evr(turn, key)), 'last': _last_price(turn, key), 'odds': _percents(one.odds),
        } for key, one in SIZES.items()],
        'wanted': [_show_craft(turn, one) for one in wanted],
        'mine': None if turn.settler is None else _mine(turn, crafts.filter(settler=turn.settler)),
    }


def _mine(turn, crafts):
    from .voyages import _player
    runes = turn.settler.runes.exclude(status__in=(Rune.BROKEN, Rune.JOINED, Rune.OUT))
    fixes = Repair.objects.filter(settler=turn.settler).select_related('rune', 'resident__quib')
    on_offer = {one.rune_id: {'id': one.pk, 'price': plain(one.price), 'money': one.money} for one in BoardOffer.objects.filter(settler=turn.settler, status=BoardOffer.OPEN, rune__isnull=False)}
    return {
        'runes': [{**show_rune(turn, one), 'offer': on_offer.get(one.pk)} for one in runes.order_by('-level', 'kind', 'id')[:MOST_RUNES]],
        'artisans': [_show_artisan(turn, one) for one in residents.in_town(turn).filter(quib__isnull=False, young=False).exclude(hold=Resident.RENTED)],
        'crafts': [_show_craft(turn, one) for one in crafts.filter(status__in=(Craft.FUNDED, Craft.WORKING))],
        'repairs': [_show_repair(turn, one) for one in fixes.filter(status=Repair.WORKING)],
        'last': [_show_done(turn, one) for one in crafts.filter(status=Craft.DONE).order_by('-due', '-id')[:LOG]],
        'last_repairs': [_show_repair(turn, one) for one in fixes.filter(status=Repair.DONE).order_by('-due', '-id')[:LOG]],
        # Whoever owes something sells for coins only, because those pay the loan first.
        'owes': Loan.objects.filter(settler=turn.settler, status__in=Loan.RUNNING).exists(), **_player(turn.settler),
    }
