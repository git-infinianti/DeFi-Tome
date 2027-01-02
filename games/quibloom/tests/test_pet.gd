extends SceneTree
## Rules of the pet, with fixed times only.
## godot --headless --path . -s tests/test_pet.gd

const H := 3600.0
## 2026-01-01 00:00 UTC; offset 0, so local time is UTC unless a test says so.
const DAY0 := 1767225600.0

var checks := 0
var failures := 0


func _init() -> void:
	# Keeps the Game autoload away from a real save.
	OS.set_environment("QUIBLOOM_SAVE", "user://test_pet_autoload.json")


func _initialize() -> void:
	var tests: Array[Callable] = [hatching, decay_awake, decay_asleep, crossing_night,
		light_rules, refusals, step_size, leave_timer, two_empty_in_12_hours, never_visited, skipping, evolution,
		evolve_care_mean, clock_back, wrong_clock, time_zone, long_absence, round_trip, bad_data,
		collection_kept, big_drops, big_drops_evolve, soft_brush, night_timer,
		night_timer_in_steps, night_timer_lost, old_save, families, pictures, trait_bonuses]
	for t in tests:
		var before := failures
		t.call()
		print("%s %s" % ["ok  " if failures == before else "FAIL", t.get_method()])
	print("%d checks, %d failed" % [checks, failures])
	quit(1 if failures > 0 else 0)


func ok(value: bool, what: String) -> void:
	checks += 1
	if not value:
		failures += 1
		printerr("  failed: " + what)


func near(got: float, want: float, what: String, slack := 0.001) -> void:
	ok(absf(got - want) <= slack, "%s: got %f, wanted %f" % [what, got, want])


## A freshly hatched baby at the given hour of day 0.
func baby(hour: float) -> Pet:
	var p := Pet.new()
	p.new_egg(DAY0 + hour * H)
	p.add_hatch(1.0, DAY0 + hour * H)
	return p


func top_up(p: Pet, value := 100.0) -> void:
	for n in Pet.NEEDS:
		p.set(n, value)


## Lives 72 h with all needs reset to `value` every hour.
func raise(p: Pet, value := 100.0) -> Array[String]:
	var seen: Array[String] = []
	for i in 72:
		top_up(p, value)
		seen.append_array(p.advance_to(p.last_time + H))
	return seen


func hatching() -> void:
	var p := Pet.new()
	p.new_egg(DAY0)
	ok(p.advance_to(DAY0 + 500 * H).is_empty() and p.food == 100.0, "eggs do not age")
	ok(not p.is_asleep() and not p.feed("sun") and not p.play() and not p.wipe(), "egg does nothing")
	ok(not p.add_hatch(0.6, DAY0 + 501 * H), "not yet")
	ok(p.add_hatch(0.6, DAY0 + 501 * H), "hatches")
	ok(p.stage == Pet.Stage.BABY and p.form == "minquib" and p.average() == 100.0, "baby")
	ok(not p.add_hatch(1.0, DAY0 + 502 * H), "hatches once")
	near(p.seconds_to_evolve(), 72 * H, "evolve countdown")


func decay_awake() -> void:
	var p := baby(10)
	p.advance_to(DAY0 + 14 * H)
	near(p.food, 44, "food"); near(p.joy, 20, "joy")
	near(p.clean, 80, "clean"); near(p.rest, 80, "rest")
	ok(p.low_needs() == ["joy"], "joy goes first")
	p.joy = 30.0
	p.rest = 30.1
	ok(p.low_needs() == ["joy"], "30 is low, 30.1 is not")
	p.advance_to(DAY0 + 21 * H)
	ok(p.joy == 0.0, "clamps at 0")


func decay_asleep() -> void:
	for light: bool in [true, false]:
		var p := baby(23)
		ok(p.is_asleep(), "asleep at 23")
		p.rest = 40.0
		p.set_light(light)
		p.advance_to(DAY0 + 27 * H)
		near(p.food, 72, "food"); near(p.joy, 68, "joy"); near(p.clean, 90, "clean")
		near(p.rest, 40.0 if light else 88.0, "rest, light %s" % light)
		p.advance_to(DAY0 + 30 * H)
		ok(p.rest <= 100.0, "rest clamps at 100")


