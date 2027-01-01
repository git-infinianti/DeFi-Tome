"""Months of Quibloom and of the casino with made-up players, honest, greedy and with many accounts. No network, nothing is kept.

    python scripts/quib_economy/quibloom_casino.py [--seed 1] [--only fund,farm,hop,interest,odds,bank,jackpot,wheel,shared]

The rules are the site's own functions wherever they need no database: rewards, fund.pace_for, interest.worth, upkeep prices, the
draw, the pet itself (care.Pet), the round of lights (round.SparkRound), all games of the casino, play.highest_bet, refill.even_out
and quib_link.daily_sats. Where the site keeps rows in a database, there is a small ledger here. A comment "mirrors" names the code that
each of its lines follows. check_mirrors() compares the two that are copied for speed with the real ones.

A price of the coin is always an assumption: nothing in the game sets one. 'Break-even' is the price at which a player only gets
back their EVR.
"""
import argparse
import hashlib
import math
import pickle
import tempfile
from collections import Counter
from decimal import Decimal
from itertools import accumulate
from pathlib import Path
from random import Random
from statistics import mean, median
from types import SimpleNamespace
from unittest.mock import patch

from world import start_django

start_django()

from Lucky import bought, daily, models as lucky_models, options as casino_options, play, quib_link, refill  # noqa: E402
from Lucky.games import BY_SLUG, GAMES  # noqa: E402
from Lucky.games.base import SLOTS  # noqa: E402
from Lucky.games.cards import blackjack_return  # noqa: E402
from Chain.chain import ISSUE_COSTS  # noqa: E402
from Quibloom import draw, fund, interest, options, proof, rewards, rules  # noqa: E402
from Quibloom.care import DAY, HOUR, Pet  # noqa: E402
from Quibloom.round import FULL_ROUND, SparkRound, _nearest  # noqa: E402

SATS = 100_000_000
VALUES = options.defaults()
CHANCES = draw.chances(VALUES)
QUIB_EVR = ISSUE_COSTS['unique'][1] / SATS  # 5 EVR that the network destroys for each quib
YEAR = 365
YEAR_EVR, YEAR_COIN = float(VALUES['upkeep_year']), float(VALUES['upkeep_coin_year'])
CHIP = float(casino_options.defaults()['chip_price'])
JACKPOT_ODDS = casino_options.defaults()['jackpot_odds']


def title(text):
    print(f'\n== {text}')


# ---------- One quib, one day ----------

def new_power(random):
    """A new quib with the real draw. Returns (level, power in hundredths of a percent)."""
    secret, asset = f'{random.getrandbits(256):064x}', f'ROOT#QUIB-{random.getrandbits(32):08X}'
    level = rewards._level(secret, 'word', asset, 0, CHANCES)
    return level, rewards.power(VALUES, level, rewards.luck(secret, 'word', asset, level))


# How somebody plays: hours of the day at which they look after it, rounds at each visit, lights caught in a round, and below what
# a need falls before they buy something for it. None: the best of a few ways, as a program would work out.
STYLES = {
    'casual': ((8, 18, 22), 2, 25, 20), 'regular': ((8, 12, 17, 22), 3, 35, 40), 'program': (tuple(range(0, 24, 2)), 9, 200, None),
}


def pet_day(style, days=20, food=0, clean=0):
    """Lives with the real Pet. Returns (coins a day before power and damping, coins a day spent in the shop).

    food, clean: a need at or below this is helped with things from the shop, when the free ones are gone. -1: never.
    """
    hours, rounds, lights, _least = STYLES[style]
    pet = Pet(**proof.pet_rules(VALUES))
    pet.new_egg(20_000 * DAY)
    pet.add_hatch(1.0, 20_000 * DAY)
    bag, spent, caught = Counter(rules.STARTER), 0, 0
    for day in range(days):
        left = VALUES['catches_per_day']
        if day:
            for item, count in rules.GIFT.items():  # mirrors game._Turn._give_gift
                bag[item] = min(bag[item] + count, rules.BASIC_MAX)
        for hour in hours:
            pet.advance_to((20_000 + day) * DAY + hour * HOUR)
            if not pet.is_alive():
                return 0.0, 0.0
            if pet.is_asleep():
                pet.set_light(False)
            for item, need, least in (('sun_drop', 'food', food), ('moon_drop', 'food', food), ('cloth', 'clean', clean)):
                if getattr(pet, need) <= max(least, 50):
                    if not bag[item] and getattr(pet, need) <= least:
                        bag[item] += 1
                        spent += float(VALUES[f'price_{item}'])
                    if bag[item] and proof.USES[item](pet):
                        bag[item] -= 1
            for _round in range(rounds):
                if not pet.can_play():
                    break
                pet.advance_to(pet.last_time + 70)
                if pet.why_not_earning() in ('', 'alone'):  # mirrors game._end_round: a quib that isn't well earns nothing in a round either
                    counted = min(lights, left)
                    left, caught = left - counted, caught + counted
                elif left == 0 and pet.clean < 12:
                    break
                pet.play()
    pet.advance_to((20_000 + days) * DAY)
    return (proof.care_worth(pet.care_points, VALUES) / SATS + caught * float(VALUES['per_catch'])) / days, spent / days


def catch(seed, width=800, height=600, wanted=200):
    """What a program taps in a round: it knows the seed, because the page needs it. Returns (taps, end, score)."""
    round, taps = SparkRound(seed, width, height, False), []
    while not round.finished:
        for light in round.sparks:
            x, y, clock = light.x // 1000, light.y // 1000, round.clock
            bad = _nearest(round.statics, x * 1000, y * 1000, 22)
            if bad is None or bad.distance(x * 1000, y * 1000) >= light.distance(x * 1000, y * 1000):
                if round.tap(x, y):
                    taps.append([clock, x, y])
                break
        if round.score >= wanted and round.clock >= FULL_ROUND:
            round.stop()
        elif not round.finished:
            round.tick()
    return taps, round.clock, round.score


