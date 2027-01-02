"""The rules of one pet: a copy, in Python, of games/quibloom/scripts/pet.gd.

Pure logic: every method that needs the time is told it. test_care.py replays
what the original game did, so change the two together or not at all.
Added here: care_points and grew_well, from which it is worked out what was earned, and
happened, which says when each thing happened. With care_hours, a game also asks for more before
anything is earned: see why_not_earning. A game from before that has 0, and its pets have no care_left
and paid_left. Such games also have a pace, at which the fund can pay: care is then counted for each day and
pace apart, because rewards.py makes less of what is earned later on a day.
"""
import math

from . import rules, trait_stats

EGG, BABY, EVOLVED, GONE = range(4)

HOUR = 3600.0
DAY = 86400.0
FULL_PACE = 10_000
SLEEP_FROM = 22.0 * HOUR
SLEEP_TO = 7.0 * HOUR
# Every change of rules ends a step, so in between everything changes evenly and one step can be long.
MAX_STEP = DAY
# Smallest simulated step, so rounding can never stall the loop.
MIN_STEP = 0.001
# Change per hour awake and asleep, in NEEDS order.
AWAKE = (-14.0, -20.0, -5.0, -5.0)
ASLEEP = (-7.0, -8.0, -2.5, 12.0)
# What care gives back.
DROP = 25.0
ROUND_JOY = 20.0
ROUND_MESS = 12.0  # playing also makes it dirty
WIPE = 30.0
LOW = 30.0
REFUSE_ABOVE = 90.0
TIMER_NIGHTS = 3
NEEDS = ('food', 'joy', 'clean', 'rest')
BABY_FORMS = ('minquib', 'fernquib', 'rosquib', 'rillquib')
# What each baby grows into: sun food, moon food, thin care.
GROWS_INTO = {
    'minquib': ('solquib', 'lunquib', 'dusquib'),
    'fernquib': ('bloomquib', 'mossquib', 'bramquib'),
    'rosquib': ('peonquib', 'violquib', 'thornquib'),
    'rillquib': ('coralquib', 'tidequib', 'murkquib'),
}
EVOLVED_FORMS = tuple(form for forms in GROWS_INTO.values() for form in forms)


