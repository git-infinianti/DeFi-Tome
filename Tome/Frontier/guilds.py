"""Guilds, the council and the war for regions.

Every fee in town leaves a part at dues:PLACE. The guild that holds that region gets it when the round ends. To hold it, members
lock coins there during the round before: a banner. Its strength is its coins times the seconds that they stand, so coins that come
in the last minute count next to nothing. Nobody ever loses a banner: a day after the round its coins go back by themselves.

What a region pays belongs to the banners that won it, not to whoever is a member later. So nobody gains by sending somebody away,
and nobody loses their part by leaving. The treasury can only become banners. When a guild ends it goes to the chest, or a
leader could empty the guild and keep it.
"""
import re
from collections import defaultdict
from decimal import Decimal
from fractions import Fraction

from django.db.models import Count, Sum

from . import burning, market, residents, watch
from .clock import DAY, WEEK
from .models import (
    BERRY, COIN, CRYSTAL, GOODS, TIMBER, Banner, Council, CouncilVote, Front, Guild, GuildMember, GuildRequest, Resident, War,
)
from .options import COIN as COINS, PERCENT, WHOLE, Option
from .turn import SATS, TownError, plain, read_sats

GROUP = 'Guilds'
OPTIONS = (
    Option('guild_price', GROUP, 'Founding a guild', COINS, Decimal(100), help='Goes to the chest of the town.'),
    Option('war_days', GROUP, 'Days that a round for the regions lasts', WHOLE, 3, 1, 30),
    Option('guild_share', GROUP, 'Part of the fees of a region for the banners that won it', PERCENT, 70, 0, 100,
           help='The rest goes to the treasury of the guild.'),
    Option('guard_bonus', GROUP, 'Most that guards add to the strength of a guild', PERCENT, 20, 0, 20,
           help='Reached when quibs with the power of ten average ones are on guard.'),
    Option('council_percent', GROUP, 'Part of the chest that the council shares out each week', PERCENT, Decimal('0.1'), 0, 10, places=2),
)

REGIONS = {
    BERRY: 'Berry Meadow', TIMBER: 'Timber Wood', CRYSTAL: 'Crystal Caves', 'lodge': 'Lodge Row', 'harbour': 'Harbour',
    # Only in a town with a night district (night.py). A round that began before it has no front there.
    'night': 'Night Market',
}
NIGHT = 'night'
CRESTS = 12
MOST_MEMBERS = 20
MOST_REQUESTS = 5
MOST_SHOWN = 40
LEAST_BANNER = SATS
FULL_GUARD = 100_000
BACK_AFTER = DAY
PAST = 6

_NAME = re.compile(r'[A-Za-z0-9]+( [A-Za-z0-9]+)*')
_LOOKS_LIKE = str.maketrans({'0': 'o', '1': 'l', 'i': 'l', '5': 's', '2': 'z', '8': 'b', ' ': ''})


def key_of(name):
    """The same for names that a reader could take for each other, such as 'Moon Owls' and 'M00N 0WL5'."""
    return name.lower().translate(_LOOKS_LIKE).replace('rn', 'm').replace('vv', 'w')


# ---------- What a player sent ----------
def _number(value):
    """An id. -1, which nothing has, for anything else."""
    return value if type(value) is int else int(value) if type(value) is float and value.is_integer() else -1


def _region(data, turn=None, war=None):
    region = data.get('region')
    if not isinstance(region, str) or region not in REGIONS:
        raise TownError('There is no such region.')
    if region == NIGHT and turn is not None:
        from . import night
        if not night.is_open(turn.land):
            raise TownError('This town has no night district.')
        if war is not None and not war.fronts.filter(region=NIGHT).exists():
            raise TownError('The Night Market opened during this round. Banners can be raised there from the next round on.')
    return region


def _guild(turn, data):
    guild = Guild.objects.filter(land=turn.land, ended=None, pk=_number(data.get('guild'))).first()
    if guild is None:
        raise TownError('That guild is no longer there.')
    return guild


