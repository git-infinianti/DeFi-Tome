"""The town quibs of a town: quibs that the system owns, working as government employees.

A town is populated by real players' quibs only. The one exception is a job that the town needs done and that no player's quib
does: then the system generates a fully grown quib of its own for it. For now there is one such job, caretaker in the daycare
(daycare.py), and only when quiblings are paid for and wait, and no caretaker of a player has room for them. The system always
tries to keep such quiblings cared for, but adds no more town quibs than it takes for that, and players always come first: as soon as a
caretaker of a player has room, the town caretaker hands its quiblings over, and a town caretaker with nobody to look after leaves.

Money, as a government does it:
- What a town quib earns goes back to the town. The daycare upkeep of the quiblings that it looks after goes to the chest.
- A town quib is paid for with food, like any quib. Generating one takes civic_start_days of meals (what raising it takes), and
  on duty it eats one meal a day, a day ahead. A meal is what a quib of a player eats: food_percent of the berries that an average
  quib gathers in a day. The town buys the berries at its stall with no fee, like all that it buys (market.py), and they go back to
  the wild. So the coins go to the stall, to the players who stock it, and never leave the town.
- The admin covers the first costs: when the town opens, civic_fund percent of the coins in its chest are set aside for its town quibs
  ('civic'), enough for the first few weeks. Once that is spent, the chest pays: coins that would otherwise go to wages, prizes and bonuses. Where neither can pay
  for a meal, the town caretaker leaves, and the system tries again when time passes.

Proof of game: nothing here reads a clock, a setting or chance outside the record. Every turn that hires, feeds or lets one go is a
deed that the sites that guard the town do again, the town quibs are rows of the town in its snapshot, and each of these events names the
resident, what it cost and who paid (civic_hired, civic_fed, civic_left).
"""
from decimal import Decimal
from fractions import Fraction

from django.contrib.auth import get_user_model

from .clock import DAY
from .models import BERRY, COIN, Resident, Settler
from .options import PERCENT, WHOLE, YES_NO, Option
from .turn import plain

GROUP = 'Town quibs'
OPTIONS = (
    Option('town_quibs', GROUP, 'The town keeps caretakers of its own in the daycare when players have none with room', YES_NO, True, missing=False,
           help='Fully grown quibs of the system, as town employees. Only as many as the quiblings that wait need, and they leave as soon as '
                'a caretaker of a player has room. What they earn goes to the chest.'),
    Option('civic_fund', GROUP, 'Part of the opening coins that the admin sets aside for town quibs', PERCENT, Decimal('0.01'), 0, 5, places=2, missing=0,
           help='Pays the first town caretakers and their food: with the usual options about 3 of them for their first weeks. After that the chest pays.'),
    Option('civic_start_days', GROUP, 'Meals that it takes to generate a grown town caretaker', WHOLE, 7, 0, 60, missing=7,
           help='Bought at the berry stall, like the meal that it eats each day. The berries go back to the wild.'),
    Option('civic_most', GROUP, 'Most town caretakers at once', WHOLE, 3, 1, 20, missing=3),
)

FUND, CHEST = 'civic', 'chest'
TOWN_USER = 'frontier-town'
TOWN_NAME = 'Town caretaker'
# What a town quib looks like, and so which path the quiblings that it raises take (daycare.py): the sun path, of good care.
TOWN_FORM = 'solquib'


def is_on(rules):
    return bool(rules['town_quibs'])


# ---------- The owner ----------

def town_settler(turn):
    """The owner of the town quibs of this town. Made the first time, inside a turn, so that a Replay makes it at the same place."""
    found = Settler.objects.filter(land=turn.land, is_town=True).first()
    if found is not None:
        return found
    settler = Settler(land=turn.land, is_town=True)
    if turn.is_replay:
        from .deeds import _nobody
        settler.user_id = 0
        settler.save()
        settler.user = _nobody(settler.pk)
        settler.save(update_fields=['user'])
    else:
        settler.user = _town_user()
        settler.save()
    return settler


