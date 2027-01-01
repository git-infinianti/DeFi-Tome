"""Storm insurance for trips: a mutual pool that players pay premiums into, and that pays a part of what storms take.

Only in towns that open with the option `insurance`. The chest is the town's central bank and has no part in it: it never pays a claim,
never lends to the pool and never takes its coins. The pool only has what premiums brought in, and pays only what it has.

A policy. A player buys so many coins of cover for up to policy_days, and pays the premium into the pool at once: that value times the
rate of the day. Cover starts waiting_hours after buying. The storms of a day follow from a block that is mined about ten minutes after the
day before begins (work.py, draws.py), so whoever reads that block knows the storms of today and tomorrow, up to 48 hours ahead. With a
wait of 48 hours nobody can know a single storm of the time that they buy cover for. Nobody can buy while a storm or its warning is on.

What a trip uses. Every trip out gathering that leaves while a policy of its player is in force takes cover from it, hit by a storm or not,
so nobody can insure only the trips that a storm will hit. A trip needs cover for what it carries, at the steady price of its good when it
leaves, times its hours out of 8: an 8 hour trip needs all of its worth, a 1 hour trip an eighth. Storms catch a trip by the time it is
outside, so that is what the risk is. A policy covers the quibs that its player had when they bought it, as long as they keep them:
a quib that arrives later, or is rented out or in after that, needs a new policy, with its own wait. Otherwise somebody with two accounts
could rent a quib to the insured one just for the trips that a storm will hit, and back for the others. Policies give what they have
left, the one that ends first first. A trip that got less than it needs
is covered only in part (the under-insurance clause of real policies): a claim pays that part. A rented quib is insured by whoever rents
it, for their part of its hauls: the share that its owner gets is not theirs to insure (an insurable interest), or a renter who gives the
owner most of a haul would gain from every storm at the owner's cost. The owner can't insure it. Salvage trips never meet a storm.

A claim. When a storm takes a part of a covered trip, the pool pays cover_percent of what it took, valued at what the trip was worth when
it left (an agreed value, so a price that somebody moves meanwhile changes nothing), times the part of the trip that is covered. It is
paid at once, in the turn of the storm. When all claims of a storm are more than the pool has, everybody gets the same part of their claim,
and the rest is not paid, ever. cover_percent is below 100, so a storm always costs more than the pool pays: nobody gains from being hit.

The rate comes from experience, as with real insurers. Over the last 28 days the town counts what storms took of all trips that came back,
insured or not, against the cover that they needed: the loss ratio. The rate is the larger of least_premium and the loss ratio times
cover_percent, plus premium_load. With the load, policies pay back about 80% of premiums on average, and the rest is the reserve against
a bad month. Once the pool has more than 3 times what claims asked during those 28 days, the load is dropped until it has less again, so
coins don't pile up there for nothing. The steady price of a good is the lower of its slow price (market.py: it rises by at most 10% a day)
and its average of the last day, so nobody can push a price for a moment to make cover cheaper or a claim larger.

Public storm relief (taxes.py) only pays on what insurance did not: relief_percent of what a storm took, less what the pool paid for it.
That is how public relief works in most countries, and it keeps a storm from ever paying more than it takes. So the budget never backs the
pool, but a player whose claim was cut because the pool ran short gets relief on what was cut, where the town has taxes.
"""
from decimal import Decimal
from fractions import Fraction

from django.db.models import F, Sum

from .clock import DAY, HOUR
from .models import COIN, GOODS, Cover, Policy, Resident, Sky
from .options import PERCENT, WHOLE, YES_NO, Option
from .turn import SATS, TownError, plain, read_number, read_sats

GROUP = 'Insurance'
OPTIONS = (
    Option('insurance', GROUP, 'Players can insure their trips against storms', YES_NO, True, missing=False,
           help='A pool that only premiums fill. The chest never pays into it.'),
    Option('cover_percent', GROUP, 'Part of a storm loss that a policy pays', PERCENT, 75, 0, 90,
           help='Below 100, so that a storm always costs more than it brings.'),
    Option('premium_load', GROUP, 'Premiums above the losses that they are expected to pay', PERCENT, 25, 0, 200,
           help='What builds the reserve of the pool. With 25, policies pay back about 80% of premiums.'),
    Option('least_premium', GROUP, 'The lowest rate, in percent of the value insured', PERCENT, Decimal(1), 0, 50, places=2,
           help='Before the load. So cover is never free while no storm has hit yet.'),
    Option('waiting_hours', GROUP, 'Hours from buying until cover starts', WHOLE, 48, 0, 336,
           help='The storms of a day can be read from its block up to 48 hours ahead. Less lets players insure storms that they know of.'),
    Option('policy_days', GROUP, 'The most days that a policy lasts', WHOLE, 7, 1, 28),
)