class Pet:
    def __init__(self, speed_percent=100, grow_hours=72, leave_hours=24, care_hours=0):
        """The rules an admin can choose: how fast needs drop, when a baby grows up, when a neglected pet leaves,
        and for how long care earns after somebody last looked after the pet (0: always)."""
        self.speed_percent = speed_percent
        self.grow_seconds = grow_hours * HOUR
        self.leave_seconds = leave_hours * HOUR
        self.care_seconds = care_hours * HOUR
        # Seconds for which care still earns, and for which upkeep is paid. Below 0 it is overdue. None: nothing to pay.
        self.care_left = 0.0
        self.paid_left = None
        # How much of its rewards the fund can pay, in hundredths of a percent.
        self.pace = FULL_PACE
        # It plays in another game than the one it hatched in, where growing up earns no bonus.
        self.guest = False
        self.stage = EGG
        self.form = 'egg'
        self.hatch_progress = 0.0
        # Unix UTC time the pet has been simulated up to. 0 means "not set yet".
        self.last_time = 0.0
        self.utc_offset = 0.0
        self.collection = []
        # Which baby this pet hatched as, and every kind of baby hatched so far.
        self.baby = 'minquib'
        self.babies = []
        self.left_form = ''
        # Seconds of good care since this object was made, each worth average / 100.
        # Hours passed with skip() do not count. Not saved.
        self.care_points = 0.0
        # The same, by [UTC day, pace], in order. Only with care_hours.
        self.care_parts = {}
        # It grew up after good care since this object was made. Not saved.
        self.grew_well = False
        # That also earns the bonus: not while its upkeep was overdue or it was about to leave. Not saved.
        self.earned_bonus = False
        self.bonus_pace = FULL_PACE
        # (time, event) for all that advance_to returned since this object was made. Not saved.
        self.happened = []
        self._reset_life()

    def advance_to(self, now):
        """Let time pass up to now and return what happened, in order."""
        events = []
        if not math.isfinite(now):
            return events
        # Unset or backwards clock: take the new time, but nothing ages.
        if self.last_time > 0.0 and now < self.last_time:
            self.clock_hold = max(self.clock_hold, self.last_time)
        elif self.clock_hold > 0.0 and now >= self.clock_hold:
            # The clock was wrong and is right again: do not count the gap as time alone.
            self.last_time = max(self.last_time, self.clock_hold)
            self.clock_hold = 0.0
        if self.last_time <= 0.0 or now < self.last_time:
            self.last_time = now
        self._sync_sleep(events)
        while self.is_alive() and self.last_time < now:
            self._step(min(self._next_step(), now - self.last_time), events)
        self.last_time = now
        return events

    def add_hatch(self, amount, now, kind='minquib'):
        """Warm the egg. True at the moment it hatches."""
        if self.stage != EGG or not math.isfinite(amount):
            return False
        self.last_time = now
        self.hatch_progress = _clamp(self.hatch_progress + max(amount, 0.0), 0.0, 1.0)
        if self.hatch_progress < 1.0:
            return False
        self._reset_life()
        self.stage = BABY
        self.baby = kind if kind in BABY_FORMS else 'minquib'
        self.form = self.baby
        if self.baby not in self.babies:
            self.babies.append(self.baby)
        self.was_asleep = self.is_asleep()
        return True

    def feed(self, kind, drops=1):
        """A big drop counts as two drops."""
        if not self.can_feed() or kind not in ('sun', 'moon'):
            return False
        self.food = min(self.food + DROP * drops * self._trait_gain(trait_stats.FOOD), 100.0)
        if kind == 'sun':
            self.sun_fed += drops
        else:
            self.moon_fed += drops
        self.last_drop = kind
        self.care_left = self.care_seconds
        self._check_neglect()
        return True

    def play(self):
        if not self.can_play():
            return False
        self.joy = min(self.joy + ROUND_JOY * self._trait_gain(trait_stats.JOY), 100.0)
        self.clean = max(self.clean - ROUND_MESS * (1.0 - self.trait_stats.get(trait_stats.MESS, 0) / 100.0), 0.0)
        self.care_left = self.care_seconds
        self._check_neglect()
        return True

    def wipe(self, amount=WIPE):
        if not self.can_wipe():
            return False
        self.clean = min(self.clean + amount * self._trait_gain(trait_stats.CLEAN), 100.0)
        self.care_left = self.care_seconds
        self._check_neglect()
        return True

    def skip(self, seconds):
        """Live through some hours at once, just as if nobody had visited.

        Afterwards the clock and the light are back as they were. Returns "evolved" and
        "left" if they happened.
        """
        if not self.is_alive() or seconds <= 0.0:
            return []
        before = self.last_time, self.clock_hold, self.light_on, self.care_points, self.care_parts, self.happened
        left = self.care_left, self.paid_left
        self.clock_hold, self.care_parts, self.happened = 0.0, {}, []
        if self.paid_left is not None and self.paid_left > 0.0:
            self.paid_left += seconds  # no time passes, so no upkeep is used up
        events = [event for event in self.advance_to(self.last_time + seconds) if event in ('evolved', 'left')]
        self.last_time, self.clock_hold, self.light_on, self.care_points, self.care_parts, self.happened = before
        self.care_left, self.paid_left = left
        self.was_asleep = self.is_asleep()
        return events

    def after_skip(self, seconds):
        """What this pet would be like after such a skip."""
        ghost = Pet.from_dict(
            self.to_dict(), self.speed_percent, self.grow_seconds / HOUR, self.leave_seconds / HOUR,
            self.care_seconds / HOUR,
        )
        ghost.skip(seconds)
        return ghost

    def set_light(self, on):
        if self.is_alive():
            self.light_on = on

    def set_night_timer(self):
        """Set the timer for the next three nights. False when one is still running."""
        if not self.is_alive() or self.night_timer > 0:
            return False
        self.night_timer = TIMER_NIGHTS
        return True

    def leave(self):
        """Leave for good, for a reason outside of its care. The browser only learns of it from the site."""
        self.left_form = self.form
        self.stage = GONE
        self.night_timer = 0

    def is_alive(self):
        return self.stage in (BABY, EVOLVED)

    def can_feed(self):
        return self.is_alive() and self.food <= REFUSE_ABOVE

    def can_play(self):
        return self.is_alive() and not self.is_asleep() and self.joy <= REFUSE_ABOVE

    def can_wipe(self):
        return self.is_alive() and self.clean <= REFUSE_ABOVE

    def is_asleep(self):
        if not self.is_alive():
            return False
        local = self._local_seconds()
        return local >= SLEEP_FROM or local < SLEEP_TO

    def average(self):
        return (self.food + self.joy + self.clean + self.rest) / 4.0

    def low_needs(self):
        return [need for need in NEEDS if self.is_alive() and getattr(self, need) <= LOW]

    def why_not_earning(self):
        """Why nothing is earned right now, for care or for a round: 'unpaid', 'leaving', 'poor', or ''.

        Care also stops after a while alone, 'alone'. A round is care itself, so that does not count for it.
        """
        if not self.care_seconds:
            return ''
        if self._is_overdue():
            return 'unpaid'
        if self._empty_needs() >= 2:
            return 'leaving'
        if self.average() < rules.GOOD_CARE:
            return 'poor'
        return '' if self.care_left > 0.0 else 'alone'

    def set_paid(self, seconds):
        """For how long upkeep is paid from now on, after a payment. None when nothing has to be paid."""
        self.paid_left = seconds

    def _is_overdue(self):
        return self.paid_left is not None and self.paid_left <= 0.0

    def seconds_to_leaving(self):
        """Seconds until the pet leaves for good, or -1 when it is not about to."""
        if not self.is_alive() or self._empty_needs() < 2:
            return -1.0
        return max(self.leave_seconds - self.neglect_seconds, 0.0)

    def seconds_to_evolve(self):
        """Seconds until evolution, or -1 when there is none to wait for."""
        if self.stage != BABY:
            return -1.0
        return max(self.grow_seconds - self.age_seconds, 0.0)

    def new_egg(self, now):
        """Start over with an egg. The collection stays."""
        self._reset_life()
        self.stage = EGG
        self.form = 'egg'
        self.left_form = ''
        self.hatch_progress = 0.0
        self.last_time = now

    def to_dict(self):
        return {
            'stage': self.stage, 'form': self.form,
            'food': self.food, 'joy': self.joy, 'clean': self.clean, 'rest': self.rest,
            'light_on': self.light_on, 'night_timer': self.night_timer,
            'sun_fed': self.sun_fed, 'moon_fed': self.moon_fed, 'last_drop': self.last_drop,
            'hatch_progress': self.hatch_progress,
            'age_seconds': self.age_seconds, 'neglect_seconds': self.neglect_seconds,
            'last_time': self.last_time, 'utc_offset': self.utc_offset,
            'collection': list(self.collection), 'baby': self.baby, 'babies': list(self.babies),
            'left_form': self.left_form,
            'care_sum': self.care_sum, 'was_asleep': self.was_asleep, 'clock_hold': self.clock_hold,
            **({'care_left': self.care_left, 'paid_left': self.paid_left, 'pace': self.pace} if self.care_seconds else {}),
            **({'guest': True} if self.guest else {}),
            **({'trait_stats': dict(self.trait_stats)} if self.trait_stats else {}),
        }

    @classmethod
    def from_dict(cls, d, speed_percent=100, grow_hours=72, leave_hours=24, care_hours=0):
        """Build a pet from saved data. Missing or bad fields get safe values."""
        p = cls(speed_percent, grow_hours, leave_hours, care_hours)
        p.stage = int(_num(d, 'stage', 0.0, 0.0, 3.0))
        for need in NEEDS:
            setattr(p, need, _num(d, need, 100.0, 0.0, 100.0))
        p.light_on = _flag(d, 'light_on', True)
        p.sun_fed = int(_num(d, 'sun_fed', 0.0, 0.0, 1e9))
        p.moon_fed = int(_num(d, 'moon_fed', 0.0, 0.0, 1e9))
        p.last_drop = _pick(d, 'last_drop', ('sun', 'moon'), '')
        p.hatch_progress = _num(d, 'hatch_progress', 0.0, 0.0, 1.0)
        p.age_seconds = _num(d, 'age_seconds', 0.0, 0.0, 1e12)
        p.neglect_seconds = _num(d, 'neglect_seconds', 0.0, 0.0, p.leave_seconds)
        p.last_time = _num(d, 'last_time', 0.0, 0.0, 1e12)
        p.utc_offset = _num(d, 'utc_offset', 0.0, -DAY, DAY)
        p.care_sum = _num(d, 'care_sum', p.average() * p.age_seconds, 0.0, 1e14)
        p.collection = _known(d.get('collection'), EVOLVED_FORMS)
        if p.is_alive():
            p.night_timer = int(_num(d, 'night_timer', 0.0, 0.0, float(TIMER_NIGHTS)))

        # The form must fit the stage.
        if p.stage == BABY:
            p.form = _pick(d, 'form', BABY_FORMS, 'minquib')
        elif p.stage == EVOLVED:
            p.form = _pick(d, 'form', EVOLVED_FORMS, 'dusquib')
        elif p.stage == GONE:
            known = BABY_FORMS + EVOLVED_FORMS
            p.left_form = _pick(d, 'left_form', known, _pick(d, 'form', known, 'minquib'))
            p.form = p.left_form
        p.baby = p.form if p.form in BABY_FORMS else baby_of(p.form)
        if isinstance(d.get('babies'), list):
            p.babies = _known(d['babies'], BABY_FORMS)
        elif p.stage != EGG or p.collection:
            p.babies = ['minquib']  # every baby was one before 0.6
        p.clock_hold = _num(d, 'clock_hold', 0.0, 0.0, 1e12)
        if p.care_seconds:
            p.care_left = _num(d, 'care_left', 0.0, 0.0, p.care_seconds)
            p.paid_left = as_number(d.get('paid_left'))
            p.pace = int(_num(d, 'pace', FULL_PACE, 0, FULL_PACE))
        p.guest = _flag(d, 'guest', False)
        p.was_asleep = _flag(d, 'was_asleep', p.is_asleep())
        p.trait_stats = trait_stats.saved(d.get('trait_stats'))
        return p

    # Simulation

    def _trait_gain(self, stat):
        return 1.0 + self.trait_stats.get(stat, 0) / 100.0

    def _local_seconds(self):
        return (self.last_time + self.utc_offset) % DAY

    def _rates(self):
        """Change per second of each need right now, in NEEDS order."""
        asleep = self.is_asleep()
        rates = [
            per_hour / HOUR * (self.speed_percent / 100.0 if per_hour < 0.0 else 1.0)
            for per_hour in (ASLEEP if asleep else AWAKE)
        ]
        if asleep and self.light_on:
            rates[3] = 0.0
        elif asleep:
            rates[3] *= self._trait_gain(trait_stats.REST)
        return rates

    def _next_step(self):
        """Longest step that does not jump over a change of rules.

        Stopping exactly at those moments gives the same result however often advance_to is called.
        """
        local = self._local_seconds()
        if local < SLEEP_TO:
            step = min(MAX_STEP, SLEEP_TO - local)
        elif local < SLEEP_FROM:
            step = min(MAX_STEP, SLEEP_FROM - local)
        else:
            step = min(MAX_STEP, DAY - local)
        if self.stage == BABY:
            step = min(step, self.grow_seconds - self.age_seconds)
        if self._empty_needs() >= 2:
            step = min(step, self.leave_seconds - self.neglect_seconds)
        total = 0.0
        for need, rate in zip(NEEDS, self._rates()):
            value = getattr(self, need)
            if rate < 0.0 < value:
                step = min(step, value / -rate)
            elif rate > 0.0 and value < 100.0:
                step = min(step, (100.0 - value) / rate)
            else:
                rate = 0.0
            total += rate
        if self.care_seconds:
            for left in (self.care_left, self.paid_left or 0.0):
                if left > 0.0:
                    step = min(step, left)
            step = min(step, DAY - self.last_time % DAY)
        # The moment at which care starts or stops to count.
        to_good_care = (rules.GOOD_CARE - self.average()) * 4.0
        if to_good_care * total > 0.0:
            step = min(step, to_good_care / total)
        return max(step, MIN_STEP)

    def _step(self, seconds, events):
        neglected = self._empty_needs() >= 2
        can_earn = not self.care_seconds or self.care_left > 0.0 and not self._is_overdue() and not neglected
        before, day = self.average(), int(self.last_time // DAY)
        for need, rate in zip(NEEDS, self._rates()):
            setattr(self, need, _moved(getattr(self, need), rate * seconds))
        self.last_time += seconds
        self.age_seconds += seconds
        average = (before + self.average()) * 0.5
        if self.stage == BABY:
            self.care_sum += average * seconds
        if average >= rules.GOOD_CARE and can_earn:
            points = average / 100.0 * seconds
            self.care_points += points
            if self.care_seconds:
                self.care_parts[day, self.pace] = self.care_parts.get((day, self.pace), 0.0) + points
        if self.care_seconds:
            self.care_left = _moved(self.care_left, -seconds, self.care_seconds)
            if self.paid_left is not None:
                self.paid_left -= seconds
        if neglected:
            self.neglect_seconds += seconds
        self._check_neglect()
        self._sync_sleep(events)

        if self.neglect_seconds >= self.leave_seconds - MIN_STEP:
            self.leave()
            self._note(events, 'left')
        elif self.stage == BABY and self.age_seconds >= self.grow_seconds - MIN_STEP:
            self._evolve()
            self.bonus_pace = self.pace
            self.earned_bonus = self.grew_well and not self.guest and not (
                self.care_seconds and (self._is_overdue() or self._empty_needs() >= 2))
            self._note(events, 'evolved')

    def _note(self, events, event):
        events.append(event)
        self.happened.append((self.last_time, event))

    def _evolve(self):
        self.stage = EVOLVED
        self.grew_well = self.care_sum / self.age_seconds >= rules.GOOD_CARE
        path = 2
        if self.grew_well:
            if self.sun_fed != self.moon_fed:
                path = 0 if self.sun_fed > self.moon_fed else 1
            elif self.last_drop:
                path = 0 if self.last_drop == 'sun' else 1
        self.form = GROWS_INTO[self.baby][path]
        if self.form not in self.collection:
            self.collection.append(self.form)

    def _empty_needs(self):
        return sum(getattr(self, need) <= 0.0 for need in NEEDS)

    def _check_neglect(self):
        if self._empty_needs() < 2:
            self.neglect_seconds = 0.0

    def _sync_sleep(self, events):
        """Note falling asleep and waking.

        A running night timer puts the light out at bedtime; waking turns it back on.
        """
        asleep = self.is_asleep()
        if asleep == self.was_asleep:
            return
        self.was_asleep = asleep
        if asleep:
            if self.night_timer > 0:
                self.night_timer -= 1
                self.light_on = False
            self._note(events, 'slept')
        elif self.is_alive():
            self.light_on = True
            self._note(events, 'woke')

    def _reset_life(self):
        self.trait_stats = {}
        self.food = self.joy = self.clean = self.rest = 100.0
        self.light_on = True
        self.care_left = self.care_seconds
        self.paid_left = None
        self.guest = False
        # Nights left on which the light goes out by itself at 22:00.
        self.night_timer = 0
        self.sun_fed = 0
        self.moon_fed = 0
        self.last_drop = ''
        self.age_seconds = 0.0
        self.neglect_seconds = 0.0
        # Integral of average() over the baby's life, for the evolution mean.
        self.care_sum = 0.0
        # Where the clock had got to before it was moved back, or 0.
        self.clock_hold = 0.0
        # Sleep state last reported, so "woke" and "slept" also follow clock and zone changes.
        self.was_asleep = False


def path_of(grown):
    """Which of its baby's three paths a grown form is: 0 sun, 1 moon, 2 thin care. -1 for others."""
    return next((forms.index(grown) for forms in GROWS_INTO.values() if grown in forms), -1)


def baby_of(grown):
    """The baby that grows into this form."""
    return next((kind for kind, forms in GROWS_INTO.items() if grown in forms), 'minquib')


def _clamp(value, low, high):
    return max(low, min(value, high))


def _moved(value, change, most=100.0):
    """Add and clamp, snapping rounding dust to a true zero."""
    result = _clamp(value + change, 0.0, most)
    return 0.0 if result < 0.000001 else result


# Reading saved values

def as_number(value):
    """The value as a float, or None when it is not an ordinary number."""
    if type(value) not in (int, float):
        return None
    try:
        number = float(value)
    except OverflowError:
        return None
    return number if math.isfinite(number) else None


def _num(d, key, fallback, low, high):
    number = as_number(d.get(key))
    return fallback if number is None else _clamp(number, low, high)


def _flag(d, key, fallback):
    value = d.get(key)
    return value if isinstance(value, bool) else fallback


def _pick(d, key, allowed, fallback):
    value = d.get(key)
    return value if isinstance(value, str) and value in allowed else fallback


def _known(saved, allowed):
    """The allowed names in a saved list, each once."""
    if not isinstance(saved, list):
        return []
    return list(dict.fromkeys(name for name in saved if isinstance(name, str) and name in allowed))
