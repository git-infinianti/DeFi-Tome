"""What a player does in a game of Quibloom, kept by the site.

Every call locks the player's row first and lets the pet live up to now, and only then does
what was asked. Two calls at once therefore wait for each other, and nothing is lost or
counted twice.

What care has earned is never added up along the way. It is worked out each time from the
pet as it was at the start (care_from) and what was done since (care_log), exactly as a check
of the proof does it, so how often somebody looks makes no difference. See proof.py.

To have a pet, a player needs a quib: an asset of its own, which decides the look. It is made,
moved and burned in quibs.py, and start_quib(), stop_quib() and resume_quib() are what that
means in the game. A keeper without one has an egg that cannot be hatched.
"""
import copy
import json
import secrets
from datetime import datetime, timezone as datetime_timezone
from functools import lru_cache

from django.db import transaction
from django.utils import timezone

from . import art, fund, interest, proof, rewards, rules, trait_stats, upkeep, uptime
from .care import DAY, EGG, EVOLVED, GONE, HOUR, Pet, as_number
from .models import Garden, Keeper, ProofEntry, Quib
from .round import MAX_SIDE, MIN_SIDE, RoundError, replay

GIFT_HOUR = 7
MAX_UTC_OFFSET = 14 * HOUR
# Open care becomes an entry of the proof when this much was done in it.
LONG_LOG = 100
# Nobody needs the switch more often than this in a minute, and each time is kept for the proof.
LIGHTS_PER_MINUTE = 20


class GameError(Exception):
    """The game refuses this. The message is shown to the player."""


# The player's row

def keeper_for(garden, user):
    """The player's keeper in a game. A new player gets a starter bag, and still needs a quib."""
    keeper = Keeper.objects.filter(garden=garden, user=user).first()
    if keeper is None:
        now = timezone.now().timestamp()
        pet = Pet()
        pet.new_egg(now)
        keeper, _created = Keeper.objects.get_or_create(garden=garden, user=user, defaults={
            'pet': pet.to_dict(),
            'bag': dict(rules.STARTER),
            'gift_day': _gift_day(pet, now),
        })
    return keeper


def locked_keeper(garden, user):
    """The player's keeper, kept from everyone else. Call inside a transaction, before reading anything else."""
    # Writing first makes SQLite hand out its single write lock, which select_for_update does not.
    if not Keeper.objects.filter(garden=garden, user=user).update(updated_at=timezone.now()):
        keeper_for(garden, user)
    return Keeper.objects.select_for_update().get(garden=garden, user=user)


# The bag

def bag_room(keeper, item):
    """How many more of an item fit in the bag."""
    if item not in rules.PRICES:
        return 0
    return max(rules.most(item) - _held(keeper, item), 0)


def add_items(keeper, items):
    """Put items ({id: how many}) in the bag of a locked keeper. What does not fit is left out."""
    for item, count in items.items():
        keeper.bag[item] = _held(keeper, item) + min(count, bag_room(keeper, item))
    keeper.save(update_fields=['bag', 'updated_at'])


def remove_items(keeper, items):
    """Take items ({id: how many}) out of the bag of a locked keeper, as far as they are still there."""
    for item, count in items.items():
        keeper.bag[item] = max(_held(keeper, item) - count, 0)
    keeper.save(update_fields=['bag', 'updated_at'])


def _held(keeper, item):
    return keeper.bag.get(item, 0)


# Quibs. Call these with a locked keeper, in the transaction that puts a move of the asset into effect.

def current_quib(keeper):
    """The quib that a player pays for, waits for or plays with, or None."""
    return keeper.quibs.filter(status__in=Quib.CURRENT_STATUSES).first()


def needs_quib(keeper):
    """Whether a player can and must get a quib to play. A pet from before there were quibs lives on without one."""
    if keeper.pet['stage'] not in (EGG, GONE):
        return False
    quib = current_quib(keeper)
    return quib is None or quib.status == Quib.STATUS_OFFERED


def start_quib(keeper, quib):
    """Give the player the egg of a quib that was just paid for."""
    pet = _without_pet(keeper)
    pet.new_egg(_now(keeper))
    upkeep.forget(quib)
    _settle_in(keeper, quib, pet)


def leave_timer(keeper, quib):
    """Why a quib is about to leave, as of the last visit: 'neglect', 'unpaid' or ''."""
    if quib is None or quib.status != Quib.STATUS_PLAYING:
        return ''
    if Pet.from_dict(keeper.pet, **proof.pet_rules(keeper.garden.rules)).seconds_to_leaving() >= 0.0:
        return Quib.LEFT_NEGLECT
    return Quib.LEFT_UNPAID if upkeep.is_overdue(quib, keeper.pet['last_time']) else ''