func crossing_night() -> void:
	var p := baby(21)
	p.set_light(false)
	ok(p.advance_to(DAY0 + 21.99 * H).is_empty() and not p.is_asleep(), "awake before 22")
	ok(p.advance_to(DAY0 + 22 * H) == ["slept"] and p.is_asleep(), "slept at 22")
	ok(p.advance_to(DAY0 + 30.99 * H).is_empty() and p.is_asleep(), "asleep before 7")
	ok(p.advance_to(DAY0 + 31 * H) == ["woke"] and not p.is_asleep(), "woke at 7")
	near(p.food, 100 - 14 - 63, "food over the night")
	near(p.rest, 100, "rest over the night")
	var q := baby(21)
	ok(q.advance_to(DAY0 + 32 * H) == ["slept", "woke"], "both in one go")
	near(q.food, 100 - 14 - 63 - 14, "food in one go")
	near(q.rest, 100 - 5 - 0 - 5, "rest with the light on")


func light_rules() -> void:
	var p := baby(20)
	p.set_light(false)
	p.advance_to(DAY0 + 23 * H)
	ok(not p.light_on, "stays off at night")
	p.advance_to(DAY0 + 31 * H)
	ok(p.light_on, "back on at 7")
	p.set_light(false)
	p.advance_to(DAY0 + 35 * H)
	ok(not p.light_on, "can be off by day")


func refusals() -> void:
	var p := baby(12)
	ok(not p.feed("sun") and not p.play() and not p.wipe(), "full pet refuses")
	ok(p.sun_fed == 0 and p.last_drop == "", "refused drops do not count")
	p.food = 90.1; p.joy = 90.1; p.clean = 90.1
	ok(not p.can_feed() and not p.can_play() and not p.can_wipe(), "over 90")
	top_up(p, 90.0)
	ok(p.feed("sun") and p.play() and p.wipe(), "at 90 it accepts")
	ok(p.food == 100.0 and p.joy == 100.0 and p.clean == 100.0, "clamped at 100")
	top_up(p, 10.0)
	ok(not p.feed("rock") and p.food == 10.0, "unknown food")
	p.clean = 12.0
	p.feed("moon"); p.play(); p.wipe()
	ok(p.food == 35.0 and p.joy == 30.0 and p.clean == 30.0, "amounts, and one wipe is 30")
	p.clean = 5.0; p.joy = 50.0
	ok(p.play() and p.clean == 0.0, "playing makes it dirty, down to 0")
	ok(p.sun_fed == 1 and p.moon_fed == 1 and p.last_drop == "moon", "drops counted")
	p.advance_to(DAY0 + 23 * H)
	ok(not p.play(), "no play while asleep")
	ok(p.feed("sun") and p.wipe(), "food and wipes are fine while asleep")


## Many small calls must equal one big one.
func step_size() -> void:
	var a := baby(9.37)
	var b := baby(9.37)
	a.advance_to(a.last_time + 40 * H)
	var end := b.last_time + 40 * H
	while b.last_time < end:
		b.advance_to(minf(b.last_time + 7.3, end))
	for n in Pet.NEEDS:
		near(b.get(n), a.get(n), n)
	near(b.neglect_seconds, a.neglect_seconds, "neglect", 1.0)
	ok(a.neglect_seconds > 0.0, "neglect was running")


