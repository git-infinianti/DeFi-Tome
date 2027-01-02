class_name Pet
extends RefCounted
## The rules of one pet. Pure logic: every method that needs the time is told it.
## The site has the same rules in Tome/Quibloom/care.py, so change the two together.

enum Stage { EGG, BABY, EVOLVED, GONE }

const HOUR := 3600.0
const DAY := 86400.0
const SLEEP_FROM := 22.0 * HOUR
const SLEEP_TO := 7.0 * HOUR
## Every change of rules ends a step, so in between everything changes evenly and one step can be long.
const MAX_STEP := DAY
## Smallest simulated step, so rounding can never stall the loop.
const MIN_STEP := 0.001
## Change per hour awake and asleep, in NEEDS order. Joy goes fastest, then food.
## Whenever care stops, both go from full to empty within 12 hours, even with a whole night in it.
const AWAKE: Array[float] = [-14.0, -20.0, -5.0, -5.0]
const ASLEEP: Array[float] = [-7.0, -8.0, -2.5, 12.0]
## What care gives back.
const DROP := 25.0
const ROUND_JOY := 20.0
const ROUND_MESS := 12.0  # playing also makes it dirty
const WIPE := 30.0
const LOW := 30.0
const GOOD_CARE := 40.0  # mean of all needs over the baby days; two good visits a day reach it
const REFUSE_ABOVE := 90.0
const TIMER_NIGHTS := 3
# Same capped integer percentages as Tome/Quibloom/trait_stats.py.
const TRAIT_STAT_CAP := 24
const TRAIT_STAT_TOTAL_CAP := 32
const TRAIT_STATS: Array[String] = ["food_gain", "joy_gain", "clean_gain", "rest_gain", "play_mess_reduction"]
const NEEDS: Array[String] = ["food", "joy", "clean", "rest"]
const BABY_FORMS: Array[String] = ["minquib", "fernquib", "rosquib", "rillquib"]
## What each baby grows into: sun food, moon food, thin care.
const GROWS_INTO: Dictionary[String, Array] = {
	"minquib": ["solquib", "lunquib", "dusquib"],
	"fernquib": ["bloomquib", "mossquib", "bramquib"],
	"rosquib": ["peonquib", "violquib", "thornquib"],
	"rillquib": ["coralquib", "tidequib", "murkquib"],
}
const EVOLVED_FORMS: Array[String] = [
	"solquib", "lunquib", "dusquib", "bloomquib", "mossquib", "bramquib",
	"peonquib", "violquib", "thornquib", "coralquib", "tidequib", "murkquib",
]

## What an admin chose for this game: how fast needs drop, when a baby grows up, and when a
## neglected pet leaves. Not part of the saved pet.
var speed_percent: float
var grow_seconds: float
var leave_seconds: float

var stage: int = Stage.EGG
var form: String = "egg"
var food: float = 100.0
var joy: float = 100.0
var clean: float = 100.0
var rest: float = 100.0
var light_on: bool = true
## Nights left on which the light goes out by itself at 22:00.
var night_timer: int = 0
var sun_fed: int = 0
var moon_fed: int = 0
var last_drop: String = ""
var hatch_progress: float = 0.0
var age_seconds: float = 0.0
var neglect_seconds: float = 0.0
## Unix UTC time the pet has been simulated up to. 0 means "not set yet".
var last_time: float = 0.0
var utc_offset: float = 0.0
var collection: Array[String] = []
## Which baby this pet hatched as, and every kind of baby hatched so far.
var baby: String = "minquib"
var babies: Array[String] = []
var left_form: String = ""
## The server sends the active bonuses, never the hidden traits of an egg.
var trait_stats: Dictionary = {}

## Integral of average() over the baby's life, for the evolution mean.
var _care_sum: float = 0.0
## Where the clock had got to before it was moved back, or 0.
var _clock_hold: float = 0.0
## Sleep state last reported, so "woke"/"slept" also follow clock and zone changes.
var _was_asleep: bool = false


func _init(speed := 100.0, grow_hours := 72.0, leave_hours := 24.0) -> void:
	speed_percent = speed
	grow_seconds = grow_hours * HOUR
	leave_seconds = leave_hours * HOUR


## Lets time pass up to `now` and returns what happened, in order.
func advance_to(now: float) -> Array[String]:
	var events: Array[String] = []
	if not is_finite(now):
		return events
	# Unset or backwards clock: take the new time, but nothing ages.
	if last_time > 0.0 and now < last_time:
		_clock_hold = maxf(_clock_hold, last_time)
	elif _clock_hold > 0.0 and now >= _clock_hold:
		# The clock was wrong and is right again: do not count the gap as time alone.
		last_time = maxf(last_time, _clock_hold)
		_clock_hold = 0.0
	if last_time <= 0.0 or now < last_time:
		last_time = now
	_sync_sleep(events)
	while is_alive() and last_time < now:
		_step(minf(_next_step(), now - last_time), events)
	last_time = now
	return events