def _member(turn):
    return GuildMember.objects.select_related('guild').filter(settler=turn.settler).first()


def _my_member(turn):
    member = _member(turn)
    if member is None:
        raise TownError('You are not in a guild.')
    return member


def _led(turn):
    """The guild that this player leads."""
    member = _my_member(turn)
    if not member.is_leader:
        raise TownError('Only the leader of the guild can do that.')
    return member.guild


def _other(turn, guild, data):
    found = guild.members.select_related('settler').filter(pk=_number(data.get('member'))).first()
    if found is None:
        raise TownError('They are no longer in your guild.')
    if found.settler_id == turn.settler.pk:
        raise TownError('That is you.')
    return found


# ---------- Guilds ----------
def _enter(turn, guild, settler, is_leader=False):
    if GuildMember.objects.filter(settler=settler).exists():
        raise TownError('They have joined a guild.' if settler.pk != turn.settler.pk else 'You are in a guild. Leave it first.')
    if guild.members.count() >= MOST_MEMBERS:
        raise TownError(f'This guild is full. {MOST_MEMBERS} is the most.')
    GuildMember.objects.create(guild=guild, settler=settler, is_leader=is_leader, joined=turn.now)
    GuildRequest.objects.filter(settler=settler).delete()
    if settler.pk in guild.sent_away:
        guild.sent_away = [one for one in guild.sent_away if one != settler.pk]
        guild.save(update_fields=['sent_away'])


def found(turn, data):
    name, crest = data.get('name'), data.get('crest')
    name = ' '.join(name[:80].split()) if isinstance(name, str) else ''
    if not 3 <= len(name) <= 24 or not _NAME.fullmatch(name) or not re.search('[A-Za-z]', name):
        raise TownError('A name has 3 to 24 plain letters, digits and spaces.')
    crest = _number(crest)
    if not 0 <= crest < CRESTS:
        raise TownError('Please pick a crest.')
    if _member(turn):
        raise TownError('You are in a guild. Leave it first.')
    if Guild.objects.filter(land=turn.land, ended=None, name_key=key_of(name)).exists():
        raise TownError('There is a guild with that name, or one that looks the same.')
    burning.pay_fee(turn, turn.me, int(turn.rules['guild_price'] * SATS))
    guild = Guild.objects.create(land=turn.land, name=name, name_key=key_of(name), crest=crest, began=turn.now)
    _enter(turn, guild, turn.settler, is_leader=True)
    turn.note('guild_found', guild=guild.pk)
    return {'guild': guild.pk}


def join(turn, data):
    """Straight away if it is open to all, or else by asking its leader."""
    guild = _guild(turn, data)
    if _member(turn):
        raise TownError('You are in a guild. Leave it first.')
    if guild.is_open and turn.settler.pk not in guild.sent_away:
        _enter(turn, guild, turn.settler)
        turn.note('guild_join', guild=guild.pk)
        return {'joined': True}
    mine = GuildRequest.objects.filter(settler=turn.settler)
    if not mine.filter(guild=guild).exists():
        if guild.members.count() >= MOST_MEMBERS:
            raise TownError(f'This guild is full. {MOST_MEMBERS} is the most.')
        if mine.filter(guild__ended=None).count() >= MOST_REQUESTS:
            raise TownError(f'You have asked {MOST_REQUESTS} guilds already. Take one of these back first.')
        GuildRequest.objects.create(guild=guild, settler=turn.settler)
    return {'asked': True}


def withdraw(turn, data):
    GuildRequest.objects.filter(settler=turn.settler, guild=_guild(turn, data)).delete()


def answer(turn, data):
    guild = _led(turn)
    request = guild.requests.select_related('settler').filter(pk=_number(data.get('request'))).first()
    if request is None:
        raise TownError('They have joined another guild, or no longer ask.')
    if data.get('yes') is not True:
        request.delete()
        return
    _enter(turn, guild, request.settler)
    turn.note('guild_join', settler=request.settler, guild=guild.pk)