func leave_timer() -> void:
	var p := baby(8)
	p.food = 0.0
	p.advance_to(DAY0 + 9 * H)
	ok(p.seconds_to_leaving() == -1.0, "one empty need is not enough")
	p.joy = 20.0
	p.advance_to(DAY0 + 10 * H)
	near(p.seconds_to_leaving(), 24 * H, "starts when the second is empty", 0.01)
	p.advance_to(DAY0 + 33.9 * H)
	near(p.seconds_to_leaving(), 0.1 * H, "runs", 0.1)
	p.food = 0.0; p.joy = 0.0; p.clean = 0.0; p.rest = 50.0
	ok(p.wipe() and p.seconds_to_leaving() > 0.0, "two still empty, so it keeps running")
	ok(p.feed("sun") and p.seconds_to_leaving() == -1.0 and p.neglect_seconds == 0.0, "care resets it")
	p.food = 0.0
	near(p.seconds_to_leaving(), 24 * H, "starts from the top")
	var start := p.last_time
	ok(not "left" in p.advance_to(start + 24 * H - 1), "still here at 23:59:59")
	ok("left" in p.advance_to(start + 24 * H), "left at 24 h")
	ok(p.stage == Pet.Stage.GONE and p.left_form == "minquib", "gone")
	ok(p.seconds_to_leaving() == -1.0 and p.low_needs().is_empty(), "no more warnings")
	ok(not p.feed("sun") and not p.play() and not p.wipe(), "no care after")
	ok(p.advance_to(start + 900 * H).is_empty(), "for good")


## Whenever care stops, at least two needs run out within 12 hours, even over a whole night.
func two_empty_in_12_hours() -> void:
	var slowest := 0.0
	for quarter in 96:
		var p := baby(quarter / 4.0)
		var start := p.last_time
		while p.food > 0.0 or p.joy > 0.0:
			p.advance_to(p.last_time + 60.0)
		slowest = maxf(slowest, (p.last_time - start) / H)
	ok(slowest <= 12.0, "food and joy empty after %.1f h at most" % slowest)
	print("     food and joy are both empty after %.1f h at most" % slowest)


func skipping() -> void:
	# The needs fall as in real hours, but the clock, light and night timer rules stay sane.
	for hour: float in [9.0, 20.0, 23.0]:
		for hours: float in [1.0, 6.0, 24.0]:
			var p := baby(hour)
			p.set_light(false)
			var lived := Pet.from_dict(p.to_dict())
			var time := p.last_time
			var ghost := p.after_skip(hours * H)
			ok(p.age_seconds == lived.age_seconds and p.food == lived.food, "looking ahead changes nothing")
			ok(p.skip(hours * H).is_empty(), "nothing to report")
			lived.advance_to(time + hours * H)
			for need in Pet.NEEDS:
				near(p.get(need), lived.get(need), "%s after %d h" % [need, int(hours)])
				near(ghost.get(need), p.get(need), "as foretold")
			near(p.age_seconds, hours * H, "older")
			ok(p.last_time == time and not p.light_on, "same time of day, same light")
			ok(p.advance_to(time + 1.0).is_empty(), "no false waking or sleeping")
	# It counts toward leaving, and can end there.
	var q := baby(9)
	q.food = 0.0
	q.joy = 0.0
	q.skip(6 * H)
	near(q.seconds_to_leaving(), 18 * H, "the countdown runs")
	ok(q.after_skip(24 * H).stage == Pet.Stage.GONE and q.is_alive(), "foretells the loss")
	ok(q.skip(24 * H) == ["left"] and q.stage == Pet.Stage.GONE, "a pet can be lost")
	ok(q.skip(H).is_empty() and Pet.new().skip(H).is_empty(), "nobody there to skip")
	# Growing up on the way.
	var r := baby(9)
	r.moon_fed = 1
	r.age_seconds = 71 * H
	r._care_sum = 90.0 * r.age_seconds
	ok(r.skip(6 * H) == ["evolved"] and r.form == "lunquib", "grows up on the way")
	ok(r.skip(H).is_empty() and r.is_alive(), "a grown pet can skip too")


