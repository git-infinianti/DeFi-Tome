"""Taxes, the town budget that players vote on, and the public works that it pays for.

The town works like a country with a central bank and a treasury that are kept apart. The chest is the central bank: it holds the money
of the town, pays guards their wages and keeps the market going by the rules that were fixed when the town opened. Nobody votes on it, and
the budget can never take anything out of it. The treasury is the government: it only has what taxes brought in, it can't borrow, and the
players who pay those taxes decide how it is spent.

Taxes, only in towns that open with the option `taxes`:
- Sales tax on every trade at a stall, in coins, on top of the fee. Whoever buys pays it out of the coins that they give, whoever sells out of
  the coins that they get.
- Income tax on what players earn for work and from what they own: guard wages, pay for scouting, the fees of a region, rent, the interest of
  fixed savings, pay for repairing runes, tips of the night shift and the bonus of a stall. It is taken in the same turn, before the rest pays
  their loans. What players get for selling goods or quibs is not income: the sales tax covers trades.

A round of the budget lasts budget_days. During it everybody who has started can vote: a sales tax and an income tax, each up to the most that
the town allows, and how the treasury is shared out among the lines below. When the round ends:
1. A vote weighs what its player paid in taxes during the last vote_rounds rounds. Many accounts of one person weigh no more than one, and
   nobody can buy weight in the last minute without paying the tax first. With fewer than least_voters the rates and the split stay as they were.
2. The new rates are the weighted middle (median) of the votes, so a few extreme votes move nothing. The new split is the weighted average.
3. The treasury goes to the lines by the new split, at once. What a line does not spend stays with it for the next round.

The lines, which are what a town spends taxes on in real life:
- buyback   public stores: the town buys goods for them when a price is below its average of the day, and the goods go back to the wild. It
            spends its fund evenly over the round, and keeps what it did not need. This comes on top of what the chest buys (market.town_buys).
- repairs   pays back repair_grant of what repairing a building cost, in coins at the price of the stalls, while the fund lasts.
- guards    shared hour by hour among the quibs on guard, by power, on top of their wages.
- roads     a public work. Each level brings roads_percent more of every haul, for everybody.
- seawall   a public work. Each level takes seawall_percent off the damage of storms, for everybody.
- relief    pays relief_percent of what a storm took, in coins at the price of the stalls, less what storm insurance paid for it
            (insurance.py). When the fund is short, everybody who was hit gets the same part of what they lost.
- reserve   goes back to the chest.

Public works have 5 levels. The first costs works_coin, each further one twice as much. They have to be kept: every round works_upkeep of what
the levels cost comes out of their fund, and when the fund can't pay it, the work loses a level. What works cost goes to the chest, like
wages that the town pays, so nothing vanishes. Nothing here is ever made out of nothing either: all that is paid came from taxes.
"""
from decimal import Decimal
from fractions import Fraction

from .clock import DAY, HOUR
from .models import COIN, GOODS, Budget, BudgetVote, Resident, Settler, Stall, TaxPaid, Works
from .options import COIN as COINS, PERCENT, WHOLE, YES_NO, Option, OptionError
from .turn import SATS, TownError, plain

GROUP = 'Taxes and the town budget'
OPTIONS = (
    Option('taxes', GROUP, 'The town has taxes and a budget that players vote on', YES_NO, True, missing=False,
           help='A treasury apart from the chest. It only gets what taxes bring in, and the players who pay them vote on how it is spent.'),
    Option('sales_tax', GROUP, 'Sales tax on a trade at a stall, at the start', PERCENT, Decimal('0.5'), 0, 10, places=2,
           help='In coins, on top of the fee. Voters can change it up to the most below.'),
    Option('sales_tax_most', GROUP, 'The most sales tax that voters can choose', PERCENT, Decimal(2), 0, 10, places=2),
    Option('income_tax', GROUP, 'Income tax at the start', PERCENT, 5, 0, 50,
           help='On wages, pay for scouting, fees of a region, rent, interest of fixed savings and other pay. Not on selling goods or quibs.'),
    Option('income_tax_most', GROUP, 'The most income tax that voters can choose', PERCENT, 20, 0, 50),
    Option('budget_days', GROUP, 'Days that a round of the budget lasts', WHOLE, 7, 1, 30),
    Option('vote_rounds', GROUP, 'Rounds of taxes that a vote weighs', WHOLE, 4, 1, 52,
           help='A vote weighs what its player paid in taxes during so many rounds up to the end of this one.'),
    Option('least_voters', GROUP, 'Fewest voters for a vote to count', WHOLE, 3, 1, 1000,
           help='With fewer, the tax rates and the split stay as they were.'),
    Option('repair_grant', GROUP, 'Part of a repair that the repair fund pays back', PERCENT, 50, 0, 100),
    Option('relief_percent', GROUP, 'Part of a storm loss that the relief fund pays', PERCENT, 50, 0, 100),
    Option('works_coin', GROUP, 'What the first level of a public work costs', COINS, Decimal(100), 0, 1_000_000_000,
           help='Each further level costs twice as much. There are 5.'),
    Option('works_upkeep', GROUP, 'What public works cost to keep each round', PERCENT, 5, 0, 100,
           help='In percent of what their levels cost. A work that its fund can not keep loses a level.'),
    Option('roads_percent', GROUP, 'More of every haul with each level of the roads', PERCENT, 3, 0, 20),
    Option('seawall_percent', GROUP, 'Less storm damage with each level of the sea wall', PERCENT, 8, 0, 20),
)

