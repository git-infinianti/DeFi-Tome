"""The economy of a town in figures, for anybody: prices, money, taxes, land, insurance and activity (views.economy, api.economy).

It only reads. It takes no turn and writes nothing, so looking at it is never a deed, and it changes nothing that a replay of the public
record would have to do again. Every figure comes from what the turns wrote down: balances from Account, their history from the Lines of
Events, and the rounds of the budget, the plots and the policies from their own tables. A copy that replays the record to the same deed
gets the same figures, and the statements on IPFS fix that record on Evrmore. `proof` says which deed the figures stand on.

The chest is the central bank and the treasury the government (taxes.py), so they are always shown apart. It is all aggregate: no figure
names a player or shows what one player holds.

History is a day at a time, in town time (clock.py): a town day is 24 hours of the town's clock, which stands still while the site is off
or the town is paused. A day that is over never changes, because every event happens at the town time of its turn and that only moves
forward. So what the days before today add up to is kept for a day, and only today is added up again.
"""
import re
from collections import defaultdict
from datetime import timedelta
from decimal import Decimal
from statistics import median

from django.core.cache import cache
from django.db.models import BigIntegerField, Case, CharField, Count, ExpressionWrapper, F, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Left, Right
from django.urls import reverse

from . import clock, granary, insurance, land as lands, market, specialty, taxes
from .clock import DAY, WEEK
from .models import (
    COIN, GOODS, UNITS, Account, Budget, Cover, Deed, Event, Line, Loan, Plot, Policy, Resident, Settler, Shipment, Stall, TaxPaid, Works,
)
from .turn import SATS, Turn, plain

VERSION = 1
KEPT = 300  # seconds that the figures of a town are kept, as long as nothing new happened there
MOST_DAYS = 365  # days of history in the figures
MONTH = 30
TRADES = ('trade', 'swap')
# Owners whose balance is followed day by day, besides the players (settler:ID) and the funds of the budget (fund:LINE).
FOLLOWED = ('chest', 'treasury', 'insurance', 'granary', 'wild', *(f'stall:{good}' for good in GOODS))
# What the places of the coin are called here, where views.PLACES has none.
MORE_PLACES = {
    'treasury': ('The treasury', 'Taxes of this round. When the round ends, the budget that players voted on shares them out.'),
    'fund': ('Budget funds', 'What each line of the budget still has to spend, such as the roads or storm relief.'),
    'insurance': ('The insurance pool', 'Premiums that players paid for storm insurance. Only premiums fill it, and it pays claims.'),
    'burned': ('Destroyed', 'Coins that the town took out of circulation from its fees, as a central bank retires money. Nothing can move them again.'),
}
STORED = 'frontier-economy'
ACTIVE_KEPT = 600
_AT, _WHO = re.compile(r'\{"at":(\d+),'), re.compile(r',"who":(\d+)\}$')


# ---------- Reading without a turn ----------

def _town_key(land):
    """What tells this town apart, also from a town that had the same number before (in tests)."""
    return f'{land.pk}-{int(land.created_at.timestamp() * 1_000_000)}'


def _last_event(land):
    return Event.objects.filter(land=land).order_by('-id').values_list('id', 'at').first() or (0, 0)


def _now(land):
    """As turn._now: never before the last thing that happened."""
    return max(clock.now(land), _last_event(land)[1])


def _day_of(field):
    # Whole seconds divided by whole seconds: the database divides without a remainder.
    return ExpressionWrapper(F(field) / DAY, output_field=BigIntegerField())


def _looking(land, now):
    """A Turn that is only read from: balances and the books of the parts. It is never finished and writes nothing."""
    return Turn(land, None, now)


def figures(land):
    """All figures of a town, as JSON. Kept for KEPT seconds, and until something new happens there."""
    last = Deed.objects.filter(land=land).order_by('-number').values_list('number', flat=True).first() or 0
    key = f'{STORED}-{_town_key(land)}-{last}-{_last_event(land)[0]}'
    found = cache.get(key)
    if found is None:
        found = work_out(land)
        cache.set(key, found, KEPT)
    return found


