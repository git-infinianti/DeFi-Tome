class_name Site
extends RefCounted
## The way to the site, which keeps the town and decides what happens in it. The page around the game (frame.html) does the
## talking. Without a browser, tests/stand_in_site.gd takes its place.

signal _answered(number: int, reply: Dictionary)
## The browser tab was shown or hidden.
signal shown(visible: bool)

var _page: JavaScriptObject
var _number := 0
var _on_answer := JavaScriptBridge.create_callback(_answer)  # kept here, or they would be freed
var _on_message := JavaScriptBridge.create_callback(_message)


func open() -> void:
	_page = JavaScriptBridge.get_interface("frontierSite")
	_page.open(_on_answer, _on_message)


## Asks one of the addresses in frame.html. body: {} only looks, anything else is sent. Returns what the site said,
## {gone: a sentence} when asking again is no use, or {lost: true} when nothing came back.
func ask(what: String, rest := "", body := {}) -> Dictionary:
	_number += 1
	var mine := _number
	_page.ask(mine, what, rest, "" if body.is_empty() else JSON.stringify(body))
	while true:
		var got: Array = await _answered
		if got[0] == mine:
			return got[1]
	return {}


## Where the page was opened at, such as "machine-3".
func place() -> String:
	return str(_page.at)


func is_calm() -> bool:
	return bool(_page.calm)


func address(path: String) -> String:
	return str(_page.origin) + path


## Leaves the game for another page of the site.
func go(url: String) -> void:
	_page.go(url)


func reload() -> void:
	_page.reload()


func copy(text: String) -> void:
	_page.copy(text)


func _answer(args: Array) -> void:
	var reply: Variant = JSON.parse_string(str(args[1]))
	_answered.emit(int(args[0]), reply if reply is Dictionary else {"lost": true})


func _message(args: Array) -> void:
	var message: Variant = JSON.parse_string(str(args[0]))
	if message is Dictionary and message.get("frontier") == "shown":
		shown.emit(message.get("visible") == true)