## Warms the egg. True at the moment it hatches.
func add_hatch(amount: float, now: float, kind := "minquib") -> bool:
	if stage != Stage.EGG or not is_finite(amount):
		return false
	last_time = now
	hatch_progress = clampf(hatch_progress + maxf(amount, 0.0), 0.0, 1.0)
	if hatch_progress < 1.0:
		return false
	_reset_life()
	hatch_progress = 1.0
	stage = Stage.BABY
	baby = kind if kind in BABY_FORMS else "minquib"
	form = baby
	if not baby in babies:
		babies.append(baby)
	_was_asleep = is_asleep()
	return true


## A big drop counts as two `drops`.
func feed(kind: String, drops := 1) -> bool:
	if not can_feed() or (kind != "sun" and kind != "moon"):
		return false
	food = minf(food + DROP * drops * _trait_gain("food_gain"), 100.0)
	if kind == "sun":
		sun_fed += drops
	else:
		moon_fed += drops
	last_drop = kind
	_check_neglect()
	return true


func play() -> bool:
	if not can_play():
		return false
	joy = minf(joy + ROUND_JOY * _trait_gain("joy_gain"), 100.0)
	clean = maxf(clean - ROUND_MESS * (1.0 - float(trait_stats.get("play_mess_reduction", 0)) / 100.0), 0.0)
	_check_neglect()
	return true


func wipe(amount := WIPE) -> bool:
	if not can_wipe():
		return false
	clean = minf(clean + amount * _trait_gain("clean_gain"), 100.0)
	_check_neglect()
	return true


## Lives through some hours at once, just as if nobody had visited: needs fall, the countdown
## to leaving runs, and the pet can grow up or leave for good. Afterwards the clock and the light
## are back as they were. Returns "evolved" and "left" if they happened.
func skip(seconds: float) -> Array[String]:
	var events: Array[String] = []
	if not is_alive() or seconds <= 0.0:
		return events
	var time := last_time
	var hold := _clock_hold
	var light := light_on
	_clock_hold = 0.0
	for e in advance_to(time + seconds):
		if e in ["evolved", "left"]:
			events.append(e)
	last_time = time
	_clock_hold = hold
	light_on = light
	_was_asleep = is_asleep()
	return events


## What this pet would be like after such a skip.
func after_skip(seconds: float) -> Pet:
	var ghost := Pet.from_dict(to_dict(), speed_percent, grow_seconds / HOUR, leave_seconds / HOUR)
	ghost.skip(seconds)
	return ghost


func set_light(on: bool) -> void:
	if is_alive():
		light_on = on


## Sets the timer for the next three nights. False when one is still running.
func set_night_timer() -> bool:
	if not is_alive() or night_timer > 0:
		return false
	night_timer = TIMER_NIGHTS
	return true


func is_alive() -> bool:
	return stage == Stage.BABY or stage == Stage.EVOLVED


func can_feed() -> bool:
	return is_alive() and food <= REFUSE_ABOVE


func can_play() -> bool:
	return is_alive() and not is_asleep() and joy <= REFUSE_ABOVE


func can_wipe() -> bool:
	return is_alive() and clean <= REFUSE_ABOVE


func is_asleep() -> bool:
	if not is_alive():
		return false
	var local := _local_seconds()
	return local >= SLEEP_FROM or local < SLEEP_TO


func average() -> float:
	return (food + joy + clean + rest) / 4.0


func low_needs() -> Array[String]:
	var low: Array[String] = []
	if is_alive():
		for need in NEEDS:
			if float(get(need)) <= LOW:
				low.append(need)
	return low


## Seconds until the pet leaves for good, or -1 when it is not about to.
func seconds_to_leaving() -> float:
	if not is_alive() or _empty_needs() < 2:
		return -1.0
	return maxf(leave_seconds - neglect_seconds, 0.0)


## Seconds until evolution, or -1 when there is none to wait for.
func seconds_to_evolve() -> float:
	if stage != Stage.BABY:
		return -1.0
	return maxf(grow_seconds - age_seconds, 0.0)


## Starts over with an egg. The collection stays.
func new_egg(now: float) -> void:
	_reset_life()
	stage = Stage.EGG
	form = "egg"
	left_form = ""
	hatch_progress = 0.0
	last_time = now


