extends Node
## Autoload "Town": what the site last said about the town, and the way to do something in it.
## Nothing here decides anything. It asks, waits and remembers.

## The state is new. Every screen draws itself again from Town.state.
signal changed
## A sentence for the player, shown for a moment. is_good: something worked.
signal told(text: String, is_good: bool)

## How much of what the last thing earned went to loans, for whoever tells about it.
var to_loans := ""

const UNITS: Array[String] = ["coin", "berry", "timber", "crystal", "evr"]  # what a player can have
const GOODS: Array[String] = ["berry", "timber", "crystal"]
const LOOK_AGAIN := 20.0
const TRIES := 3

var site: Site
## The answer of api/state/, or {} until it came. See Tome/Frontier/play.py.
var state := {}
var busy := false
var _came_at := 0.0
var _notes := ConfigFile.new()
var _pictures: Dictionary[int, Texture2D] = {}
var _asked: Dictionary[int, bool] = {}


func _ready() -> void:
	_notes.load(_path())
	if site == null:
		site = Site.new() if OS.has_feature("web") else (load("res://tests/stand_in_site.gd") as GDScript).new()
	site.open()
	Motion.calm = site.is_calm()


## Seconds that are left of a time in the state, as it is now. null stays null.
func left(seconds: Variant) -> Variant:
	return null if seconds == null else maxf(0.0, float(seconds) - since())


## Seconds since the state came.
func since() -> float:
	return Time.get_ticks_msec() / 1000.0 - _came_at


func me() -> Dictionary:
	return state.me if state.get("me") is Dictionary else {}


## Whether players start here with a quib that they raised to maturity (hire.py). New towns always do: every quib in town is a player's.
func starts_grown() -> bool:
	return bool(state.get("hire", {}).get("start_grown", false))


## Whether the player can do things in town. Where they start with a grown quib, only once one of theirs has arrived.
func has_started() -> bool:
	return not me().is_empty() and bool(state.get("hire", {}).get("started", true))


## What the player has of a unit, in satoshis.
func has(unit: String) -> int:
	return Money.to_sats(me().get("purse", {}).get(unit, "0"))


func name_of(unit: String) -> String:
	return state.get("wares", {}).get(unit, {}).get("name", unit.capitalize())


## The quibs in town, as residents.show() describes them. Only idle ones if asked.
## The quibs of the player in town. Not quiblings, which the daycare shows: they can't work until they are grown.
func quibs(only_idle := false) -> Array:
	return me().get("residents", []).filter(func(one: Dictionary) -> bool:
		return one.status == "here" and not one.get("young", false) and (not only_idle or one.job == "" and one.hold != "for_sale"))


func quib(id: int) -> Dictionary:
	for one: Dictionary in me().get("residents", []):
		if int(one.id) == id:
			return one
	return {}


## Its own picture, or a plain one until that has come. `changed` follows once it did.
func picture(one: Dictionary) -> Texture2D:
	var id := int(one.id)
	if _pictures.has(id):
		return _pictures[id]
	if one.get("picture", "") != "" and not _asked.has(id) and OS.has_feature("web"):
		_asked[id] = true
		_fetch_picture(id, one.picture)
	return Art.sprite(one.form)


## Fetches the town. Returns "" or what went wrong.
func fetch() -> String:
	var got: Dictionary = await site.ask("state")
	if got.has("gone"):
		return got.gone
	if not got.has("wares"):
		return "The town can't be reached right now. Everything you have there is safe."
	_take(got)
	return ""


## Does one thing, such as Town.do("gather", {"resident": 3}). Returns the `result` of the site, or {} when it did not happen: then
## the player has already been told why. Always check has("done") or a key that you know, because {} is also falsy.
func do(what: String, data := {}) -> Dictionary:
	if busy:
		return {}
	busy = true
	var body := data.duplicate()
	body["do"] = what
	body["key"] = "%x-%x" % [randi(), Time.get_ticks_usec()]
	var got := {}
	for i in TRIES:
		got = await site.ask("act", "", body)
		if not got.has("lost"):
			break
	busy = false
	if got.has("wares"):
		_take(got)
		var result: Dictionary = got.get("result", {})
		result["done"] = true
		to_loans = result.get("to_loans", "")
		return result
	told.emit(got.get("problem", got.get("gone", "The town can't be reached right now. Look again in a moment.")), false)
	Sfx.play("refuse")
	return {}


func recall(key: String, otherwise: Variant = "") -> Variant:
	return _notes.get_value("town", key, otherwise)


func remember(key: String, value: Variant) -> void:
	_notes.set_value("town", key, value)
	_notes.save(_path())


## "2 h 5 min", "4 min" or "12 s"
static func duration(seconds: float) -> String:
	var s := ceili(seconds)
	if s < 60:
		return "%d s" % s
	@warning_ignore_start("integer_division")
	if s < 3600:
		return "%d min" % (s / 60)
	if s < 86400:
		return "%d h %d min" % [s / 3600, s % 3600 / 60] if s % 3600 >= 60 else "%d h" % (s / 3600)
	return "%d d %d h" % [s / 86400, s % 86400 / 3600] if s % 86400 >= 3600 else "%d d" % (s / 86400)


func _take(got: Dictionary) -> void:
	state = got
	_came_at = Time.get_ticks_msec() / 1000.0
	changed.emit()


func _fetch_picture(id: int, url: String) -> void:
	var request := HTTPRequest.new()
	add_child(request)
	request.request_completed.connect(func(_result: int, code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
		request.queue_free()
		var image := Image.new()
		if code == 200 and image.load_png_from_buffer(body) == OK:
			_pictures[id] = Art.enlarged(image, 6)
			changed.emit())
	request.request(site.address(url))


func _path() -> String:
	var custom := OS.get_environment("FRONTIER_SAVE")
	return custom if custom != "" else "user://town.cfg"