TREASURY, CHEST = 'treasury', 'chest'
LINES = ('buyback', 'repairs', 'guards', 'roads', 'seawall', 'relief', 'reserve')
NAMES = {
    'buyback': 'Public stores', 'repairs': 'Repair grants', 'guards': 'Guard pay', 'roads': 'Roads', 'seawall': 'Sea wall',
    'relief': 'Storm relief', 'reserve': 'Back to the chest',
}
WORKS = ('roads', 'seawall')
# Of 10000, until the first vote that counts.
FIRST_SPLIT = {'buyback': 2000, 'repairs': 1000, 'guards': 1500, 'roads': 1500, 'seawall': 1000, 'relief': 1000, 'reserve': 2000}
MOST_LEVEL = 5
ALL = 10_000


def check_options(chosen):
    if chosen['sales_tax'] > chosen['sales_tax_most']:
        raise OptionError('The sales tax at the start can be at most the most that voters can choose.')
    if chosen['income_tax'] > chosen['income_tax_most']:
        raise OptionError('The income tax at the start can be at most the most that voters can choose.')


def fund(line):
    """Where the coins of a line lie. The reserve has none: it goes to the chest at once."""
    return CHEST if line == 'reserve' else f'fund:{line}'


def is_on(rules):
    return bool(rules['taxes'])


def current(land):
    return Budget.objects.filter(land=land, is_over=False).first() if is_on(land.rules) else None


def _parts(value):
    """A percentage as parts of 10000."""
    return int(Decimal(value) * 100)


# ---------- Taking taxes ----------

def _record(turn, settler_id, sats):
    budget = current(turn.land)
    if budget is None or not sats:
        return
    row, _is_new = TaxPaid.objects.get_or_create(budget=budget, settler_id=settler_id)
    row.sats += sats
    row.save(update_fields=['sats'])


def sales_parts(land):
    budget = current(land)
    return budget.sales_tax if budget else 0


