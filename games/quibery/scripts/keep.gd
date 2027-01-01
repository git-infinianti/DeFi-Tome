extends Node
## Autoload "Keep": what the site last said about the player's vault, and the way to do something in it.
## Nothing here decides anything. The site counts the work, finishes orders and works out the rank. This asks, waits and remembers.

## The state is new. Every screen draws itself again from Keep.state.
signal changed
## A sentence for the player, shown for a moment. is_good: something worked.
signal told(text: String, is_good: bool)

const TRIES := 3

var site: Site
## The answer of api/state/, or {} until it came. See Tome/Quibery/play.py.
var state := {}
var busy := false


func _ready() -> void:
	if site == null:
		site = Site.new() if OS.has_feature("web") else (load("res://tests/stand_in_site.gd") as GDScript).new()
	site.open()
	Motion.calm = site.is_calm()


func is_signed_in() -> bool:
	return bool(state.get("is_signed_in", false))


func link(name: String) -> String:
	return str(state.get("links", {}).get(name, ""))


func go(name: String) -> void:
	var url := link(name)
	if url != "":
		site.go(url)


func desk_name(desk: String) -> String:
	for one: Dictionary in state.get("desks", []):
		if one.id == desk:
			return one.name
	return desk.capitalize()


func clerk_at(desk: String) -> Dictionary:
	for one: Dictionary in state.get("clerks", []):
		if one.desk == desk:
			return one
	return {}


## Fetches the vault. Returns "" or what went wrong.
func fetch() -> String:
	var got: Dictionary = await site.ask("state")
	if got.has("gone"):
		return got.gone
	if not got.has("desks"):
		return str(got.get("problem", "The Quibery can't be reached right now. Everything in your wallet is safe."))
	_take(got)
	return ""


## Does one thing, such as Keep.do("take", {"order": "gap:7:2027-01-01"}). Returns the `result` of the site, or {} when it did not
## happen: then the player has already been told why.
func do(what: String, data := {}) -> Dictionary:
	if busy:
		return {}
	busy = true
	var body := data.duplicate()
	body["do"] = what
	# The same key again, if an answer got lost, so that nothing is done twice.
	body["key"] = "%x-%x" % [randi(), Time.get_ticks_usec()]
	var got := {}
	for i in TRIES:
		got = await site.ask("act", "", body)
		if not got.has("lost"):
			break
	busy = false
	if got.has("desks"):
		_take(got)
		var result: Dictionary = got.get("result", {})
		if str(result.get("words", "")) != "":
			told.emit(result.words, true)
		return result if not result.is_empty() else {"done": true}
	if got.has("lost"):
		told.emit("The site did not answer. Nothing changed that you can't see. Try again.", false)
	else:
		Sfx.play("refuse")
		told.emit(str(got.get("problem", got.get("gone", "That did not work."))), false)
	return {}


func _take(got: Dictionary) -> void:
	state = got
	changed.emit()
