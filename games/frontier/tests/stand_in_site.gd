extends Site
## Plays the part of the site where there is no browser: in the checks and in the Godot editor. The state is put together
## from tests/samples: core.json, and one file for each part, whose content is what state() of that part answers. For
## each thing that is done, `answers` can hold a function (body) -> result that also changes `state`.

var state: Dictionary
var asked: Array[Dictionary] = []
var went: Array[String] = []
var answers: Dictionary[String, Callable] = {}
var at := ""
var down := false
var problem := ""  # refuses the next thing with this line


func _init() -> void:
	state = _read("core")
	for part: String in ["work", "build", "market", "granary", "certificates", "board", "lodge", "watch", "voyages", "guilds", "runes", "upkeep", "rentals", "night", "daycare", "taxes", "land", "insurance"]:
		state[part] = _read(part)


func _read(name: String) -> Dictionary:
	var path := "res://tests/samples/%s.json" % name
	return JSON.parse_string(FileAccess.get_file_as_string(path)) if FileAccess.file_exists(path) else {}


func open() -> void:
	pass


func place() -> String:
	return at


func is_calm() -> bool:
	return OS.get_environment("FRONTIER_CALM") != ""


func address(path: String) -> String:
	return path


func go(url: String) -> void:
	went.append(url)


func reload() -> void:
	went.append("reload")


func copy(_text: String) -> void:
	pass


func ask(what: String, _rest := "", body := {}) -> Dictionary:
	asked.append({"what": what, "body": body})
	await (Engine.get_main_loop() as SceneTree).process_frame
	if down:
		return {"lost": true}
	if what == "act":
		if problem != "":
			var line := problem
			problem = ""
			return {"ok": false, "problem": line}
		var result: Dictionary = answers[body.do].call(body) if answers.has(body.do) else {}
		var answer := state.duplicate(true)
		answer.result = result
		return answer
	return state.duplicate(true)