def why_not_out(keeper, quib):
    """Why a quib cannot be taken out now, as of the last visit, or ''. Eggs can always go."""
    if quib is None or quib.status != Quib.STATUS_PLAYING:
        return 'You have no quib in this game.'
    return {
        Quib.LEFT_NEGLECT: 'Your quib is about to leave, because two or more of its needs are empty. '
                           'Fill them first, so that fewer than two are empty. Then you can take it out.',
        Quib.LEFT_UNPAID: 'Your quib is about to leave, because its upkeep is not paid. '
                          'Pay it until today or later first. Then you can take it out.',
        '': '',
    }[leave_timer(keeper, quib)]


def bring_up_to_date(keeper, now=None):
    """Let the pet of a locked keeper live up to now, unless its game is closed. Returns the time of the pet."""
    _Turn(keeper, now=now).save()
    return keeper.pet['last_time']


def stop_quib(keeper, at=None, even_leaving=False):
    """Take the quib out of the game. Returns its pet, for which time stands still from now on.

    The caller keeps the pet in quib.pet and changes the status. What was earned stays with the player.
    at: the time of a visit since which nothing was done, for the pet exactly as it was then.
    even_leaving: it goes even when it is about to leave: its move into the game never happened, or it is burned.
    """
    uptime.ensure()
    quib = current_quib(keeper)
    if quib is None or quib.status != Quib.STATUS_PLAYING:
        raise GameError('You have no quib in this game.')
    turn = _Turn(keeper)
    turn.save()
    if turn.pet.stage == GONE:
        raise GameError('Your quib has left for good, so it can no longer be taken out.')
    problem = '' if even_leaving else why_not_out(keeper, quib)
    if problem:
        raise GameError(problem)
    if at is not None:
        _go_back_to(keeper, at)
    proof.seal_care(keeper)
    taken = keeper.pet
    pet = Pet.from_dict(taken)
    pet.new_egg(turn.now)
    keeper.pet = pet.to_dict()
    keeper.care_from, keeper.care_log, keeper.care_sats = {}, [], 0
    keeper.interest_points = 0
    keeper.next_baby = keeper.round_seed = ''
    keeper.save()
    return taken


def _go_back_to(keeper, at):
    """Forget the time since a visit at which nothing was done, so that a record made then is still right."""
    since = max([keeper.care_from.get('last_time', at), *(line[0] for line in keeper.care_log)])
    if not since <= at <= keeper.pet['last_time']:
        raise GameError('Something happened to your quib in the meantime. Please try again.')
    # Sealing works out the rest of the pet from its care.
    keeper.pet = {**keeper.pet, 'last_time': at}


def resume_quib(keeper, quib):
    """Let the pet of a quib live on with this player, from where time stopped for it. It can come from another game."""
    mine = _without_pet(keeper)
    stopped_at = quib.pet['last_time']
    pet = Pet.from_dict(quib.pet, **proof.pet_rules(keeper.garden.rules))
    pet.last_time = _now(keeper)
    # The player's collection stays their own, and what this one is joins it.
    pet.collection = mine.collection
    pet.babies = mine.babies
    if pet.is_alive():
        pet.babies += [baby for baby in (pet.baby,) if baby not in pet.babies]
        pet.collection += [form for form in (pet.form,) if pet.stage == EVOLVED and form not in pet.collection]
    if quib.garden_id != keeper.garden_id:
        # What is paid in the other game waits there. Growing up earns nothing for a baby that moved.
        stopped_at = upkeep.move(quib, keeper.garden, stopped_at, pet.last_time if pet.is_alive() else None)
        pet.guest = pet.is_alive()
        pet.paid_left = None if quib.paid_until is None else quib.paid_until - stopped_at
    pet.pace = fund.pace_now(keeper.garden, pet.last_time)
    _settle_in(keeper, quib, pet)
    if pet.is_alive():
        keeper.next_baby = ''
        keeper.care_from = {**keeper.pet, **_brought_in(quib)}
        # The profile is part of a v2 quib. Preserve the brought-in snapshot
        # and the exact instant a profile takes effect if it was absent.
        if proof.do(pet, 'trait_stats', _active_trait_stats(quib))[0]:
            keeper.care_log.append([pet.last_time, 'trait_stats', dict(pet.trait_stats)])
            keeper.pet = pet.to_dict()
        keeper.save()
        upkeep.stood_still(quib, pet.last_time, stopped_at, 'out')