def leave(turn, data):
    """Banners stay where they are until their time is over. If the leader goes, whoever has been there longest leads."""
    member = _my_member(turn)
    guild = member.guild
    member.delete()
    follower = guild.members.first()
    if follower is None:
        guild.ended = turn.now
        guild.save(update_fields=['ended'])
        guild.requests.all().delete()
        turn.move(guild.owner, 'chest', COIN, turn.balance(guild.owner))
    elif member.is_leader:
        follower.is_leader = True
        follower.save(update_fields=['is_leader'])
    turn.note('guild_leave', guild=guild.pk, is_end=follower is None)


def kick(turn, data):
    guild = _led(turn)
    member = _other(turn, guild, data)
    member.delete()
    guild.sent_away = [*(one for one in guild.sent_away if one != member.settler_id), member.settler_id][-200:]
    guild.save(update_fields=['sent_away'])
    turn.note('guild_kick', settler=member.settler, guild=guild.pk)


def promote(turn, data):
    guild = _led(turn)
    member = _other(turn, guild, data)
    guild.members.filter(is_leader=True).update(is_leader=False)
    guild.members.filter(pk=member.pk).update(is_leader=True)
    turn.note('guild_lead', settler=member.settler, guild=guild.pk)


def set_open(turn, data):
    guild = _led(turn)
    guild.is_open = data.get('open') is True
    guild.save(update_fields=['is_open'])


# ---------- The war ----------
def _war(land):
    return War.objects.filter(land=land, is_over=False).first()


def _start_war(turn, number=1, began=None, holders=None, won_in=None):
    began = turn.now if began is None else began
    war = War.objects.create(land=turn.land, number=number, began=began, ends=began + turn.rules['war_days'] * DAY)
    holders = holders or {}
    Front.objects.bulk_create(
        Front(war=war, region=region, holder=holders.get(region), won_in=won_in if holders.get(region) else None) for region in REGIONS
    )
    return war


def banner(turn, data):
    """Lock coins for the own guild. from_treasury: the leader does it with coins of the guild."""
    region = _region(data, turn, _war(turn.land))
    sats = read_sats(data.get('coins'))
    if sats < LEAST_BANNER:
        raise TownError(f'A banner takes at least {plain(LEAST_BANNER)} {turn.land.wares[COIN].name}.')
    from_treasury = data.get('from_treasury') is True
    guild = _led(turn) if from_treasury else _my_member(turn).guild
    war = _war(turn.land)
    mine, _is_new = Banner.objects.get_or_create(
        war=war, region=region, guild=guild, settler=None if from_treasury else turn.settler,
        defaults={'land': turn.land, 'back_at': war.ends + BACK_AFTER},
    )
    turn.move(guild.owner if from_treasury else turn.me, mine.owner, COIN, sats)
    mine.sats += sats
    mine.weight += sats * (war.ends - turn.now)
    mine.save(update_fields=['sats', 'weight'])
    turn.note('banner', guild=guild.pk, region=region, banner=mine.pk, round=war.number, from_treasury=from_treasury)
    return {'region': region, 'coins': plain(mine.sats)}


def collect(turn, data):
    """What regions paid for the banners of this player, also those for a guild that they have left."""
    total = 0
    for one in Banner.objects.filter(settler=turn.settler, pay_sats__gt=0):
        turn.move(one.owner, turn.me, COIN, one.pay_sats)
        total += one.pay_sats
        one.pay_sats = 0
        one.save(update_fields=['pay_sats'])
    if not total:
        raise TownError('There is nothing to collect yet.')
    turn.earn(turn.settler, total, income=True)
    turn.note('guild_collect')
    return {'coins': plain(total)}


