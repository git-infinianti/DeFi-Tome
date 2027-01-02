"""Proof of game: nothing is paid that the site has not played again.

Everything that earns coins becomes a ProofEntry with all that is needed to repeat it: a round
is its seed and the taps, care is the pet at the start and what was done when. A payout carries
its entries in one proof, and check_proof() repeats them from that proof alone.

What it shows: the game was played by its rules and in real time. What it cannot show: that a
person played rather than a program, that the items used were in the bag, or that the site
itself recorded honestly. The daily limit is there for the first of these.
"""
import hashlib
import json
from datetime import datetime, timezone as datetime_timezone
from decimal import Decimal

from Wallet.models import WalletAddress

from . import draw, interest, options, rewards, trait_stats, upkeep
from .care import BABY, DAY, GONE, HOUR, NEEDS, WIPE, Pet, as_number
from .models import Keeper, ProofEntry, Quib
from .round import MAX_SIDE, MAX_TAPS, MAX_TICKS, MIN_SIDE, TICKS, RoundError, replay
from .rules import RARITIES, SKIP_HOURS

VERSION = 1
SATS = 100_000_000
# Seconds that the clocks of the site and the browser may differ in a round.
CLOCK_SLACK = 2
# In the pet that care starts from, and in its entry: the transaction that brought a pet into the game.
BROUGHT_IN = 'brought_in'
# What may differ between the end of one care and the start of the next: time stands still while a game is paused.
NOT_CHAINED = ('last_time',)


# Amounts

def plain(amount):
    """An amount as text, without zeros at the end."""
    return f'{Decimal(amount).normalize():f}'


def coins(sats):
    return Decimal(sats) / SATS


def sats(amount):
    return int(amount * SATS)


def care_worth(points, values):
    """Satoshis for care points, where values are the options of the game."""
    return int(Decimal(points) * values['care_per_hour'] * SATS / Decimal(HOUR))


def percent(hundredths):
    """Power or pace, to read."""
    return f'{plain(Decimal(hundredths) / 100)}%'


# In the data of a reward that was earned under rules that an admin changed since: their fingerprint. A proof then also
# carries those rules (rule_sets). A reward without it was earned under the rules that the proof names.
RULES = 'rules_hash'


