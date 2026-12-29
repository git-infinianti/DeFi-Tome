extends SceneTree
## Plays random lives on the real Pet and writes down every step, so that the site's copy of the
## rules (Tome/Quibloom/care.py) can be compared with it:
##   godot --headless --path games/quibloom -s tests/record_care.gd -- <how many> <steps> <file>
## The fixture of the site's tests, Tome/Quibloom/fixtures_care.json, has lives from the first phone
## game, which must never change, and after them lives from this script with other rules.

const RULES: Array[Array] = [[100, 72, 24], [250, 20, 6], [40, 30, 48], [25, 1, 2], [400, 100, 240]]
const OFFSETS: Array[float] = [0.0, -18000.0, 20700.0, 50400.0, 3600.0, -50400.0]
const LONGEST_PAUSE: Array[float] = [6.0, 9.0, 14.0, 3.0, 30.0, 5.0, 8.0]

var _before: Dictionary


func _init() -> void:
	var args := OS.get_cmdline_user_args()
	var lives: Array[String] = []
	for n in int(args[0]):
		lives.append(_live(n + 1, int(args[1])))
	var file := FileAccess.open(args[2], FileAccess.WRITE)
	file.store_string("[\n" + ",\n".join(lives) + "\n]\n")
	file.close()
	quit()


func _live(number: int, count: int) -> String:
	var rng := RandomNumberGenerator.new()
	rng.seed = number
	var rules := RULES[number % RULES.size()]
	var pet := Pet.new(rules[0], rules[1], rules[2])
	var now := 1790000000.0 + rng.randf() * 86400.0
	pet.utc_offset = OFFSETS[number % 6]
	_before = {}
	var steps: Array[String] = []
	for i in count:
		var op := _choose(rng, pet, i, now, LONGEST_PAUSE[number % 7] * 100.0 / rules[0])
		if op[0] == "advance":
			now = op[1]
		var out: Variant = null
		match op[0]:
			"hatch": out = pet.add_hatch(op[1], op[2], op[3])
			"new_egg": pet.new_egg(op[1])
			"advance": out = pet.advance_to(op[1])
			"feed": out = pet.feed(op[1], op[2])
			"play": out = pet.play()
			"wipe": out = pet.wipe(op[1])
			"light": pet.set_light(op[1])
			"timer": out = pet.set_night_timer()
			"skip": out = pet.skip(op[1])
			"reload": pet = Pet.from_dict(pet.to_dict(), rules[0], rules[1], rules[2])
		steps.append(JSON.stringify([op, out, _changes(pet.to_dict())], "", false, true))
	return JSON.stringify({"utc_offset": OFFSETS[number % 6], "rules": rules}).trim_suffix("}") + ',"steps":[\n' + ",\n".join(steps) + "\n]}"


func _choose(rng: RandomNumberGenerator, pet: Pet, i: int, now: float, pause: float) -> Array:
	if pet.stage == Pet.Stage.EGG:
		return ["hatch", [0.4, 1.0, 1.0][rng.randi() % 3], now, Pet.BABY_FORMS[rng.randi() % 4]]
	if pet.stage == Pet.Stage.GONE:
		return ["new_egg", now]
	if i % 4 == 0:
		if rng.randf() < 0.04:
			return ["advance", now - 7200.0 - rng.randf() * 20000.0]  # the clock is moved back
		return ["advance", now + rng.randf() * pause * 3600.0]
	var kind: String = ["sun", "moon"][rng.randi() % 2]
	return [
		["feed", kind, 1 + rng.randi() % 2], ["feed", kind, 2], ["play"], ["play"], ["wipe", [30.0, 60.0][rng.randi() % 2]],
		["light", false], ["light", rng.randi() % 2 == 0], ["timer"], ["reload"], ["skip", [3600.0, 21600.0, 86400.0][rng.randi() % 3]],
	][rng.randi() % 10]


func _changes(pet: Dictionary) -> Dictionary:
	var changed := {}
	for key: String in pet:
		if _before.get(key) != pet[key] or not _before.has(key):
			changed[key] = snappedf(pet[key], 0.0000001) if pet[key] is float else pet[key]
	_before = pet
	return changed