def work_out(land):
    now = _now(land)
    turn = _looking(land, now)
    names = {unit: ware.name for unit, ware in land.wares.items()}
    days = _days(land, now)
    balances = _balances(land)
    return {
        'version': VERSION,
        'town': _town(land, names),
        'proof': _proof(land, now),
        'day_length': DAY,
        'prices': _prices(land, days, names, now),
        'specialty': _specialty(land.rules, names),
        'money': _money(land, turn, days, balances),
        'taxes': _taxes(land, turn, now),
        'land': _land(land, turn, now),
        'insurance': _insurance(land, turn, now),
        'activity': _activity(land, now, balances),
    }


# ---------- What happened, a day at a time ----------

def _flows(land, since, until):
    """{(day, place, unit): coins or goods that came in less what went out} of events from town time `since` up to `until`.
    place: an owner of FOLLOWED, 'players' for all players and 'funds' for all funds of the budget."""
    net = defaultdict(int)
    for side, sign in (('source', -1), ('target', 1)):
        place = Case(
            When(**{f'{side}__startswith': 'settler:'}, then=Value('players')), When(**{f'{side}__startswith': 'fund:'}, then=Value('funds')),
            default=F(side), output_field=CharField(),
        )
        rows = (
            Line.objects.filter(land=land, unit__in=UNITS, event__at__gte=since, event__at__lt=until)
            .filter(Q(**{f'{side}__in': FOLLOWED}) | Q(**{f'{side}__startswith': 'settler:'}) | Q(**{f'{side}__startswith': 'fund:'}))
            .annotate(day=_day_of('event__at'), place=place).values('day', 'place', 'unit').annotate(sats=Sum('sats')).order_by()
        )
        for row in rows:
            net[row['day'], row['place'], row['unit']] += sign * row['sats']
    return net


def _trades(land, since, until):
    """{(day, good): [trades, coins]}: trades at the stalls, and the coins that changed hands in them."""
    found = defaultdict(lambda: [0, 0])
    lines = Line.objects.filter(land=land, unit=COIN, event__kind__in=TRADES, event__at__gte=since, event__at__lt=until)
    for player, stall in (('source', 'target'), ('target', 'source')):  # buying, selling
        rows = (
            lines.filter(**{f'{player}__startswith': 'settler:', f'{stall}__startswith': 'stall:'})
            .annotate(day=_day_of('event__at')).values('day', stall).annotate(count=Count('event', distinct=True), sats=Sum('sats')).order_by()
        )
        for row in rows:
            one = found[row['day'], row[stall].partition(':')[2]]
            one[0] += row['count']
            one[1] += row['sats']
    return found


def _added_up(land, since, until):
    return {'flows': dict(_flows(land, since, until)), 'trades': {key: list(value) for key, value in _trades(land, since, until).items()}}


def _days(land, now):
    """[{day, number, balances: {(place, unit): sats}, trades: {good: [count, coins]}}] from the first day of the town until today."""
    first = Event.objects.filter(land=land).order_by('id').values_list('at', flat=True).first()
    if first is None:
        return []
    first_day, today = first // DAY, now // DAY
    # The days that are over never change.
    key = f'{STORED}-days-{_town_key(land)}-{today}'
    before = cache.get(key)
    if before is None:
        before = _added_up(land, 0, today * DAY)
        cache.set(key, before, DAY)
    now_on = _added_up(land, today * DAY, now + 1)
    flows = defaultdict(dict)
    for (day, place, unit), sats in [*before['flows'].items(), *now_on['flows'].items()]:
        flows[day][place, unit] = flows[day].get((place, unit), 0) + sats
    trades = defaultdict(dict)
    for (day, good), value in [*before['trades'].items(), *now_on['trades'].items()]:
        trades[day][good] = value
    running, found = defaultdict(int), []
    for day in range(first_day, today + 1):
        for key_of, sats in flows.get(day, {}).items():
            running[key_of] += sats
        found.append({'day': day, 'number': day - first_day + 1, 'balances': dict(running), 'trades': trades.get(day, {})})
    return found[-MOST_DAYS:]