POOL = 'insurance'
LOOK_BACK = 28 * DAY
FULL_TRIP = 8 * HOUR  # a trip this long needs cover for all of its worth
RESERVE = 3  # the load is dropped while the pool has this many times what claims asked during LOOK_BACK
MOST_OPEN = 5  # policies of a player that have not ended
MILLION = 1_000_000
WARNING, STORM = 30 * 60, 20 * 60  # as in work.py


def is_on(rules):
    return bool(rules['insurance'])


def steady_price(land, good, now):
    """What one of a good counts for here, in coins as a Fraction, or None while there is no price."""
    from . import market
    slow, day = market.slow_price(land, good, now), market.average(land, good, now, DAY)
    return min(slow, day) if slow and day else None


def _storm_near(turn):
    """Whether a storm is on or its warning is out."""
    sky = Sky.objects.filter(land=turn.land).first()
    if sky is None:
        return False
    is_on_now = sky.last_storm is not None and sky.last_storm <= turn.now < sky.last_storm + STORM
    return is_on_now or sky.next_storm is not None and sky.next_storm - turn.now <= WARNING


# ---------- The rate ----------

def experience(turn):
    """(needs, lost, claimed) of all trips that came back during the last 28 days, in satoshis of the coin."""
    found = Cover.objects.filter(land=turn.land, ends__gt=turn.now - LOOK_BACK, ends__lte=turn.now).aggregate(
        needs=Sum('needs'), lost=Sum('lost'), claimed=Sum('claimed'))
    return found['needs'] or 0, found['lost'] or 0, found['claimed'] or 0