func to_dict() -> Dictionary:
	var data := {
		"stage": stage, "form": form,
		"food": food, "joy": joy, "clean": clean, "rest": rest,
		"light_on": light_on, "night_timer": night_timer,
		"sun_fed": sun_fed, "moon_fed": moon_fed, "last_drop": last_drop,
		"hatch_progress": hatch_progress,
		"age_seconds": age_seconds, "neglect_seconds": neglect_seconds,
		"last_time": last_time, "utc_offset": utc_offset,
		"collection": collection.duplicate(), "baby": baby, "babies": babies.duplicate(), "left_form": left_form,
		"care_sum": _care_sum, "was_asleep": _was_asleep, "clock_hold": _clock_hold,
	}
	if not trait_stats.is_empty():
		data["trait_stats"] = trait_stats.duplicate()
	return data


## Builds a pet from saved data. Missing or bad fields get safe values.
static func from_dict(d: Dictionary, speed := 100.0, grow_hours := 72.0, leave_hours := 24.0) -> Pet:
	var p := Pet.new(speed, grow_hours, leave_hours)
	p.stage = int(_num(d, "stage", 0.0, 0.0, 3.0))
	for need in NEEDS:
		p.set(need, _num(d, need, 100.0, 0.0, 100.0))
	p.light_on = _flag(d, "light_on", true)
	p.sun_fed = int(_num(d, "sun_fed", 0.0, 0.0, 1e9))
	p.moon_fed = int(_num(d, "moon_fed", 0.0, 0.0, 1e9))
	p.last_drop = _pick(d, "last_drop", ["sun", "moon"], "")
	p.hatch_progress = _num(d, "hatch_progress", 0.0, 0.0, 1.0)
	p.age_seconds = _num(d, "age_seconds", 0.0, 0.0, 1e12)
	p.neglect_seconds = _num(d, "neglect_seconds", 0.0, 0.0, p.leave_seconds)
	p.last_time = _num(d, "last_time", 0.0, 0.0, 1e12)
	p.utc_offset = _num(d, "utc_offset", 0.0, -DAY, DAY)
	p._care_sum = _num(d, "care_sum", p.average() * p.age_seconds, 0.0, 1e14)

	var saved: Variant = d.get("collection")
	if saved is Array:
		for entry: Variant in saved:
			if entry is String and entry in EVOLVED_FORMS and not entry in p.collection:
				p.collection.append(entry)

	if p.is_alive():
		p.night_timer = int(_num(d, "night_timer", 0.0, 0.0, float(TIMER_NIGHTS)))

	# The form must fit the stage.
	match p.stage:
		Stage.EGG:
			p.form = "egg"
		Stage.BABY:
			p.form = _pick(d, "form", BABY_FORMS, "minquib")
		Stage.EVOLVED:
			p.form = _pick(d, "form", EVOLVED_FORMS, "dusquib")
		Stage.GONE:
			var known := BABY_FORMS.duplicate()
			known.append_array(EVOLVED_FORMS)
			p.left_form = _pick(d, "left_form", known, _pick(d, "form", known, "minquib"))
			p.form = p.left_form
	p.baby = p.form if p.stage == Stage.BABY else (baby_of(p.form) if p.form in EVOLVED_FORMS else (p.form if p.form in BABY_FORMS else "minquib"))
	var hatched: Variant = d.get("babies")
	if hatched is Array:
		for entry: Variant in hatched:
			if entry is String and entry in BABY_FORMS and not entry in p.babies:
				p.babies.append(entry)
	elif p.stage != Stage.EGG or not p.collection.is_empty():
		p.babies.append("minquib")  # every baby was one before 0.6
	p._clock_hold = _num(d, "clock_hold", 0.0, 0.0, 1e12)
	p._was_asleep = _flag(d, "was_asleep", p.is_asleep())
	p.trait_stats = _read_trait_stats(d.get("trait_stats"))
	return p


# --- Simulation ---

func _trait_gain(stat: String) -> float:
	return 1.0 + float(trait_stats.get(stat, 0)) / 100.0


func _local_seconds() -> float:
	return fposmod(last_time + utc_offset, DAY)


## Change per second of each need right now, in NEEDS order.
func _rates() -> Array[float]:
	var asleep := is_asleep()
	var rates: Array[float] = []
	for per_hour in (ASLEEP if asleep else AWAKE):
		rates.append(per_hour / HOUR * (speed_percent / 100.0 if per_hour < 0.0 else 1.0))
	if asleep and light_on:
		rates[3] = 0.0
	elif asleep:
		rates[3] *= _trait_gain("rest_gain")
	return rates


## Longest step that does not jump over a change of rules. Stopping exactly at
## those moments gives the same result however often advance_to is called.
func _next_step() -> float:
	var step := MAX_STEP
	var local := _local_seconds()
	if local < SLEEP_TO:
		step = minf(step, SLEEP_TO - local)
	elif local < SLEEP_FROM:
		step = minf(step, SLEEP_FROM - local)
	else:
		step = minf(step, DAY - local)
	if stage == Stage.BABY:
		step = minf(step, grow_seconds - age_seconds)
	if _empty_needs() >= 2:
		step = minf(step, leave_seconds - neglect_seconds)
	var rates := _rates()
	for i in NEEDS.size():
		var value: float = get(NEEDS[i])
		if value > 0.0 and rates[i] < 0.0:
			step = minf(step, value / -rates[i])
		elif value < 100.0 and rates[i] > 0.0:
			step = minf(step, (100.0 - value) / rates[i])
	return maxf(step, MIN_STEP)


