"""The stalls: one for each good, where it is traded for the coin.

A stall holds coins and goods, and its price is the one divided by the other. A trade never lets their product fall, so a
stall can't be emptied. Whoever puts in both, in the proportion of the stall, owns a share of all that lies in it. Every trade
pays a fee. Most of it stays in the stall, so the shares are worth more. The rest goes to the chest and to whoever holds the region.

The town is a customer too: every half hour it buys a little of each good for coins of the chest, and brings it back to the wild.
Otherwise everybody would only sell, and prices would fall until nothing is worth gathering. See _buy.

A bonus from the chest lies at 'bonus:GOOD' and is paid out over a week, so that nobody gets it for a share of one minute.
"""
from decimal import Decimal
from fractions import Fraction
from math import ceil, isqrt

from . import burning, clock, runes, taxes
from .models import COIN, GOODS, Account, Stall, StallShare
from .options import COIN as COIN_AMOUNT, PERCENT, YES_NO, Option
from .turn import SATS, TownError, plain, read_sats

SCALE = 10**18
# One of so many parts of a fee leaves the stall.
LEAVES = 5
AVERAGE_OVER = clock.HOUR
# The chart shows a day.
POINT_EVERY, POINTS = clock.HOUR // 2, 48
BONUS_LASTS = clock.WEEK
# See _slow. In percent a day.
RISES, FALLS = 10, 50
TOGETHER = 10 * clock.MINUTE
# After an outage, the town buys for at most so many half hours.
MOST_TOGETHER = 48

OPTIONS = (
    Option('stall_seed', 'Market', 'Part of the chest that goes into the three stalls at the start', PERCENT, 10, 1, 50,
           help='Shared evenly, with goods of the same value from the wild. The town keeps these shares for good, so there is always something to trade with.', fixed=True),
    *(Option(f'price_{good}', 'Market', f'First price of one {good}, in coins', COIN_AMOUNT, Decimal(price), Decimal('0.00000001'),
             help='From then on trades decide the price.', fixed=True)
      for good, price in (('berry', '0.02'), ('timber', '0.05'), ('crystal', '0.25'))),
    Option('stall_fee', 'Market', 'Fee of a trade', PERCENT, Decimal(1), 0, 10, places=2,
           help='Four fifths stay in the stall for those who stock it. A tenth goes to the chest, and a tenth to the guild that holds the region.'),
    Option('reserve_policy', 'Monetary policy', 'Protect 30 days of essential expenses', YES_NO, False, missing=False,
           help='Limit new discretionary chest spending and new fixed-savings promises to the coins beyond the 30-day guard, scout and civic meal forecast. Already promised payments are protected.'),
    Option('town_buys', 'Market', 'What the town spends on goods, in percent of the chest a day', PERCENT, Decimal('0.2'), 0, 5, places=2, missing=Decimal(0),
           help='A third for each good, a little every half hour. The goods go back to the wild. Without it there are more sellers than buyers, and prices fall.'),
)


FIXED = {'reserve_policy': True}