def rate(turn):
    """(millionths of the value that a policy costs now, the loss ratio as a Fraction, whether the load counts)."""
    rules = turn.rules
    needs, lost, claimed = experience(turn)
    ratio = Fraction(lost, needs) if needs else Fraction(0)
    base = max(Fraction(str(rules['least_premium'])) / 100, ratio * rules['cover_percent'] / 100)
    loaded = not claimed or turn.balance(POOL) < RESERVE * claimed
    found = min(Fraction(1), base * (100 + rules['premium_load'] * loaded) / 100)
    return -(-found.numerator * MILLION // found.denominator), ratio, loaded


def premium(value, millionths):
    """What cover of this value costs, rounded up."""
    return -(-value * millionths // MILLION)


# ---------- Buying ----------

def why_not(turn):
    """Why nobody can buy a policy now, or ''."""
    if not is_on(turn.rules):
        return 'This town has no storm insurance.'
    if _storm_near(turn):
        return 'Nobody can buy cover while a storm or its warning is on. Come back when it has passed.'
    return ''


def insure(turn, data):
    """data: value, the coins of cover. days: how long it lasts, at most policy_days. rate: the rate that the player saw, in millionths
    (optional): when it is higher now, nothing is bought."""
    problem = why_not(turn)
    if problem:
        raise TownError(problem)
    rules = turn.rules
    value = read_sats(data.get('value'), 'The cover')
    most = rules['policy_days']
    days = read_number(data.get('days', most), f'A policy lasts from 1 to {most} days.')
    if days > most:
        raise TownError(f'A policy lasts from 1 to {most} days.')
    if Policy.objects.filter(land=turn.land, settler=turn.settler, ends__gt=turn.now).count() >= MOST_OPEN:
        raise TownError(f'You can have at most {MOST_OPEN} policies at once. Buy more cover when one has ended.')
    millionths = rate(turn)[0]
    seen = data.get('rate')
    if type(seen) in (int, float) and millionths > seen:
        raise TownError(f'The rate just changed to {_percent(millionths)}%. Look at it again.')
    cost = premium(value, millionths)
    starts = turn.now + rules['waiting_hours'] * HOUR
    turn.move(turn.me, POOL, COIN, cost)
    quibs = list(Resident.objects.filter(land=turn.land, settler=turn.settler, status=Resident.HERE).order_by('id').values_list('id', flat=True))
    policy = Policy.objects.create(
        land=turn.land, settler=turn.settler, value=value, premium=cost, rate=millionths, bought=turn.now, starts=starts, ends=starts + days * DAY,
        quibs=quibs,
    )
    turn.note('insure', policy=policy.pk, value=plain(value), premium=plain(cost), rate=millionths, starts=policy.starts, ends=policy.ends, quibs=quibs)
    return {'policy': policy.pk, 'premium': plain(cost), 'starts_in': policy.starts - turn.now, 'ends_in': policy.ends - turn.now}


ACTIONS = {'insure': insure}


# ---------- What work.py tells ----------

def trip_left(turn, resident, good, sats):
    """A quib went out gathering with so much of a good set aside. Writes down what the trip is worth, and gives it cover from the policies
    of its player that are in force. Returns the Cover, or None where the town has no insurance or the good no price."""
    if not is_on(turn.rules) or not sats:
        return None
    price = steady_price(turn.land, good, turn.now)
    value = int(sats * price) * _interest(resident) // 100 if price else 0
    needs = value * (resident.job_ends - turn.now) // FULL_TRIP
    if not needs:
        return None
    left, used = needs, {}
    policies = Policy.objects.filter(land=turn.land, settler=resident.settler, starts__lte=turn.now, ends__gt=turn.now).order_by('ends', 'id')
    for policy in policies:
        take = min(policy.value - policy.used, left)
        if take <= 0 or not _is_listed(resident, policy):
            continue
        policy.used += take
        policy.save(update_fields=['used'])
        used[str(policy.pk)] = take
        left -= take
        if not left:
            break
    return Cover.objects.create(
        land=turn.land, settler=resident.settler, resident=resident, good=good, began=turn.now, ends=resident.job_ends, sats=sats, value=value,
        needs=needs, covered=needs - left, policies=used,
    )


def _is_listed(resident, policy):
    """Whether a policy covers this quib: its player had it when they bought the policy, and it has not been rented out or in since."""
    from .models import Lease
    return resident.pk in policy.quibs and not Lease.objects.filter(resident=resident, began__gte=policy.bought).exists()


def _interest(resident):
    """The percent of a haul that is its player's to insure: of a rented quib, what the owner does not get."""
    if resident.hold != Resident.RENTED:
        return 100
    from .rentals import _running
    return 100 - _running(resident).share


def _cover_of(resident):
    return Cover.objects.filter(resident=resident, began=resident.job_began).select_related('settler').order_by('-id').first()


def storm(turn, hit):
    """A storm took goods of trips: [(Resident, satoshis of its good)]. Pays the claims from the pool, all the same part of theirs where it
    has too little. Returns {Settler: satoshis of the coin} that each got."""
    if not is_on(turn.rules) or not hit:
        return {}
    claims = []
    for resident, loses in hit:
        cover = _cover_of(resident)
        if cover is None or not loses:
            continue
        lost = cover.value * loses // cover.sats
        claim = lost * turn.rules['cover_percent'] * cover.covered // (100 * cover.needs)
        cover.lost += lost
        cover.claimed += claim
        claims.append((cover, claim))
    asked, has = sum(claim for _cover, claim in claims), turn.balance(POOL)
    part = Fraction(1) if asked <= has else Fraction(has, asked)
    paid, by_whom = {}, {}
    for cover, claim in claims:
        sats = int(claim * part)
        cover.paid += sats
        cover.save(update_fields=['lost', 'claimed', 'paid'])
        if not sats:
            continue
        turn.move(POOL, cover.settler.owner, COIN, sats)
        turn.earn(cover.settler, sats)
        paid[cover.settler] = paid.get(cover.settler, 0) + sats
        by_whom[str(cover.settler_id)] = paid[cover.settler]
        _to_policies(cover, sats)
    if asked:
        turn.note('insurance_paid', settler=None, paid={key: plain(sats) for key, sats in by_whom.items()}, asked=plain(asked),
                  part=str(part.numerator * 100 // part.denominator))
    return paid


def _to_policies(cover, sats):
    """What a trip got counts for the policies that covered it, by the cover that each gave."""
    left = sats
    items = sorted(cover.policies.items(), key=lambda one: int(one[0]))
    for i, (key, used) in enumerate(items):
        share = left if i + 1 == len(items) else sats * used // cover.covered
        Policy.objects.filter(pk=int(key)).update(paid=F('paid') + share)
        left -= share


# ---------- Time ----------

def tick(turn):
    """What no rate counts any more goes, so that the table stays small."""
    if is_on(turn.rules):
        Cover.objects.filter(land=turn.land, ends__lt=turn.now - LOOK_BACK - DAY).delete()


# ---------- What the screen shows ----------

def _percent(millionths):
    """Millionths as a percentage with at most two places, rounded up."""
    return plain(-(-millionths // 100) * 1_000_000)


def state(turn):
    """
    null where the town has no insurance, or {
      rate         percent of the value that cover costs now, as text. millionths: the same, to count premiums: value x it / 1000000, up
      loss_ratio   percent as text: what storms took of all trips during the last look_back days, of the cover that they needed
      loaded       whether the premium load counts now (it is dropped while the pool has a large reserve)
      pool         coins in the pool
      cover, load, least   percent: cover_percent, premium_load, least_premium
      waits        seconds from buying until cover starts.  most_days: policy_days.  look_back: days.  most_open: policies at once
      why_not      '' or why nobody can buy now
      prices       good -> the steady price that trips are worth, or null
      mine         null where nobody is signed in, or {
                     policies  [{id, value, used, left, premium, paid, rate, starts_in, ends_in, is_on, quibs}] that have not ended, by when
                               they end. quibs: the ids of the quibs whose trips it covers
                     left      cover left in the policies that are in force now
                     trips     resident id -> {part, needs, lost, claimed, paid}: the trip that it is on now, where it has cover or a claim.
                               part: percent of what it needs that is covered
                     claims    up to 5 claims of the last 7 days, newest first: {ago, good, lost, claimed, paid}
                   }
    }
    """
    rules = turn.rules
    if not is_on(rules):
        return None
    millionths, ratio, loaded = rate(turn)
    mine = None
    if turn.settler is not None:
        policies = Policy.objects.filter(land=turn.land, settler=turn.settler, ends__gt=turn.now).order_by('ends', 'id')
        shown = [{
            'id': one.pk, 'value': plain(one.value), 'used': plain(one.used), 'left': plain(one.value - one.used), 'premium': plain(one.premium),
            'paid': plain(one.paid), 'rate': _percent(one.rate), 'starts_in': max(0, one.starts - turn.now), 'ends_in': one.ends - turn.now,
            'is_on': one.starts <= turn.now, 'quibs': one.quibs,
        } for one in policies]
        left = sum(one.value - one.used for one in policies if one.starts <= turn.now)
        trips = {}
        for resident in Resident.objects.filter(settler=turn.settler, status=Resident.HERE, job=Resident.GATHER).order_by('id'):
            cover = _cover_of(resident)
            if cover is not None and (cover.covered or cover.claimed):
                trips[resident.pk] = {
                    'part': cover.covered * 100 // cover.needs, 'needs': plain(cover.needs), 'lost': plain(cover.lost),
                    'claimed': plain(cover.claimed), 'paid': plain(cover.paid),
                }
        claims = Cover.objects.filter(land=turn.land, settler=turn.settler, claimed__gt=0, ends__gt=turn.now - 7 * DAY).order_by('-began', '-id')[:5]
        mine = {
            'policies': shown, 'left': plain(left), 'trips': trips,
            'claims': [{
                'ago': max(0, turn.now - one.began), 'good': one.good, 'lost': plain(one.lost), 'claimed': plain(one.claimed), 'paid': plain(one.paid),
            } for one in claims],
        }
    prices = {}
    for good in GOODS:
        price = steady_price(turn.land, good, turn.now)
        prices[good] = None if price is None else plain(int(price * SATS))
    return {
        'rate': _percent(millionths), 'millionths': millionths, 'loss_ratio': plain(int(ratio * 10_000) * 1_000_000), 'loaded': loaded,
        'pool': plain(turn.balance(POOL)), 'cover': rules['cover_percent'], 'load': rules['premium_load'],
        'least': f'{Decimal(rules["least_premium"]).normalize():f}', 'waits': rules['waiting_hours'] * HOUR, 'most_days': rules['policy_days'],
        'look_back': LOOK_BACK // DAY, 'most_open': MOST_OPEN, 'why_not': why_not(turn), 'prices': prices, 'mine': mine,
    }
