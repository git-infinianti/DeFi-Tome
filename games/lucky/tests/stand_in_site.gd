extends Site
## Plays the part of the site where there is no browser: in the tests and in the Godot editor. It answers with what the
## real site once said (tests/site.json, written by Tome/Lucky/tests_app.py), so it knows a few rounds of every game.

const SAMPLES := "res://tests/site.json"

var told: Dictionary
var at := ""
# For tests.
var asked: Array[Dictionary] = []
var went: Array[String] = []
var down := false  # nothing arrives
var swallow := 0  # so many requests arrive, but no answer comes back
var delay := 0.0
var problem := ""  # refuses the next thing with this line
## Which kept round comes next, by game.
var next := {}
var table_at := 0

var _running: Array = []  # the answers of the round that is being played, after the last one given
var _open: Variant = null
var _balance := ""
var _rounds := 0


func _init() -> void:
	told = JSON.parse_string(FileAccess.get_file_as_string(SAMPLES))
	_balance = told.floor.balance


func open() -> void:
	pass


func place() -> String:
	return at


func is_calm() -> bool:
	return OS.get_environment("LUCKY_CALM") != ""


func address(path: String) -> String:
	return path


func go(url: String) -> void:
	went.append(url)


func reload() -> void:
	went.append("reload")


func copy(_text: String) -> void:
	pass


func ask(what: String, rest := "", body := {}) -> Dictionary:
	asked.append({"what": what, "rest": rest, "body": body})
	var tree := Engine.get_main_loop() as SceneTree
	if delay > 0.0:
		await tree.create_timer(delay).timeout
	else:
		await tree.process_frame
	if down:
		return {"lost": true}
	var answer := _reply(what, rest, body)
	if swallow > 0:
		swallow -= 1
		return {"lost": true}
	return answer.duplicate(true)


func _reply(what: String, rest: String, body: Dictionary) -> Dictionary:
	if problem != "" and not body.is_empty():
		var refused := {"ok": false, "problem": problem}
		problem = ""
		if what in ["start", "move", "reveal"]:
			refused.merge(_state(body.get("game", "wheel")))
			refused.ok = false
		return refused
	match what:
		"floor": return told.floor
		"adult": return {"ok": true}
		"quib": return {"ok": true, "problem": "", "amount": "3"}
		"daily": return told.daily
		"spin":
			told.daily = told.daily_after
			return told.spin
		"tables":
			if rest == "":
				return {"ok": true, "problem": "", "id": 1}
			if not body.is_empty():
				table_at = mini(table_at + 1, told.tables.size() - 1)
			var view: Dictionary = told.tables[table_at].duplicate(true)
			view.version = table_at
			return {"ok": true, "problem": "", "table": view}
		"start":
			var kept: Array = told.rounds[body.game]
			var number: int = next.get(body.game, 0)
			next[body.game] = (number + 1) % kept.size()
			_running = kept[number].duplicate()
			return _step()
		"move": return _step()
		"reveal":
			var answer := _state(_slug(body))
			_rounds = 0
			answer.revealed = {"commitment": answer.book.commitment, "secret": "ab".repeat(32), "word": "moon", "rounds": 3}
			answer.book.word = ""
			answer.book.rounds = 0
			return answer
	return _state(_slug(body, rest))


func _step() -> Dictionary:
	var answer: Dictionary = _running.pop_front().duplicate(true)
	_rounds += 1
	answer.book.rounds = _rounds
	_open = null if answer.round.is_done else answer.round
	return answer


## Which game a machine is.
func _slug(body: Dictionary, rest := "") -> String:
	var number: int = int(body.get("machine", rest.trim_prefix("?machine=").to_int()))
	for one: Dictionary in told.floor.games:
		if one.machine != null and int(one.machine) == number:
			return one.slug
	return "wheel"


func _state(slug: String) -> Dictionary:
	var answer: Dictionary = told.states[slug].duplicate(true)
	answer.round = _open
	answer.book.rounds = _rounds
	return answer