func never_visited() -> void:
	for hour: float in [8.0, 14.0, 20.0, 23.0]:
		var p := baby(hour)
		var start := p.last_time
		var warned := -1.0
		while p.stage != Pet.Stage.GONE and p.last_time < start + 200 * H:
			p.advance_to(p.last_time + 60)
			if warned < 0.0 and p.seconds_to_leaving() >= 0.0:
				warned = (p.last_time - start) / H
		var left := (p.last_time - start) / H
		ok(p.stage == Pet.Stage.GONE, "leaves")
		near(left - warned, 24, "a full day of warning", 0.05)
		print("     never visited, hatched %02d:00 -> timer starts after %.1f h, leaves after %.1f h (%s local)"
			% [int(hour), warned, left, Time.get_time_string_from_unix_time(int(p.last_time)).left(5)])
		if hour == 8.0:
			# Joy is gone after 5 h and food after 100 / 14 h.
			near(left, 100.0 / 14.0 + 24, "worked out by hand", 0.05)


func evolution() -> void:
	# sun, moon, last drop -> form
	var cases := [[3, 1, "moon", "solquib"], [1, 3, "sun", "lunquib"],
		[2, 2, "sun", "solquib"], [2, 2, "moon", "lunquib"], [0, 0, "", "dusquib"]]
	for c: Array in cases:
		var p := baby(8)
		p.sun_fed = c[0]; p.moon_fed = c[1]; p.last_drop = c[2]
		ok(raise(p).count("evolved") == 1, "evolves once")
		ok(p.stage == Pet.Stage.EVOLVED and p.form == c[3], "%s gave %s" % [c, p.form])
		ok(p.collection == [c[3]], "in the collection")
		ok(p.seconds_to_evolve() == -1.0 and not "evolved" in raise(p), "never again")
	var q := baby(8)
	q.sun_fed = 5
	ok(raise(q, 40.0).has("evolved") and q.form == "dusquib", "poor care")


## Every baby has its own three grown forms, also after saving and loading.
func families() -> void:
	var seen: Array[String] = []
	for kind in Pet.BABY_FORMS:
		for path in 3:
			var p := Pet.new()
			p.new_egg(DAY0 + 8 * H)
			ok(p.add_hatch(1.0, DAY0 + 8 * H, kind) and p.form == kind and p.babies == [kind], "hatches " + kind)
			p.sun_fed = 1 if path == 0 else 0
			p.moon_fed = 1 if path == 1 else 0
			p = Pet.from_dict(p.to_dict())
			ok(p.baby == kind and p.babies == [kind], "loads " + kind)
			raise(p, 100.0 if path < 2 else 30.0)
			ok(p.form == Pet.GROWS_INTO[kind][path] and Pet.path_of(p.form) == path and Pet.baby_of(p.form) == kind, "%s path %d gave %s" % [kind, path, p.form])
			p = Pet.from_dict(p.to_dict())
			ok(p.baby == kind and p.collection == [p.form], "loads the grown form")
			seen.append(p.form)
			p.new_egg(p.last_time)
			ok(p.babies == [kind], "babies met are kept with a new egg")
	ok(seen.size() == 12 and seen.all(func(f: String) -> bool: return f in Pet.EVOLVED_FORMS), "twelve forms")
	var old := baby(8).to_dict()
	old.erase("baby"); old.erase("babies")
	var p := Pet.from_dict(old)
	ok(p.form == "minquib" and p.baby == "minquib" and p.babies == ["minquib"], "a save from before stays a Minquib")
	ok(Pet.from_dict({"stage": 0}).babies.is_empty(), "nothing met yet")
	ok(Pet.from_dict({"stage": 1, "form": "dragon", "babies": ["dragon", 3, "rosquib", "rosquib"]}).babies == ["rosquib"], "filtered")


## Every form can be drawn: full grids, known letters, a face inside.
func pictures() -> void:
	var forms := Pet.BABY_FORMS + Pet.EVOLVED_FORMS
	for form in forms:
		var rows: Array = CreatureSprites.BODY[form]
		var good := rows.size() == 24
		for row: String in rows:
			good = good and row.length() == 24
			for letter in row:
				good = good and (letter == "." or CreatureSprites.PALETTE[form].has(letter))
		ok(good, "grid of " + form)
		ok(CreatureSprites.TINT[form].size() == 5 and CreatureSprites.FACE[form].size() == 5, "colours and face of " + form)
		ok(preload("res://scripts/ui/spark_art.gd").tints(form).size() == 4, "sparks of " + form)
		for kind: String in CreatureView.DURATION:
			for i in 11:
				var line: Variant = CreatureSprites.line_of(form)
				var own: Array = line.move(form, kind, i / 10.0) if line else FirstMoves.move(form, kind, i / 10.0)
				ok(own.is_empty() or (own[0].length() < 9.0 and own[1].x > 0.6 and own[1].y > 0.6 and own[1].x < 1.5 and own[1].y < 1.5), "%s stays in frame in %s" % [form, kind])


