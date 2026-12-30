extends Node
## Autoload "Casino": what the site told about this casino, and the way to ask it for more.
## Nothing here decides anything. It asks, waits and remembers.

signal floor_changed
signal money_changed

const FIRST := ["misty", "sleepy", "golden", "quiet", "mossy", "silver", "brave", "gentle", "dusky", "velvet", "merry", "starry"]
const SECOND := ["lantern", "garden", "moon", "petal", "river", "acorn", "comet", "feather", "pebble", "willow", "ember", "clover"]

var site: Site
## The answer of api/floor/, or {} until it came.
var floor := {}
## What the player can see of their chips now. A running round is not in it, so that nothing tells the result too early.
var balance := 0: set = _set_balance
var _notes := ConfigFile.new()
var _picture := ""
var quib_picture: Texture2D


func _ready() -> void:
	_notes.load(_path())
	if site == null:
		site = Site.new() if OS.has_feature("web") else (load("res://tests/stand_in_site.gd") as GDScript).new()
	site.open()
	Motion.calm = site.is_calm()


## Fetches how the casino stands. Returns "" or what went wrong.
func fetch() -> String:
	var got: Dictionary = await site.ask("floor")
	if got.has("gone"):
		return got.gone
	if not got.has("games"):
		return "The site can't be reached right now. Your chips and your rounds are kept there."
	floor = got
	balance = Money.to_sats(floor.balance)
	_fetch_picture()
	floor_changed.emit()
	return ""


func game(id: String) -> Dictionary:
	for one: Dictionary in floor.get("games", []):
		if one.id == id:
			return one
	return {}


func coin() -> String:
	return floor.get("coin", "")


func go(where: String) -> void:
	var url: String = floor.get("urls", {}).get(where, "")
	if url != "":
		site.go(url)


## The first adult question. True once the site remembers the answer.
func confirm_adult() -> bool:
	var got: Dictionary = await site.ask("adult", "", {"yes": true})
	if got.get("ok") == true:
		floor.is_adult = true
	return floor.get("is_adult") == true


func random_word() -> String:
	return "%s-%s-%d" % [FIRST.pick_random(), SECOND.pick_random(), randi_range(1000, 9999)]


func recall(key: String, otherwise: Variant = "") -> Variant:
	return _notes.get_value("casino", key, otherwise)


func remember(key: String, value: Variant) -> void:
	_notes.set_value("casino", key, value)
	_notes.save(_path())


func _set_balance(sats: int) -> void:
	balance = maxi(0, sats)
	money_changed.emit()


## The quib that sits with the player, as the site draws it.
func _fetch_picture() -> void:
	var quib: Variant = floor.get("quib")
	var url: String = quib.quib.picture if quib is Dictionary and quib.quib is Dictionary else ""
	if url == _picture:
		return
	_picture = url
	quib_picture = null
	if url == "" or not OS.has_feature("web"):
		return
	var request := HTTPRequest.new()
	add_child(request)
	request.request_completed.connect(func(_result: int, code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
		request.queue_free()
		var image := Image.new()
		if code == 200 and url == _picture and image.load_png_from_buffer(body) == OK:
			image.generate_mipmaps()
			quib_picture = ImageTexture.create_from_image(image)
			floor_changed.emit())
	request.request(site.address(url))


func _path() -> String:
	var custom := OS.get_environment("LUCKY_SAVE")
	return custom if custom != "" else "user://casino.cfg"