def rules_hash(options_json, coin):
    """What decides rewards, as one fingerprint."""
    text = json.dumps({'version': VERSION, 'coin': coin, 'options': options_json}, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(text.encode()).hexdigest()


# Care

def pet_rules(values):
    return {
        'speed_percent': values['needs_speed'], 'grow_hours': values['grow_hours'], 'leave_hours': values['leave_hours'],
        'care_hours': values['care_hours'],
    }


def do(pet, action, arg):
    """Do one thing with a pet, as written in a care log. Returns (whether the pet took it, what happened)."""
    if action == 'light':
        changed = pet.is_alive() and pet.light_on != arg
        pet.set_light(arg)
        return changed, []
    if action == 'paid' and pet.care_seconds and pet.is_alive():
        # Upkeep was paid, or a payment turned out not to have happened. arg: seconds that are paid from now on.
        if as_number(arg) is None:
            raise ValueError('This is not a number of seconds.')
        pet.set_paid(arg)
        return True, []
    if action == 'pace' and pet.care_seconds and pet.is_alive():
        # How much of its rewards the fund can pay from now on, in hundredths of a percent.
        if type(arg) is not int or not 0 <= arg <= rewards.FULL:
            raise ValueError('This is not a pace.')
        pet.pace = arg
        return True, []
    if action == 'trait_stats' and pet.is_alive():
        # Written by the server at the instant a profile becomes active, never
        # supplied by the browser. The values, not a mutable catalogue lookup,
        # are what proof replay must use.
        if not trait_stats.valid(arg):
            raise ValueError('This is not a valid trait stat profile.')
        changed = pet.trait_stats != arg
        pet.trait_stats = dict(arg)
        return changed, []
    if action == 'play':
        return pet.play(), []
    if action == 'use' and arg in SKIP_HOURS:
        return pet.is_alive(), pet.skip(SKIP_HOURS[arg] * HOUR)
    if action == 'use' and arg in USES:
        return USES[arg](pet), []
    raise ValueError('There is no such action.')


USES = {
    'sun_drop': lambda pet: pet.feed('sun'),
    'moon_drop': lambda pet: pet.feed('moon'),
    'big_sun': lambda pet: pet.feed('sun', 2),
    'big_moon': lambda pet: pet.feed('moon', 2),
    'cloth': lambda pet: pet.wipe(),
    'soft_brush': lambda pet: pet.wipe(2.0 * WIPE),
    'night_timer': lambda pet: pet.set_night_timer(),
}


def play_care(start, log, until, values):
    """The pet at `until`, when it was `start` and all in the log was done with it."""
    if 'trait_stats' in start and not trait_stats.valid(start['trait_stats']):
        raise ValueError('This is not a valid trait stat profile.')
    pet = Pet.from_dict(start, **pet_rules(values))
    for time, action, arg in log:
        pet.advance_to(time)
        if not do(pet, action, arg)[0]:
            raise ValueError('The pet would have refused that.')
    pet.advance_to(until)
    return pet


def seal_care(keeper):
    """Turn the open care of a locked keeper into an entry, up to their last visit.

    What it is worth comes from playing it again, so a check of the proof gets the same amount.
    Returns the entry, or None when there was nothing to keep.
    """
    if not keeper.care_from:
        return None
    entry = None
    start = day_before(keeper, keeper.care_from['last_time'])
    values, until = keeper.garden.rules, keeper.pet['last_time']
    pet = play_care(keeper.care_from, keeper.care_log, until, values)
    if until > keeper.care_from['last_time'] or keeper.care_log:
        quib = keeper.quibs.filter(status='playing').first()
        interest.accrue(keeper, quib, pet.care_points)
        power = rewards.power_of(quib, values) if quib else rewards.FULL
        amount, after = care_pays(pet, values, start, power)
        entry = ProofEntry.objects.create(
            keeper=keeper, kind=ProofEntry.KIND_CARE, amount_sats=amount,
            data=_care_data(keeper, quib, until, {'before': start, 'after': after} if values['care_hours'] else {}),
        )
        count_day(keeper, start, after)
        keeper.earned_sats += amount
        bonus = grown_pays(values, power, pet.bonus_pace)
        if pet.earned_bonus and bonus:
            ProofEntry.objects.create(
                keeper=keeper, kind=ProofEntry.KIND_GROWN, amount_sats=bonus,
                data={
                    'form': pet.form, 'care_until': until,
                    **({'quib': quib and quib.asset, 'pace': pet.bonus_pace} if values['care_hours'] else {}),
                },
            )
            keeper.earned_sats += bonus
    keeper.pet = pet.to_dict()
    keeper.care_from = keeper.pet if pet.is_alive() else {}
    keeper.care_log = []
    keeper.care_sats = keeper.interest_points = 0
    keeper.save()
    return entry


def care_pays(pet, values, before, power):
    """What the care of a pet since it was made pays. Returns (satoshis, the day after it).

    A day is [its number since 1970, the satoshis earned on it before power and pace].
    """
    if not pet.care_seconds:
        return care_worth(pet.care_points, values), before
    (day, used), total = before, 0
    for (its_day, pace), points in pet.care_parts.items():
        if its_day > day:
            day, used = its_day, 0
        base = care_worth(points, values)
        total += rewards.worth(values, used, base, power, pace)
        used += base
    return total, [day, used]


def grown_pays(values, power, pace):
    """The bonus for growing up. It comes once for each quib, so no other rewards of the day make it less."""
    return sats(values['grown_bonus']) * power * pace // (rewards.FULL * rewards.FULL)


def day_before(keeper, time):
    """[UTC day, satoshis earned on it so far before power and pace], for a reward that begins at `time`.

    Accounts that share an address of a wallet are one player here.
    """
    day = int(time // DAY)
    if not keeper.garden.rules['damp_percent']:
        return [day, 0]
    others = Keeper.objects.filter(
        garden=keeper.garden_id, earned_day=day,
        user__user_wallet__addresses__address__in=WalletAddress.objects.filter(
            wallet__user=keeper.user_id, network_mode=keeper.garden.network_mode,
        ).values('address'),
    ).exclude(pk=keeper.pk).distinct()
    used = keeper.earned_today if keeper.earned_day == day else 0
    return [day, used + sum(other.earned_today for other in others)]


def count_day(keeper, before, after):
    """Add a reward to the day of a locked keeper, who has to be saved next."""
    added = after[1] - before[1] if after[0] == before[0] else after[1]
    keeper.earned_today = added + (keeper.earned_today if keeper.earned_day == after[0] else 0)
    keeper.earned_day = after[0]


def _care_data(keeper, quib, until, day):
    start = dict(keeper.care_from)
    brought_in = start.pop(BROUGHT_IN, '')
    data = {'pet': start, 'until': until, 'log': keeper.care_log, **day}
    if brought_in:
        data[BROUGHT_IN] = brought_in
    if quib:
        data['quib'] = quib.asset
    return data


# The proof of a payout

def open_entries(keeper):
    """What was not collected yet, oldest first."""
    return keeper.proof_entries.filter(payout=None).order_by('id')


def open_sats(keeper):
    """What the open entries are worth together. Upkeep that was paid from them counts against it."""
    return sum(-sats if kind == ProofEntry.KIND_UPKEEP else sats
               for kind, sats in open_entries(keeper).values_list('kind', 'amount_sats'))


def build_proof(keeper, amount, to_address):
    """The proof for paying `amount` (Decimal) to a locked keeper whose care is sealed.

    It holds all open entries. What they are worth beyond the amount is carried to the next proof.
    """
    garden = keeper.garden
    entries = list(open_entries(keeper))
    carried_in = keeper.earned_sats - open_sats(keeper)
    before = keeper.payouts.exclude(action__status='failed').first()
    older = {entry.data.get(RULES) for entry in entries} - {None, garden.rules_hash}
    return {
        'version': VERSION,
        'game': garden.title,
        'rules': garden.options,
        'rules_hash': rules_hash(garden.options, garden.coin),
        'coin': garden.coin,
        'to': to_address,
        'entries': [{'kind': e.kind, 'amount': plain(coins(e.amount_sats)), 'data': e.data} for e in entries],
        'carried_in': plain(coins(carried_in)),
        'carried_out': plain(coins(keeper.earned_sats) - amount),
        'amount': plain(amount),
        'previous': before.proof_cid if before else '',
        **_quibs_of(garden, entries),
        **({'rule_sets': {key: garden.past_rules[key] for key in sorted(older)}} if older else {}),
    }


def _quibs_of(garden, entries):
    """What the power of each quib in a proof follows from."""
    if not rewards.has_power(garden.rules):
        return {}
    names = {entry.data.get('quib') for entry in entries if entry.kind != ProofEntry.KIND_UPKEEP}
    found = Quib.objects.filter(asset__in=names - {None}).select_related('garden', 'origin')
    return {'quibs': {quib.asset: rewards.record(quib, draw.chances_of(quib)) for quib in found}}


def check_proof(proof):
    """Play everything in a proof again. Returns (whether all is right, [(what, detail, whether it is right)])."""
    findings = []
    for label, check in (
        ('Rules', _check_rules), ('Rounds', _check_rounds), ('Care', _check_care),
        ('Growing up', _check_grown), ('Earning power', _check_power), ('Damping', _check_damping),
        ('Upkeep', _check_upkeep), ('Total', _check_total),
    ):
        try:
            detail, ok = check(proof), True
        except Wrong as wrong:
            detail, ok = str(wrong), False
        except Exception:  # A forged proof can hold anything.
            detail, ok = 'This part cannot be read.', False
        if detail:
            findings.append((label, detail, ok))
    return all(ok for _label, _detail, ok in findings), findings


class Wrong(Exception):
    """What does not add up in a proof."""


def _need(condition, message):
    if not condition:
        raise Wrong(message)


def _entries(proof, kind):
    return [entry for entry in proof['entries'] if entry['kind'] == kind]


def _amount(value):
    amount = Decimal(value) if isinstance(value, str) else None
    _need(amount is not None and amount.is_finite(), 'An amount is not a number.')
    return amount


def _coin(proof):
    return proof['coin'].rsplit('/', 1)[-1]


def _count(number, one, many=''):
    return f'{number} {one if number == 1 else many or one + "s"}'


def _check_rules(proof):
    _need(proof['version'] == VERSION, 'This is not a version of the proof that can be checked here.')
    _need(set(entry['kind'] for entry in proof['entries']) <= {'care', 'round', 'grown', 'upkeep'}, 'There is an unknown kind of entry.')
    options.from_json(proof['rules'])
    _need(proof['rules_hash'] == rules_hash(proof['rules'], proof['coin']), 'The rules do not match their fingerprint.')
    older = proof.get('rule_sets', {})
    _need(isinstance(older, dict), 'The earlier rules cannot be read.')
    for key, stored in older.items():
        options.from_json(stored)
        _need(key == rules_hash(stored, proof['coin']), 'Earlier rules do not match their fingerprint.')
    for entry in proof['entries']:
        key = entry['data'].get(RULES, proof['rules_hash'])
        _need(key == proof['rules_hash'] or key in older, 'A reward was earned under rules that the proof does not carry.')
    if older:
        return f'The rules match their fingerprint. An admin changed them {_count(len(older), "time")} while these were earned, and each reward is checked with the rules it was earned under.'
    return 'The rules match their fingerprint.'


def _values(proof, entry):
    """The options that a reward was earned under."""
    key = entry['data'].get(RULES, proof['rules_hash'])
    return options.from_json(proof['rules'] if key == proof['rules_hash'] else proof['rule_sets'][key])


def _power(proof, values, asset):
    """The power of a quib in a proof, worked out from its draw."""
    if not rewards.has_power(values):
        return rewards.FULL
    try:
        return rewards.power(values, *rewards.check_record(proof['quibs'][asset], asset))
    except ValueError as error:
        raise Wrong(f'{asset}: {error}.') from None


def _day(value):
    _need(isinstance(value, list) and len(value) == 2 and all(type(number) is int and number >= 0 for number in value),
          'A day cannot be read.')
    return value


def _pace(value):
    _need(type(value) is int and 0 <= value <= rewards.FULL, 'A pace cannot be read.')
    return value


def _check_power(proof):
    values, quibs = options.from_json(proof['rules']), proof.get('quibs') or {}
    parts = [f'{asset} earns {percent(_power(proof, values, asset))}' for asset in quibs]
    return f'Worked out again from its draw: {", ".join(parts)}.' if parts else ''


def _check_damping(proof):
    """Each reward goes on from what the ones before it had earned that day. More is fine: it only makes a reward less."""
    last = None
    damped = [_values(proof, entry)['damp_percent'] for entry in proof['entries']]
    if not any(damped):
        return ''
    for entry in proof['entries']:
        if entry['kind'] not in ('care', 'round') or not _values(proof, entry)['damp_percent']:
            continue
        before, after = _day(entry['data']['before']), _day(entry['data']['after'])
        if last:
            _need(before[0] >= last[0], 'A reward counts for an earlier day than the one before it.')
            _need(before[0] > last[0] or before[1] >= last[1], 'A reward leaves out what was earned earlier that day.')
        last = after
    if last:
        steps = ' or '.join(f'{step}%' for step in sorted(set(damped) - {0}))
        return f'Each reward counts all that came before it on the same day. Every step down pays {steps} less.'


def _check_rounds(proof):
    rounds = _entries(proof, 'round')
    total, per_day, seeds, last_end = 0, {}, set(), 0
    for number, entry in enumerate(rounds, 1):
        data, name, values = entry['data'], f'Round {number}', _values(proof, entry)
        problem = round_problem(data['width'], data['height'], data['taps'], data['end'])
        _need(not problem and type(data['net']) is bool, f'{name}: {problem or "it cannot be read."}')
        try:
            score = replay(data['seed'], data['width'], data['height'], data['net'], data['taps'], data['end']).score
        except RoundError as error:
            raise Wrong(f'{name}: {error}') from None
        counted = data['counted']
        _need(score == data['score'], f'{name}: played again, it gives {_count(score, "light")} and not {data["score"]}.')
        _need(type(counted) is int and 0 <= counted <= score, f'{name}: more lights were counted than caught.')
        if values['care_hours']:
            base, before, after = sats(counted * values['per_catch']), _day(data['before']), _day(data['after'])
            _need(before[0] == int(data['ended'] // DAY) and after == [before[0], before[1] + base],
                  f'{name}: it counts for the wrong day.')
            amount = coins(rewards.worth(values, before[1], base, _power(proof, values, data['quib']), _pace(data['pace'])))
        else:
            amount = counted * values['per_catch']
        _need(_amount(entry['amount']) == amount, f'{name}: the amount does not fit the lights.')
        _need(ticks_allowed(data['started'], data['ended']) >= data['end'], f'{name}: it was played faster than time passes.')
        _need(last_end <= data['started'] <= data['ended'], f'{name}: it began before the one before had ended.')
        _need(data['seed'] not in seeds, f'{name}: it is in the proof twice.')
        seeds.add(data['seed'])
        last_end = data['ended']
        day = datetime.fromtimestamp(data['ended'], datetime_timezone.utc).date()
        per_day[day] = per_day.get(day, 0) + counted
        _need(per_day[day] <= values['catches_per_day'], f'{name}: more lights were counted than one day allows.')
        total += counted
    if rounds:
        return f'{_count(len(rounds), "round")} played again tap by tap, with {_count(total, "light")} that counted.'


def round_problem(width, height, taps, end):
    """Why a round with these values cannot be played again, or ''."""
    if not all(type(side) is int and MIN_SIDE <= side <= MAX_SIDE for side in (width, height)):
        return 'The field has an impossible size.'
    if type(end) is not int or not 0 < end <= MAX_TICKS:
        return 'The round has an impossible length.'
    if not isinstance(taps, list) or len(taps) > MAX_TAPS:
        return 'The taps cannot be read.'
    for tap in taps:
        if not isinstance(tap, list) or len(tap) != 3 or any(type(value) is not int for value in tap):
            return 'The taps cannot be read.'
        if not 0 <= tap[0] <= end or not 0 <= tap[1] <= width or not 0 <= tap[2] <= height:
            return 'There are taps outside of the field or the round.'
    return ''


def ticks_allowed(started, ended):
    """How many ticks can have been played between two moments."""
    return int((ended - started + CLOCK_SLACK) * TICKS)


def _check_care(proof):
    cares = _entries(proof, 'care')
    before, before_quib, earlier = None, None, bool(proof['previous'])
    seconds, actions, brought_in = 0, 0, 0
    for number, entry in enumerate(cares, 1):
        data, name, values = entry['data'], f'Care {number}', _values(proof, entry)
        start, log, until = data['pet'], data['log'], data['until']
        _need_in_order(start, log, until, name)
        quib = data.get('quib')
        if data.get(BROUGHT_IN):
            _need(isinstance(data[BROUGHT_IN], str) and quib, f'{name}: it does not say which quib was brought in.')
            brought_in += 1
        elif not _is_newborn(start, values):
            # A pet that was there before must be the one that the last care ended with.
            _need(before_quib == quib and _same_pet(before, start) if before else earlier,
                  f'{name}: the pet does not come from the care before.')
        _need(before is None or start['last_time'] >= before['last_time'], f'{name}: it began before the last care had ended.')
        try:
            pet = play_care(start, log, until, values)
        except ValueError:
            raise Wrong(f'{name}: something was done that the pet would have refused.') from None
        if values['care_hours']:
            day = _day(data['before'])
            _need(day[0] == int(start['last_time'] // DAY), f'{name}: it counts for the wrong day.')
            amount, after = care_pays(pet, values, day, _power(proof, values, quib))
            _need(after == data['after'], f'{name}: it counts another amount for its day.')
        else:
            amount = care_worth(pet.care_points, values)
        _need(sats(_amount(entry['amount'])) == amount, f'{name}: lived again, it is worth another amount.')
        before, before_quib = pet.to_dict(), quib
        seconds += until - start['last_time']
        actions += len(log)
    if cares:
        return f'{_count(round(seconds / HOUR), "hour")} of care lived again, with {_count(actions, "action")}.' + (
            f' {_count(brought_in, "quib")} came into the game from a wallet.' if brought_in else ''
        )


def _need_in_order(start, log, until, name):
    times = [start['last_time'], *(line[0] for line in log), until]
    _need(all(as_number(time) is not None for time in times) and times == sorted(times), f'{name}: the times are not in order.')


def _is_newborn(pet, values):
    if values['care_hours']:
        paid = values['upkeep_first_days'] * DAY if upkeep.applies(values) else None
        if pet.get('care_left') != values['care_hours'] * HOUR or pet.get('paid_left') != paid:
            return False
    return pet['stage'] == BABY and pet['age_seconds'] == 0 and pet['care_sum'] == 0 and all(pet[need] == 100 for need in NEEDS)


def _same_pet(before, start):
    return (before.get('trait_stats', {}) == start.get('trait_stats', {})
            and all(before[key] == start.get(key) for key in before if key not in NOT_CHAINED))


def _check_grown(proof):
    """A baby grows up once, so every bonus must follow the care in which it did."""
    last, grown = None, []
    for entry in proof['entries']:
        if entry['kind'] == 'grown':
            _need(last is not None, 'A bonus is not for a baby that grew up in the care before it.')
            values = _values(proof, entry)
            pet = play_care(last['pet'], last['log'], last['until'], last_values)
            _need(pet.earned_bonus and pet.form == entry['data']['form'], 'A bonus is not for a baby that grew up after good care.')
            power = _power(proof, values, last.get('quib'))
            _need(sats(_amount(entry['amount'])) == grown_pays(values, power, pet.bonus_pace), 'A bonus has the wrong amount.')
            grown.append(pet.form)
            last = None
        elif entry['kind'] == 'care':
            last, last_values = entry['data'], _values(proof, entry)
    if grown:
        return f'{_count(len(grown), "baby", "babies")} grew up after good care: {", ".join(grown)}.'


def _check_upkeep(proof):
    """Payments for a quib from coins that were earned. They are subtracted, so only their price matters here."""
    paid = _entries(proof, 'upkeep')
    for number, entry in enumerate(paid, 1):
        data, values = entry['data'], _values(proof, entry)
        _need(proof['coin'] == 'EVR' or not upkeep.is_in_evr(values), 'In this game upkeep is not paid with what was earned.')
        problem = _payment_problem(values, data['period'], data['count'], data['seconds'], entry['amount'])
        _need(not problem and as_number(data['time']) is not None and isinstance(data['quib'], str),
              f'Payment {number}: {problem or "it cannot be read."}')
    if paid:
        total = sum(_amount(entry['amount']) for entry in paid)
        return f'{_count(len(paid), "payment")} for keeping a quib, {plain(total)} {_coin(proof)} from what was earned.'


def _payment_problem(values, period, count, seconds, amount):
    """What is wrong with a payment of upkeep, or ''."""
    if period not in upkeep.PERIODS or upkeep.price(values, period) <= 0:
        return 'the rules do not offer that time.'
    if type(count) is not int or not 1 <= count <= upkeep.MOST_AT_ONCE:
        return 'it is for an impossible number of times.'
    if seconds != upkeep.PERIODS[period] * DAY * count:
        return 'the time does not fit what was paid for.'
    return '' if _amount(amount) == upkeep.price(values, period) * count else 'the amount is not the price in the rules.'


def _check_total(proof):
    earned, spent = (
        sum((_amount(entry['amount']) for entry in proof['entries'] if (entry['kind'] == 'upkeep') == is_spent), Decimal(0))
        for is_spent in (False, True)
    )
    carried_in, carried_out, amount = (_amount(proof[key]) for key in ('carried_in', 'carried_out', 'amount'))
    _need(all(_amount(entry['amount']) >= 0 for entry in proof['entries']) and amount > 0 and carried_out >= 0,
          'An amount is below zero.')
    _need(carried_in == 0 or proof['previous'], 'Something is carried over, but there is no earlier proof.')
    _need(carried_in + earned - spent == carried_out + amount, 'The amounts do not add up.')
    parts = [f'{plain(earned)} earned']
    if carried_in:
        parts.append(f'{plain(carried_in)} left over from before')
    if spent:
        parts.append(f'{plain(spent)} used for upkeep')
    detail = f'{" and ".join(parts)}, {plain(amount)} {_coin(proof)} paid'
    return f'{detail}, {plain(carried_out)} kept for next time.' if carried_out else f'{detail}.'


# The proof that a quib left

def leaving_proof(quib):
    """All that is needed to see for yourself that a quib left for good, before and after its asset is burned."""
    garden, entry = quib.garden, quib.left_entry
    document = {
        'version': VERSION, 'game': garden.title, 'asset': quib.asset, 'coin': garden.coin,
        'rules': garden.options, 'rules_hash': rules_hash(garden.options, garden.coin),
    }
    if quib.left_reason == quib.LEFT_UNPAID:
        return {
            **document, 'reason': quib.LEFT_UNPAID, 'left_at': quib.left_at.timestamp(), 'upkeep_log': quib.upkeep_log,
        }
    return {**document, 'entry': {'kind': entry.kind, 'amount': plain(coins(entry.amount_sats)), 'data': entry.data}}


def check_leaving(document):
    """Live the last care of a quib again, or add up its upkeep.

    Returns (whether it really left, [(what, detail, whether it is right)]).
    """
    unpaid = isinstance(document, dict) and document.get('reason') == 'unpaid'
    findings = []
    for label, check in (('Rules', _check_leaving_rules), ('Leaving', _check_left_unpaid if unpaid else _check_left)):
        try:
            detail, ok = check(document), True
        except Wrong as wrong:
            detail, ok = str(wrong), False
        except Exception:  # A forged document can hold anything.
            detail, ok = 'This part cannot be read.', False
        findings.append((label, detail, ok))
    return all(ok for _label, _detail, ok in findings), findings


def _check_leaving_rules(document):
    return _check_rules({**document, 'entries': []})


def _check_left(document):
    values, entry = options.from_json(document['rules']), document['entry']
    data, asset = entry['data'], document['asset']
    _need(entry['kind'] == 'care', 'This is not a record of care.')
    _need(isinstance(asset, str) and asset and data['quib'] == asset, 'The care was for another quib.')
    start, log, until = data['pet'], data['log'], data['until']
    _need_in_order(start, log, until, 'The care')
    try:
        pet = play_care(start, log, until, values)
    except ValueError:
        raise Wrong('Something was done that the pet would have refused.') from None
    _need(Pet.from_dict(start).is_alive(), 'The pet was not alive when this care began.')
    _need(pet.stage == GONE, 'Lived again, the pet is still there, so its asset must not be burned.')
    # During a skip, all happens at the moment at which the skip was used.
    left = [time for time, event in pet.happened if event == 'left'] or [log[-1][0]]
    empty = ' and '.join(need for need in NEEDS if getattr(pet, need) <= 0)
    return (
        f'Lived again, the pet leaves on {_moment(left[-1])}, after {_count(values["leave_hours"], "hour")} '
        f'in a row in which two or more needs were empty. At the end these were empty: {empty}.'
    )


def _check_left_unpaid(document):
    values, log, left_at = options.from_json(document['rules']), document['upkeep_log'], document['left_at']
    _need(isinstance(document['asset'], str) and document['asset'], 'It does not say which quib left.')
    _need(as_number(left_at) is not None and upkeep.applies(values), 'In this game a quib does not leave for upkeep.')
    _need([log[0][1], log[0][2]] in (['hatched', values['upkeep_first_days'] * DAY], ['arrived', 0]),
          'The first days do not fit the rules.')
    for number, line in enumerate(log[1:], 2):
        _need(as_number(line[0]) is not None and line[0] <= left_at + CLOCK_SLACK, f'Line {number} has an impossible time.')
        _need(as_number(line[2]) is not None and line[2] >= 0, f'Line {number} takes time away.')
        problem = 'it is unknown.'
        if line[1] == 'paid':
            problem = _payment_problem(values, line[3], line[4], line[2], line[5])
            if not problem and len(line) > 7 and _amount(line[7]) != upkeep.coin_price(values, line[3]) * line[4]:
                problem = 'the amount is not the price in the rules.'
        elif line[1] == 'held' or (line[1] == 'still' and line[3] in ('pause', 'outage', 'out')):
            problem = ''
        _need(not problem, f'Line {number}: {problem}')
    until, days = upkeep.paid_until(log), values['upkeep_grace_days']
    # The time of leaving is kept to the microsecond.
    _need(until + days * DAY <= left_at + 0.001, 'It was paid for longer than that, so its asset must not be burned.')
    paid, held = (sum(1 for line in log if line[1] == kind) for kind in ('paid', 'held'))
    waited = f' It got more time {_count(held, "time")}, while the fund could not pay its player or upkeep could not be paid.' if held else ''
    return (
        f'With {_count(paid, "payment")} its upkeep was paid until {_moment(until)}. '
        f'It left on {_moment(left_at)}, when nothing more had come for at least {_count(days, "day")}.{waited}'
    )


# What a quib is like when it is taken out

STAGES = ('Egg', 'Baby', 'Grown up', 'Left')


def stats_record(quib, pet, time):
    """All there is to say about a quib at the moment it leaves the game for a wallet. pet: its dict."""
    garden = quib.garden
    values = garden.rules
    # Its care only counts toward how it grows up while it is a baby.
    childhood = min(pet['age_seconds'], values['grow_hours'] * HOUR)
    return {
        'version': VERSION, 'game': garden.title, 'asset': quib.asset, 'rarity_name': RARITIES[quib.rarity],
        'coin': garden.coin, 'rules_hash': rules_hash(garden.options, garden.coin), 'taken_out': time,
        'form': pet['form'], 'stage': STAGES[pet['stage']], 'age_hours': round(pet['age_seconds'] / HOUR, 1),
        'needs': {need: round(pet[need], 1) for need in NEEDS},
        'sun_fed': pet['sun_fed'], 'moon_fed': pet['moon_fed'],
        'average_care': round(pet['care_sum'] / childhood, 1) if childhood else None,
        'upkeep': {'seconds_left': quib.paid_until - time, 'log': quib.upkeep_log} if quib.upkeep_log else None,
        # Exactly what it goes on from. Which quibs a player has met is about the player.
        'pet': {key: value for key, value in pet.items() if key not in ('collection', 'babies', 'pace')},
    }


def check_stats(record, quib):
    """Whether a record says what the site has kept of a quib that is out. Returns (ok, [(what, detail, ok)])."""
    try:
        kept = json.loads(json.dumps(stats_record(quib, quib.pet, record['taken_out'])))
        wrong = sorted(key for key in kept.keys() | record.keys() if key not in kept or record.get(key) != kept[key])
    except Exception:  # Anyone can write anything in a record.
        return False, [('Stats', 'This record cannot be read.', False)]
    if wrong:
        return False, [('Stats', f'The site has kept something else here: {", ".join(wrong)}.', False)]
    return True, [('Stats', 'The site has kept exactly these stats, and the quib goes on from them.', True)]


def _moment(time):
    return f'{datetime.fromtimestamp(time, datetime_timezone.utc):%d %b %Y, %H:%M} UTC'