def _guards(turn, settler_ids):
    """settler id -> the power that it has on guard now. Only those who have any."""
    count = getattr(watch, 'guard_power', None)
    if count is None:
        return {}
    on_guard = Resident.objects.filter(land=turn.land, job=Resident.GUARD, status=Resident.HERE, settler__in=settler_ids)
    settlers = {one.settler_id: one.settler for one in on_guard.select_related('settler')}
    return {pk: power for pk, settler in settlers.items() if (power := count(turn, settler)) > 0}


def _guild_guards(turn, guild_ids):
    """guild id -> the power that its members have on guard now."""
    whose = dict(GuildMember.objects.filter(guild__in=guild_ids).values_list('settler_id', 'guild_id'))
    found = defaultdict(int)
    for settler_id, power in _guards(turn, whose).items():
        found[whose[settler_id]] += power
    return found


def _standings(turn, war, holders):
    """region -> the guilds with banners there, the strongest first. As it will be at the end if nobody adds a banner."""
    stands = {region: {} for region in REGIONS}
    for one in war.banners.filter(guild__ended=None).select_related('guild'):
        stand = stands[one.region].setdefault(one.guild_id, {'guild': one.guild, 'weight': 0, 'sats': 0, 'first': one.pk})
        stand['weight'] += one.weight
        stand['sats'] += one.sats
    guards = _guild_guards(turn, {pk for found in stands.values() for pk in found})
    most = turn.rules['guard_bonus']
    for region, found in stands.items():
        for pk, stand in found.items():
            stand['bonus'] = Fraction(most * min(guards[pk], FULL_GUARD), FULL_GUARD)
            stand['score'] = stand['weight'] * (100 + stand['bonus'])
            # In coins that would have stood there for the whole round.
            stand['strength'] = int(stand['score'] / (100 * (war.ends - war.began)))
        holder = holders.get(region)
        stands[region] = sorted(found.values(), key=lambda one: (-one['score'], one['guild'].pk != holder, one['first']))
    return stands


def _pay(turn, front, dues):
    """Share out what a region brought during a round among the banners that won it, and the treasury."""
    owner = front.holder.owner if front.holder and front.holder.ended is None else 'chest'
    left = dues
    if front.holder:
        won = list(Banner.objects.filter(war=front.won_in_id, region=front.region, guild=front.holder))
        total = sum(one.weight for one in won)
        for one in won:
            # The part of banners from the treasury stays in the treasury.
            part = dues * turn.rules['guild_share'] * one.weight // (100 * total) if one.settler_id else 0
            if part:
                turn.move(f'dues:{front.region}', one.owner, COIN, part)
                one.pay_sats += part
                one.save(update_fields=['pay_sats'])
                left -= part
    turn.move(f'dues:{front.region}', owner, COIN, left)
    front.paid_sats = dues
    turn.note('region_paid', settler=None, region=front.region, guild=front.holder_id, round=front.war.number)


def _end_war(turn, war):
    fronts = list(war.fronts.select_related('holder', 'war'))
    brought = {front.region: turn.balance(f'dues:{front.region}') for front in fronts}
    if not any(front.holder_id for front in fronts) and not any(brought.values()) and not war.banners.exists():
        # Nothing happened, and nothing did in the rounds after it either.
        lasts = war.ends - war.began
        passed = (turn.now - war.began) // lasts
        war.number, war.began, war.ends = war.number + passed, war.began + passed * lasts, war.ends + passed * lasts
        war.save(update_fields=['number', 'began', 'ends'])
        return
    standings = _standings(turn, war, {front.region: front.holder_id for front in fronts})
    holders = {}
    for front in fronts:
        if brought[front.region]:
            _pay(turn, front, brought[front.region])
        if standings[front.region]:
            best = standings[front.region][0]
            front.winner, front.strength_sats = best['guild'], best['strength']
            holders[front.region] = best['guild']
        front.save(update_fields=['winner', 'strength_sats', 'paid_sats'])
    war.is_over = True
    war.save(update_fields=['is_over'])
    turn.note('war_over', settler=None, round=war.number, winners={region: guild.pk for region, guild in holders.items()})
    _start_war(turn, war.number + 1, war.ends, holders, war)