def _balances(land):
    """{(owner kind, unit): sats} now: the part of the owner before the colon, such as settler or trip."""
    found = defaultdict(int)
    for owner, unit, sats in Account.objects.filter(land=land, unit__in=UNITS, sats__gt=0).values_list('owner', 'unit', 'sats').iterator():
        found[owner.partition(':')[0], unit] += sats
    return found


# ---------- The parts ----------

def _town(land, names):
    return {
        'number': land.pk, 'title': land.title, 'network': land.network_mode, 'status': land.status,
        'wares': {unit: {'name': names[unit], 'asset': ware.asset} for unit, ware in land.wares.items()},
    }


def _proof(land, now):
    """What the figures stand on, and where to check it."""
    from .guarding import _public
    newest = Deed.objects.filter(land=land).order_by('-number').values_list('number', flat=True).first() or 0
    public = _public(land).order_by('-number').values_list('number', 'digest').first()
    statements = Shipment.objects.filter(land=land, kind=Shipment.OUT).exclude(statement_cid='').select_related('action').order_by('-id')[:5]
    return {
        'deed': newest, 'public_deed': public[0] if public else 0, 'digest': public[1] if public else '',
        'held_back': newest - public[0] if public else newest, 'town_time': now,
        'rules_hash': land.rules_hash, 'pot': land.pot.address,
        'record': reverse('frontier_record', args=[land.pk]), 'record_file': reverse('frontier_record_file', args=[land.pk]),
        'how': reverse('frontier_how', args=[land.pk]), 'page': reverse('frontier_economy', args=[land.pk]),
        'api': reverse('frontier_economy_api', args=[land.pk]),
        'statements': [{
            'number': one.pk, 'url': reverse('frontier_statement', args=[one.pk]), 'cid': one.statement_cid, 'txid': one.action.txid,
        } for one in statements],
    }


def _text(value):
    """A percentage or another number of the rules as text, such as '2.5'."""
    return f'{Decimal(str(value)).normalize():f}'