def _without_pet(keeper):
    """The egg or the memory of a pet that a player has, which the pet of a quib may replace."""
    pet = Pet.from_dict(keeper.pet)
    if pet.is_alive():
        raise GameError('You already look after a pet in this game.')
    return pet


def _take_over_day(keeper, before):
    """A quib that already earned for somebody today has no new day with the next player. Otherwise one quib that is passed around
    could earn a whole day for each of many accounts. before: the Keeper who had it last."""
    if before.pk == keeper.pk:
        return
    if before.play_day and (keeper.play_day is None or before.play_day >= keeper.play_day):
        keeper.play_today = max(before.play_today, keeper.play_today if keeper.play_day == before.play_day else 0)
        keeper.play_day = before.play_day
    if before.earned_day >= keeper.earned_day:
        keeper.earned_today = max(before.earned_today, keeper.earned_today if keeper.earned_day == before.earned_day else 0)
        keeper.earned_day = before.earned_day


def _settle_in(keeper, quib, pet):
    _take_over_day(keeper, Keeper.objects.get(pk=quib.keeper_id))
    keeper.pet = pet.to_dict()
    keeper.care_from, keeper.care_log, keeper.care_sats = {}, [], 0
    keeper.interest_points = 0
    keeper.round_seed = ''
    keeper.next_baby = quib.traits['kind']
    keeper.save()
    quib.keeper = keeper
    quib.status = Quib.STATUS_PLAYING
    quib.pet = {}
    quib.save(update_fields=[
        'keeper', 'status', 'pet', 'garden', 'origin', 'upkeep_log', 'upkeep_kept', 'paid_until',
    ])


def _brought_in(quib):
    """For the proof: the transaction with which a pet that is not new came into the game."""
    last = quib.moves.exclude(action__status='failed').last()
    return {proof.BROUGHT_IN: last.action.txid} if last and last.kind == last.KIND_BRING_IN else {}


def _now(keeper):
    """The time for the pet. It never goes back, even when the clock of the site is corrected."""
    return max(uptime.now(keeper.garden.network_mode).timestamp(), keeper.pet['last_time'])


# What the site calls

def look(keeper):
    """The pet as it is now, only to look at. Nothing is kept, and in a closed game it is as it was."""
    pet = Pet.from_dict(keeper.pet, **proof.pet_rules(keeper.garden.rules))
    if keeper.garden.status == Garden.STATUS_OPEN:
        pet.advance_to(_now(keeper))
    return pet


def visit(garden, user):
    """Bring the pet up to now. Returns (what happened, the state for the game)."""
    uptime.ensure()
    with transaction.atomic():
        turn = _Turn(locked_keeper(garden, user))
        turn.save()
        return turn.events, turn.state()


def state(garden, user):
    return visit(garden, user)[1]


def act(garden, user, action, data):
    """Do one thing for the player. Returns (what happened, the state for the game).

    A GameError leaves everything as it was, as if the player had not come at all, except
    that a round with impossible taps is over.
    """
    uptime.ensure()
    if action == 'round_end':
        return _end_round(garden, user, data)
    do = ACTIONS.get(action) if isinstance(action, str) else None
    if do is None:
        raise GameError('The game does not know how to do that. Please reload the page.')
    with transaction.atomic():
        turn = _Turn(locked_keeper(garden, user))
        turn.need_open()
        do(turn, data)
        turn.save()
        return turn.events, turn.state()


def pause(garden):
    """Close an open game for a while. Care up to now is kept. Time stands still for the pets until reopen()."""
    uptime.ensure()
    with transaction.atomic():
        # Writing first takes the lock, so that no visit falls in between.
        if Garden.objects.filter(pk=garden.pk, status=Garden.STATUS_OPEN).update(status=Garden.STATUS_PAUSED):
            for keeper in _keepers_with_care(garden):
                _Turn(keeper, is_open=True).save()
    garden.refresh_from_db(fields=['status'])


def reopen(garden):
    """Open a paused game again. The pets go on from where they were."""
    with transaction.atomic():
        if Garden.objects.filter(pk=garden.pk, status=Garden.STATUS_PAUSED).update(status=Garden.STATUS_OPEN):
            now = uptime.now(garden.network_mode).timestamp()
            for keeper in _keepers_with_care(garden):
                _skip_time(keeper, now, 'pause')
    garden.refresh_from_db(fields=['status'])


def stand_still(garden, start, end):
    """Make up for an outage: every pet lives up to its start, and then goes on from its end.

    A pet that was already seen after the start only skips the rest, and one seen after the end skips nothing.
    """
    for keeper in _keepers_with_care(garden):
        if keeper.pet['last_time'] < start:
            _Turn(keeper, now=start).save()
        if keeper.care_from and keeper.pet['last_time'] < end:
            _skip_time(keeper, end, 'outage')