def _bring_back(turn, one):
    owner = one.settler.owner if one.settler_id else one.guild.owner if one.guild.ended is None else 'chest'
    turn.move(one.owner, owner, COIN, one.sats)
    one.is_back = True
    one.save(update_fields=['is_back'])
    turn.note('banner_back', settler=one.settler, banner=one.pk, region=one.region, guild=one.guild_id)


# ---------- The council ----------
def vote(turn, data):
    good = data.get('good')
    if not isinstance(good, str) or good not in GOODS:
        raise TownError('Please pick one of the three stalls.')
    CouncilVote.objects.update_or_create(
        council=Council.objects.get(land=turn.land, is_over=False), settler=turn.settler, defaults={'good': good},
    )


def _weights(turn, council):
    """good -> the power on guard of everybody who votes for it."""
    votes = dict(council.votes.values_list('settler_id', 'good'))
    found = dict.fromkeys(GOODS, 0)
    for settler_id, power in _guards(turn, votes).items():
        found[votes[settler_id]] += power
    return found


def _budget(turn):
    from .treasury_reserve import discretionary
    budget = int(turn.balance('chest') * Fraction(turn.rules['council_percent']) / 100)
    return min(budget, discretionary(turn)) if budget and turn.rules.get('reserve_policy') else budget


def _end_council(turn, council):
    if not council.votes.exists():
        passed = (turn.now - council.began) // WEEK
        council.began, council.ends = council.began + passed * WEEK, council.ends + passed * WEEK
        council.save(update_fields=['began', 'ends'])
        return
    weights = _weights(turn, council)
    total, budget = sum(weights.values()), _budget(turn)
    for good, weight in weights.items():
        sats = budget * weight // total if weight else 0
        if sats:
            council.paid[good] = str(market.reward(turn, good, sats) or 0)
    council.is_over = True
    council.save(update_fields=['is_over', 'paid'])
    turn.note('council', settler=None, paid=council.paid)
    Council.objects.create(land=turn.land, began=council.ends, ends=council.ends + WEEK)


# ---------- What time does ----------
def begin(turn):
    if not War.objects.filter(land=turn.land, is_over=False).exists():
        _start_war(turn)
    if not Council.objects.filter(land=turn.land, is_over=False).exists():
        Council.objects.create(land=turn.land, began=turn.now, ends=turn.now + WEEK)


def tick(turn):
    """One thing after the other, in the order in which they were due, also when nobody looked for weeks."""
    begin(turn)
    while True:
        due = []
        one = Banner.objects.filter(land=turn.land, is_back=False, back_at__lte=turn.now).select_related(
            'settler', 'guild').order_by('back_at', 'id').first()
        if one:
            due.append((one.back_at, 0, _bring_back, one))
        war = _war(turn.land)
        if war.ends <= turn.now:
            due.append((war.ends, 1, _end_war, war))
        council = Council.objects.get(land=turn.land, is_over=False)
        if council.ends <= turn.now:
            due.append((council.ends, 2, _end_council, council))
        if not due:
            return
        _at, _order, act, what = min(due, key=lambda one: one[:2])
        act(turn, what)