func evolve_care_mean() -> void:
	# The mean covers all 72 h, not the final moment.
	for value: float in [39.0, 41.0]:
		var p := baby(8)
		p.sun_fed = 1
		while p.stage == Pet.Stage.BABY:
			top_up(p, value)
			p.advance_to(p.last_time + 60.0)
		ok(p.form == ("dusquib" if value < 40.0 else "solquib"), "mean near %d" % value)
	var late := baby(8)
	late.sun_fed = 1
	for i in 71:
		top_up(late, 90.0)
		late.advance_to(late.last_time + H)
	top_up(late, 5.0)
	late.advance_to(late.last_time + H)
	ok(late.form == "solquib", "one bad hour is forgiven")


## The phone clock is a year behind for a while, then right again.
func wrong_clock() -> void:
	var p := baby(8)
	p.advance_to(DAY0 + 10 * H)
	p.advance_to(DAY0 - 8760 * H)
	p.advance_to(DAY0 - 8759 * H)
	p = Pet.from_dict(p.to_dict())
	ok(not "left" in p.advance_to(DAY0 + 11 * H), "it does not leave when the clock is corrected")
	ok(p.stage == Pet.Stage.BABY, "still here")
	near(p.age_seconds, 4 * H, "only lived time counts")
	p.advance_to(DAY0 + 100 * H)
	ok(p.stage == Pet.Stage.GONE, "real neglect still counts afterwards")


func clock_back() -> void:
	var p := baby(12)
	p.advance_to(DAY0 + 15 * H)
	var before := p.to_dict()
	ok(p.advance_to(DAY0 + 13 * H).is_empty(), "nothing happens")
	ok(p.food == before.food and p.age_seconds == before.age_seconds, "no time passes")
	p.advance_to(DAY0 + 14 * H)
	near(p.food, 100 - 42 - 14, "carries on from the new time")
	p.advance_to(NAN)
	p.advance_to(INF)
	ok(is_finite(p.last_time), "nonsense times are ignored")
	# From night back into the day.
	var q := baby(21)
	q.set_light(false)
	q.advance_to(DAY0 + 23 * H)
	ok(q.advance_to(DAY0 + 20 * H) == ["woke"] and q.light_on, "wakes if it is day again")


func time_zone() -> void:
	var p := baby(12)
	p.utc_offset = 10 * H
	ok(p.is_asleep(), "22:00 at UTC+10")
	p.utc_offset = -5 * H
	ok(not p.is_asleep(), "07:00 at UTC-5")
	p.utc_offset = -5.5 * H
	ok(p.is_asleep(), "06:30 at UTC-5:30")


func long_absence() -> void:
	var began := Time.get_ticks_msec()
	var p := baby(8)
	var events := p.advance_to(p.last_time + 365 * 24 * H)
	ok(events.count("left") == 1 and events[-1] == "left", "left during the year")
	near(p.last_time, DAY0 + (8 + 365 * 24) * H, "caught up")
	var took := Time.get_ticks_msec() - began
	ok(took < 2000, "under 2 s")
	print("     one year took %d ms" % took)


func round_trip() -> void:
	var p := baby(9)
	p.collection = ["lunquib"]
	p.advance_to(DAY0 + 20.123 * H)
	p.feed("moon"); p.set_light(false)
	p.advance_to(DAY0 + 40.5 * H)
	var text := JSON.stringify(p.to_dict(), "", true, true)
	var q := Pet.from_dict(JSON.parse_string(text))
	ok(same(p, q), "same after JSON")
	p.advance_to(DAY0 + 90 * H)
	q.advance_to(DAY0 + 90 * H)
	ok(same(p, q), "same future")
	var g := Pet.from_dict(p.to_dict())
	ok(p.stage != Pet.Stage.GONE or g.left_form == p.left_form, "gone pets survive saving")