def _town_user():
    """An account that nobody can sign in to, the same for the town quibs of every town. bulk_create, since a new account of a site gets a
    wallet and gifts."""
    people = get_user_model()
    people.objects.bulk_create([people(username=TOWN_USER, password='!', is_active=False)], ignore_conflicts=True)
    return people.objects.get(username=TOWN_USER)


# ---------- What it costs ----------

def meal(turn):
    """Berries that a town quib eats in a day, in satoshis: those of an average quib of a player. 0 where nobody eats."""
    from . import work
    if not turn.rules['food_percent']:
        return 0
    return work._up(work.a_day(turn, BERRY) * turn.rules['food_percent'] / 100, work.STEP)


def _buy(turn, meals):
    """The town buys so many meals, from the civic fund first, then from the chest. Returns (coins, {payer: coins}), or None."""
    from . import market
    berries = meal(turn) * meals
    fund = turn.balance(FUND)
    sats = market.buy_for_town(turn, BERRY, berries, (FUND, CHEST))
    if sats is None:
        return None
    return sats, {FUND: min(fund, sats), CHEST: sats - min(fund, sats)}


def _paid(who):
    return {key: plain(value) for key, value in who.items() if value}


def begin(turn):
    """The town opens: the admin's part for the town quibs goes from the chest to the fund."""
    sats = int(turn.balance(CHEST) * Fraction(turn.rules['civic_fund']) / 100)
    if sats:
        turn.move(CHEST, FUND, COIN, sats)
        turn.note('civic_fund', settler=None, coins=plain(sats))


# ---------- Hiring and letting go ----------

def on_duty(turn, job):
    return Resident.objects.filter(land=turn.land, settler__is_town=True, quib__isnull=True, status=Resident.HERE, job=job).select_related('settler').order_by('id')


def hire(turn, job, at):
    """Generate a grown town quib for a job, if the town can pay for it. Returns the Resident, or None."""
    if on_duty(turn, job).count() >= turn.rules['civic_most']:
        return None
    bought = _buy(turn, turn.rules['civic_start_days'] + 1)
    if bought is None:
        return None
    sats, who = bought
    resident = Resident.objects.create(
        land=turn.land, settler=town_settler(turn), status=Resident.HERE, power=10_000, talent=BERRY, job=job, job_began=at,
        job_data={'fed_until': at + DAY},
    )
    turn.note('civic_hired', settler=None, resident=resident.pk, job=job, coins=plain(sats), paid_by=_paid(who))
    return resident


def let_go(turn, resident, why):
    """A town quib leaves: nobody needs it, a player's quib took the job, or the town can't feed it. It was never an asset."""
    resident.status, resident.job, resident.job_ends, resident.job_data = Resident.GONE, Resident.IDLE, None, {}
    resident.save(update_fields=['status', 'job', 'job_ends', 'job_data'])
    turn.note('civic_left', settler=None, resident=resident.pk, why=why)


def feed(turn, resident):
    """A town quib on duty gets its meals up to a day from now, for each day that passed. Returns False where the town can't pay."""
    fed_until = int(resident.job_data.get('fed_until', turn.now))
    if fed_until > turn.now:
        return True
    days = (turn.now - fed_until) // DAY + 1
    bought = _buy(turn, days)
    if bought is None:
        return False
    sats, who = bought
    resident.job_data = {**resident.job_data, 'fed_until': fed_until + days * DAY}
    resident.save(update_fields=['job_data'])
    turn.note('civic_fed', settler=None, resident=resident.pk, days=days, coins=plain(sats), paid_by=_paid(who))
    return True


def state(turn):
    """
    on           whether the town keeps town quibs of its own
    fund         coins left in the civic fund, as text
    meal         berries that a town quib eats in a day, as text
    quibs        the town quibs on duty: resident, job
    """
    rules = turn.rules
    if not is_on(rules):
        return {'on': False}
    found = Resident.objects.filter(land=turn.land, settler__is_town=True, quib__isnull=True, status=Resident.HERE).order_by('id')
    return {
        'on': True, 'fund': plain(turn.balance(FUND)), 'meal': plain(meal(turn)),
        'quibs': [{'resident': one.pk, 'job': one.job} for one in found],
    }


ACTIONS = {}