# ---------- What the screen shows ----------
def _people(turn, settler_ids):
    """settler id -> how others see them: by their strongest quib, never by the name of their account."""
    best, power = {}, defaultdict(int)
    here = Resident.objects.filter(settler__in=settler_ids, status=Resident.HERE, young=False).exclude(hold=Resident.RENTED)
    here = here.select_related('quib').order_by('-power', 'id')
    for one in here:
        best.setdefault(one.settler_id, one)
        power[one.settler_id] += one.power
    seen, people = defaultdict(int), {}
    for pk in settler_ids:
        one = best.get(pk)
        name = residents.name_of(one) if one else 'Settler without a quib'
        seen[name] += 1
        looks = residents.show(one, turn.now) if one else {'id': 0, 'form': 'solquib', 'picture': ''}
        people[pk] = {
            'name': name if seen[name] == 1 else f'{name} ({seen[name]})', 'power': power[pk] / 100,
            'quib': {key: looks[key] for key in ('id', 'form', 'picture')},
        }
    return people


def _brief(guild):
    return guild and {'id': guild.pk, 'name': guild.name, 'crest': guild.crest, 'has_ended': guild.ended is not None}


def _show_mine(turn, member, war):
    guild = member.guild
    members = list(guild.members.all())
    asking = list(guild.requests.all()) if member.is_leader else []
    people = _people(turn, [one.settler_id for one in members])
    askers = _people(turn, [one.settler_id for one in asking])
    guards = _guards(turn, [one.settler_id for one in members])
    planted = dict(war.banners.filter(guild=guild, settler__isnull=False).values_list('settler').annotate(Sum('sats')).order_by())
    return {
        **_brief(guild), 'is_open': guild.is_open, 'is_leader': member.is_leader, 'treasury': plain(turn.balance(guild.owner)),
        'guard': sum(guards.values()) / 100,
        'bonus': float(Fraction(turn.rules['guard_bonus'] * min(sum(guards.values()), FULL_GUARD), FULL_GUARD)),
        'members': [{
            'id': one.pk, **people[one.settler_id], 'is_leader': one.is_leader, 'is_me': one.settler_id == turn.settler.pk,
            'guard': guards.get(one.settler_id, 0) / 100, 'banners': plain(planted.get(one.settler_id, 0)),
        } for one in members],
        'requests': [{'id': one.pk, **askers[one.settler_id]} for one in asking],
    }


def _show_regions(turn, war, member):
    fronts = {front.region: front for front in war.fronts.select_related('holder')}
    standings = _standings(turn, war, {region: front.holder_id for region, front in fronts.items()})
    mine = defaultdict(int)
    if member:
        for region, settler_id, sats in war.banners.filter(guild=member.guild).values_list('region', 'settler_id', 'sats'):
            if settler_id in (None, turn.settler.pk):
                mine[region, settler_id] += sats
    shown = []
    for region, name in REGIONS.items():
        if region not in fronts or region == NIGHT and not _shows_night(turn, fronts[region]):
            continue
        stands = standings[region]
        most = stands[0]['score'] if stands else 1
        shown.append({
            'key': region, 'name': name, 'holder': _brief(fronts[region].holder), 'brought': plain(turn.balance(f'dues:{region}')),
            'stands': [{
                **_brief(one['guild']), 'strength': plain(one['strength']), 'coins': plain(one['sats']), 'bonus': float(one['bonus']),
                'part': round(float(one['score'] / most), 4), 'is_mine': bool(member) and one['guild'].pk == member.guild_id,
            } for one in stands[:8]],
            'more': max(0, len(stands) - 8),
            'mine': plain(mine[region, turn.settler.pk]) if member else '0', 'treasury': plain(mine[region, None]),
        })
    return shown


def _shows_night(turn, front):
    """The Night Market is only shown where there is a district, or was one that still has something to give."""
    from . import night
    return night.is_open(turn.land) or front.holder_id is not None or turn.balance(f'dues:{NIGHT}') > 0