## Godot's JSON reader can be off in a number's last digit.
func same(a: Pet, b: Pet) -> bool:
	var x := a.to_dict()
	var y := b.to_dict()
	for key: String in x:
		if x[key] is float:
			if absf(x[key] - y[key]) > 0.000001:
				return false
		elif x[key] != y[key]:
			return false
	return x.size() == y.size()


func bad_data() -> void:
	ok(Pet.from_dict({}).stage == Pet.Stage.EGG, "empty")
	var junk := {}
	for key: String in Pet.new().to_dict():
		junk[key] = ["what", null]
	ok(Pet.from_dict(junk).form == "egg", "wrong types")
	var p := Pet.from_dict({"stage": 1, "form": "dragon", "food": 900, "joy": -5, "clean": NAN,
		"collection": ["solquib", "solquib", "dragon", 7], "last_drop": "rock"})
	ok(p.form == "minquib" and p.food == 100.0 and p.joy == 0.0 and p.clean == 100.0, "clamped")
	ok(p.collection == ["solquib"] and p.last_drop == "", "filtered")
	ok(p.advance_to(DAY0).find("left") < 0 and p.stage == Pet.Stage.BABY, "no saved time, no time passes")
	ok(Pet.from_dict({"stage": 3}).left_form == "minquib", "gone without a form")


func collection_kept() -> void:
	var p := baby(8)
	p.sun_fed = 1
	raise(p)
	p.advance_to(p.last_time + 200 * H)
	ok(p.stage == Pet.Stage.GONE and p.left_form == "solquib", "evolved pet left")
	for drop: String in ["moon", "sun"]:
		p.new_egg(p.last_time)
		ok(p.stage == Pet.Stage.EGG and p.left_form == "" and p.sun_fed == 0, "fresh egg")
		p.add_hatch(1.0, p.last_time)
		p.set(drop + "_fed", 1)
		raise(p)
	ok(p.collection == ["solquib", "lunquib"], "kept, no doubles")


func big_drops() -> void:
	var p := baby(12)
	ok(not p.feed("sun", 2) and p.sun_fed == 0, "refused when full, and not counted")
	p.food = 5.0
	ok(p.feed("sun", 2) and p.food == 55.0, "fills 50")
	ok(p.sun_fed == 2 and p.last_drop == "sun", "counts as two")
	ok(p.feed("moon", 2) and p.food == 100.0 and p.moon_fed == 2, "clamped at 100")


## One big moon drop ties with two sun drops and beats one.
func big_drops_evolve() -> void:
	for suns: int in [1, 2, 3]:
		var p := baby(8)
		p.food = 0.0
		p.feed("moon", 2)
		for i in suns:
			p.food = 0.0
			p.feed("sun")
		raise(p)
		ok(p.form == ("lunquib" if suns == 1 else "solquib"), "one big moon, %d sun gave %s" % [suns, p.form])


func soft_brush() -> void:
	var p := baby(12)
	ok(not p.wipe(100.0), "same refusal as a wipe")
	p.clean = 0.0
	ok(p.wipe(100.0) and p.clean == 100.0, "completely clean")