def sales_tax(land, coins):
    """The sales tax on so many coins of a trade, rounded up."""
    return -(-coins * sales_parts(land) // ALL)


def pay_sales_tax(turn, source, settler, sats):
    """source: the owner that the coins come from, the player or the stall. The caller notes it."""
    if sats:
        turn.move(source, TREASURY, COIN, sats)
        _record(turn, settler.pk, sats)


def take_income_tax(turn):
    """What players earned in this turn that is income. turn.py calls this before their loans are paid."""
    taxed, turn.taxed = turn.taxed, {}
    budget = current(turn.land)
    if budget is None or not budget.income_tax:
        return
    for settler_id, sats in sorted(taxed.items()):
        owner = f'settler:{settler_id}'
        tax = min(sats * budget.income_tax // ALL, turn.balance(owner))
        if tax <= 0:
            continue
        turn.move(owner, TREASURY, COIN, tax)
        _record(turn, settler_id, tax)
        if settler_id in turn.earned:
            turn.earned[settler_id] = max(0, turn.earned[settler_id] - tax)
        turn.note('income_tax', settler=Settler.objects.get(pk=settler_id), tax=plain(tax))


# ---------- What the funds pay for ----------

def _value(land, goods):
    """What goods are worth at the stalls now, in satoshis of the coin."""
    from . import market
    total = 0
    for good, sats in goods.items():
        price = market.spot(land, good)
        if price and sats:
            total += int(price * sats)
    return total


def repair_grant(turn, price):
    """A player repaired something for these goods. The repair fund pays back a part, in coins. Inside the turn of the repair, before its note.
    Returns what it paid."""
    if not is_on(turn.rules) or not turn.rules['repair_grant']:
        return 0
    sats = min(_value(turn.land, price) * turn.rules['repair_grant'] // 100, turn.balance(fund('repairs')))
    turn.move(fund('repairs'), turn.me, COIN, sats)
    return sats


def relief(turn, lost, insured=None):
    """A storm took goods. lost: {Settler: {good: sats}}. Pays everybody the same part of what they lost, at most relief_percent.
    insured: {Settler: coins} that storm insurance paid for the same storm (insurance.py). Relief only pays on the rest, as public relief
    does in most countries, so that a storm never brings more than it takes. Empty in towns without insurance, which keep their rules."""
    if not is_on(turn.rules) or not turn.rules['relief_percent'] or not lost:
        return
    insured = insured or {}
    claims = {
        settler: max(0, _value(turn.land, goods) - insured.get(settler, 0)) * turn.rules['relief_percent'] // 100 for settler, goods in lost.items()
    }
    total, has = sum(claims.values()), turn.balance(fund('relief'))
    if not total or not has:
        return
    part = min(Fraction(1), Fraction(has, total))
    paid = {}
    for settler, claim in sorted(claims.items(), key=lambda one: one[0].pk):
        sats = int(claim * part)
        if sats:
            turn.move(fund('relief'), settler.owner, COIN, sats)
            turn.earn(settler, sats)
            paid[str(settler.pk)] = plain(sats)
    if paid:
        turn.note('storm_relief', settler=None, paid=paid, part=str(part.numerator * 100 // part.denominator))


def level(land, what):
    if not is_on(land.rules):
        return 0
    return Works.objects.filter(land=land, what=what).values_list('level', flat=True).first() or 0


def roads_factor(land):
    """What roads add to every haul, as a Fraction."""
    return Fraction(100 + level(land, 'roads') * land.rules['roads_percent'], 100) if is_on(land.rules) else Fraction(1)


def seawall_factor(land):
    """The part of storm damage that the sea wall leaves, as a Fraction."""
    return Fraction(max(0, 100 - level(land, 'seawall') * land.rules['seawall_percent']), 100) if is_on(land.rules) else Fraction(1)


def cost_of(rules, number):
    """What level `number` of a public work costs, in satoshis."""
    return int(rules['works_coin'] * SATS) * 2 ** (number - 1)


def built(rules, levels):
    """What all levels up to this cost together."""
    return sum(cost_of(rules, number) for number in range(1, levels + 1))


def _keep_works(turn):
    """At the end of a round: each work pays its upkeep, and builds what its fund allows."""
    changed = {}
    for work in Works.objects.filter(land=turn.land).order_by('id'):
        source = fund(work.what)
        upkeep = built(turn.rules, work.level) * turn.rules['works_upkeep'] // 100
        has = turn.balance(source)
        if upkeep > has:
            turn.move(source, CHEST, COIN, has)
            work.level -= 1
        else:
            turn.move(source, CHEST, COIN, upkeep)
        while work.level < MOST_LEVEL and turn.balance(source) >= cost_of(turn.rules, work.level + 1):
            turn.move(source, CHEST, COIN, cost_of(turn.rules, work.level + 1))
            work.level += 1
        work.save(update_fields=['level'])
        changed[work.what] = work.level
    return changed


def _guards(turn, sats):
    """Share coins among the quibs on guard, by power. Returns what was paid."""
    guards = list(Resident.objects.filter(land=turn.land, job=Resident.GUARD, status=Resident.HERE).select_related('settler').order_by('id'))
    total = sum(one.power for one in guards)
    if not total or not sats:
        return 0
    paid = {}
    for one in guards:
        paid[one.settler] = paid.get(one.settler, 0) + sats * one.power // total
    done = 0
    for settler, part in sorted(paid.items(), key=lambda one: one[0].pk):
        if part:
            turn.move(fund('guards'), settler.owner, COIN, part)
            turn.earn(settler, part)
            done += part
    return done


def _stores(turn, sats):
    """Buy goods for the public stores where a price is below its average of the day. Returns what was spent."""
    from . import market
    spent = 0
    for good in GOODS:
        stall = Stall.objects.filter(land=turn.land, good=good).first()
        average = market.average(turn.land, good, turn.now, DAY)
        price = market.spot(turn.land, good)
        some = sats // len(GOODS)
        if stall is None or not price or average is None or price >= average or not some:
            continue
        coins, goods = market._holds(turn.land, good)
        get = market.work_out(coins, goods, 'buy', some, 0)['get']
        if not get:
            continue
        place = f'stall:{good}'
        turn.move(fund('buyback'), place, COIN, some)
        turn.move(place, 'wild', good, get)
        market._sample(stall, turn.now)
        stall.save()
        spent += some
    return spent


def _spend(turn, budget, until):
    """What the funds for guards and stores spend up to a time: evenly over what is left of the round."""
    until = min(until, budget.ends)
    at = max(budget.spent_until, budget.began)
    if until <= at or until - at < HOUR and until < budget.ends:
        return
    left = budget.ends - at
    guards = turn.balance(fund('guards')) * (until - at) // left
    stores = turn.balance(fund('buyback')) * (until - at) // left
    paid, bought = _guards(turn, guards), _stores(turn, stores)
    budget.spent_until = until
    budget.save(update_fields=['spent_until'])
    if paid or bought:
        turn.note('budget_spent', settler=None, guards=plain(paid), stores=plain(bought))


# ---------- The vote ----------

def weights(turn, budget):
    """settler id -> what their vote weighs: the taxes that they paid in the rounds that count, up to this one."""
    found = {}
    rows = TaxPaid.objects.filter(budget__land=turn.land, budget__number__gt=budget.number - turn.rules['vote_rounds'], budget__number__lte=budget.number)
    for settler_id, sats in rows.values_list('settler_id', 'sats'):
        found[settler_id] = found.get(settler_id, 0) + sats
    return found


def _middle(pairs):
    """The weighted median of (value, weight): the value where half of all weight is reached."""
    pairs = sorted(pairs)
    total, seen = sum(weight for _value, weight in pairs), 0
    for value, weight in pairs:
        seen += weight
        if 2 * seen >= total:
            return value
    return pairs[-1][0]


def tally(turn, budget):
    """(sales tax, income tax, split, voters) that the votes of a round decide."""
    weigh = weights(turn, budget)
    votes = [(vote, weigh.get(vote.settler_id, 0)) for vote in budget.votes.order_by('id')]
    votes = [(vote, weight) for vote, weight in votes if weight > 0]
    if len(votes) < turn.rules['least_voters']:
        return budget.sales_tax, budget.income_tax, budget.split, len(votes)
    total = sum(weight for _vote, weight in votes)
    split = {line: sum(vote.split.get(line, 0) * weight for vote, weight in votes) // total for line in LINES}
    split['reserve'] += ALL - sum(split.values())
    return (
        min(_middle([(vote.sales_tax, weight) for vote, weight in votes]), _parts(turn.rules['sales_tax_most'])),
        min(_middle([(vote.income_tax, weight) for vote, weight in votes]), turn.rules['income_tax_most'] * 100),
        split, len(votes),
    )


def _end_round(turn, budget):
    _spend(turn, budget, budget.ends)
    sales, income, split, voters = tally(turn, budget)
    has = turn.balance(TREASURY)
    spent = {}
    for line in LINES:
        sats = has * split[line] // ALL if line != 'reserve' else 0
        spent[line] = sats
    spent['reserve'] = has - sum(spent.values())
    for line, sats in spent.items():
        turn.move(TREASURY, fund(line), COIN, sats)
    works = _keep_works(turn)
    budget.is_over, budget.voters = True, voters
    budget.spent = {line: plain(sats) for line, sats in spent.items()}
    budget.save(update_fields=['is_over', 'voters', 'spent'])
    turn.note('budget', settler=None, number=budget.number, voters=voters, sales_tax=sales, income_tax=income, split=split,
              spent=budget.spent, works=works)
    return Budget.objects.create(
        land=turn.land, number=budget.number + 1, began=budget.ends, ends=budget.ends + turn.rules['budget_days'] * DAY,
        sales_tax=sales, income_tax=income, split=split, spent_until=budget.ends,
    )


def _read_rate(value, most, what):
    try:
        number = Decimal(str(value)[:12].strip())
    except ArithmeticError:
        raise TownError(f'The {what} must be a number.') from None
    if not number.is_finite() or number < 0 or number * 100 != int(number * 100):
        raise TownError(f'The {what} must be a percentage with at most two decimal places.')
    if number > most:
        raise TownError(f'The {what} can be at most {most:f}%.')
    return int(number * 100)


def vote(turn, data):
    """data: sales_tax and income_tax in percent, split: {line: whole percent}, together 100."""
    budget = current(turn.land)
    if budget is None:
        raise TownError('This town has no taxes and no budget.')
    split = data.get('split')
    if not isinstance(split, dict) or set(split) - set(LINES):
        raise TownError('Share out the budget among its lines.')
    parts = {}
    for line in LINES:
        value = split.get(line, 0)
        if type(value) not in (int, float) or value != int(value) or not 0 <= value <= 100:
            raise TownError(f'{NAMES[line]} needs a whole percentage from 0 to 100.')
        parts[line] = int(value) * 100
    if sum(parts.values()) != ALL:
        raise TownError('The parts of the budget have to add up to 100%.')
    sales = _read_rate(data.get('sales_tax'), turn.rules['sales_tax_most'], 'sales tax')
    income = _read_rate(data.get('income_tax'), Decimal(turn.rules['income_tax_most']), 'income tax')
    BudgetVote.objects.update_or_create(
        budget=budget, settler=turn.settler, defaults={'sales_tax': sales, 'income_tax': income, 'split': parts},
    )
    turn.note('budget_vote', number=budget.number)
    return {'weight': plain(weights(turn, budget).get(turn.settler.pk, 0))}


ACTIONS = {'budget_vote': vote}


# ---------- Time ----------

def begin(turn):
    if not is_on(turn.rules):
        return
    Budget.objects.create(
        land=turn.land, number=1, began=turn.now, ends=turn.now + turn.rules['budget_days'] * DAY, sales_tax=_parts(turn.rules['sales_tax']),
        income_tax=turn.rules['income_tax'] * 100, split=FIRST_SPLIT, spent_until=turn.now,
    )
    for what in WORKS:
        Works.objects.create(land=turn.land, what=what)


def tick(turn):
    budget = current(turn.land)
    if budget is None:
        return
    while budget.ends <= turn.now:
        budget = _end_round(turn, budget)
    _spend(turn, budget, turn.now // HOUR * HOUR)


# ---------- What the screen shows ----------

def _percent(parts):
    return plain(parts * SATS // 100)


def state(turn):
    """
    null where the town has no taxes, or {
      sales_tax, income_tax, sales_most, income_most   percent as text. sales_parts: the sales tax of 10000, for counting a trade
      treasury     coins that taxes brought in this round so far
      round        {number, left, lasts}: seconds
      split        line -> percent as text, what the treasury gets when the round ends unless the vote changes it
      lines        [[line, name]] in their order
      funds        line -> coins as text that it has, not the reserve
      works        what -> {level, most, percent, next, upkeep}: next: what the next level costs, null at the most. upkeep: a round
      grants       {repair, relief}: percent
      voters, least_voters, vote_rounds
      mine         null where nobody is signed in, or {weight, share, vote}: weight: coins of tax that count. share: percent of all weight.
                   vote: {sales_tax, income_tax, split} or null
      last         null, or {number, voters, spent: line -> coins}
    }
    """
    budget = current(turn.land)
    if budget is None:
        return None
    rules = turn.rules
    weigh = weights(turn, budget)
    total = sum(weigh.values())
    mine = None
    if turn.settler is not None:
        vote_now = budget.votes.filter(settler=turn.settler).first()
        weight = weigh.get(turn.settler.pk, 0)
        mine = {
            'weight': plain(weight), 'share': _percent(weight * ALL // total) if total else '0',
            'vote': None if vote_now is None else {
                'sales_tax': _percent(vote_now.sales_tax), 'income_tax': _percent(vote_now.income_tax),
                'split': {line: vote_now.split.get(line, 0) // 100 for line in LINES},
            },
        }
    last = Budget.objects.filter(land=turn.land, is_over=True).order_by('-number').first()
    works = {}
    for work in Works.objects.filter(land=turn.land).order_by('id'):
        works[work.what] = {
            'level': work.level, 'most': MOST_LEVEL, 'percent': rules[f'{work.what}_percent'] * work.level,
            'next': plain(cost_of(rules, work.level + 1)) if work.level < MOST_LEVEL else None,
            'upkeep': plain(built(rules, work.level) * rules['works_upkeep'] // 100),
        }
    return {
        'sales_tax': _percent(budget.sales_tax), 'income_tax': _percent(budget.income_tax), 'sales_parts': budget.sales_tax,
        'sales_most': f'{Decimal(rules["sales_tax_most"]).normalize():f}', 'income_most': str(rules['income_tax_most']),
        'treasury': plain(turn.balance(TREASURY)),
        'round': {'number': budget.number, 'left': max(0, budget.ends - turn.now), 'lasts': budget.ends - budget.began},
        'split': {line: _percent(budget.split.get(line, 0)) for line in LINES},
        'lines': [[line, NAMES[line]] for line in LINES],
        'funds': {line: plain(turn.balance(fund(line))) for line in LINES if line != 'reserve'},
        'works': works,
        'grants': {'repair': rules['repair_grant'], 'relief': rules['relief_percent']},
        'voters': budget.votes.count(), 'least_voters': rules['least_voters'], 'vote_rounds': rules['vote_rounds'],
        'mine': mine,
        'last': None if last is None else {'number': last.number, 'voters': last.voters, 'spent': last.spent},
    }