def _show_guilds(turn, war, asked):
    """The strongest, and those that this player asked."""
    power = dict(Resident.objects.filter(
        land=turn.land, status=Resident.HERE, quib__isnull=False, settler__guild_member__isnull=False, young=False,
    ).exclude(hold=Resident.RENTED).values_list('settler__guild_member__guild').annotate(Sum('power')).order_by())
    guilds = Guild.objects.filter(land=turn.land, ended=None).annotate(size=Count('members'))
    found = sorted(guilds, key=lambda one: (one.pk not in asked, -power.get(one.pk, 0), one.pk))[:MOST_SHOWN]
    holds = defaultdict(list)
    for region, guild_id in war.fronts.filter(holder__isnull=False).values_list('region', 'holder_id'):
        holds[guild_id].append(REGIONS[region])
    return [{
        **_brief(one), 'is_open': one.is_open, 'members': one.size, 'is_full': one.size >= MOST_MEMBERS,
        'power': power.get(one.pk, 0) / 100, 'holds': holds[one.pk], 'asked': one.pk in asked,
    } for one in found]


def _show_council(turn):
    council = Council.objects.get(land=turn.land, is_over=False)
    weights = _weights(turn, council)
    total = sum(weights.values())
    last = Council.objects.filter(land=turn.land, is_over=True).order_by('-id').first()
    mine = turn.settler and council.votes.filter(settler=turn.settler).values_list('good', flat=True).first()
    return {
        'left': council.ends - turn.now, 'lasts': WEEK, 'budget': plain(_budget(turn)), 'mine': mine or '',
        'power': _guards(turn, [turn.settler.pk]).get(turn.settler.pk, 0) / 100 if turn.settler else 0,
        'votes': {good: {'power': weight / 100, 'percent': weight * 1000 // total / 10 if total else 0} for good, weight in weights.items()},
        'last': None if last is None else {good: plain(int(last.paid.get(good, 0))) for good in GOODS},
    }


def _show_past(turn):
    found = War.objects.filter(land=turn.land, is_over=True).order_by('-id').prefetch_related('fronts__holder', 'fronts__winner')[:PAST]
    return [{'round': war.number, 'ago': turn.now - war.ends, 'regions': [{
        'key': front.region, 'name': REGIONS[front.region], 'winner': _brief(front.winner), 'strength': plain(front.strength_sats),
        'holder': _brief(front.holder), 'paid': plain(front.paid_sats),
    } for front in war.fronts.all()]} for war in found]


def state(turn):
    war = _war(turn.land)
    if war is None:  # a paused town from before there were guilds
        return {}
    settler, member = turn.settler, turn.settler and _member(turn)
    asked = set(GuildRequest.objects.filter(settler=settler).values_list('guild_id', flat=True)) if settler else set()
    out = Banner.objects.filter(settler=settler, is_back=False).select_related('guild') if settler else ()
    pay = settler and Banner.objects.filter(settler=settler, pay_sats__gt=0).aggregate(all=Sum('pay_sats'))['all']
    return {
        'price': plain(int(turn.rules['guild_price'] * SATS)), 'most_members': MOST_MEMBERS, 'share': turn.rules['guild_share'],
        'guard_bonus': turn.rules['guard_bonus'], 'least': plain(LEAST_BANNER),
        'war': {
            'round': war.number, 'left': war.ends - turn.now, 'lasts': war.ends - war.began, 'back': war.ends + BACK_AFTER - turn.now,
        },
        'regions': _show_regions(turn, war, member),
        'mine': _show_mine(turn, member, war) if member else None,
        'guilds': _show_guilds(turn, war, asked),
        'banners': [{
            'region': one.region, 'name': REGIONS[one.region], 'guild': _brief(one.guild), 'coins': plain(one.sats),
            'left': one.back_at - turn.now, 'is_over': one.war_id != war.pk,
        } for one in out],
        'to_collect': plain(pay or 0),
        'council': _show_council(turn),
        'past': _show_past(turn),
    }


ACTIONS = {
    'guild_found': found, 'guild_join': join, 'guild_withdraw': withdraw, 'guild_answer': answer, 'guild_leave': leave,
    'guild_kick': kick, 'guild_promote': promote, 'guild_open': set_open, 'guild_collect': collect, 'banner': banner, 'vote': vote,
}