func _step(seconds: float, events: Array[String]) -> void:
	var neglected := _empty_needs() >= 2
	var before := average()
	var rates := _rates()
	food = _moved(food, rates[0] * seconds)
	joy = _moved(joy, rates[1] * seconds)
	clean = _moved(clean, rates[2] * seconds)
	rest = _moved(rest, rates[3] * seconds)
	last_time += seconds
	age_seconds += seconds
	if stage == Stage.BABY:
		_care_sum += (before + average()) * 0.5 * seconds
	if neglected:
		neglect_seconds += seconds
	_check_neglect()
	_sync_sleep(events)

	if neglect_seconds >= leave_seconds - MIN_STEP:
		left_form = form
		stage = Stage.GONE
		night_timer = 0
		events.append("left")
	elif stage == Stage.BABY and age_seconds >= grow_seconds - MIN_STEP:
		_evolve()
		events.append("evolved")


## Adds and clamps, snapping rounding dust to a true zero.
static func _moved(value: float, change: float) -> float:
	var result := clampf(value + change, 0.0, 100.0)
	return 0.0 if result < 0.000001 else result


func _evolve() -> void:
	stage = Stage.EVOLVED
	var path := 2
	if _care_sum / age_seconds >= GOOD_CARE:
		if sun_fed != moon_fed:
			path = 0 if sun_fed > moon_fed else 1
		elif last_drop != "":
			path = 0 if last_drop == "sun" else 1
	form = GROWS_INTO[baby][path]
	if not form in collection:
		collection.append(form)


## Which of its baby's three paths a grown form is: 0 sun, 1 moon, 2 thin care. -1 for others.
static func path_of(grown: String) -> int:
	for forms: Array in GROWS_INTO.values():
		if grown in forms:
			return forms.find(grown)
	return -1


## The baby that grows into this form.
static func baby_of(grown: String) -> String:
	for kind in BABY_FORMS:
		if grown in GROWS_INTO[kind]:
			return kind
	return "minquib"


func _empty_needs() -> int:
	return int(food <= 0.0) + int(joy <= 0.0) + int(clean <= 0.0) + int(rest <= 0.0)


func _check_neglect() -> void:
	if _empty_needs() < 2:
		neglect_seconds = 0.0


## Notes falling asleep and waking. A running night timer puts the light out at
## bedtime; waking turns the light back on.
func _sync_sleep(events: Array[String]) -> void:
	var asleep := is_asleep()
	if asleep == _was_asleep:
		return
	_was_asleep = asleep
	if asleep:
		if night_timer > 0:
			night_timer -= 1
			light_on = false
		events.append("slept")
	elif is_alive():
		light_on = true
		events.append("woke")


func _reset_life() -> void:
	trait_stats = {}
	food = 100.0
	joy = 100.0
	clean = 100.0
	rest = 100.0
	light_on = true
	night_timer = 0
	sun_fed = 0
	moon_fed = 0
	last_drop = ""
	age_seconds = 0.0
	neglect_seconds = 0.0
	_care_sum = 0.0
	_clock_hold = 0.0
	_was_asleep = false


# --- Reading saved values ---

## JSON numbers can arrive as floats, but the care proof format only allows
## whole, positive percentages in the agreed range.
static func _read_trait_stats(value: Variant) -> Dictionary:
	if not value is Dictionary:
		return {}
	var result: Dictionary = {}
	var total := 0
	for stat: Variant in value:
		var amount: Variant = value[stat]
		if not (stat is String and stat in TRAIT_STATS and (amount is int or amount is float)):
			return {}
		var number := float(amount)
		if not is_finite(number) or number < 1.0 or number > TRAIT_STAT_CAP or floorf(number) != number:
			return {}
		result[stat] = int(number)
		total += int(number)
	return result if total <= TRAIT_STAT_TOTAL_CAP else {}

static func _num(d: Dictionary, key: String, fallback: float, low: float, high: float) -> float:
	var v: Variant = d.get(key)
	if (v is float or v is int) and is_finite(float(v)):
		return clampf(float(v), low, high)
	return fallback


static func _flag(d: Dictionary, key: String, fallback: bool) -> bool:
	var v: Variant = d.get(key)
	return v if v is bool else fallback


static func _pick(d: Dictionary, key: String, allowed: Array[String], fallback: String) -> String:
	var v: Variant = d.get(key)
	return v if v is String and v in allowed else fallback
