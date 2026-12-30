extends Site
## Plays the part of the site where there is no browser: in the tests and in the Godot editor.
## It follows the same rules, except that care earns nothing here, and it sells and pays at once.

const STARTER := {"sun_drop": 4, "moon_drop": 4, "cloth": 3}
const PRICES := {
	"sun_drop": "5", "moon_drop": "5", "cloth": "6", "big_sun": "12", "big_moon": "12", "soft_brush": "14",
	"spark_net": "8", "night_timer": "40", "skip_hour": "250", "skip_six": "1200", "skip_day": "3000",
}
const LOOKS := "res://tests/looks.json"  # one quib of each level, made by art.py
const GRACE := 3 * 86400.0  # to pay the upkeep late
const GIFT: Array[String] = ["sun_drop", "moon_drop", "cloth"]

var pet := Pet.new()
var bag := {}
var net_armed := false
var next_baby := ""
var gift_day := 0
var quib := {}  # {} while the player has none
var paid_until := 0.0  # 0 where nothing has to be paid
var earned := 0.0  # good enough for play money
var wallet := 500.0
var catches_left := 200
var paused := false
## What an admin would have chosen. Tests change it.
var options := {
	"coin": "Spark", "prices": PRICES, "per_catch": "1", "grown_bonus": "100", "min_collect": "10",
	"daily_gift": true, "speed_percent": 100, "grow_hours": 72, "leave_hours": 24,
}
var offset := 0.0  # seconds that the site's clock is ahead

# For tests.
var sent: Array[Dictionary] = []
var told: Array[Dictionary] = []
var down := false  # nothing arrives
var swallow := false  # everything arrives, but no answer comes back
var holding := false  # answers wait for release()
var prompt := false  # answers come before send() returns
var refusal := ""  # refuses the next action with this line
var follow: Node  # a Game whose pet and bag are simply believed, so that a test can change them

var _round: Variant = null
var _result := {}
var _held: Array[Dictionary] = []


func _init() -> void:
	fresh()


func fresh() -> void:
	bag = STARTER.duplicate()
	pet = _pet_from({})
	pet.new_egg(now())
	net_armed = false
	next_baby = ""
	quib = {}
	paid_until = 0.0
	gift_day = _today()
	earned = 0.0
	catches_left = 200


func open() -> void:
	pass


## The player has paid for a quib, and gets its egg. `level` is how rare it is, or a surprise.
func adopt(level := randi() % 5) -> void:
	var samples: Array = JSON.parse_string(FileAccess.get_file_as_string(LOOKS))
	quib = samples[level]
	quib.merge({"id": 1, "status": "playing", "left_reason": ""})
	paid_until = 0.0
	next_baby = quib.traits.kind
	pet.new_egg(now())
	if follow:
		follow.pet.new_egg(now())
		follow.next_baby = next_baby


func now() -> float:
	return Time.get_unix_time_from_system() + offset


func send(action: Dictionary) -> void:
	sent.append(action.duplicate())
	var reply := {}
	if not down:
		reply = _answer_to(action)
	if swallow:
		reply = {}
	_held.append(reply)
	if prompt:
		release()
	elif not holding:
		release.call_deferred()


func release() -> void:
	if not _held.is_empty():
		answered.emit(_held.pop_front())


func tell(message: Dictionary) -> void:
	told.append(message)
	match message.quibloom:
		"buy":
			if follow == null:
				for id: String in message.items:
					wallet -= float(options.prices[id]) * message.items[id]
					bag[id] = bag.get(id, 0) + message.items[id]
		"collect":
			wallet += earned
			earned = 0.0
		"adopt": adopt()
		"upkeep": paid_until += 7 * 86400.0
		_: return
	wallet_told.emit(str(wallet).trim_suffix(".0"))
	fee_told.emit("0.0132", "5", "test EVR")
	refresh_asked.emit()


func _today() -> int:
	return floori((now() + pet.utc_offset - 7.0 * 3600.0) / 86400.0)


