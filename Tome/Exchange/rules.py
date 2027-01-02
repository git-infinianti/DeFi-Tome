"""The numbers of the game, and the rules that need no network and no database."""
import hashlib
import hmac
import random
from collections import namedtuple
from datetime import timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from statistics import median

from django.conf import settings

from Chain.chain import ChainError

from .models import Company, Term

FULL = 100
# Percent of what a quib gets done. They multiply.
TALENT, WANTED, CHIEF, LUNCH = 125, 150, 150, 150
# A bull or bear market is this change of all prices together over this time. It moves the part of the workers by so many points.
SEASON_CHANGE, SEASON_DAYS, SEASON_POINTS = Decimal('0.05'), 7, 10
BEAR_LUNCH = 50
# Between two looks at who has the coin.
LOOK_HOURS = (3, 15)
# What all coins in people's hands count for together at one look. So coins that were just made can't outweigh the looks before.
LOOK = 10 ** 12
# Percent of all coins there are that somebody needs, besides more than half of those in people's hands, to run the company.
LEAST_OF_ALL = 20
# What a lunch is worth when nobody chose a price, in EVR.
LUNCH_WORTH = Decimal('0.05')
# How far a clue can be off, in percent of the truth, by how long an average quib has looked into it.
CLUES = ((4 * 3600, 60), (24 * 3600, 30), (72 * 3600, 10))

Setting = namedtuple('Setting', 'key label help default least most places')
TERMS = (
    Setting('fee', 'Fee on trades (%)', 'Whoever takes an order for the coin in the market of this site pays this, in EVR: a buyer on top of the price, a seller out of what they get. It is what the company earns.',
            Decimal('1'), Decimal('0'), Decimal('2'), 2),
    Setting('workers', 'Part for the quibs that work (%)', 'Of everything the company earns. The rest is for the shareholders.', Decimal(40), Decimal(20), Decimal(80), 0),
    Setting('lunch', 'Price of a lunch', 'In the coin. A quib that had lunch gets half as much more done until the earnings day, which is worth little in a quiet week, so keep it cheap. Leave it empty when you start a company to get a price worth about 0.05 EVR.', Decimal(1), None, Decimal(1_000_000), 8),
    Setting('days', 'Days between two earnings days', '', Decimal(7), Decimal(3), Decimal(30), 0),
    Setting('weekly_payroll', 'Weekly funded payroll budget',
            'In this company’s own coin. The budget is prorated to its earnings period and divided by work points; when the funded reserve covers less than 30 days, future wages are reduced. Zero disables new funded wages. Existing earnings and already allocated wages stay owed.',
            Decimal(0), Decimal(0), Decimal(21_000_000_000), 8),
)


def read_terms(values, units):
    """The terms that somebody typed, checked, as text."""
    found = {}
    for one in TERMS:
        try:
            raw = values.get(one.key, '')
            if one.key == 'weekly_payroll' and raw in ('', None):
                raw = one.default
            number = Decimal(str(raw).strip()[:40])
        except InvalidOperation as exc:
            raise ChainError(f'{one.label}: type a number.') from exc
        places = min(one.places, units) if one.key in ('lunch', 'weekly_payroll') else one.places
        least = Decimal(1).scaleb(-units) if one.least is None else one.least
        if not number.is_finite() or not least <= number <= one.most:
            raise ChainError(f'{one.label}: choose from {least:f} to {one.most:f}.')
        if number != round(number, places):
            raise ChainError(f'{one.label}: use at most {places} decimal places.' if places else f'{one.label}: use a whole number.')
        found[one.key] = f'{number.normalize():f}'
    return found


def suggested_lunch(price, units):
    """A cheap lunch in coins of which one costs so much EVR, or None when nobody knows, as text."""
    step = Decimal(1).scaleb(-units)
    coins = LUNCH_WORTH / price if price else next(one.default for one in TERMS if one.key == 'lunch')
    coins = min(Decimal(1_000_000), max(step, coins))
    rounded = coins.quantize(Decimal(1).scaleb(max(coins.adjusted(), -units)))  # one digit that counts
    return f'{max(step, rounded).normalize():f}'


def term_value(company, key):
    return Decimal(company.terms[key])


def lunch_price(company, term):
    """Half in a bear market, but never less than the smallest amount."""
    price = term_value(company, 'lunch')
    if term.season == Term.BEAR:
        step = Decimal(1).scaleb(-company.units)
        price = max(step, (price * BEAR_LUNCH / 100).quantize(step))
    return price


def workers_percent(company, term):
    change = {Term.BULL: SEASON_POINTS, Term.BEAR: -SEASON_POINTS}.get(term.season, 0)
    return min(90, max(10, int(term_value(company, 'workers')) + change))


def points(job, company, term, seconds, has_lunch):
    """What a quib gets done in so many seconds."""
    value = Fraction(job.power * max(0, int(seconds)))
    for applies, percent in (
        (job.talent == company.trade, TALENT), (job.talent == term.wanted, WANTED),
        (company.chief_id == job.quib_id, CHIEF), (has_lunch, LUNCH),
    ):
        if applies and job.kind == job.WORK:
            value = value * percent / 100
    return int(value)


def season(changes):
    """changes: for each company with a usual price this week and the week before, the one divided by the other."""
    if not changes:
        return Term.CALM
    # The middle one, so that a single company can't turn the season of all.
    middle = median(changes) - 1
    return Term.BULL if middle >= SEASON_CHANGE else Term.BEAR if middle <= -SEASON_CHANGE else Term.CALM


def wanted(block):
    """Which kind of quib is in demand. Anybody can work it out from the block."""
    trades = [key for key, _label in Company.TRADES]
    return trades[int(hashlib.sha256(f'quib-exchange:{block}'.encode()).hexdigest(), 16) % len(trades)]


def next_look(now, ends_at):
    """Nobody knows the moment before, so having the coin only for the count does not work."""
    hours = random.SystemRandom().uniform(*LOOK_HOURS)
    return min(now + timedelta(hours=hours), max(now, ends_at))


def share_out(sats, weights, step=1):
    """key -> its part of sats, rounded down to whole steps. Together never more than sats."""
    total = sum(weights.values())
    if not total or sats <= 0:
        return {}
    parts = {key: sats * weight // total // step * step for key, weight in weights.items()}
    return {key: part for key, part in parts.items() if part}


def clue(term, user_id, researched, truth):
    """(low, high) around what the company earned so far, or None as long as too little is known.

    researched: seconds of an average quib. The same person always gets the same error, so asking again tells nothing new.
    """
    off = next((percent for need, percent in reversed(CLUES) if researched >= need), None)
    if off is None:
        return None
    text = f'exchange-clue:{term.pk}:{user_id}:{off}'
    place = int(hmac.new(settings.SECRET_KEY.encode(), text.encode(), 'sha256').hexdigest(), 16) % 101
    return truth * (10_000 - off * place) // 10_000, truth * (10_000 + off * (100 - place)) // 10_000