def _skip_time(keeper, until, why):
    """Close the care of a locked keeper, and let the pet go on from `until`."""
    proof.seal_care(keeper)
    if keeper.care_from:
        quib = current_quib(keeper)
        if quib:
            upkeep.stood_still(quib, until, keeper.pet['last_time'], why)
        # A new dict: what the pet was before must not change with it.
        keeper.pet = {**keeper.pet, 'last_time': max(until, keeper.pet['last_time'])}
        keeper.care_from = keeper.pet
        keeper.save()


def _keepers_with_care(garden):
    return Keeper.objects.select_for_update().filter(garden=garden).exclude(care_from={})


class _Turn:
    """One call for one player, whose keeper is locked. Starts by bringing the pet up to now."""

    def __init__(self, keeper, is_open=None, now=None):
        self.keeper = keeper
        self.garden = keeper.garden
        self.values = self.garden.rules
        self.is_open = self.garden.status == Garden.STATUS_OPEN if is_open is None else is_open
        seen = keeper.pet['last_time']
        self.now = _now(keeper) if now is None else max(now, seen)
        self.events = []
        self.gift = self.rescue = self.no_bonus = False
        pet_rules = proof.pet_rules(self.values)
        if not self.is_open:
            self.pet = Pet.from_dict(keeper.pet, **pet_rules)
            return
        if keeper.care_from:
            self._note_upkeep()
            self._note_pace()
            self.pet = proof.play_care(keeper.care_from, keeper.care_log, self.now, self.values)
            self.events = [event for time, event in self.pet.happened if time > seen]
        else:
            self.pet = Pet.from_dict(keeper.pet, **pet_rules)
            self.pet.advance_to(self.now)
        self._note_trait_stats()
        # The bonus of a baby that grew up in this turn, unless that earned nothing.
        self.no_bonus = self.pet.grew_well and not self.pet.earned_bonus
        self._value_care()
        self.gift = self._give_gift()
        self.rescue = self._rescue()

    def save(self):
        """Keep it all. Care becomes an entry of the proof at the end of a stretch, and when a baby grew up in it."""
        if not self.is_open:
            return
        self._value_care()
        if self.keeper.care_from:
            interest.accrue(self.keeper, current_quib(self.keeper), self.pet.care_points)
        self.keeper.pet = self.pet.to_dict()
        self.keeper.save()
        if self.pet.grew_well or not self.pet.is_alive() or len(self.keeper.care_log) >= LONG_LOG:
            entry = proof.seal_care(self.keeper)
            if entry and self.pet.stage == GONE:
                self._let_quib_go(entry)

    def _note_trait_stats(self):
        """Activate the current look only after the previous care has been replayed.

        Only newly generated (v2+) quibs have permanent bonuses. Neither a
        legacy quib nor its earlier care is changed.
        """
        if not self.pet.is_alive():
            return
        quib = current_quib(self.keeper)
        wanted = _active_trait_stats(quib)
        if wanted != self.pet.trait_stats:
            if self.keeper.care_from:
                self.do('trait_stats', wanted)
            else:
                # A legacy pet without an open care stretch has no log to change.
                # Its new snapshot is authoritative from this instant only.
                self.pet.trait_stats = wanted

    def _note_upkeep(self):
        """Write down in the care that upkeep was paid since the last visit. Time that was overdue until then earns nothing."""
        pet, quib = self.keeper.pet, current_quib(self.keeper) if self.values['care_hours'] else None
        if quib is None or quib.status != Quib.STATUS_PLAYING or quib.paid_until is None:
            return
        left, known = quib.paid_until - pet['last_time'], pet.get('paid_left')
        if known is None or abs(left - known) > 1.0:
            self.keeper.care_log.append([pet['last_time'], 'paid', left])

    def _note_pace(self):
        """Write down in the care at which pace the fund pays since the last visit."""
        pace, pet = fund.pace_now(self.garden, self.now), self.keeper.pet
        if self.values['care_hours'] and pet.get('pace', rewards.FULL) != pace:
            self.keeper.care_log.append([pet['last_time'], 'pace', pace])

    def close_care(self):
        """Make an entry of the care so far, so that what comes next counts after it on this day."""
        if self.values['damp_percent'] and self.keeper.care_from and self.pet.is_alive():
            self.keeper.pet = self.pet.to_dict()
            proof.seal_care(self.keeper)
            self.pet = Pet.from_dict(self.keeper.pet, **proof.pet_rules(self.values))

    def _let_quib_go(self, entry):
        """The pet left for good. Its asset is burned next, once the care was played again."""
        quib = current_quib(self.keeper)
        if quib and quib.status == Quib.STATUS_PLAYING:
            left = [time for time, event in self.pet.happened if event == 'left']
            quib.status = Quib.STATUS_LEFT
            quib.left_reason = Quib.LEFT_NEGLECT
            quib.left_at = datetime.fromtimestamp(left[-1] if left else self.now, datetime_timezone.utc)
            quib.left_entry = entry
            quib.save(update_fields=['status', 'left_reason', 'left_at', 'left_entry'])

    def state(self):
        keeper, values = self.keeper, self.values
        quib = self._shown_quib()
        why_not = why_not_out(keeper, quib)
        paid = upkeep.status(quib, keeper.pet, self.now) if quib and quib.status == Quib.STATUS_PLAYING else None
        return {
            'now': self.now,
            'pet': self.pet.to_dict(),
            'next_baby': keeper.next_baby,
            'needs_quib': needs_quib(keeper),
            'quib': quib and _quib_state(quib, self.pet),
            'burn_rule': burn_rule(self.garden),
            'pay_rule': pay_rule(self.garden),
            'upkeep': paid if paid and paid.pop('applies') else None,
            'can_take_out': not why_not,
            'why_not': why_not,
            'bag': {item: _held(keeper, item) for item in rules.PRICES},
            'net_armed': keeper.net_armed,
            'gift': self.gift,
            'rescue': self.rescue,
            'round': self._round(),
            'paused': not self.is_open,
            'coin': self.garden.coin_name,
            'earned': proof.plain(earned(keeper)),
            'prices': {item: proof.plain(self.garden.price(item)) for item in rules.PRICES},
            'per_catch': proof.plain(values['per_catch']),
            'rates': self.rates(),
            'catches_left_today': self.catches_left(),
            # What the game shows when a pet grows up: nothing, when that earned nothing.
            'grown_bonus': proof.plain(0 if self.no_bonus else self._grown_bonus()),
            'why_not_earning': why_not_earning(self.pet, self.garden),
            'min_collect': proof.plain(values['min_collect']),
            'daily_gift': values['daily_gift'],
            **proof.pet_rules(values),
        }

    def _shown_quib(self):
        """The player's quib, or the one that just left."""
        quib = current_quib(self.keeper)
        if quib is None and self.pet.stage == GONE:
            quib = self.keeper.quibs.filter(status__in=(Quib.STATUS_LEFT, Quib.STATUS_BURNED)).order_by('-left_at').first()
        return quib if quib and quib.status != Quib.STATUS_OFFERED else None

    def _round(self):
        keeper = self.keeper
        if not keeper.round_seed:
            return None
        width, height = keeper.round_size
        return {'seed': keeper.round_seed, 'width': width, 'height': height, 'net': keeper.round_net}

    def _value_care(self):
        keeper = self.keeper
        since = keeper.care_from['last_time'] if keeper.care_from else self.now
        self.power = self._power()
        keeper.care_sats, day = proof.care_pays(self.pet, self.values, proof.day_before(keeper, since), self.power)
        today = int(self.now // DAY)
        self.used_today = day[1] if day[0] == today else 0

    def _power(self):
        quib = current_quib(self.keeper)
        return rewards.power_of(quib, self.values) if quib else rewards.FULL

    def _grown_bonus(self):
        piece = 10 ** (8 - self.garden.units)
        return proof.coins(proof.grown_pays(self.values, self._power(), self.pet.pace) // piece * piece)

    def rates(self):
        """What rewards pay right now, and what of that comes from the quib, from today's damping and from the fund."""
        values, pet = self.values, self.pet
        if not values['care_hours'] or not self.is_open or not pet.is_alive():
            return None
        def now(amount):
            return proof.plain(proof.coins(rewards.worth(values, self.used_today, proof.sats(amount), self.power, pet.pace)))
        damping = rewards.rate(values, self.used_today)
        return {
            'power': proof.percent(self.power), 'damping': proof.percent(int(damping * rewards.FULL)),
            'pace': proof.percent(pet.pace), 'is_damped': damping < 1, 'is_slow': pet.pace < rewards.FULL,
            'care_per_hour': now(values['care_per_hour']), 'per_catch': now(values['per_catch']),
        }

    def catches_left(self):
        """How many lights can still count on this UTC day."""
        played = self.keeper.play_today if self.keeper.play_day == self._utc_day() else 0
        return max(self.values['catches_per_day'] - played, 0)

    def count_lights(self, score):
        """Count what was caught in a round, as far as the day allows. Returns how many."""
        left = self.catches_left()
        counted = min(score, left)
        self.keeper.play_day = self._utc_day()
        self.keeper.play_today = self.values['catches_per_day'] - left + counted
        return counted

    def _utc_day(self):
        return datetime.fromtimestamp(self.now, datetime_timezone.utc).date()

    def do(self, action, arg):
        """Do something with the pet, and write it down for the proof. Returns (whether it took it, what happened)."""
        done, happened = proof.do(self.pet, action, arg)
        if done:
            self.keeper.care_log.append([self.now, action, arg])
        return done, happened

    # Free help

    def _give_gift(self):
        """The basics, once a day. Only a later day counts, so moving to another time zone gives no extra gifts."""
        today = _gift_day(self.pet, self.now)
        if not self.values['daily_gift'] or not self.pet.is_alive() or today <= self.keeper.gift_day:
            return False
        self.keeper.gift_day = today
        given = False
        for item, count in rules.GIFT.items():
            room = bag_room(self.keeper, item)
            if room:
                self.keeper.bag[item] = _held(self.keeper, item) + min(count, room)
                given = True
        if given:
            self.events.append('gift')
        return given

    def _rescue(self):
        """One free helping for a pet that is about to leave, when the bag has nothing to help it with.

        What the player earned makes no difference: collecting and buying cost a network fee, and
        nobody may lose a quib for want of EVR.
        """
        if self.pet.seconds_to_leaving() < 0.0:
            return False
        given = []
        if self.pet.food <= 0.0 and not self._holds_any('sun_drop', 'moon_drop', 'big_sun', 'big_moon'):
            given += ['sun_drop', 'moon_drop']
        if self.pet.clean <= 0.0 and not self._holds_any('cloth', 'soft_brush'):
            given.append('cloth')
        for item in given:
            self.keeper.bag[item] = 1
        if given:
            self.events.append('rescue')
        return bool(given)

    # What the actions need

    def _holds_any(self, *items):
        return any(_held(self.keeper, item) for item in items)

    def need_open(self):
        if not self.is_open:
            raise GameError('This game is paused. Your pet waits for you, just as it is now.')

    def need_pet(self):
        if self.pet.stage == EGG:
            self.need_quib()
            raise GameError('Your egg has not hatched yet.')
        if not self.pet.is_alive():
            raise GameError('Your quib has left for good. You can get a new one.')

    def need_quib(self):
        quib = current_quib(self.keeper)
        if quib is None or quib.status == Quib.STATUS_OFFERED:
            raise GameError('You need a quib first.')
        if quib.status == Quib.STATUS_MAKING:
            raise GameError('Your quib is still being made. Its egg arrives in a moment.')

    def need(self, item):
        if not self._holds_any(item):
            raise GameError(f'You have no {rules.ITEMS[item][0].lower()} left.')

    def take(self, item):
        self.keeper.bag[item] -= 1


def earned(keeper):
    """What a player could collect, as Decimal, rounded down to what the coin can be split into."""
    piece = 10 ** (8 - keeper.garden.units)
    return proof.coins((keeper.earned_sats + keeper.care_sats) // piece * piece)


def why_not_earning(pet, garden, in_round=False):
    """Why a pet earns nothing right now, for its player to read, or ''."""
    if not pet.is_alive():
        return ''
    hours, coin = garden.rules['care_hours'], garden.coin_name
    texts = {
        'unpaid': f'Your quib earns no {coin}, because its upkeep is not paid.',
        'leaving': f'Your quib earns no {coin}, because two or more of its needs are empty.',
        'poor': f'Your quib earns no {coin}, because its needs are too low.',
        'alone': f'Your quib earns no {coin} for care, because nobody looked after it for '
                 f'{hours} {"hour" if hours == 1 else "hours"}. Feed it, clean it or play a round.',
        'fund': f'Nobody earns {coin} right now, because the reward fund is empty.',
        '': '',
    }
    why = pet.why_not_earning() or ('' if pet.pace else 'fund')
    return '' if in_round and why == 'alone' else texts[why]


def earning_now(keeper):
    """(why the pet of a keeper earns nothing, what rewards pay) as on a visit right now, only to look at."""
    turn = _Turn(copy.deepcopy(keeper))
    return why_not_earning(turn.pet, keeper.garden), turn.rates()


def _gift_day(pet, now):
    """The number of the player's local day, where a day begins at GIFT_HOUR."""
    return int((now + pet.utc_offset - GIFT_HOUR * HOUR) // DAY)


def burn_rule(garden):
    """What a player has to know before paying for a quib."""
    values = garden.rules
    days = values['upkeep_grace_days']
    unpaid = f'or its upkeep is still not paid {days} {"day" if days == 1 else "days"} after it was due, '
    return (
        f'If two or more needs of your quib stay empty for {values["leave_hours"]} hours in a row, '
        f'{unpaid if upkeep.applies(values) else ""}it leaves for good, '
        'and its asset is destroyed. Nobody can bring it back.'
    )


def pay_rule(garden):
    """Where the coins go that players pay for items."""
    burned = garden.rules['burn_percent']
    if burned == 0:
        return 'Everything you pay goes back to the rewards for players.'
    if burned == 100:
        return 'Everything you pay is destroyed for good.'
    part = 'Half' if burned == 50 else f'{proof.plain(burned)}%'
    return f'{part} of what you pay is destroyed for good. The rest goes back to the rewards for players.'


def _quib_state(quib, pet):
    """A quib for the browser. What is in an egg stays a surprise."""
    is_egg = quib.status == Quib.STATUS_MAKING or pet.stage == EGG
    # Before the transaction is known there may be no draw yet.
    traits = json.dumps(quib.traits, sort_keys=True) if quib.traits else ''
    return {
        'id': quib.pk, 'asset': quib.asset, 'status': quib.status,
        'name': None if is_egg else art.title(quib.traits),
        'rarity': None if is_egg else quib.rarity,
        'rarity_name': None if is_egg else rules.RARITIES[quib.rarity],
        'looks': _looks(traits, is_egg) if traits else {},
        'trait_stats': {} if is_egg else dict(pet.trait_stats),
        'trait_effects': [] if is_egg else trait_stats.describe(pet.trait_stats),
        'left_reason': quib.left_reason,
    }


@lru_cache(maxsize=256)
def _looks(traits, is_egg):
    """Traits as text, because the same quib is drawn on every visit."""
    return (art.egg_looks if is_egg else art.looks)(json.loads(traits))


def _active_trait_stats(quib):
    if quib is None or quib.status != Quib.STATUS_PLAYING or quib.catalogue_version < 2:
        return {}
    return trait_stats.profile(quib.traits, version=quib.catalogue_version)


# The actions. Each gets the turn and what the browser sent, which can be anything.

def _hatch(turn, data):
    offset = as_number(data.get('utc_offset'))
    if offset is None:
        raise GameError('The game could not read the time of your device. Please reload the page.')
    pet, keeper = turn.pet, turn.keeper
    if pet.stage != EGG:
        raise GameError('There is no egg to hatch.')
    turn.need_quib()
    is_first = not pet.babies
    pet.utc_offset = max(-MAX_UTC_OFFSET, min(offset, MAX_UTC_OFFSET))
    pet.add_hatch(1.0, turn.now, keeper.next_baby)
    keeper.next_baby = ''
    quib = current_quib(keeper)
    pet.trait_stats = _active_trait_stats(quib)
    upkeep.start(quib, turn.now)
    if quib.paid_until is not None:
        pet.set_paid(turn.values['upkeep_first_days'] * DAY)
    pet.pace = fund.pace_now(turn.garden, turn.now)
    keeper.care_from = pet.to_dict()
    keeper.care_log = []
    if is_first:
        # The starter bag is the gift of the first day, which is only known now.
        keeper.gift_day = _gift_day(pet, turn.now)
    turn.events.append('hatched')


def _new_egg(turn, data):
    raise GameError('Every egg is a quib of its own now. Get a new quib on the page of this game.')


def _feed(turn, data):
    kind = data.get('kind')
    if kind not in ('sun', 'moon'):
        raise GameError('Choose a sun drop or a moon drop.')
    _use(turn, {'item': f'{kind}_drop'})


def _wipe(turn, data):
    _use(turn, {'item': 'cloth'})


def _light(turn, data):
    on = data.get('on')
    if not isinstance(on, bool):
        raise GameError('The light can only be on or off.')
    turn.need_pet()
    recent = [line for line in turn.keeper.care_log if line[1] == 'light' and line[0] > turn.now - 60]
    if len(recent) >= LIGHTS_PER_MINUTE:
        raise GameError('The light needs a short rest. Try again in a minute.')
    if turn.do('light', on)[0]:
        turn.events.append('light')


# Why a pet does not take an item.
REFUSED = {
    'sun_drop': 'Your pet is full right now.', 'moon_drop': 'Your pet is full right now.',
    'big_sun': 'Your pet is full right now.', 'big_moon': 'Your pet is full right now.',
    'cloth': 'Your pet is clean already.', 'soft_brush': 'Your pet is clean already.',
    'night_timer': 'A night timer is running already.',
}
EVENTS = {'sun_drop': 'fed_sun', 'moon_drop': 'fed_moon', 'cloth': 'wiped'}


def _use(turn, data):
    item = data.get('item')
    if not isinstance(item, str) or item not in rules.ITEMS:
        raise GameError('There is no such item.')
    turn.need_pet()
    turn.need(item)
    happened = []
    if item == 'spark_net':
        if turn.keeper.net_armed:
            raise GameError(f'{rules.ITEMS[item][0]}: one is ready for your next round already.')
        turn.keeper.net_armed = True
    else:
        done, happened = turn.do('use', item)
        if not done:
            raise GameError(REFUSED[item])
    turn.take(item)
    turn.events += [EVENTS.get(item, f'used_{item}'), *happened]


def _round_start(turn, data):
    size = [data.get('width'), data.get('height')]
    if any(type(side) is not int or not MIN_SIDE <= side <= MAX_SIDE for side in size):
        raise GameError('The game does not fit in this window. Make it larger or smaller and try again.')
    turn.need_pet()
    if turn.pet.is_asleep():
        raise GameError('Your pet is asleep. Play again in the morning.')
    if not turn.pet.can_play():
        raise GameError('Your pet is as happy as can be. Play again a little later.')
    keeper = turn.keeper
    keeper.round_seed = secrets.token_hex(32)
    keeper.round_started_at = datetime.fromtimestamp(turn.now, datetime_timezone.utc)
    keeper.round_size = size
    keeper.round_net = keeper.net_armed
    keeper.net_armed = False


ACTIONS = {
    'hatch': _hatch, 'new_egg': _new_egg, 'feed': _feed, 'wipe': _wipe, 'light': _light, 'use': _use,
    'round_start': _round_start,
}


# The end of a round

def _end_round(garden, user, data):
    """Play the round again to find its score, and count it. The state also has the "round_result"."""
    # A long round takes a moment to play again, so that is done before anything is locked.
    played = keeper_for(garden, user)
    if not played.round_seed:
        raise GameError('There is no round being played.')
    score, problem = _play_again(played, data)
    with transaction.atomic():
        turn = _Turn(locked_keeper(garden, user))
        turn.need_open()
        keeper = turn.keeper
        if keeper.round_seed != played.round_seed:
            raise GameError('There is no round being played.')
        keeper.round_seed = ''
        why = why_not_earning(turn.pet, garden, in_round=True)
        counted = 0 if problem or why else turn.count_lights(score)
        amount = _add_round(turn, played.round_seed, data, score, counted) if counted else 0
        # A pet that fell asleep before the end missed the fun, but what was caught still counts.
        if not problem and turn.do('play', None)[0]:
            turn.events.append('played')
        turn.save()
        result = turn.state()
    if problem:
        raise GameError(problem)
    result['round_result'] = {
        'score': score, 'counted': counted, 'earned': proof.plain(proof.coins(amount)),
        'why': why,
    }
    return turn.events, result


def _play_again(keeper, data):
    """The score of a round, or (0, why it does not count)."""
    width, height = keeper.round_size
    taps, end = data.get('taps'), data.get('end')
    if proof.round_problem(width, height, taps, end):
        return 0, 'The game could not read this round, so it does not count.'
    if end > proof.ticks_allowed(keeper.round_started_at.timestamp(), timezone.now().timestamp()):
        return 0, 'This round was faster than time passes, so it does not count.'
    try:
        return replay(keeper.round_seed, width, height, keeper.round_net, taps, end).score, ''
    except RoundError:
        return 0, 'This round could not be played again, so it does not count.'


def _add_round(turn, seed, data, score, counted):
    """Returns the satoshis that it earned."""
    turn.close_care()
    keeper, values = turn.keeper, turn.values
    width, height = keeper.round_size
    base, extra = proof.sats(counted * values['per_catch']), {}
    amount = base
    if values['care_hours']:
        quib, before = current_quib(keeper), proof.day_before(keeper, turn.now)
        after = [before[0], before[1] + base]
        amount = rewards.worth(values, before[1], base, turn.power, turn.pet.pace)
        proof.count_day(keeper, before, after)
        extra = {'quib': quib and quib.asset, 'pace': turn.pet.pace, 'before': before, 'after': after}
    ProofEntry.objects.create(keeper=keeper, kind=ProofEntry.KIND_ROUND, amount_sats=amount, data={
        'seed': seed, 'width': width, 'height': height, 'net': keeper.round_net,
        'started': keeper.round_started_at.timestamp(), 'ended': turn.now,
        'taps': data['taps'], 'end': data['end'], 'score': score, 'counted': counted, **extra,
    })
    keeper.earned_sats += amount
    return amount
