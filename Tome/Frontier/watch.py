"""Guards, scouts and the prices that the lodge goes by.

Guards share a part of the chest each day. What they earned is set aside at 'wages' every hour, so it can't be spent twice, and an
index says how much each of them gets: whoever comes later or leaves earlier gets exactly their time. A quib that stands down gets
what it earned at once, and is busy for a day more without wages.

Scouts say what each good is worth. Rounds follow each other without a gap. When one is over, the middle report counts: first of
each player's own reports and then of all players, so that many quibs have no more say than one. Nobody sees a report before.
"""
from decimal import Decimal
from fractions import Fraction
from statistics import median

from django.db.models import Sum

from . import clock, market, residents, runes, work
from .models import COIN, GOODS, Report, Resident, ScoutRound, Watch
from .options import COIN as AMOUNT, PERCENT, WHOLE, Option
from .turn import SATS, TownError, plain, read_sats

GUARDS, SCOUTS = 'Guards', 'Scouts'
OPTIONS = (
    Option('wage_percent', GUARDS, 'Wages of all guards, in percent of the chest a day', PERCENT, Decimal('0.1'), 0, 5, places=2,
           help='Shared by power. Below 100 average quibs on guard, the share of the missing ones stays in the chest.'),
    Option('guard_leave_hours', GUARDS, 'Hours that a quib needs to come back from guard', WHOLE, 24, 1, 168,
           help='It earns nothing in that time.'),
    Option('most_shield', GUARDS, 'The most of the storm damage that guards prevent', PERCENT, 60, 0, 90),
    Option('scout_hours', SCOUTS, 'Hours that a round of scouting takes', WHOLE, 4, 1, 12),
    Option('scout_bond', SCOUTS, 'Coins that are put behind each report', AMOUNT, Decimal(5),
           help='Half of them are lost when the report is far off.'),
    Option('scout_percent', SCOUTS, 'What good reports get each round, in percent of the chest', PERCENT, Decimal('0.01'), 0, 2, places=2,
           help='Shared by power and by how long a quib was out. A player gets at most a quarter of it.'),
    Option('scout_market', SCOUTS, 'Nobody is paid for a report that is further from the market than', PERCENT, 5, 0, 100, missing=0,
           help='Otherwise a few players who agree on a wrong price could take the pay of the honest ones. With 0 only the middle report counts.'),
)

SCALE = 10 ** 18
# A budget is never shared by less than this: 100 average quibs. Otherwise the first few would empty the chest.
FULL = 1_000_000
# How many players have to report for a round to count.
NEEDED = 3
# In percent of the middle price: up to here a report earns something, and beyond this it loses half of its bond.
CLOSE, FAR = 5, 15
# How far the scouted price can move the town's price away from the market, in percent, and for how long it is good.
REACH, GOOD_FOR = 20, 12 * clock.HOUR
# Refused is what is so many times more or less than the market says.
ABSURD = 5
# The most that one player gets of what a round pays, in percent.
MOST_SHARE = 25


# ---------- Guards ----------

def _on_guard(land):
    return Resident.objects.filter(land=land, job=Resident.GUARD)


def _power(found):
    return found.aggregate(sum=Sum('power'))['sum'] or 0


def guard_power(turn, settler):
    """The power of all quibs of a player that are on guard right now."""
    return _power(_on_guard(turn.land).filter(settler=settler))


def shield(land):
    """The part of the damage of a storm that the guards prevent, as a Fraction from 0 to 1."""
    guards = _power(_on_guard(land))
    if not guards:
        return Fraction(0)
    outside = work.gathering_power(land)
    return min(Fraction(land.rules['most_shield'], 100), Fraction(guards, guards + outside))


def _watch(turn):
    return Watch.objects.get_or_create(land=turn.land, defaults={'paid_until': turn.now})[0]