func _answer_to(action: Dictionary) -> Dictionary:
	var ok := true
	if follow:
		pet = _pet_from(follow.pet.to_dict())
		bag = follow.bag.duplicate()
		net_armed = follow.net_armed
		if follow.next_baby != "":
			next_baby = follow.next_baby
	if paused:
		paid_until += now() - pet.last_time if paid_until > 0.0 else 0.0
		pet.last_time = now()
	pet.advance_to(now())
	if pet.is_alive() and paid_until > 0.0 and now() >= paid_until + GRACE:
		pet.left_form = pet.form
		pet.stage = Pet.Stage.GONE
		quib.merge({"status": "left", "left_reason": "unpaid"}, true)
	var gift := not paused and pet.is_alive() and gift_day != _today()
	if gift:
		gift_day = _today()
		for id in GIFT:
			bag[id] = mini(bag.get(id, 0) + 1, Game.BASIC_MAX)
	var problem := refusal if refusal != "" or not paused or action.is_empty() else Game.PAUSED
	refusal = ""
	if not action.is_empty():
		ok = problem == "" and _act(action)
	var reply := {"ok": ok, "problem": "" if ok else problem if problem else "That did not work.", "events": [], "state": {
		"now": now(), "pet": JSON.parse_string(JSON.stringify(pet.to_dict(), "", true, true)), "next_baby": next_baby,
		"bag": bag.duplicate(), "net_armed": net_armed, "gift": gift, "rescue": false, "round": _round, "paused": paused,
		"earned": str(earned).trim_suffix(".0"), "catches_left_today": catches_left, "quib": _shown_quib(),
		"needs_quib": not pet.is_alive() and quib.get("status") not in ["making", "playing"],
		"upkeep": null if paid_until == 0.0 or not pet.is_alive() else {
			"paid_until": paid_until, "overdue": now() >= paid_until, "leaves_at": paid_until + GRACE, "days_owed": 0},
		"pay_rule": "Everything you pay goes back to the rewards for players.",
		"burn_rule": "If two or more needs of your quib stay empty for %d hours in a row, or its upkeep is still not paid 3 days after it was due, it leaves for good, and its asset is destroyed. Nobody can bring it back." % options.leave_hours,
	}}
	reply.state.merge(options)
	if ok and action.get("action") == "round_end":
		reply.round_result = _result
	return reply


## What is in an egg stays a surprise.
func _shown_quib() -> Variant:
	if quib.is_empty():
		return null
	if pet.stage == Pet.Stage.GONE and quib.status == "playing":
		quib.merge({"status": "left", "left_reason": "neglect"}, true)
	var shown := quib.duplicate(true)
	shown.erase("traits")
	if pet.stage == Pet.Stage.EGG:
		shown.merge({"name": null, "rarity": null, "rarity_name": null, "looks": {"egg": quib.looks.egg}}, true)
	return shown


func _pet_from(d: Dictionary) -> Pet:
	return Pet.from_dict(d, options.speed_percent, options.grow_hours, options.leave_hours)


## Plays a round again, as the site does. -1 when it cannot have been played like this.
func _replay(taps: Array, end: int) -> int:
	var play := SparkRound.new(_round.seed, _round.width, _round.height, _round.net)
	var next := 0
	while true:
		while next < taps.size() and taps[next][0] == play.clock and not play.finished:
			play.tap(taps[next][1], taps[next][2])
			next += 1
		if play.finished or play.clock >= end:
			break
		play.tick()
	return play.score if next == taps.size() and play.clock == end and play.stop() else -1


func _act(action: Dictionary) -> bool:
	match action.action:
		"round_start":
			_round = {"seed": Crypto.new().generate_random_bytes(32).hex_encode(), "width": action.width, "height": action.height, "net": net_armed}
			net_armed = false
			return true
		"round_end":
			var score := _replay(action.taps, action.end) if _round else -1
			_round = null
			if score < 0:
				return false
			var more := mini(score, catches_left)
			var worth: float = more * float(options.per_catch)
			catches_left -= more
			earned += worth
			_result = {"score": score, "counted": more, "earned": str(worth).trim_suffix(".0")}
			if follow == null:
				pet.play()
			return true
	return follow != null or _care(action)


func _care(action: Dictionary) -> bool:
	match action.action:
		"hatch":
			pet.utc_offset = action.utc_offset
			gift_day = _today()
			return pet.add_hatch(1.0, now(), next_baby)
		"feed": return _uses(action.kind + "_drop", func() -> bool: return pet.feed(action.kind))
		"wipe": return _uses("cloth", pet.wipe)
		"light":
			pet.set_light(action.on)
			return true
		"use": return _uses(action.item, _use.bind(action.item))
	return false


func _uses(id: String, what: Callable) -> bool:
	if bag.get(id, 0) < 1 or not what.call():
		return false
	bag[id] -= 1
	return true


func _use(id: String) -> bool:
	match id:
		"big_sun": return pet.feed("sun", 2)
		"big_moon": return pet.feed("moon", 2)
		"soft_brush": return pet.wipe(2.0 * Pet.WIPE)
		"night_timer": return pet.set_night_timer()
		"spark_net":
			var free := not net_armed
			net_armed = true
			return free
	pet.skip(Game.SKIPS[id] * 3600.0)
	return true