def _price(coins, goods):
    return plain(coins * SATS // goods) if coins > 0 and goods > 0 else None


def _change(now, then):
    """Percent from then to now, as text with 2 places, or None."""
    if now is None or then is None or not Decimal(then):
        return None
    return f'{(Decimal(now) / Decimal(then) - 1) * 100:.2f}'


def _prices(land, days, names, now_at):
    stalls = {one.good: one for one in Stall.objects.filter(land=land)}
    found = {}
    for good in GOODS:
        stall = stalls.get(good)
        if stall is None:
            continue
        place = f'stall:{good}'
        daily = []
        for one in days:
            price = _price(one['balances'].get((place, COIN), 0), one['balances'].get((place, good), 0))
            count, coins = one['trades'].get(good, (0, 0))
            daily.append({'day': one['day'], 'number': one['number'], 'price': price, 'trades': count, 'volume': plain(coins)})
        spot = market.spot(land, good)
        now = plain(int(spot * SATS)) if spot else None
        last_day = [plain(point * SATS // market.SCALE) for point in _last_day(stall, now_at)]
        month = [one['price'] for one in daily[-MONTH:] if one['price'] is not None]

        def ago(number, daily=daily):
            # The price at the end of the day `number` days before today.
            return daily[-1 - number]['price'] if len(daily) > number else None
        found[good] = {
            'name': names[good], 'now': now,
            'change_day': _change(now, last_day[0]) if len(last_day) == market.POINTS else None,
            'change_week': _change(now, ago(7)), 'change_month': _change(now, ago(MONTH)),
            'low_month': min(month, key=Decimal) if month else None, 'high_month': max(month, key=Decimal) if month else None,
            'last_day': last_day, 'point_every': market.POINT_EVERY, 'days': daily,
        }
    return found


def _last_day(stall, now):
    """The chart of a stall up to now, as market._draw_points would fill it in, without writing it: the last price stood since then."""
    history = list(stall.history)
    if stall.next_point <= now and stall.samples:
        due = (now - stall.next_point) // market.POINT_EVERY + 1
        history = (history + [stall.samples[-1][1]] * min(due, market.POINTS))[-market.POINTS:]
    return history


def _specialty(rules, names):
    found = specialty.of(rules)
    if found is None:
        return None
    return {
        'rich': found['rich'], 'rich_name': names.get(found['rich'], ''), 'rich_percent': _text(found['rich_percent']),
        'poor': found['poor'], 'poor_name': names.get(found['poor'], ''), 'poor_percent': _text(found['poor_percent']),
        'words': specialty.sentences(rules, names),
    }


def _money(land, turn, days, balances):
    from .views import PLACES
    names = {key: (name, text) for key, name, text in PLACES}
    names.update(MORE_PLACES)
    coins = {kind: sats for (kind, unit), sats in balances.items() if unit == COIN}
    supply = sum(coins.values())
    order = [*names, *sorted(kind for kind in coins if kind not in names)]
    books = granary.state(turn)
    running = Loan.objects.filter(land=land, status__in=Loan.RUNNING)
    rules = turn.rules
    funds = {}
    if taxes.is_on(rules):
        funds = {line: plain(turn.balance(taxes.fund(line))) for line in taxes.LINES if line != 'reserve'}
    return {
        'supply': plain(supply), 'destroyed': plain(coins.get('burned', 0)), 'circulating': plain(supply - coins.get('burned', 0)),
        'chest': plain(coins.get('chest', 0)), 'players': plain(coins.get('settler', 0)),
        'chest_percent': _share(coins.get('chest', 0), supply), 'players_percent': _share(coins.get('settler', 0), supply),
        'treasury': plain(coins.get('treasury', 0)) if taxes.is_on(rules) else None, 'funds': funds,
        'insurance': plain(coins.get('insurance', 0)) if insurance.is_on(rules) else None,
        'places': [{
            'place': kind, 'name': names.get(kind, (kind.capitalize(), ''))[0], 'about': names.get(kind, ('', ''))[1], 'coins': plain(coins[kind]),
        } for kind in order if coins.get(kind)],
        'granary': {
            'saved': books['saved'], 'idle': books['idle'], 'lent': books['lent'], 'lent_percent': books['lent_percent'],
            'borrow_rate': books['rate'], 'saver_rate': books['saver_rate'], 'lost': books['lost'],
            'loans': running.count(), 'fixed': plain(coins.get('term', 0)),
        },
        'days': [{
            'day': one['day'], 'number': one['number'], 'chest': plain(one['balances'].get(('chest', COIN), 0)),
            'players': plain(one['balances'].get(('players', COIN), 0)),
            'treasury': plain(one['balances'].get(('treasury', COIN), 0) + one['balances'].get(('funds', COIN), 0)),
            'insurance': plain(one['balances'].get(('insurance', COIN), 0)), 'granary': plain(one['balances'].get(('granary', COIN), 0)),
        } for one in days],
    }


def _share(part, whole):
    return f'{Decimal(part) * 100 / whole:.2f}' if whole else '0'


def _taxes(land, turn, now):
    if not taxes.is_on(land.rules):
        return None
    rounds = list(Budget.objects.filter(land=land).order_by('-number')[:52])[::-1]
    if not rounds:
        return None
    paid = dict(TaxPaid.objects.filter(budget__in=rounds).values('budget').annotate(sats=Sum('sats')).values_list('budget', 'sats'))
    came = dict(
        Line.objects.filter(land=land, target=taxes.TREASURY, unit=COIN)
        .annotate(number=Case(*(When(event__at__gte=one.began, event__at__lt=one.ends, then=Value(one.number)) for one in rounds),
                              output_field=IntegerField()))
        .exclude(number=None).values('number').annotate(sats=Sum('sats')).values_list('number', 'sats').order_by()
    )
    # What the vote at the end of each round decided, as the note of that moment has it: the split that shared out its treasury, and the
    # levels of the public works after it. A round that is on only has the split that it started with.
    decided = {}
    for data in Event.objects.filter(land=land, kind='budget').values_list('data', flat=True):
        decided[data.get('number')] = data
    votes = dict(
        Budget.objects.filter(pk__in=[one.pk for one in rounds if not one.is_over]).annotate(count=Count('votes')).values_list('number', 'count'))
    current = rounds[-1] if not rounds[-1].is_over else None
    rules = land.rules
    works = {
        one.what: {'level': one.level, 'most': taxes.MOST_LEVEL, 'percent': _text(rules[f'{one.what}_percent'] * one.level)}
        for one in Works.objects.filter(land=land).order_by('id')
    }
    return {
        'sales_tax': taxes._percent(current.sales_tax) if current else None, 'income_tax': taxes._percent(current.income_tax) if current else None,
        'sales_most': f'{Decimal(rules["sales_tax_most"]).normalize():f}', 'income_most': str(rules['income_tax_most']),
        'round': None if current is None else {
            'number': current.number, 'began': current.began, 'ends': current.ends, 'left': max(0, current.ends - now),
            'votes': votes.get(current.number, 0), 'taxes': plain(paid.get(current.pk, 0)),
        },
        'treasury': plain(turn.balance(taxes.TREASURY)), 'least_voters': rules['least_voters'], 'round_days': rules['budget_days'],
        'lines': [[line, taxes.NAMES[line]] for line in taxes.LINES],
        'works': works,
        'rounds': [{
            'number': one.number, 'began': one.began, 'ends': one.ends, 'is_over': one.is_over,
            'sales_tax': taxes._percent(one.sales_tax), 'income_tax': taxes._percent(one.income_tax),
            'taxes': plain(paid.get(one.pk, 0)), 'treasury_in': plain(came.get(one.number, 0)),
            'voters': one.voters if one.is_over else votes.get(one.number, 0),
            'split': {line: taxes._percent(_split_of(one, decided).get(line, 0)) for line in taxes.LINES},
            'spent': {line: one.spent.get(line, '0') for line in taxes.LINES} if one.is_over else None,
            'works': decided.get(one.number, {}).get('works') if one.is_over else None,
        } for one in rounds],
    }


def _split_of(budget, decided):
    """Parts of 10000 of the treasury for each line when a round ends: as the votes decided for a round that is over, else as it stands."""
    if budget.is_over and budget.number in decided:
        return decided[budget.number].get('split') or budget.split
    return budget.split


def _land(land, turn, now):
    rules = land.rules
    if not lands.is_on(rules):
        return None
    plots = list(Plot.objects.filter(land=land))
    owned = [one for one in plots if one.owner_id is not None]
    values = sorted(one.value for one in owned)
    taken = Event.objects.filter(land=land, kind='land_taken')
    paid = Line.objects.filter(land=land, unit=COIN, event__kind__in=('land_tax', 'land_arrears'), event__at__gt=now - WEEK,
                               target__in=(taxes.TREASURY, taxes.CHEST)).aggregate(sats=Sum('sats'))['sats'] or 0
    return {
        'plots': len(plots), 'owned': len(owned), 'owners': len({one.owner_id for one in owned}),
        'on_sale': sum(one.sale_began is not None for one in plots),
        'median': plain(int(median(values))) if values else None, 'low': plain(values[0]) if values else None,
        'high': plain(values[-1]) if values else None,
        'tax_a_day': plain(sum(lands.day_tax(rules, value) for value in values)), 'tax_week': plain(paid),
        'land_tax': f'{Decimal(rules["land_tax"]).normalize():f}', 'transfer_tax': _text(rules['transfer_tax']),
        'first_price': plain(lands.first_price(rules)), 'to': lands._to(rules),
        'taken': taken.count(), 'taken_month': taken.filter(at__gt=now - MONTH * DAY).count(),
        'regions': {good: {
            'name': lands.REGIONS[good], 'plots': sum(one.good == good for one in plots), 'owned': sum(one.good == good for one in owned),
        } for good in GOODS},
    }


def _insurance(land, turn, now):
    if not insurance.is_on(land.rules):
        return None
    millionths, ratio, loaded = insurance.rate(turn)
    needs, lost, claimed = insurance.experience(turn)
    policies = Policy.objects.filter(land=land)
    total = policies.aggregate(premiums=Sum('premium'), paid=Sum('paid'))
    recent = policies.filter(bought__gt=now - insurance.LOOK_BACK).aggregate(premiums=Sum('premium'))
    covers = Cover.objects.filter(land=land).aggregate(claimed=Sum('claimed'), paid=Sum('paid'), lost=Sum('lost'))
    recent_paid = Cover.objects.filter(land=land, ends__gt=now - insurance.LOOK_BACK, ends__lte=now).aggregate(paid=Sum('paid'))['paid'] or 0
    in_force = policies.filter(starts__lte=now, ends__gt=now)
    premiums, paid = total['premiums'] or 0, covers['paid'] or 0
    return {
        'rate': insurance._percent(millionths), 'loss_ratio': plain(int(ratio * 10_000) * 1_000_000), 'loaded': loaded,
        'pool': plain(turn.balance(insurance.POOL)), 'cover': _text(land.rules['cover_percent']), 'look_back': insurance.LOOK_BACK // DAY,
        'premiums': plain(premiums), 'claims': plain(covers['claimed'] or 0), 'paid': plain(paid), 'storm_losses': plain(covers['lost'] or 0),
        'paid_of_premiums': _share(paid, premiums) if premiums else None,
        'recent': {
            'premiums': plain(recent['premiums'] or 0), 'needed': plain(needs), 'lost': plain(lost), 'claims': plain(claimed), 'paid': plain(recent_paid),
        },
        'policies': policies.count(), 'in_force': in_force.count(),
        'cover_in_force': plain(sum(value - used for value, used in in_force.values_list('value', 'used'))),
    }


def _active(land, now):
    """(players who did something themselves in the last day, in the last week). A deed of the record says who did it: 'who' is
    empty when time did. Its body is packed with sorted keys, so it begins with its town time and ends with who: only those ends are read.
    Kept for ACTIVE_KEPT seconds, because new deeds come all the time in a busy town."""
    key = f'{STORED}-active-{_town_key(land)}-{now // ACTIVE_KEPT}'
    found = cache.get(key)
    if found is not None:
        return found
    since = Event.objects.filter(land=land, at__gt=now - WEEK).order_by('id').values_list('created_at', flat=True).first()
    day, week = set(), set()
    if since is not None:
        rows = (
            Deed.objects.filter(land=land, created_at__gte=since - timedelta(minutes=1)).exclude(body__endswith=',"who":null}')
            .annotate(head=Left('body', 24), tail=Right('body', 24)).values_list('head', 'tail')
        )
        for head, tail in rows.iterator():
            at, who = _AT.match(head), _WHO.search(tail)
            if at and who and int(at[1]) > now - WEEK:
                week.add(who[1])
                if int(at[1]) > now - DAY:
                    day.add(who[1])
    found = (len(day), len(week))
    cache.set(key, found, ACTIVE_KEPT)
    return found


def _activity(land, now, balances):
    active_day, active_week = _active(land, now)
    here = Resident.objects.filter(land=land, status=Resident.HERE)
    names = dict(Resident.JOBS)
    jobs = dict(here.filter(quib__isnull=False, young=False).values('job').annotate(count=Count('id')).values_list('job', 'count').order_by())
    goods = {}
    for good in GOODS:
        wild, players = balances.get(('wild', good), 0), balances.get(('settler', good), 0)
        stalls = balances.get(('stall', good), 0)
        everywhere = sum(sats for (kind, unit), sats in balances.items() if unit == good)
        goods[good] = {'wild': plain(wild), 'players': plain(players), 'stalls': plain(stalls), 'elsewhere': plain(everywhere - wild - players - stalls)}
    storms = Event.objects.filter(land=land, kind='storm_began')
    lost = dict(
        Line.objects.filter(land=land, event__kind='storm', unit__in=GOODS, event__at__gt=now - WEEK)
        .values('unit').annotate(sats=Sum('sats')).values_list('unit', 'sats').order_by()
    )
    brought = dict(
        Line.objects.filter(land=land, event__kind__in=('collect', 'call_home'), unit__in=GOODS, target__startswith='settler:', event__at__gt=now - WEEK)
        .values('unit').annotate(sats=Sum('sats')).values_list('unit', 'sats').order_by()
    )
    trades = Event.objects.filter(land=land, kind__in=TRADES)
    return {
        'players': Settler.objects.filter(land=land).count(), 'active_day': active_day, 'active_week': active_week,
        'trades_day': trades.filter(at__gt=now - DAY).count(), 'trades_week': trades.filter(at__gt=now - WEEK).count(),
        'quibs': sum(jobs.values()),
        'jobs': [{'job': job or 'idle', 'name': name, 'quibs': jobs[job]} for job, name in names.items() if jobs.get(job)],
        'helpers': here.filter(quib__isnull=True).count(), 'young': here.filter(young=True).count(),
        'goods': goods,
        'storms_week': storms.filter(at__gt=now - WEEK).count(), 'storms_month': storms.filter(at__gt=now - MONTH * DAY).count(),
        'storm_lost_week': {good: plain(lost.get(good, 0)) for good in GOODS},
        'brought_week': {good: plain(brought.get(good, 0)) for good in GOODS},
    }


# ---------- Charts, drawn on the server as SVG ----------

WIDTH, HEIGHT, MARGIN = 600, 160, 8


def line_chart(points, label):
    """points: [(what the point is called, a number as text or None)], oldest first. Returns what frontier/_chart.html draws, or None
    while there are fewer than two numbers. The line is broken where a point has none."""
    known = [Decimal(value) for _name, value in points if value is not None]
    if len(known) < 2:
        return None
    low, high = min(known), max(known)
    step = (WIDTH - 2 * MARGIN) / max(1, len(points) - 1)

    def y(value):
        part = (Decimal(value) - low) / (high - low) if high > low else Decimal('0.5')
        return round(HEIGHT - MARGIN - float(part) * (HEIGHT - 2 * MARGIN), 1)
    steps, drawing, dots = [], False, []
    for index, (name, value) in enumerate(points):
        if value is None:
            drawing = False
            continue
        x = round(MARGIN + index * step, 1)
        steps.append(f'{"L" if drawing else "M"}{x} {y(value)}')
        dots.append({'x': x, 'y': y(value), 'name': name, 'value': value})
        drawing = True
    return {
        'path': ' '.join(steps), 'dots': dots if len(dots) <= 60 else [], 'low': low, 'high': high, 'label': label,
        'first': points[0][0], 'last': points[-1][0], 'width': WIDTH, 'height': HEIGHT, 'top': MARGIN, 'bottom': HEIGHT - MARGIN,
    }


def bar_chart(points, label):
    """points: [(name, a number as text)]. Columns from 0, or None without any."""
    if not points:
        return None
    highest = max(Decimal(value) for _name, value in points) or Decimal(1)
    step, gap = WIDTH / len(points), 3
    return {
        'label': label, 'high': highest, 'width': WIDTH, 'height': HEIGHT, 'first': points[0][0], 'last': points[-1][0],
        'bars': [{
            'x': round(index * step + gap / 2, 1), 'width': round(max(1.0, step - gap), 1), 'name': name, 'value': value,
            'tall': round(float(Decimal(value) / highest) * (HEIGHT - 4), 1), 'y': round(HEIGHT - float(Decimal(value) / highest) * (HEIGHT - 4), 1),
        } for index, (name, value) in enumerate(points)],
    }


SHOWN_DAYS = 90


def span(seconds):
    """'3 days and 4 hours', for people."""
    days, hours = seconds // DAY, seconds % DAY // 3600
    parts = [f'{days} day{"s" * (days != 1)}' if days else '', f'{hours} hour{"s" * (hours != 1)}' if hours or not days else '']
    return ' and '.join(part for part in parts if part)


def page(found):
    """What the page shows besides the figures: the charts, and some figures put together for reading."""
    money = found['money']['days'][-SHOWN_DAYS:]
    prices = []
    for good, one in found['prices'].items():
        days = one['days'][-SHOWN_DAYS:]
        hours = one['last_day'] + ([one['now']] if one['now'] else [])
        prices.append({
            'good': good, **one,
            'chart': line_chart([(f'Day {day["number"]}', day['price']) for day in days], f'Price of one {one["name"]} in coins, day by day'),
            'hours': line_chart(
                [('Now' if index == len(hours) - 1 else f'{(len(hours) - 1 - index) / 2:g} hours ago', value) for index, value in enumerate(hours)],
                f'Price of one {one["name"]} in coins during the last day'),
            'table': days[-MONTH:][::-1],
        })
    drawn = {
        'prices': prices,
        'chest_chart': line_chart([(f'Day {day["number"]}', day['chest']) for day in money], 'Coins in the chest, day by day'),
        'players_chart': line_chart([(f'Day {day["number"]}', day['players']) for day in money], 'Coins with players, day by day'),
        'days_shown': len(money),
        'goods_rows': [{
            'name': found['town']['wares'][good]['name'], **one, 'lost': found['activity']['storm_lost_week'][good],
            'brought': found['activity']['brought_week'][good],
        } for good, one in found['activity']['goods'].items()],
    }
    if found['land']:
        drawn['regions'] = [{'good_name': found['town']['wares'][good]['name'], **one} for good, one in found['land']['regions'].items()]
    if found['taxes']:
        rounds = found['taxes']['rounds']
        drawn['taxes_chart'] = bar_chart([(f'Round {one["number"]}', one['taxes']) for one in rounds], 'Taxes paid in each round of the budget')
        drawn['treasury_chart'] = line_chart([(f'Day {day["number"]}', day['treasury']) for day in money], 'Coins in the treasury and its funds, day by day')
        funds = found['money']['funds']
        drawn['fund_rows'] = [(name, funds[line]) for line, name in found['taxes']['lines'] if line in funds]
        drawn['works_rows'] = [(what, taxes.NAMES.get(what, what), one) for what, one in found['taxes']['works'].items()]
        drawn['rounds'] = [{**one, 'split_rows': [
            (name, one['split'][line], one['spent'][line] if one['spent'] else None) for line, name in found['taxes']['lines']
        ]} for one in rounds[::-1]]
        if found['taxes']['round']:
            drawn['round_left'] = span(found['taxes']['round']['left'])
    if found['insurance']:
        drawn['insurance_chart'] = line_chart([(f'Day {day["number"]}', day['insurance']) for day in money], 'Coins in the insurance pool, day by day')
    return drawn