def _earned(turn, watch, until):
    """(the index at a time, the coins to set aside for it). Hour by hour, so that it doesn't matter when somebody looks."""
    index, power, chest = watch.wage_index, _power(_on_guard(turn.land)), turn.balance('chest')
    if not power:
        return index, 0
    percent, left, at = Fraction(turn.rules['wage_percent']), chest, watch.paid_until
    while at < until:
        then = min(until, (at // clock.HOUR + 1) * clock.HOUR)
        budget = left * percent.numerator * (then - at) // (percent.denominator * 100 * clock.DAY)
        step = budget * SCALE // max(power, FULL)
        index += step
        left -= -(-step * power // SCALE)  # rounded up, and never above the budget
        at = then
    return index, chest - left


def _set_aside(turn, until):
    """Moves what the guards earned up to a time out of the chest. Before anybody comes, leaves or collects."""
    watch = _watch(turn)
    if until > watch.paid_until:
        watch.wage_index, sats = _earned(turn, watch, until)
        watch.paid_until = until
        watch.save(update_fields=['wage_index', 'paid_until'])
        if sats:
            turn.move('chest', 'wages', COIN, sats)
            turn.note('wages', settler=None)
    return watch.wage_index


def _due(resident, index):
    return resident.power * (index - int(resident.job_data.get('_index', index))) // SCALE


def _by_rune(turn, resident, sats):
    """(what a rune adds to wages that are due, the seconds that it is used for). The chest pays it, on top of what it shares out."""
    seconds = max(0, turn.now - int(resident.job_data.get('_since', resident.job_began)))
    more = sats * runes.covered(turn, resident, runes.GUARD, seconds) * runes.boost(turn, resident, runes.GUARD) / 100
    return min(int(more), turn.balance('chest')), seconds


def _pay_rune(turn, resident, sats):
    more, seconds = _by_rune(turn, resident, sats)
    turn.move('chest', resident.settler.owner, COIN, more)
    runes.wear(turn, resident, runes.GUARD, seconds)
    return more


def guard(turn, data):
    resident = residents.mine_idle(turn, data)
    if resident.is_helper:
        raise TownError('The town helper can only gather. Guards have to be grown quibs of your own.')
    index = _set_aside(turn, turn.now)
    residents.give_job(turn, resident, Resident.GUARD, None, _index=str(index))
    turn.note('guard', resident=resident.pk)


def end_guard(turn, resident):
    """Pay a guard what it earned and let it come back. Also lodge.py calls this, when a loan is not paid. Returns what it got."""
    if resident.job != Resident.GUARD:
        return 0
    sats = _due(resident, _set_aside(turn, turn.now))
    turn.move('wages', resident.settler.owner, COIN, sats)
    sats += _pay_rune(turn, resident, sats)
    turn.earn(resident.settler, sats, income=True)
    residents.give_job(turn, resident, Resident.STANDING_DOWN, turn.now + turn.rules['guard_leave_hours'] * clock.HOUR)
    turn.note('stand_down', settler=resident.settler, resident=resident.pk, wages=plain(sats))
    return sats


def stand_down(turn, data):
    """Also for a quib that is for sale: it is not a new job."""
    resident = residents.mine(turn, data)
    if resident.job != Resident.GUARD:
        raise TownError('This quib is not on guard.')
    return {'wages': plain(end_guard(turn, resident))}


def collect_wages(turn, data):
    index, sats, more = _set_aside(turn, turn.now), 0, 0
    for resident in _on_guard(turn.land).filter(settler=turn.settler).select_related('settler'):
        due = _due(resident, index)
        sats += due
        more += _pay_rune(turn, resident, due)
        resident.job_data.update(_index=str(index), _since=turn.now)
        resident.save(update_fields=['job_data'])
    if not sats:
        raise TownError('There are no wages to collect yet.')
    turn.move('wages', turn.me, COIN, sats)
    sats += more
    turn.earn(turn.settler, sats, income=True)
    turn.note('collect_wages', wages=plain(sats))
    return {'wages': plain(sats)}


# ---------- Scouts ----------

def _round_now(turn):
    """(start, end) of the round that is running."""
    lasts = turn.rules['scout_hours'] * clock.HOUR
    start = turn.now - turn.now % lasts
    return start, start + lasts


def _limits(average):
    """The lowest and the highest price that is taken, in satoshis."""
    price = average * SATS
    return max(1, -(-price // ABSURD)), max(1, price * ABSURD // 1)


def _read_prices(turn, typed):
    if not isinstance(typed, dict):
        raise TownError('A report needs a price for each good.')
    prices = {}
    for good in GOODS:
        name = turn.land.wares[good].name
        if type(typed.get(good)) not in (str, int):
            raise TownError(f'The price of {name} is missing.')
        prices[good] = read_sats(typed[good], f'The price of {name}')
        average = market.average(turn.land, good)
        if not average:
            raise TownError(f'The market has no price for {name} yet, so there is nothing to compare a report with.')
        least, most = _limits(average)
        if not least <= prices[good] <= most:
            raise TownError(f'That price of {name} is more than {ABSURD} times away from the market. Please check it.')
    return prices


def scout(turn, data):
    resident = residents.mine_idle(turn, data)
    if resident.is_helper:
        raise TownError('The town helper can only gather. Scouts have to be grown quibs of your own.')
    prices = _read_prices(turn, data.get('prices'))
    start, end = _round_now(turn)
    found, _is_new = ScoutRound.objects.get_or_create(land=turn.land, ends_at=end, defaults={'starts_at': start})
    if found.reports.filter(resident=resident).exists():
        raise TownError('This quib has already reported in this round.')
    bond = int(turn.rules['scout_bond'] * SATS)
    report = Report.objects.create(
        round=found, settler=turn.settler, resident=resident, prices=prices, bond_sats=bond, weight=resident.power * (end - turn.now),
    )
    turn.move(turn.me, report.owner, COIN, bond)
    residents.give_job(turn, resident, Resident.SCOUT, end)
    # Without the prices: events can be read by others.
    turn.note('scout', resident=resident.pk, report=report.pk)


def _middle(reports, good):
    """The middle of what the players say, each with the middle of their own reports. In satoshis."""
    said = {}
    for report in reports:
        said.setdefault(report.settler_id, []).append(report.prices[good])
    return int(median(Fraction(median(map(Fraction, prices))) for prices in said.values()))


def _is_near(report, goods, average, percent):
    return all(abs(Fraction(report.prices[good], SATS) - average[good]) * 100 <= percent * average[good] for good in goods)


def _judge(report, middle, goods, average, market_percent=0):
    """The worst of its prices decides. Nobody loses a bond for a report that is near the market, whatever the others said, and
    nobody is paid for one that is far from it."""
    if not goods:
        return Report.VOID
    off = max(Fraction(abs(report.prices[good] - middle[good]) * 100, middle[good]) for good in goods)
    if off > FAR and _is_near(report, goods, average, FAR):
        return Report.FAIR
    if off <= CLOSE and market_percent and not _is_near(report, goods, average, market_percent):
        return Report.FAIR
    return Report.CLOSE if off <= CLOSE else Report.WRONG if off > FAR else Report.FAIR


def _end_round(turn, found):
    reports = list(found.reports.select_related('settler', 'resident'))
    found.settlers = len({report.settler_id for report in reports})
    found.status, found.middle, goods = ScoutRound.VOID, {}, []
    average = {good: market.average(turn.land, good) for good in GOODS}
    if found.settlers >= NEEDED and any(average.values()):
        found.status, found.middle = ScoutRound.COUNTED, {good: _middle(reports, good) for good in GOODS}
        # Nobody is judged by a middle that is far from the market: a few players together could take the bonds of honest ones.
        goods = [good for good, sats in found.middle.items()
                 if average[good] and abs(Fraction(sats, SATS) - average[good]) * 100 <= REACH * average[good]]
    pot = turn.balance('chest') * Fraction(turn.rules['scout_percent']) // 100
    for report in reports:
        report.result = _judge(report, found.middle, goods, average, turn.rules['scout_market'])
        report.back_sats = report.bond_sats // 2 if report.result == Report.WRONG else report.bond_sats
    good_ones = [report for report in reports if report.result == Report.CLOSE]
    lost = sum(report.bond_sats - report.back_sats for report in reports)
    _share_out(good_ones, pot, lost, found.ends_at - found.starts_at)
    # What bonds lose goes through the chest, so that also what nobody gets has a place. So those come first.
    for report in sorted(reports, key=lambda one: one.result != Report.WRONG):
        turn.move(report.owner, 'chest', COIN, report.bond_sats - report.back_sats)
        turn.move(report.owner, report.settler.owner, COIN, report.back_sats)
        turn.move('chest', report.settler.owner, COIN, report.earned_sats)
        turn.earn(report.settler, report.earned_sats, income=True)
        report.save(update_fields=['result', 'back_sats', 'earned_sats'])
        turn.note('scout_back', settler=report.settler, report=report.pk, result=report.result)
        if report.resident.job == Resident.SCOUT and report.resident.job_ends == found.ends_at:
            residents.end_job(report.resident, turn.now)
    found.save(update_fields=['status', 'middle', 'settlers'])
    turn.note('scouted', settler=None, status=found.status, settlers=found.settlers,
              prices={good: plain(sats) for good, sats in found.middle.items()})


def _share_out(reports, pot, lost, lasts):
    """Sets what each good report earns. The pot has a limit for each player, what others lost has none."""
    total, each = sum(report.weight for report in reports), {}
    for report in reports:
        report.earned_sats = pot * report.weight // max(total, FULL * lasts)
        each[report.settler_id] = each.get(report.settler_id, 0) + report.earned_sats
    most = pot * MOST_SHARE // 100
    for report in reports:
        if each[report.settler_id] > most:
            report.earned_sats = report.earned_sats * most // each[report.settler_id]
        report.earned_sats += lost * report.weight // total


# ---------- Prices ----------

def _scouted(land, now):
    """The last round that counted and is still good, or None."""
    return ScoutRound.objects.filter(land=land, status=ScoutRound.COUNTED, ends_at__gt=now - GOOD_FOR).order_by('-ends_at').first()


def _safe(average, scouted, good):
    if not average:
        return None
    if scouted is None:
        return average
    said, reach = Fraction(scouted.middle[good], SATS), average * REACH / 100
    return min(average, max(said, average - reach))


def safe_price(land, good):
    """What one of a good counts for when somebody borrows on it, in coins as a Fraction. None while there is no price. It is the lowest
    of the hour's average, what scouts said, and a price that rises only slowly."""
    now = clock.now(land)
    safe = _safe(market.average(land, good, now), _scouted(land, now), good)
    return safe and min(safe, market.slow_price(land, good, now))


def held_price(land, good):
    """What it counts for in a loan that is already open. It has to be low for a day and also now before anybody loses something, and
    scouts have no part in it. So a rival can't push a good loan into trouble within an hour."""
    now = clock.now(land)
    prices = [market.average(land, good, now), market.average(land, good, now, clock.DAY)]
    return max(prices) if all(prices) else None


# ---------- What time does, and what the screen shows ----------

ACTIONS = {'guard': guard, 'stand_down': stand_down, 'collect_wages': collect_wages, 'scout': scout}


def begin(turn):
    _watch(turn)


def tick(turn):
    hour = turn.now - turn.now % clock.HOUR
    if _watch(turn).paid_until < hour:
        _set_aside(turn, hour)
    for resident in Resident.objects.filter(land=turn.land, job=Resident.STANDING_DOWN, job_ends__lte=turn.now):
        residents.end_job(resident, turn.now)
    for found in ScoutRound.objects.filter(land=turn.land, status=ScoutRound.OPEN, ends_at__lte=turn.now).order_by('ends_at'):
        _end_round(turn, found)


def state(turn):
    return {'guards': _guards_state(turn), 'scouts': _scouts_state(turn)}


def _idle(turn):
    """The quibs that could be sent now."""
    return [] if turn.settler is None else residents.in_town(turn).filter(
        job=Resident.IDLE, hold__in=(Resident.FREE, Resident.PLEDGED), quib__isnull=False)


def _a_day(turn, one, budget, power):
    return budget * one.power * (100 + runes.boost(turn, one, runes.GUARD)) // (max(power, FULL) * 100)


def _guards_state(turn):
    guards, chest = _on_guard(turn.land), turn.balance('chest')
    power, budget = _power(guards), int(chest * Fraction(turn.rules['wage_percent']) / 100)
    index = _earned(turn, _watch(turn), turn.now)[0]
    mine = [] if turn.settler is None else list(guards.filter(settler=turn.settler))
    due = {one.pk: _due(one, index) for one in mine}
    for one in mine:
        due[one.pk] += _by_rune(turn, one, due[one.pk])[0]
    return {
        'count': guards.count(), 'power': power / 100, 'budget': plain(budget),
        # In percent.
        'shield': int(shield(turn.land) * 1000) / 10, 'most_shield': turn.rules['most_shield'],
        'leave_hours': turn.rules['guard_leave_hours'],
        'due': plain(sum(due.values())),
        'mine': [{'resident': one.pk, 'a_day': plain(_a_day(turn, one, budget, power)), 'due': plain(due[one.pk])} for one in mine],
        'could': [{'resident': one.pk, 'a_day': plain(_a_day(turn, one, budget, power + one.power))} for one in _idle(turn)],
    }


def _scouts_state(turn):
    land, rules, (start, end) = turn.land, turn.rules, _round_now(turn)
    scouted, running = _scouted(land, turn.now), ScoutRound.objects.filter(land=land, ends_at=end).first()
    reports = running.reports.all() if running else Report.objects.none()
    pot, out = turn.balance('chest') * Fraction(rules['scout_percent']) // 100, reports.aggregate(sum=Sum('weight'))['sum'] or 0
    prices = {}
    for good in GOODS:
        average = market.average(land, good)
        safe = _safe(average, scouted, good)
        prices[good] = {
            'safe': safe and plain(int(safe * SATS)), 'market': average and plain(int(average * SATS)),
            'scouted': scouted and plain(scouted.middle[good]),
            # Which of the two the town goes by.
            'by': None if safe is None else 'market' if safe == average else 'scouts',
            'is_limited': bool(safe and scouted and safe != average and Fraction(scouted.middle[good], SATS) != safe),
            **_form(market.spot(land, good), average),
        }
    return {
        'prices': prices, 'scouted_ago': scouted and turn.now - scouted.ends_at, 'good_for': GOOD_FOR,
        'round': {
            'left': end - turn.now, 'lasts': end - start, 'reports': reports.count(),
            'settlers': reports.values('settler').distinct().count(),
            'mine': [_show_report(report) for report in reports.filter(settler=turn.settler).select_related('resident__quib')],
        },
        'bond': plain(int(rules['scout_bond'] * SATS)), 'needed': NEEDED, 'close': CLOSE, 'far': FAR, 'reach': REACH,
        # At most, for a report that turns out close.
        'could': [{'resident': one.pk, 'earns': plain(min(
            pot * MOST_SHARE // 100, pot * one.power * (end - turn.now) // max(out + one.power * (end - turn.now), FULL * (end - start)),
        ))} for one in _idle(turn)],
        'last': _last_rounds(turn),
    }


def _form(spot, average):
    """What the form for a report starts with. Four digits are enough for a guess, and one step is about a percent."""
    if not average:
        return {'guess': None, 'step': None, 'least': None, 'most': None}
    least, most = _limits(average)
    sats = min(most, max(least, int((spot or average) * SATS)))
    digits = 10 ** max(0, len(str(sats)) - 4)
    guess = min(most, max(least, round(Fraction(sats, digits)) * digits))
    return {'guess': plain(guess), 'step': plain(max(1, guess // 100)), 'least': plain(least), 'most': plain(most)}


def _show_report(report):
    return {
        'resident': report.resident_id, 'name': residents.name_of(report.resident), 'form': residents.form_of(report.resident),
        'prices': {good: plain(sats) for good, sats in report.prices.items()}, 'result': report.result,
        'bond': plain(report.bond_sats), 'back': plain(report.back_sats), 'earned': plain(report.earned_sats),
    }


def _last_rounds(turn):
    rounds = list(ScoutRound.objects.filter(land=turn.land).exclude(status=ScoutRound.OPEN).order_by('-ends_at')[:5])
    mine = {}
    for report in Report.objects.filter(round__in=rounds, settler=turn.settler).select_related('resident__quib') if turn.settler else ():
        mine.setdefault(report.round_id, []).append(_show_report(report))
    return [{
        'ago': turn.now - one.ends_at, 'counted': one.status == ScoutRound.COUNTED, 'settlers': one.settlers,
        'prices': {good: plain(sats) for good, sats in one.middle.items()}, 'mine': mine.get(one.pk, []),
    } for one in rounds]