# ---------- Counting. MarketMath in the game counts the same, see tests/samples/market_cases.json ----------
def up(number, by):
    return -(-number // by)


def work_out(coins, goods, side, amount, fee_parts):
    """What a trade does to a stall. amount: coins for 'buy', goods for 'sell'. fee_parts: of 10000. Rounded in favour of the stall."""
    if side == 'buy':
        fee = up(amount * fee_parts, 10_000)
        get = goods * (amount - fee) // (coins + amount - fee)
        leaves = fee // LEAVES
        after = coins + amount - leaves, goods - get
    else:
        gross = coins * amount // (goods + amount)
        fee = up(gross * fee_parts, 10_000)
        get = gross - fee
        leaves = fee // LEAVES
        after = coins - get - leaves, goods + amount
    return {'get': get, 'fee': fee, 'leaves': leaves, 'after': after}


def moves(before, after):
    """How far a trade moves the price, in hundredths of a percent."""
    return ceil(abs(Fraction(after[0] * before[1], after[1] * before[0]) - 1) * 10_000)


def fee_parts(turn, quib=None):
    """quib: one whose rune lowers the fee, see runes.haggler()."""
    return ceil(int(turn.rules['stall_fee'] * 100) * runes.fee_part(turn, quib))


# ---------- What a stall holds and what it costs ----------
def _unit(good):
    return f'~stall:{good}'


def _holds(land, good):
    """(coins, goods) in a stall."""
    found = dict(Account.objects.filter(land=land, owner=f'stall:{good}', unit__in=(COIN, good)).values_list('unit', 'sats'))
    return found.get(COIN, 0), found.get(good, 0)


def spot(land, good):
    """How many coins one of a good costs right now, as a Fraction. None while there is no stall."""
    coins, goods = _holds(land, good)
    return Fraction(coins, goods) if coins and goods else None


def average(land, good, now=None, over=AVERAGE_OVER):
    """What one of a good cost on average during the last hour, as a Fraction. Each price counts for as long as it stood, so a
    trade that is undone in the same second changes nothing. None while there is no stall."""
    stall = Stall.objects.filter(land=land, good=good).first()
    if stall is None:
        return None
    now = clock.now(land) if now is None else now
    total = seconds = 0
    until = now
    for since, price in reversed(stall.samples):
        lasted = until - max(since, now - over)
        if lasted > 0:
            total += price * lasted
            seconds += lasted
            until = since
        if since <= now - over:
            break
    return Fraction(total, seconds * SCALE) if seconds else Fraction(stall.samples[-1][1], SCALE)


def _slow(stall, now):
    """Follows the price, up by at most RISES percent a day and down by at most FALLS, by how long each price stood. So nobody gets a
    large loan on goods whose price they pushed up themselves, however thin the stall is."""
    price, slow, passed = stall.samples[-1][1], int(stall.slow), max(0, now - stall.slow_at)
    if price > slow:
        return min(price, slow + slow * RISES * passed // (100 * clock.DAY))
    return max(price, slow - slow * FALLS * passed // (100 * clock.DAY))


def slow_price(land, good, now=None):
    """A Fraction, or None while there is no stall."""
    stall = Stall.objects.filter(land=land, good=good).first()
    return Fraction(_slow(stall, clock.now(land) if now is None else now), SCALE) if stall else None


def in_stall(land, good):
    """How much of a good lies in its stall."""
    return _holds(land, good)[1]


def _thin(samples, now):
    """Of what is older than an hour, prices of the same TOGETHER seconds become their average, so that a busy day stays short."""
    found = samples[:1]
    for i in range(1, len(samples)):
        since, price = samples[i]
        ends = samples[i + 1][0] if i + 1 < len(samples) else None
        before = found[-1]
        if ends is not None and ends <= now - AVERAGE_OVER and before[0] // TOGETHER == since // TOGETHER:
            lasted, more = since - before[0], ends - since
            found[-1] = [before[0], (before[1] * lasted + price * more) // (lasted + more)]
        else:
            found.append([since, price])
    return found


def _draw_points(stall, now):
    """Fill in the chart up to now. The last price stood all the time since then."""
    if stall.next_point > now:
        return
    due = (now - stall.next_point) // POINT_EVERY + 1
    stall.history = (stall.history + [stall.samples[-1][1]] * min(due, POINTS))[-POINTS:]
    stall.next_point += due * POINT_EVERY


def _sample(stall, now):
    """Remember the price after something changed what lies in a stall."""
    _draw_points(stall, now)
    stall.slow, stall.slow_at = _slow(stall, now), max(now, stall.slow_at)
    coins, goods = _holds(stall.land_id, stall.good)
    # The price before this moment, if several things happen in the same second, is the one that counted until now.
    samples = [one for one in stall.samples if one[0] < now] + [[now, coins * SCALE // goods]]
    old = [one for one in samples if one[0] <= now - clock.DAY]
    stall.samples = _thin(samples[max(0, len(old) - 1):], now)


# ---------- Bonus ----------
def _let_bonus_flow(stall, town, now):
    """Count what became due of a bonus. town: shares of the town. Returns the part of the town, which goes back to the chest."""
    if not stall.bonus_left:
        stall.bonus_at = now
        return 0
    if now >= stall.bonus_ends:
        due = stall.bonus_left
    else:
        due = stall.bonus_left * max(0, now - stall.bonus_at) // (stall.bonus_ends - stall.bonus_at)
    players = stall.shares - town
    theirs = due * players // stall.shares
    if players:
        stall.bonus_each += theirs * SCALE // players
    stall.bonus_left -= due
    stall.bonus_at = max(now, stall.bonus_at)
    return due - theirs


def _catch_up(turn, stall):
    """Before shares change or a bonus is paid: whoever has shares now gets what came until now."""
    back = _let_bonus_flow(stall, turn.balance('chest', _unit(stall.good)), turn.now)
    turn.move(f'bonus:{stall.good}', 'chest', COIN, back)


def reward(turn, good, sats):
    """Give coins from the chest to everyone who stocks a stall, by their share, over the next week. The part for the town's own
    shares comes back to the chest. Writes its own note. Returns how much was set aside: never more than the chest has."""
    stall = Stall.objects.filter(land=turn.land, good=good).first()
    from .treasury_reserve import discretionary
    sats = min(sats, discretionary(turn))
    if stall is None or sats <= 0:
        return 0
    _catch_up(turn, stall)
    turn.move('chest', f'bonus:{good}', COIN, sats)
    stall.bonus_left += sats
    stall.bonus_ends = turn.now + BONUS_LASTS
    stall.save()
    turn.note('stall_bonus', settler=None, good=good)
    return sats


def _settle(share, stall, shares):
    """Write down what a player's shares earned until now. In memory only."""
    share.fees += shares * (stall.fees_each - share.fees_seen) // SCALE
    share.bonus += shares * (stall.bonus_each - share.bonus_seen) // SCALE
    share.fees_seen, share.bonus_seen = stall.fees_each, stall.bonus_each


# ---------- What a player does ----------
def _stall(turn, data):
    good = data.get('good')
    stall = Stall.objects.filter(land=turn.land, good=good).first() if good in GOODS else None
    if stall is None:
        raise TownError('There is no such stall in this town.')
    return stall


def _worked_out(turn, stall, data):
    side = data.get('side')
    if side not in ('buy', 'sell'):
        raise TownError('Choose whether you want to buy or to sell.')
    amount = read_sats(data.get('amount'))
    before = _holds(turn.land, stall.good)
    found = taxed(turn.land, *before, side, amount, fee_parts(turn, runes.haggler(turn)))
    if found['get'] <= 0:
        raise TownError('That is too little. You would get nothing for it.')
    return side, amount, found, {
        'get': plain(found['get']), 'fee': plain(found['fee']), 'tax': plain(found['tax']), 'moves': plain(moves(before, found['after']) * SATS // 100),
        'price_after': plain(found['after'][0] * SATS // found['after'][1]),
    }


def taxed(land, coins, goods, side, amount, fee_parts):
    """work_out() with the sales tax of the town (taxes.py)."""
    return with_tax(coins, goods, side, amount, fee_parts, taxes.sales_parts(land))


def with_tax(coins, goods, side, amount, fee_parts, tax_parts):
    """work_out() with a sales tax of tax_parts of 10000, in coins and rounded up: out of what a buyer gives, or out of what a seller gets.
    get: what the player gets after it. tax: what the treasury gets. in: what goes into the stall. MarketMath.taxed() in the game counts
    the same, see tests/samples/taxed_cases.json."""
    if side == 'buy':
        tax = up(amount * tax_parts, 10_000)
        found = work_out(coins, goods, side, amount - tax, fee_parts)
        return {**found, 'tax': tax, 'in': amount - tax}
    found = work_out(coins, goods, side, amount, fee_parts)
    tax = min(up(found['get'] * tax_parts, 10_000), found['get'])
    return {**found, 'get': found['get'] - tax, 'tax': tax, 'in': amount}


def quote(turn, data):
    """What a trade would do."""
    return _worked_out(turn, _stall(turn, data), data)[3]


def trade(turn, data):
    """amount: what the player gives, coins to buy and goods to sell. least: the worst result that they agreed to."""
    stall = _stall(turn, data)
    good, place = stall.good, f'stall:{stall.good}'
    side, amount, found, shown = _worked_out(turn, stall, data)
    gives, gets = (COIN, good) if side == 'buy' else (good, COIN)
    quib, holds = runes.haggler(turn), _holds(turn.land, good)[0]
    if found['get'] < read_sats(data.get('least'), 'The least that you want to get'):
        raise TownError(f'The price just changed. You would get {plain(found["get"])} {turn.land.wares[gets].name} now. Look at it again.')
    turn.move(turn.me, place, gives, found['in'])
    turn.move(place, turn.me, gets, found['get'])
    taxes.pay_sales_tax(turn, turn.me if side == 'buy' else place, turn.settler, found['tax'])
    if quib:
        runes.has_haggled(turn, quib, found['in'] if side == 'buy' else found['get'] + found['tax'] + found['fee'], holds)
    if side == 'sell':
        turn.earn(turn.settler, found['get'])
    to_chest = found['leaves'] // 2
    burning.pay_fee(turn, place, to_chest)
    turn.move(place, f'dues:{good}', COIN, found['leaves'] - to_chest)
    stall.fees_each += (found['fee'] - found['leaves']) * SCALE // stall.shares
    _sample(stall, turn.now)
    stall.save()
    turn.note('trade', good=good, side=side, gave=plain(amount), got=shown['get'], fee=shown['fee'])
    return shown


def stock(turn, data):
    """Put coins and goods into a stall. most_goods: the most goods that the player agreed to add to the coins."""
    stall = _stall(turn, data)
    good, place = stall.good, f'stall:{stall.good}'
    coins, most = read_sats(data.get('coins')), read_sats(data.get('most_goods'), 'The most that you want to add')
    all_coins, all_goods = _holds(turn.land, good)
    goods, new = up(coins * all_goods, all_coins), coins * stall.shares // all_coins
    if not new:
        raise TownError('That is too little for a share of this stall.')
    if goods > most:
        raise TownError(f'The price just changed. It takes {plain(goods)} {turn.land.wares[good].name} now. Look at it again.')
    _catch_up(turn, stall)
    share, _is_new = StallShare.objects.get_or_create(stall=stall, settler=turn.settler)
    _settle(share, stall, turn.balance(turn.me, _unit(good)))
    turn.move(turn.me, place, COIN, coins)
    turn.move(turn.me, place, good, goods)
    turn.arrive(turn.me, _unit(good), new)
    share.coins_in += coins
    share.goods_in += goods
    share.save()
    stall.shares += new
    _sample(stall, turn.now)
    stall.save()
    turn.note('stock', good=good)
    return {'coins': plain(coins), 'goods': plain(goods)}


def unstock(turn, data):
    """Take out a part of one's share, in whole percent, as coins and goods."""
    stall = _stall(turn, data)
    good, place = stall.good, f'stall:{stall.good}'
    part = data.get('part')
    if type(part) not in (int, float) or part not in range(1, 101):
        raise TownError('Choose how much to take out, from 1 to 100 percent.')
    part = int(part)
    shares = turn.balance(turn.me, _unit(good))
    if not shares:
        raise TownError('You have no share of this stall.')
    out = shares * part // 100
    all_coins, all_goods = _holds(turn.land, good)
    coins, goods = all_coins * out // stall.shares, all_goods * out // stall.shares
    if not coins and not goods:
        raise TownError('That is too little to take out.')
    _catch_up(turn, stall)
    share = StallShare.objects.get(stall=stall, settler=turn.settler)
    _settle(share, stall, shares)
    turn.depart(turn.me, _unit(good), out)
    turn.move(place, turn.me, COIN, coins)
    turn.move(place, turn.me, good, goods)
    # What was put in and earned is told for the part that stays.
    for name in ('coins_in', 'goods_in', 'fees'):
        setattr(share, name, getattr(share, name) * (shares - out) // shares)
    share.save()
    stall.shares -= out
    _sample(stall, turn.now)
    stall.save()
    turn.note('unstock', good=good)
    return {'coins': plain(coins), 'goods': plain(goods)}


def collect_stall(turn, data):
    """Take the bonus that one's share got."""
    stall = _stall(turn, data)
    share = StallShare.objects.filter(stall=stall, settler=turn.settler).first()
    if share is not None:
        _catch_up(turn, stall)
        _settle(share, stall, turn.balance(turn.me, _unit(stall.good)))
    if share is None or not share.bonus:
        raise TownError('There is no bonus for you to collect yet.')
    paid, share.bonus = share.bonus, 0
    turn.move(f'bonus:{stall.good}', turn.me, COIN, paid)
    turn.earn(turn.settler, paid, income=True)
    share.save()
    stall.save()
    turn.note('collect_stall', good=stall.good)
    return {'coins': plain(paid)}


ACTIONS = {'quote': quote, 'trade': trade, 'stock': stock, 'unstock': unstock, 'collect_stall': collect_stall}


# ---------- What happens by itself ----------
def begin(turn):
    """The town stocks each stall. If the wild has too little for the first price, fewer coins go in, never at another price."""
    each = turn.balance('chest') * turn.rules['stall_seed'] // 100 // len(GOODS)
    for good in GOODS:
        if Stall.objects.filter(land=turn.land, good=good).exists():
            continue
        price = Fraction(turn.rules[f'price_{good}'])
        goods = min(int(each / price), turn.balance('wild', good) // 2)
        coins = min(each, int(goods * price))
        if not coins or not goods:
            continue
        turn.move('chest', f'stall:{good}', COIN, coins)
        turn.move('wild', f'stall:{good}', good, goods)
        shares = isqrt(coins * goods)
        turn.arrive('chest', _unit(good), shares)
        stall = Stall(land=turn.land, good=good, shares=shares, bonus_at=turn.now, next_point=turn.now + POINT_EVERY)
        stall.samples = [[turn.now, coins * SCALE // goods]]
        stall.history = [stall.samples[0][1]]
        stall.slow, stall.slow_at = stall.samples[0][1], turn.now
        stall.save()
        turn.note('stall_opened', good=good)


def tick(turn):
    """The chart goes on, and the town buys. A bonus is counted when somebody's shares change."""
    for stall in Stall.objects.filter(land=turn.land, next_point__lte=turn.now):
        times = (turn.now - stall.next_point) // POINT_EVERY + 1
        _draw_points(stall, turn.now)
        if _buy(turn, stall, times):
            stall.save()
        else:
            stall.save(update_fields=['history', 'next_point'])


def _buy(turn, stall, times):
    """What the town buys at a stall in so many half hours, all at once if nobody looked for a while. It pays no fee, as it would pay itself. So little
    each time that it moves the price by less than the fee of everybody else, and nobody can gain by trading around it."""
    percent = Fraction(turn.rules['town_buys'])
    sats = int(turn.balance('chest') * percent * min(times, MOST_TOGETHER) * POINT_EVERY / (100 * clock.DAY * len(GOODS)))
    if sats and turn.rules.get('reserve_policy'):
        from .treasury_reserve import discretionary
        sats = min(sats, discretionary(turn))
    coins, goods = _holds(turn.land, stall.good)
    get = work_out(coins, goods, 'buy', sats, 0)['get'] if sats else 0
    if not get:
        return False
    place = f'stall:{stall.good}'
    turn.move('chest', place, COIN, sats)
    turn.move(place, 'wild', stall.good, get)
    _sample(stall, turn.now)
    turn.note('town_bought', settler=None, good=stall.good)
    return True


def town_price(land, good, get):
    """Coins that it takes the town to buy so many of a good at its stall now, with no fee like all that the town buys, or None where
    the stall can't sell that many."""
    if get <= 0:
        return 0
    coins, goods = _holds(land, good)
    if not coins or get >= goods:
        return None
    sats = up(coins * get, goods - get)
    while work_out(coins, goods, 'buy', sats, 0)['get'] < get:
        sats += 1
    return sats


def buy_for_town(turn, good, get, payers):
    """The town buys so many of a good at its stall, with no fee, and they go back to the wild, like what it buys every half hour
    (_buy). payers: owners who pay, in order, each as much as it has. Returns the coins, or None where the stall can't sell that many
    or the payers don't have enough, and then nothing moved."""
    sats = town_price(turn.land, good, get)
    if sats is None or sum(turn.balance(one) for one in payers) < sats:
        return None
    if not sats:
        return 0
    place, left = f'stall:{good}', sats
    for one in payers:
        part = min(left, turn.balance(one))
        turn.move(one, place, COIN, part)
        left -= part
    turn.move(place, 'wild', good, get)
    stall = Stall.objects.get(land=turn.land, good=good)
    _sample(stall, turn.now)
    stall.save()
    return sats


def hand_on(turn, good, source, target, some):
    """A part of a stall goes from one player to another. What it earned until now stays with the first."""
    stall = Stall.objects.get(land=turn.land, good=good)
    _catch_up(turn, stall)
    has, shares = turn.balance(source.owner, _unit(good)), []
    for settler in (source, target):
        share, _is_new = StallShare.objects.get_or_create(stall=stall, settler=settler)
        _settle(share, stall, turn.balance(settler.owner, _unit(good)))
        shares.append(share)
    for name in ('coins_in', 'goods_in'):
        part = getattr(shares[0], name) * some // has
        setattr(shares[0], name, getattr(shares[0], name) - part)
        setattr(shares[1], name, getattr(shares[1], name) + part)
    turn.move(source.owner, target.owner, _unit(good), some)
    for share in shares:
        share.save()
    stall.save()


def worth_of(turn, good, some):
    """What so many shares of a stall would get now."""
    coins, goods = _holds(turn.land, good)
    shares = Stall.objects.get(land=turn.land, good=good).shares
    return {COIN: coins * some // shares, good: goods * some // shares}


def state(turn):
    return {
        'fee': f'{turn.rules["stall_fee"]:f}', 'fee_parts': fee_parts(turn, runes.haggler(turn)), 'full_fee_parts': fee_parts(turn),
        'stalls': {stall.good: _show(turn, stall) for stall in Stall.objects.filter(land=turn.land)},
    }


def _show(turn, stall):
    # In memory only: nothing is saved by looking.
    _let_bonus_flow(stall, turn.balance('chest', _unit(stall.good)), turn.now)
    coins, goods = _holds(turn.land, stall.good)
    price = Fraction(coins, goods)
    change = round((price * SCALE / stall.history[0] - 1) * 1000) if stall.history[0] else 0
    return {
        'price': plain(coins * SATS // goods), 'coins': plain(coins), 'goods': plain(goods),
        # In percent, against the oldest point of the chart.
        'change': f'{change / 10:.1f}',
        'history': [plain(one * SATS // SCALE) for one in stall.history],
        'bonus_left': plain(stall.bonus_left),
        'mine': _show_share(turn, stall, coins, goods) if turn.settler else None,
    }


def _show_share(turn, stall, coins, goods):
    share = StallShare.objects.filter(stall=stall, settler=turn.settler).first()
    if share is None:
        return None
    shares = turn.balance(turn.me, _unit(stall.good))
    _settle(share, stall, shares)
    if not shares and not share.bonus:
        return None
    my_coins, my_goods = coins * shares // stall.shares, goods * shares // stall.shares
    return {
        'percent': f'{shares * 10_000 // stall.shares / 100:.2f}',
        'coins_in': plain(share.coins_in), 'goods_in': plain(share.goods_in),
        'coins': plain(my_coins), 'goods': plain(my_goods),
        # In coins at the price of now: the share, and what was put in if it had just been kept.
        'worth': plain(my_coins + my_goods * coins // goods),
        'kept': plain(share.coins_in + share.goods_in * coins // goods),
        'fees': plain(share.fees), 'bonus': plain(share.bonus),
    }