def pays(base, power=rewards.FULL, pace=rewards.FULL):
    """Coins for a day with `base` coins before power, damping and pace."""
    return rewards.worth(VALUES, 0, int(base * SATS), power, pace) / SATS


_DAYS = {}


def day_of(style):
    if style not in _DAYS:
        least = STYLES[style][3]
        ways = [(least, least)] if least is not None else [(food, clean) for food in (-1, 0, 20, 40, 60) for clean in (-1, 0, 20, 40)]
        _DAYS[style] = max((pet_day(style, food=food, clean=clean) for food, clean in ways), key=lambda one: pays(one[0]) - one[1])
    return _DAYS[style]


# ---------- The reward fund ----------

def pace_for(free, most, values=VALUES):
    """The real fund.pace_for. free: what the fund holds without what is owed, most: as fund.most_in_a_day, both in satoshis."""
    with patch.object(fund, 'owed', lambda _garden: 0), patch.object(fund, 'most_in_a_day', lambda _garden: int(most)):
        return fund.pace_for(SimpleNamespace(rules=values), int(free))


MIX = (('casual', .5), ('regular', .35), ('program', .15))


def fund_year(random, players, supply, farm=0, days=YEAR, values=VALUES, mint=False):
    """A year of a fund. farm: accounts of one person, each with one quib. Everybody pays the default 10 coins a day.

    mint: an admin makes more coins for the fund whenever it would last fewer than fund_days, as a central bank would, so that
    rewards never slow down. Burns (burn_percent of purchases, upkeep_burn_percent of upkeep) take coins out for good.
    """
    shop_burn, upkeep_burn = float(values['burn_percent']) / 100, float(values['upkeep_burn_percent']) / 100
    burned = minted = 0.0
    styles = [name for name, share in MIX for _ in range(round(share * players))][:players] + ['program'] * farm
    people = []
    for place, style in enumerate(styles):
        base, shop = day_of(style)
        people.append(SimpleNamespace(base=base, shop=shop, power=new_power(random)[1], coins=0.0, late=0, farm=place >= players, back=0.0, evr=0.0))
    free, full = float(supply), rewards.full_day(values)
    first_slow, paces, paid, upkeep_paid, shop_paid, farmed, half = None, [], 0, 0, 0, 0, None
    price = float(values['upkeep_coin_day'])
    normal, history = None, []
    for day in range(days):
        most = sum(full * one.power // rewards.FULL for one in people)  # mirrors fund.most_in_a_day, without the bonus of babies
        if mint and free * SATS < most * values['fund_days']:
            made = most * values['fund_days'] / SATS - free
            free, minted = free + made, minted + made
        pace = pace_for(free * SATS, most, values)
        paces.append(pace)
        if pace < rewards.FULL and first_slow is None:
            first_slow = day
        today = 0
        for one in people:
            if one.late > values['upkeep_first_days'] + values['upkeep_grace_days']:
                continue
            got = pays(one.base, one.power, pace)
            if day == 3:
                got += float(values['grown_bonus']) * one.power * pace / rewards.FULL ** 2  # mirrors proof.grown_pays
            cost = (price if day >= values['upkeep_first_days'] else 0) + one.shop
            one.coins += got
            today += got
            farmed += got if one.farm else 0
            if one.coins >= cost:
                one.coins -= cost
                # The coin part of upkeep and purchases go to the fund, less what is destroyed: quibs._pay_upkeep, coin._buy.
                gone = (cost - one.shop) * upkeep_burn + one.shop * shop_burn
                free += cost - gone
                burned += gone
                upkeep_paid, shop_paid, one.late = upkeep_paid + cost - one.shop, shop_paid + one.shop, 0
            else:
                one.late += 1
        free -= today
        paid += today
        history.append(today)
        gone = [one for one in people if one.late > values['upkeep_first_days'] + values['upkeep_grace_days']]
        if gone:
            people = [one for one in people if one not in gone]
        if normal is None and day == 5:
            normal = today
        if normal and half is None and today < normal / 2:
            half = day
    return SimpleNamespace(first_slow=first_slow, half=half, last=paces[-1] / 100, paid=paid, back=upkeep_paid + shop_paid, shop=shop_paid, farmed=farmed,
                           held=supply + minted - burned - free, left=len(people), of=players + farm, last_day=history[-1],
                           burned=burned, minted=minted)


def show_fund(random):
    title('Quibloom: what one day brings (the real pet, real rounds; power 100%)')
    print('style          coins before  after damping  shop   net of 10 upkeep')
    for style in STYLES:
        base, shop = day_of(style)
        print(f'{style:14} {base:10.1f} {pays(base):13.1f} {shop:6.1f} {pays(base) - shop - 10:12.1f}')
    lights = [catch(f'{random.getrandbits(256):064x}') for _ in range(10)]
    print(f'A program catches the 200 lights of a day in {mean(end for _t, end, _s in lights) / 60:.0f} s, in {sum(s >= 200 for *_x, s in lights)} of 10 single rounds.')
    print(f'Average power of new quibs {float(rewards.average_quib(VALUES)):.1f}%. A full day of 248 pays {rewards.full_day(VALUES) / SATS:.1f}.')
    title('Quibloom: a year of the reward fund (50% casual, 35% regular, 15% programs)')
    print('coins in fund  players  slows on day  half pay on day  paid out     came back  in player hands  last pace  quibs left')
    for supply in (rules.SUPPLY, 10_000_000, 1_000_000):
        for players in (50, 200, 1000):
            one = fund_year(random, players, supply)
            print(f'{supply:13,} {players:8} {str(one.first_slow):>12} {str(one.half):>15} {one.paid:12,.0f} {one.back / max(one.paid, 1):10.0%}'
                  f' {one.held / supply:15.2%} {one.last:9.1f}% {one.left:6}/{one.of}')


# ---------- What a quib costs and brings ----------

def break_even(base, power, evr, shop=0.0):
    """The lowest EVR price of a coin at which a quib pays for itself in a year, with upkeep paid for a year at once."""
    net = pays(base, power) * YEAR - YEAR_COIN - shop * YEAR + float(VALUES['grown_bonus']) * power / rewards.FULL
    return evr / net if net > 0 else math.inf


def show_farm(random):
    title('Quibloom: the price of a coin at which a quib pays back its EVR in a year (5 + 24 EVR and 2,400 coins)')
    print('style           ' + ''.join(f'{power:>9}%' for power in (50, 60, 100, 200, 500)))
    for style in STYLES:
        base, shop = day_of(style)
        print(f'{style:15}' + ''.join(f'{break_even(base, power * 100, QUIB_EVR + YEAR_EVR, shop):10.5f}' for power in (50, 60, 100, 200, 500)))
    base, shop = day_of('program')
    at = CHIP
    net = (pays(base) - shop - YEAR_COIN / YEAR) * at - YEAR_EVR / YEAR
    print(f'At {at} EVR a coin (what the casino asks) an average quib of a program brings {net:.2f} EVR a day net and pays back in {QUIB_EVR / net:.1f} days.')

    title('One person with 100 accounts, one quib each')
    print('coins in fund  others  farm gets of all rewards   coins a year, before upkeep and shop   cost EVR   break-even price')
    for supply in (rules.SUPPLY, 1_000_000):
        for players in (50, 200, 1000):
            one = fund_year(random, players, supply, farm=100)
            net = one.farmed - 100 * (YEAR_COIN + day_of('program')[1] * YEAR)
            cost = 100 * (QUIB_EVR + YEAR_EVR)
            print(f'{supply:13,} {players:7} {one.farmed / one.paid:20.0%} {one.farmed:16,.0f} {cost:10,.0f} {cost / net if net > 0 else math.inf:14.5f}')
    alone = [pays(base * 100), pays(base) * 100]
    print(f'Damping is per player: 100 days of work by one account would pay {alone[0]:,.0f} a day, by 100 accounts {alone[1]:,.0f}.')

    title('Burning quibs until a good one comes (5 EVR each, the real draw)')
    found = sorted((new_power(random)[1] for _ in range(60_000)), reverse=True)
    print('keep from   one in   EVR to get it   average power   coins a day    pays back in days at 0.0005 / 0.002 / 0.01 EVR (more than an average quib)')
    for least in (150, 200, 300, 400, 450, 490):
        good = [power for power in found if power >= least * 100]
        if not good:
            continue
        tries, power = len(found) / len(good), mean(good)
        more = pays(base, int(power)) - pays(base)
        back = ' / '.join(f'{tries * QUIB_EVR / (more * price):,.0f}' for price in (.0005, .002, .01))
        print(f'{least:8}% {tries:8.0f} {tries * QUIB_EVR:14,.0f} {power / 100:14.0f}% {pays(base, int(power)):13.0f}    {back}')
    print('Best place to stop when a quib is used for a year:')
    for price in (.0005, .002, .01):
        best = max(((mean(found[:count]) / rewards.FULL * pays(base) * YEAR * price - len(found) / count * QUIB_EVR, found[count - 1], len(found) / count)
                    for count in range(100, len(found), 100)), key=lambda one: one[0])
        plain = mean(found) / rewards.FULL * pays(base) * YEAR * price - QUIB_EVR
        print(f'  {price} EVR a coin: keep from {best[1] / 100:.0f}% ({best[2]:.0f} tries, {best[2] * QUIB_EVR:.0f} EVR), {best[0]:,.0f} EVR a year against {plain:,.0f} with the first one')


# ---------- One quib, many accounts ----------

def show_hop(_random, accounts=30):
    """On the real code, with the ledger of its tests instead of a network."""
    from datetime import timedelta

    from django.contrib.auth.models import User
    from django.db import transaction

    from Chain.chain import EVR, to_sats
    from Quibloom import game, quibs
    from Quibloom.test_quibs import QuibTestCase

    class Hop(QuibTestCase):
        def create(self, **changes):
            return super().create(**{**changes, 'options': options.to_json(VALUES)})

        def runTest(self):
            pass

        def go(self):
            users = [self.anna, self.ben, *(User.objects.create_user(f'bot{n}') for n in range(accounts - 2))]
            for user in users:
                self.ledger[user.username, EVR] = to_sats(20)
            quib, began, total, hops = self.adopt(self.anna), self.moment, Decimal(0), []
            # Seven in the morning for the quib, so that it is awake for the next 15 hours.
            game.act(self.garden, self.anna, 'hatch', {'utc_offset': -5 * 3600})
            power = rewards.power_of(quib)
            for before, user in zip([None, *users], users):
                if before:
                    quibs.take_out(self.garden, before)
                    self.confirm()
                    self.wait(minutes=2)
                    # The payment of the asset from one wallet to the other.
                    self.ledger[before.username, quib.asset], self.ledger[user.username, quib.asset] = 0, to_sats(1)
                    quibs.bring_in(self.garden, user, quib.asset)
                    self.confirm()
                    self.wait(minutes=2)
                state = game.visit(self.garden, user)[1]
                while state['pet']['joy'] > 90:
                    self.wait(minutes=5)
                    state = game.visit(self.garden, user)[1]
                if state['pet']['stage'] not in (1, 2) or self.moment - began > timedelta(hours=14, minutes=58):
                    break
                # Each account has a starter bag of its own.
                for action, need, least in (('feed', 'food', 60), ('feed', 'food', 60), ('wipe', 'clean', 50)):
                    if state['pet'][need] <= least:
                        state = game.act(self.garden, user, action, {'kind': 'sun'} if action == 'feed' else {})[1]
                started = game.act(self.garden, user, 'round_start', {'width': 800, 'height': 600})[1]['round']
                taps, end, _score = catch(started['seed'])
                self.wait(seconds=end / 60 + 1)
                state = game.act(self.garden, user, 'round_end', {'taps': taps, 'end': end})[1]
                total += Decimal(state['earned'])
                hops.append(state['round_result']['counted'])
            spent = [20 - self.ledger[user.username, EVR] / SATS for user in users]
            return power, hops, total, self.moment - began, spent

    title('One quib that visits many accounts on one day (the real quibs.take_out, bring_in and game.act, default options)')
    with transaction.atomic():
        case = Hop()
        case.setUp()
        try:
            power, hops, total, took, spent = case.go()
        finally:
            case.doCleanups()
        transaction.set_rollback(True)
    most = rewards.full_day(VALUES) / SATS * power / rewards.FULL
    print(f'A quib of {power / 100:.0f}% went through {len(hops)} accounts in {took}: {sum(hops)} lights counted, {total:,.0f} coins earned. '
          f'One account gets at most {most:.0f} in a whole day: {total / Decimal(most):.0f} times. Nothing was bought in the shop.')
    fees = sum(spent) - 5 - .04
    each = total / len(hops) * rewards.FULL / power
    print(f'EVR paid in fees: {fees:.2f} with 0.01 for each payment, and 5 for the one quib. At 100% power {each * len(hops):,.0f} coins a day, at 458% {each * len(hops) * Decimal("4.58"):,.0f}. '
          f'Break-even at 100%: {Decimal(fees + .1) / (each * len(hops)):.6f} EVR a coin.')


# ---------- Interest ----------

def show_interest(_random):
    title('Interest: what the upkeep of a quib brings in, and what its interest takes out (perfect care)')
    print('year  EVR in  EVR interest     coin in  coin interest')
    paid = {'evr': QUIB_EVR, 'coin': 0.0}
    for year in (1, 2, 3, 5, 10, 13, 14, 20):
        paid = {'evr': QUIB_EVR + YEAR_EVR * year, 'coin': YEAR_COIN * year}
        out = {kind: sum(interest.worth(VALUES, kind, paid[kind] * SATS, ((year - 1) * YEAR + day) * DAY, DAY) for day in range(YEAR)) / SATS for kind in paid}
        print(f'{year:4} {YEAR_EVR:7.1f} {out["evr"]:12.2f} {YEAR_COIN:12,.0f} {out["coin"]:12,.1f}')
    print('_take() never gives more than there is, so an empty fund stops interest and owes nothing. A year paid daily brings 36.5 EVR in.')


# ---------- The games of the casino ----------

class Fast:
    """In place of fair.Draw, with the same methods. Fast numbers instead of HMAC, so that enough rounds can be played."""

    def __init__(self, random):
        self.random = random
        self.below = lambda count: int(random.random() * count)

    def shuffled(self, items):
        rest = list(items)
        while rest:
            place = self.below(len(rest))
            rest[place], rest[-1] = rest[-1], rest[place]
            yield rest.pop()

    def weighted(self, weights):
        number = self.below(sum(weights))
        for index, weight in enumerate(weights):
            number -= weight
            if number < 0:
                return index


class Replay(Fast):
    """The same numbers again for the next step of one round."""

    def __init__(self, seed):
        super().__init__(Random(seed))


def play_round(game, first, random):
    if game.kind == SLOTS or game.slug in ('wheel', 'light-drop', 'scratch', 'baccarat'):
        return game.play(Fast(random), [first])
    seed, moves = random.getrandbits(60), [first]
    result = game.play(Replay(seed), moves)
    while not result.is_done:
        if game.slug == 'thorns':
            move = 'stop' if len(moves) > 3 else len(moves)  # three leaves and stop
        elif game.slug == 'high-low':
            guesses = result.view['guesses']
            move = 'stop' if len(moves) > 2 or not guesses else max(guesses, key=lambda one: guesses[one]['chance'])
        else:
            move = result.view['advice']
        moves.append(move)
        result = game.play(Replay(seed), moves)
    return result


ROUNDS = {'three-card': 400_000, 'baccarat': 60_000, 'lucky-lanterns': 200_000, 'night-garden': 120_000, 'tide-pool': 120_000, 'starfall': 200_000}


def table_of(game, first, random):
    """[(net win of the player as a multiple of the bet, chance)], from many rounds of the real game, and what it gives back.

    Where the game knows its exact return, the chance of losing everything is moved a little so that the table has it too.
    """
    if game.slug == 'video-poker':
        # The chances that the game itself counted for the best choices (VideoPoker.chances).
        wins = {game.pays[hand][1] - 1: 1 / often for hand, often in game.chances.items()}
        return {**wins, -1: 1 - sum(wins.values())}, 1 + sum(net * chance for net, chance in wins.items()) - (1 - sum(wins.values()))
    count = ROUNDS.get(game.slug, 30_000)
    kept = game.__dict__.get('line_pays')
    if game.kind == SLOTS:
        # The real line_pays, asked only once for each row.
        seen, real = {}, type(game).line_pays.__get__(game)
        game.line_pays = lambda row: seen.get(key := ''.join(row)) or seen.setdefault(key, real(row))
    try:
        nets = Counter()
        for _number in range(count):
            result = play_round(game, first, random)
            nets[float(result.paid - result.staked)] += 1
    finally:
        if game.kind == SLOTS and kept is None:
            del game.line_pays
    table = {net: seen / count for net, seen in nets.items()}
    measured = 1 + sum(net * chance for net, chance in table.items())
    exact = None
    if hasattr(game, 'returned_exactly'):
        exact = game.returned_exactly()
        exact = float(exact[first] if isinstance(exact, dict) else exact)
    elif game.slug in ('thorns', 'high-low'):
        exact = float(game.edge)  # both pay edge / chance, so every way to play gives back the same
    elif game.slug == 'blackjack':
        exact = blackjack_return()
    if exact is not None:
        # Scale the wins a little: with so few rounds the rarest ones are seen too often or not at all.
        lost = -sum(net * chance for net, chance in table.items() if net < 0)
        won = sum(net * chance for net, chance in table.items() if net > 0)
        part = (exact - 1 + lost) / won
        scaled = {net: chance * part for net, chance in table.items() if net > 0}
        rest = {net: chance for net, chance in table.items() if net <= 0}
        rest[-1.0] = rest.get(-1.0, 0) + 1 - sum(scaled.values()) - sum(rest.values())
        table = {**scaled, **rest}
    return table, exact if exact is not None else measured


def tables(seed):
    """All tables, kept in a temporary file, because it takes a while."""
    path = Path(tempfile.gettempdir()) / f'quib-casino-tables-{seed}.pickle'
    if path.exists():
        return pickle.loads(path.read_bytes())
    random, found = Random(seed), {}
    for game in GAMES:
        for first in [value for value, *_label in game.choices] or ['']:
            table, back = table_of(game, first, random)
            found[game.slug, first] = (table, back)
    path.write_bytes(pickle.dumps(found))
    return found


def show_odds(_random, seed):
    title('Casino: what each game gives back (exact where the game can work it out) and how rough it is')
    print('game                    choice   gives back  house edge  says        variance   wins 100x or more: one in')
    for (slug, first), (table, back) in tables(seed).items():
        game, edge = BY_SLUG[slug], 1 - back
        variance = sum(chance * net ** 2 for net, chance in table.items()) - edge ** 2
        rare = sum(chance for net, chance in table.items() if net >= 99)
        print(f'{game.name:23} {first:8} {back:9.2%} {edge:10.2%}   {game.returned[:12]:12} {variance:8.1f}   {f"{1 / rare:,.0f}" if rare else "-"}')


# ---------- The bank ----------

def new_house(bank):
    """A casino with default options as bank.create_house and machines.open_first make it, only not saved."""
    values = casino_options.defaults()
    house = lucky_models.House(coin='C', coin_name='C', units=0, options=casino_options.to_json(values), bank_sats=int(bank) * SATS)
    share = house.bank_sats * int(house.rules['machine_share'] * 100) // 10_000  # mirrors machines.open_first
    share -= share % SATS
    terms = {'min_bet': house.options['min_bet'], 'max_bet': house.options['max_bet'], 'rate': '1'}
    machines = [lucky_models.Machine(house=house, title=game.name, game=game.slug, coin='C', coin_name='C', units=0, pool_sats=share, target_sats=share,
                                     terms=terms) for game in GAMES if game.kind == SLOTS]
    house.bank_sats -= share * len(machines)
    return house, machines


class Bank:
    """The chips of a casino as plain numbers, for millions of bets. check_mirrors() compares it with the real functions."""

    def __init__(self, bank):
        house, machines = new_house(bank)
        self.bank, self.pools = house.bank_sats // SATS, {one.game: one.pool_sats // SATS for one in machines}
        self.target, self.taken = next(iter(self.pools.values())), Counter()
        self.risk, self.max_bet = float(house.rules['risk_percent']) / 100, float(house.rules['max_bet'])

    def highest(self, game):
        if game.kind == SLOTS:  # mirrors play.highest_at
            return min(self.max_bet, self.pools[game.slug] // game.exposure)
        return min(self.max_bet, max(self.bank, 0) * self.risk // game.exposure)  # mirrors play.highest_bet

    def even_out(self, slug, can_bet=True):  # mirrors refill.even_out
        pool = self.pools[slug]
        if pool * 100 > self.target * refill.FULL:
            self.bank += pool - self.target
            self.pools[slug] = self.target
        elif pool * 100 < self.target * refill.LOW or not can_bet:
            more = min(self.target - pool, self.target * refill.MOST_A_DAY - self.taken[slug], self.bank // refill.PART_OF_BANK)
            if more > 0:
                self.bank -= more
                self.pools[slug] += more
                self.taken[slug] += more

    def bet(self, game, bet, net):
        if game.kind == SLOTS:  # mirrors play._apply_machine
            self.pools[game.slug] -= bet * net
            self.even_out(game.slug, self.pools[game.slug] >= game.exposure)
        else:
            self.bank -= bet * net  # mirrors play._apply

    @property
    def whole(self):
        return self.bank + sum(self.pools.values())


def check_mirrors(random):
    """Bank against play.highest_bet, play.highest_at and refill.even_out, on random states."""
    with patch.object(play, 'at_risk', lambda _house: 0), patch.object(play, 'save', lambda *_a: None):
        for _number in range(400):
            size = int(10 ** random.uniform(4, 9))
            house, machines = new_house(size)
            mine = Bank(size)
            mine.bank = int(mine.bank * random.random())
            house.bank_sats = mine.bank * SATS
            for machine in machines:
                pool = int(machine.pool_sats / SATS * random.uniform(0, 2))
                machine.pool_sats, mine.pools[machine.game] = pool * SATS, pool
                refill.even_out(house, machine)
                mine.even_out(machine.game, pool >= BY_SLUG[machine.game].exposure)
                assert abs(machine.pool_sats / SATS - mine.pools[machine.game]) <= 1, (machine.pool_sats / SATS, mine.pools[machine.game])
            for machine in machines:
                now = mine.highest(BY_SLUG[machine.game])
                assert abs(play.highest_at(machine) / SATS - (now if now >= 1 else 0)) <= 1
            for game in GAMES:
                if game.kind != SLOTS:
                    now = mine.highest(game)
                    assert abs(play.highest_bet(house, game, 0) / SATS - (now if now >= 1 else 0)) <= 1
    print('The ledger of the bank agrees with play.highest_bet, play.highest_at and refill.even_out on 400 random states.')


def bank_year(random, bank, found, heavy, light=60, days=YEAR, only=None, rounds=400):
    """light: players with 20 bets of 1 to 5 chips a day. heavy: players with `rounds` bets a day, always the highest one there is."""
    house, drawn = Bank(bank), {}
    keys = [key for key in found if key[1] not in ('tie',)]
    slots = [key for key in keys if BY_SLUG[key[0]].kind == SLOTS]
    heavy_keys = only or slots + [('blackjack', ''), ('video-poker', ''), ('light-drop', 'high'), ('scratch', '')]
    whole, top, low, closed, staked, empty, small = house.whole, house.whole, 1.0, 0, 0, 0, house.target // 2
    draws = {key: (list(table), list(accumulate(table.values()))) for key, (table, _back) in found.items()}

    def next_net(key):
        ready = drawn.get(key)
        if not ready:
            nets, weights = draws[key]
            ready = drawn[key] = random.choices(nets, cum_weights=weights, k=5000)
        return ready.pop()
    lowest_pool = 1.0
    for _day in range(days):
        house.taken.clear()
        for number in range(light * 20 + heavy * rounds):
            is_heavy = number >= light * 20
            key = random.choice(heavy_keys if is_heavy else keys)
            game = BY_SLUG[key[0]]
            most = house.highest(game)
            bet = most if is_heavy else min(random.randint(1, 5), most)
            if bet < 1:
                closed += 1
                if game.kind == SLOTS:
                    house.even_out(game.slug, False)  # mirrors refill._reopen, every 5 minutes
                continue
            staked += bet
            house.bet(game, bet, next_net(key))
            if game.kind == SLOTS:
                lowest_pool = min(lowest_pool, house.pools[game.slug] / house.target)
        now = house.whole
        top = max(top, now)
        low = min(low, now / top)
    return SimpleNamespace(end=house.whole / whole, drop=1 - low, closed=closed, staked=staked, pool=lowest_pool)


def show_bank(random, seed):
    check_mirrors(random)
    found = tables(seed)
    title('Casino: how safe the limits are for the highest bets, always (Kelly: a bank that takes more than twice its best bet shrinks in the end)')
    print('game                    highest bet as part of its purse   best for the purse   ratio   chance to ever fall to half')
    for key, (table, back) in found.items():
        game = BY_SLUG[key[0]]
        if key[1] == 'tie':
            continue
        edge = 1 - back
        second = sum(chance * net ** 2 for net, chance in table.items())
        part = 1 / game.exposure if game.kind == SLOTS else .01 / game.exposure
        ratio = part / (edge / second)
        half = .5 ** (2 / ratio - 1) if ratio < 2 else 1.0
        if ratio > .1:
            print(f'{game.name:18} {key[1]:6} {part:22.4%} {edge / second:22.4%} {ratio:13.2f} {half:16.1%}')
    print(f'The highest bet of 1,000 is what counts once the bank is larger: 20 million chips for machines, 80 million for scratch cards, 0.4 million for blackjack.')
    title('Casino: a year of the bank, 60 light players (20 bets of 1 to 5) and heavy ones (400 highest bets a day)')
    print('bank at start  heavy  runs   bank after a year (least, middle, most)   deepest fall   lowest pool   refused bets')
    for bank, heavy, runs in ((800_000_000, 0, 2), (800_000_000, 3, 3), (10_000_000, 3, 4), (1_000_000, 3, 6), (100_000, 3, 6)):
        many = [bank_year(random, bank, found, heavy, light=20) for _ in range(runs)]
        ends = sorted(one.end for one in many)
        print(f'{bank:13,} {heavy:6} {runs:5}   {ends[0]:10.3f}x {median(ends):10.3f}x {ends[-1]:10.3f}x {max(one.drop for one in many):15.1%} '
              f'{min(one.pool for one in many):12.1%} {sum(one.closed for one in many):12,}')


# ---------- The jackpot ----------

def chances_of(random, bought_chips, farmed_chips, bet=10, game='lucky-lanterns'):
    """One player who holds both and spins until they can't. Returns (chances of the jackpot, chips bet in all).

    mirrors play._apply_bought and _apply_jackpot with the site's own bought.py: a spin uses bought chips first, and what it
    pays back counts as bought in the same share. Under the old rule every chip that was bet was a chance.
    """
    machine, held, balance, chances, spun = BY_SLUG[game], bought_chips * SATS, (bought_chips + farmed_chips) * SATS, 0, 0
    bet_sats = bet * SATS
    while balance >= bet_sats:
        paid = play.part(bet_sats, play_round(machine, '', random).paid)
        counted = bought.counted(bet_sats, held)
        held = bought.capped(bought.after_spin(held, bet_sats, counted, paid), balance - bet_sats + paid)
        balance += paid - bet_sats
        chances, spun = chances + counted, spun + bet_sats
    return chances / SATS, spun / SATS


def jackpot_year(random, buyers, farmed, days=YEAR, only_bought=True):
    """buyers: chips a day that are bought for EVR and bet on machines until they are gone. farmed: coins from Quibloom, the same way.
    only_bought: the rule since the economy simulation, that only bought chips are chances. False: the old rule, every chip.

    Returns (EVR in, won with bought chips, won with farmed ones, jackpots, size on an average day).
    """
    edge = 1 - .9553  # the four machines on average
    pot, won, count, sizes = 0.0, [0.0, 0.0], 0, []
    for _day in range(days):
        for step in range(24):
            pot += buyers * CHIP * .8 / 24  # mirrors bank.split_sale and _settle: 80% to the till
            for place, chips in enumerate((buyers, 0 if only_bought else farmed)):
                bet = chips / 24 / edge  # what is bet in all until it is gone
                # mirrors play._apply_jackpot: each bought chip is one chance in jackpot_odds, and it is won from 1 EVR on
                if pot >= 1 and random.random() < 1 - math.exp(-bet / JACKPOT_ODDS):
                    won[place] += pot
                    pot, count = 0.0, count + 1
        sizes.append(pot)
    return buyers * CHIP * .8 * days, won[0], won[1], count, mean(sizes)


def show_jackpot(random, seed):
    title('Jackpot: from which size on a bet brings more than it costs')
    found = tables(seed)
    backs = {slug: back for (slug, _first), (_table, back) in found.items() if BY_SLUG[slug].kind == SLOTS}
    print('machine            edge     EVR in the jackpot at a coin price of 0.01 / 0.002 / 0.0005')
    for slug, back in backs.items():
        print(f'{BY_SLUG[slug].name:18} {1 - back:6.2%}   ' + ' / '.join(f'{(1 - back) * price * JACKPOT_ODDS:,.0f}' for price in (.01, .002, .0005)))
    edge = min(1 - back for back in backs.values())
    print(f'Somebody who buys chips for {CHIP} and plays until they win gets 80% of what they lose back in the same jackpot: '
          f'worth it from {edge * CHIP * JACKPOT_ODDS * .2:,.0f} EVR on. That takes {JACKPOT_ODDS:,} chips of bets, so a purse of thousands of EVR.')
    print(f'A coin that is bet until it is gone is {1 / (1 - .9553):.0f} chances: worth {1 / (1 - .9553) / JACKPOT_ODDS * 100:.4f} EVR for each 100 EVR in the jackpot.')
    title('Jackpot: chances of one player who spins 10 at a time on Lucky Lanterns until they can\'t, with the real reels')
    print('bought   farmed   chips bet   chances now   chances before   chances for each bought chip')
    for held, farmed in ((1000, 0), (1000, 1000), (100, 3000), (0, 3000)):
        runs = [chances_of(random, held, farmed) for _ in range(20)]
        chances, spun = mean(run[0] for run in runs), mean(run[1] for run in runs)
        print(f'{held:6,} {farmed:8,} {spun:11,.0f} {chances:13,.0f} {spun:16,.0f} {chances / held if held else 0:20.1f}')
    print(f'An average of 20 players, so rare big wins swing it. In the long run a bought chip is about {1 / (1 - .9507):.0f} chances on Lucky Lanterns '
          'whether its player also holds farmed coins or not, as every chip was before. Farmed coins are none.')
    title('Jackpot: a year, with bought chips only and with coins from Quibloom in the same machines')
    print('rule              bought a day  farmed a day   EVR in   won by buyers   won by farmers   times   size on a usual day')
    for only_bought in (False, True):
        for buyers, farmed in ((2000, 0), (2000, 2000), (2000, 15_000), (2000, 60_000)):
            runs = [jackpot_year(random, buyers, farmed, only_bought=only_bought) for _ in range(20)]
            one = [mean(run[place] for run in runs) for place in range(5)]
            rule = 'only bought chips' if only_bought else 'every chip (old)'
            print(f'{rule:17} {buyers:12,} {farmed:13,} {one[0]:8,.0f} {one[1]:15,.0f} {one[2]:16,.0f} {one[3]:7.1f} {one[4]:14,.0f}')


# ---------- The daily wheel ----------

def wheel_places(bank):
    """The places of a new wheel as (what, how much, weight). Mirrors daily.wheel_of. Returns also the chips of a day."""
    a_day = bank * daily.USUAL_PART.numerator // daily.USUAL_PART.denominator
    places = [('chips', times, weight) for times, weight in daily.STARTER if times <= a_day]
    places += [('quib', level, weight) for level, weight in enumerate(daily.STARTER_QUIBS) if weight]
    return [*places, ('', 0, daily.STARTER_WEIGHT - sum(weight for *_what, weight in places))], a_day


def wheel_days(random, bank, spinners, days=90, spins_a_day=200, quibs_a_day=3, places=None):
    """`spinners` accounts of one person that spin right after midnight, and collect what they win at once. Returns (chips, Counter of quibs, spins)."""
    first, a_day = wheel_places(bank)
    places = places or first
    chips, quibs, spins = 0, Counter(), 0
    for _day in range(days):
        given, left = 0, quibs_a_day
        for number in range(min(spinners, spins_a_day)):
            shown = [one for one in places if one[0] != 'quib' or left]  # mirrors daily.shown and why_no_quibs
            if max(much for what, much, _w in shown if what == 'chips') > a_day - given:
                break  # mirrors daily.why_closed
            what, much, _weight = random.choices(shown, [weight for *_rest, weight in shown])[0]
            spins += 1
            if what == 'chips':
                chips, given = chips + much, given + much
            elif what == 'quib':
                quibs[much], left = quibs[much] + 1, left - 1
    return chips, quibs, spins


# What it costs on average to get a quib of a level or better with ordinary eggs.
REPLACES = [QUIB_EVR / (sum(CHANCES[level:]) / 100) for level in range(5)]


def show_wheel(random):
    title('Daily wheel: many accounts of one person (100 EVR once from outside, one quib made, 1 day old)')
    places, _a_day = wheel_places(800_000_000)
    total = sum(weight for *_rest, weight in places)
    chips = sum(much * weight for what, much, weight in places if what == 'chips') / total
    better = sum((REPLACES[level] - QUIB_EVR) * weight for what, level, weight in places if what == 'quib') / total
    print(f'One spin: {chips:.2f} chips ({chips * CHIP:.3f} EVR at the price of the counter), {sum(w for what, _m, w in places if what == "quib") / total:.0%} a quib, which saves '
          f'{better:.2f} EVR of ordinary eggs on average. EVR to get a level with ordinary eggs: {", ".join(f"{one:.0f}" for one in REPLACES)}.')
    print('The 100 EVR can be sent out and in again for the next account: deposits.from_outside only asks who sent it. Cost for each account: 5 EVR and fees.')
    print('accounts   once EVR   90 days: spins  chips    uncommon rare epic ultra   EVR saved on eggs   pays back in days')
    for spinners in (10, 20, 50, 200):
        chips, quibs, spins = wheel_days(random, 800_000_000, spinners)
        saved = sum((REPLACES[level] - QUIB_EVR) * count for level, count in quibs.items())
        print(f'{spinners:8} {spinners * QUIB_EVR:10,.0f} {spins:15,} {chips:7,} {quibs[1]:10} {quibs[2]:4} {quibs[3]:4} {quibs[4]:5} {saved:17,.0f} {spinners * QUIB_EVR / (saved / 90):17.1f}')
    for bank in (8_000_000, 800_000, 80_000):
        chips, _quibs, spins = wheel_days(random, bank, 200)
        print(f'With {bank:,} chips in the bank the wheel gives {chips / 90:.0f} chips a day and closes after {spins / 90:.0f} spins.')
    fewer = [(what, much, weight if what != 'quib' else {1: 40, 2: 10, 3: 3, 4: 0}[much]) for what, much, weight in places if what]
    fewer = [one for one in fewer if one[2]]
    fewer.append(('', 0, daily.STARTER_WEIGHT - sum(weight for *_w, weight in fewer)))
    _c, quibs, _s = wheel_days(random, 800_000_000, 50, quibs_a_day=1, places=fewer)
    saved = sum((REPLACES[level] - QUIB_EVR) * count for level, count in quibs.items())
    print(f'With 1 quib a day and weights 40, 10, 3 and no ultra rare: 50 accounts save {saved:,.0f} EVR in 90 days, {50 * QUIB_EVR / (saved / 90):.0f} days to pay back.')
    house, _machines = new_house(1_000_000)
    each = quib_link.daily_sats(house, SimpleNamespace(rules=VALUES, coin='C')) / SATS
    print(f'Chips a day for a well-kept quib: {each:.0f}, worth {each * CHIP:.3f} EVR at the counter against {YEAR_EVR / YEAR:.3f} EVR and '
          f'{YEAR_COIN / YEAR:.1f} coins of upkeep a day. With a shared coin that is {each * YEAR / YEAR_COIN:.0%} of the coin part back. '
          f'All together at most a thousandth of the bank a day: {1_000_000 * .8 / quib_link.PART_OF_BANK / each:.0f} quibs with a bank of 1 million.')


# ---------- One coin for all ----------

def show_shared(random):
    title('One coin for a town (1,000,000 in its chest), a Quibloom game and a casino')
    lost = .0447
    for text, whole, bank in (('a new coin of 1,000,000,000, a quarter of it in the casino', 750_000_000, 250_000_000),
                              ('1,000,000 in each of the three', 1_000_000, 1_000_000)):
        print(text)
        print('  players   rewards    upkeep+shop   quib chips   wheel    lost in casino*   net to players a year   in chests of 1M   on day 90')
        for players in (50, 200, 1000):
            year = fund_year(random, players, whole)
            short = fund_year(random, players, whole, days=90)
            chips = min(3 * players, bank * .8 / quib_link.PART_OF_BANK) * YEAR
            won, _q, _s = wheel_days(random, int(bank * .8), min(players, 200), days=YEAR)
            # *A third of the players bet a third of what they earn, 5 times over, at the average edge of the machines.
            gone = year.paid / 9 * 5 * lost
            net = year.paid - year.back + chips + won - gone
            print(f'{players:9} {year.paid:10,.0f} {year.back:12,.0f} {chips:12,.0f} {won:8,.0f} {gone:14,.0f} {net:22,.0f} {net / 1e6:16.1f} {short.held / 1e6:12.2f}')
    print('Burned: purchases and upkeep go back to the fund here. New games destroy burn_percent of purchases and upkeep_burn_percent of upkeep, see --only burns.')
    year = fund_year(random, 200, 750_000_000)
    for price in (.0005, .002, .01):
        print(f'  200 players who sell all they get: {(year.paid - year.back) / YEAR * price:,.0f} EVR a day of buying needed to hold a price of {price}')


def show_burns(random):
    title('Quibloom: coins that an admin makes so the fund never slows, and coins that burns take out again (a year)')
    print('shop burn  upkeep burn  players  coins made  coins burned  burned of made  paid out     in player hands')
    for shop, upkeep in ((0, 0), (0, 25), (20, 25), (20, 50), (50, 50)):
        values = {**VALUES, 'burn_percent': Decimal(shop), 'upkeep_burn_percent': Decimal(upkeep)}
        for players in (50, 200, 1000):
            one = fund_year(random, players, 1_000_000, values=values, mint=True)
            print(f'{shop:8}% {upkeep:11}% {players:8} {one.minted:11,.0f} {one.burned:13,.0f} {one.burned / max(one.minted, 1):14.0%}'
                  f' {one.paid:12,.0f} {one.held:14,.0f}')


SHOWS = {
    'fund': show_fund, 'farm': show_farm, 'hop': show_hop, 'interest': show_interest, 'odds': show_odds, 'bank': show_bank,
    'jackpot': show_jackpot, 'wheel': show_wheel, 'shared': show_shared, 'burns': show_burns,
}


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--seed', type=int, default=1)
    parser.add_argument('--only', default=','.join(SHOWS), help='some of: ' + ', '.join(SHOWS))
    chosen = parser.parse_args()
    for name in chosen.only.split(','):
        # The same numbers for a part, whether it runs alone or not.
        random = Random(int(hashlib.sha256(f'{chosen.seed} {name}'.encode()).hexdigest()[:12], 16))
        SHOWS[name](random, *([chosen.seed] if name in ('odds', 'bank', 'jackpot') else []))


if __name__ == '__main__':
    main()
