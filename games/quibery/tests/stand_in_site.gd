extends Site
## Plays the part of the site where there is no browser: in the checks and in the Godot editor. The answers are real ones,
## recorded from the site in tests/site.json by `QUIBERY_RECORD=1 python manage.py test Quibery.tests.test_play.Record`.
## For each thing that is done, `answers` can hold a function (body) -> result that also changes `state`.

var samples: Dictionary
var state: Dictionary
var asked: Array[Dictionary] = []
var went: Array[String] = []
var answers: Dictionary[String, Callable] = {}
var at := ""
var down := false
var problem := ""  # refuses the next thing with this line


func _init() -> void:
	samples = JSON.parse_string(FileAccess.get_file_as_string("res://tests/site.json"))
	state = samples.playing.duplicate(true)


func open() -> void:
	pass


func place() -> String:
	return at


func is_calm() -> bool:
	return OS.get_environment("QUIBERY_CALM") != ""


func address(path: String) -> String:
	return path


func go(url: String) -> void:
	went.append(url)


func reload() -> void:
	went.append("reload")


func copy(_text: String) -> void:
	pass


func ask(what: String, _rest := "", body := {}) -> Dictionary:
	await Engine.get_main_loop().process_frame
	asked.append({"what": what, "body": body})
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