func night_timer() -> void:
	var p := baby(20)
	ok(p.set_night_timer() and p.night_timer == 3, "three nights")
	ok(not p.set_night_timer(), "one at a time")
	p.advance_to(DAY0 + 21.99 * H)
	ok(p.light_on and p.night_timer == 3, "waits until 22")
	for night in 3:
		p.advance_to(DAY0 + (21.99 + night * 24) * H)
		top_up(p)
		p.rest = 10.0
		p.advance_to(DAY0 + (22 + night * 24) * H)
		ok(not p.light_on and p.night_timer == 2 - night, "light out on night %d" % (night + 1))
		p.advance_to(DAY0 + (24 + night * 24) * H)
		near(p.rest, 34, "rests with the light out", 0.2)
		p.advance_to(DAY0 + (31 + night * 24) * H)
		ok(p.light_on, "light back on in the morning")
	top_up(p)
	p.advance_to(DAY0 + 95 * H)
	ok(p.light_on and p.night_timer == 0, "a fourth night is up to the player")
	ok(p.set_night_timer() and p.light_on, "set during the night, it starts the next evening")
	p.set_light(false)
	p.advance_to(DAY0 + 97 * H)
	ok(p.night_timer == 3, "and does not count tonight")


## Closed for days, or watched all along: the same nights. Saving midway too.
func night_timer_in_steps() -> void:
	var a := baby(9.5)
	a.set_night_timer()
	var b := Pet.from_dict(JSON.parse_string(JSON.stringify(a.to_dict(), "", true, true)))
	ok(b.night_timer == 3, "round trip")
	var end := a.last_time + 40 * H
	for part: float in [end - 30 * H, end - 20 * H, end - 10 * H, end]:
		top_up(a, 100.0)
		top_up(b, 100.0)
		a.advance_to(part)
		while b.last_time < part:
			b.advance_to(minf(b.last_time + 731.0, part))
			b = Pet.from_dict(b.to_dict())
	ok(a.night_timer == 1 and b.night_timer == 1 and a.light_on == b.light_on, "two nights used")
	for n in Pet.NEEDS:
		near(b.get(n), a.get(n), n)


func night_timer_lost() -> void:
	var p := baby(8)
	ok(not Pet.new().set_night_timer(), "not for an egg")
	p.food = 0.0; p.joy = 0.0
	p.set_night_timer()
	p.advance_to(p.last_time + 25 * H)
	ok(p.stage == Pet.Stage.GONE and p.night_timer == 0, "gone with the pet")
	ok(not p.set_night_timer(), "not after it left")
	var q := baby(8)
	q.set_night_timer()
	q.new_egg(q.last_time)
	ok(q.night_timer == 0, "not passed on to a new egg")


func old_save() -> void:
	var p := baby(20)
	var d := p.to_dict()
	d.erase("night_timer")
	var q := Pet.from_dict(d)
	ok(q.to_dict() == p.to_dict(), "a 0.2 save loads with no timer")
	d.night_timer = 99
	ok(Pet.from_dict(d).night_timer == 3, "clamped")


func trait_bonuses() -> void:
	var p := baby(12)
	ok(not p.to_dict().has("trait_stats"), "old pet snapshots stay unchanged")
	p.trait_stats = {"food_gain": 10, "joy_gain": 8, "clean_gain": 6, "play_mess_reduction": 5}
	p.food = 40.0
	p.joy = 40.0
	p.clean = 40.0
	ok(p.feed("sun") and p.play(), "bonuses don't change care action requirements")
	near(p.food, 67.5, "food gain")
	near(p.joy, 61.6, "joy gain")
	near(p.clean, 28.6, "reduced play mess")
	ok(p.wipe(), "wipe accepted")
	near(p.clean, 60.4, "clean gain")
	var night := baby(23)
	night.trait_stats = {"rest_gain": 12}
	night.rest = 40.0
	night.set_light(false)
	night.advance_to(DAY0 + 24 * H)
	near(night.rest, 53.44, "sleep gain only when dark")
	var loaded := Pet.from_dict(p.to_dict())
	ok(loaded.trait_stats == p.trait_stats, "stats saved and loaded")
	ok(Pet.from_dict({"trait_stats": {"food_gain": 25}}).trait_stats.is_empty(), "out of bounds stats rejected")
	ok(Pet.from_dict({"trait_stats": {"food_gain": 24, "joy_gain": 24}}).trait_stats.is_empty(), "aggregate cap checked")
	loaded.new_egg(DAY0)
	ok(loaded.trait_stats.is_empty() and not loaded.to_dict().has("trait_stats"), "a new egg has no visible stats")
