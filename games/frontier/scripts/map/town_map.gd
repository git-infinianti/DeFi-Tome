class_name TownMap
extends Control
## The village: where everything in the game is found, and what the player's quibs are doing right now. It fills any size.
## The still parts are pictures made by tools/draw_map.py. This draws what stands and moves on them, from back to front.

signal place_pressed(place: String)
signal quib_pressed(id: int)

const HOMES := {"berry": "meadow", "timber": "wood", "crystal": "caves"}
const NAMES := {
	"caves": "Caves", "tower": "Tower", "wood": "Wood", "lodge": "Lodge", "granary": "Savings", "guildhall": "Guild hall",
	"cabin": "Your cabin", "meadow": "Meadow", "harbour": "Harbour",
}
## What shines at night: x, y from the feet, and how far.
const WINDOWS := {
	"cabin": [Vector3(-8, -14, 0.8), Vector3(0, -26, 0.4)], "lodge": [Vector3(-17, -17, 0.7), Vector3(18, -17, 0.7)],
	"granary": [Vector3(0, -16, 0.7)], "tower": [Vector3(0, -52, 1.2)], "guildhall": [Vector3(-23, -24, 0.7), Vector3(23, -24, 0.7)],
	"harbour": [Vector3(-16, -41, 1.0)],
}
const FLASH_EVERY := 6.5
## Quibs that stand somewhere stand next to each other, seen from the feet of that place.
const STANDS := {
	"tower": Vector2(-22, 9), "lodge": Vector2(-20, 9), "market": Vector2(-22, 11), "meadow": Vector2(-22, 4), "wood": Vector2(-24, 10), "caves": Vector2(-20, 10),
}
const PACE := 1.0 / 30.0

## For pictures: the hour that is shown, or -1 for the one on the player's clock.
static var fixed_hour := -1.0

var hour := 19.0
var gloom := 0.0
var storm_is_on := false
var time := 0.0
var plan: Dictionary = MapSpots.TALL
var is_wide := false
var scale_of := 2.0
var walkers: Array[MapWalker] = []
var _origin := Vector2.ZERO
var _sky := MapSky.new(self)
var _glow := MapGlow.new(self)
var _labels := Control.new()
var _things: Array[Dictionary] = []
var _pressed := ""
var _wait := 0.0
var _has_cart := false


func _init() -> void:
	size_flags_vertical = SIZE_EXPAND_FILL
	size_flags_horizontal = SIZE_EXPAND_FILL
	clip_contents = true
	texture_filter = TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	material = MapPaint.sharp()
	_sky.show_behind_parent = true
	_labels.set_anchors_preset(PRESET_FULL_RECT)
	_labels.mouse_filter = MOUSE_FILTER_IGNORE
	for child: Control in [_sky, _glow, _labels]:
		add_child(child)
	resized.connect(_fit)


func _ready() -> void:
	refresh()


## From cells of the plan to the screen.
func at(cell: Vector2) -> Vector2:
	return _origin + cell * scale_of


## Takes over what is new in Town.state. Quibs that stroll stay where they are.
func refresh() -> void:
	_look_at_the_sky()
	_has_cart = false
	for one: Dictionary in Town.state.get("build", {}).get("buildings", []):
		_has_cart = _has_cart or one.get("what") == "cart" and int(one.get("level", 0)) > 0
	var before: Dictionary[int, MapWalker] = {}
	for walker in walkers:
		before[int(walker.one.id)] = walker
	walkers = []
	var standing := {}
	for one: Dictionary in Town.quibs():
		var walker: MapWalker = before.get(int(one.id), MapWalker.new())
		walker.one = one
		if _place_it(walker, standing):
			walkers.append(walker)
	_draw_labels()
	if Motion.calm:
		_make_room(1.0)
	_redraw()


## Where a quib is seen. False while it is away.
func _place_it(walker: MapWalker, standing: Dictionary) -> bool:
	var one := walker.one
	var where := ""
	walker.sign_over = ""
	if one.hold == "for_sale":
		where = "lodge"
		walker.sign_over = "lock"
	elif one.job in ["guard", "standing_down"]:
		where = "tower"
		walker.sign_over = "shield" if one.job == "guard" else ""
	elif one.job == "scout":
		where = "market"
		walker.sign_over = "spyglass"
	elif one.job == "shift":
		where = "market"
		walker.sign_over = "lantern"
	elif one.job == "nurse":
		where = "market"
		walker.sign_over = "bloom"
	elif one.job in ["gather", "salvage"]:
		if one.left == null or Town.left(one.left) > 0.0:
			return false
		walker.sign_over = one.get("doing", {}).get("good", "berry")
		where = HOMES.get(walker.sign_over, "meadow")
	elif one.job != "":
		return false
	elif one.hold == "rented":
		walker.sign_over = "key"
	if where == "":
		walker.stroll(plan, walkers.size())
		return true
	var number: int = standing.get(where, 0)
	standing[where] = number + 1
	var feet: Vector2 = plan.places.get(where, plan.places.stall_timber)
	walker.stand(feet + STANDS[where] + Vector2(number % 4 * 15, number / 4 * 5))
	return true


## The hour and the storm, in which everything is coloured.
func _look_at_the_sky() -> void:
	var now := Time.get_datetime_dict_from_system()
	hour = fixed_hour if fixed_hour >= 0.0 else now.hour + now.minute / 60.0
	var storm := StormBand.storm()
	storm_is_on = StormBand.is_on(storm)
	gloom = 1.0 if storm_is_on else (0.35 if not storm.is_empty() else 0.0)


func _fit() -> void:
	is_wide = size.x > size.y * 1.4
	plan = MapSpots.WIDE if is_wide else MapSpots.TALL
	var safe: Vector2 = plan.safe
	scale_of = maxf(minf(size.x / safe.x, size.y / safe.y), size.x / plan.full.x)
	# Whole steps look sharper, as long as there is room for them.
	if scale_of > 1.5:
		scale_of = maxf(snappedf(scale_of - 0.125, 0.25), size.x / plan.full.x)
	# What is left over is mostly sky.
	_origin = Vector2(size.x / 2.0, (size.y - safe.y * scale_of) * 0.72)
	_things = []
	for name: String in plan.places:
		_things.append({"name": name, "at": plan.places[name], "picture": name})
	for lamp: Vector2 in plan.lamps:
		_things.append({"name": "", "at": lamp, "picture": "lamp"})
	_things.append({"name": "harbour", "at": plan.ship, "picture": "ship"})
	for walker in walkers:
		walker.strolls = false
	refresh()


func _process(delta: float) -> void:
	_wait += delta
	if Motion.calm:
		if _wait > 30.0:
			_wait = 0.0
			refresh()
		return
	if _wait < PACE or not is_visible_in_tree():
		return
	var passed := minf(_wait, 0.2)
	_wait = 0.0
	if int(time / 5.0) != int((time + passed) / 5.0):
		var was := [snappedf(hour, 0.1), gloom]
		_look_at_the_sky()
		if was != [snappedf(hour, 0.1), gloom]:
			_sky.queue_redraw()
		for walker in walkers.duplicate():
			walker.one = Town.quib(int(walker.one.id))
	time += passed
	for walker in walkers:
		walker.step(passed, plan)
	_make_room(passed)
	queue_redraw()
	_glow.queue_redraw()


func _redraw() -> void:
	queue_redraw()
	_sky.queue_redraw()
	_glow.queue_redraw()


## How bright the sky is lit by lightning, from 0 to 1. Rare and never harsh.
func flash() -> float:
	if Motion.calm or not storm_is_on:
		return 0.0
	var t := fposmod(time, FLASH_EVERY)
	return maxf(0.0, 1.0 - t / 0.35) if t < 0.35 else 0.0


# --- Drawing ---------------------------------------------------------------

func _draw() -> void:
	if size.x < 1.0 or _things.is_empty():
		return
	var ground := MapPaint.tones(hour, gloom)[3]
	var light := ground.lerp(Color.WHITE, 0.22)
	_draw_clouds()
	_draw_water()
	var order: Array = []
	order.append_array(_things)
	order.append_array(walkers)
	order.sort_custom(func(a: Variant, b: Variant) -> bool: return a.at.y < b.at.y)
	var dark := MapPaint.lamplight(hour, gloom)
	for thing: Variant in order:
		if thing is MapWalker:
			_draw_quib(thing, light)
		else:
			_draw_thing(thing, light, dark)


func _draw_thing(thing: Dictionary, light: Color, dark: float) -> void:
	var texture := MapPaint.picture(thing.picture)
	var cells := texture.get_size()
	var feet: Vector2 = thing.at
	if thing.picture == "ship":
		feet += Vector2(sin(time * 0.12) * 5.0, sin(time * 1.4) * 1.2)
	var tint := light
	if _pressed != "" and _pressed == thing.name:
		tint = light.lightened(0.35) * 1.12
		tint.a = 1.0
	var box := Rect2(at(feet - Vector2(cells.x / 2.0, cells.y)), cells * scale_of)
	draw_texture_rect(texture, box, false, tint)
	if dark > 0.05 and MapPaint.has(thing.picture + "_lit"):
		draw_texture_rect(MapPaint.picture(thing.picture + "_lit"), box, false, Color(1, 1, 1, dark))
	if thing.picture == "cabin":
		if _has_cart:
			_draw_icon("cart", feet + Vector2(-31, -9), 22.0, light)
		_draw_smoke(feet + Vector2(13, -46))


func _draw_quib(walker: MapWalker, light: Color) -> void:
	var one := walker.one
	if one.is_empty():
		return
	var shadow := MapPaint.disc("shadow")
	var by := 1.0 - walker.lift * 0.06
	draw_texture_rect(shadow, Rect2(at(walker.at - Vector2(9 * by, 2.5)), Vector2(18 * by, 5) * scale_of), false, Color(0.03, 0.04, 0.14, 0.4))
	var texture := Town.picture(one)
	var side := 32.0 * scale_of
	var top := at(walker.at - Vector2(16, 27 + walker.lift))
	var tint := light.lerp(Color.WHITE, 0.45)
	if _pressed == "quib:%d" % int(one.id):
		tint = Color(1.25, 1.25, 1.25)
	if walker.looks_left:
		draw_set_transform(Vector2(top.x * 2.0 + side, 0), 0.0, Vector2(-1, 1))
	draw_texture_rect(texture, Rect2(top, Vector2(side, side)), false, tint)
	draw_set_transform(Vector2.ZERO)
	if walker.sign_over != "":
		var bob := 0.0 if Motion.calm else sin(time * 2.5 + walker.at.x) * 1.0
		_draw_icon(walker.sign_over, walker.at + Vector2(0, -31 - walker.lift + bob), 13.0, Color.WHITE)


func _draw_icon(name: String, middle: Vector2, cells: float, tint: Color) -> void:
	var side := cells * scale_of
	draw_texture_rect(Art.sprite(name), Rect2(at(middle) - Vector2.ONE * side / 2.0, Vector2.ONE * side), false, tint)


func _draw_clouds() -> void:
	var texture := MapPaint.picture("cloud")
	var cells := texture.get_size()
	var top := at(Vector2(0, plan.top)).y
	var tones := MapPaint.tones(hour, gloom)
	var wide := size.x + cells.x * scale_of * 3.0
	var count := 9 if storm_is_on else (6 if gloom > 0.0 else 3)
	for i in count:
		var by := 1.0 + float(i % 3) * 0.5 if gloom > 0.0 else 0.8 + i * 0.2
		var speed := (5.0 + i % 4 * 3.0) * (4.0 if storm_is_on else 1.0)
		var x := fposmod(MapPaint.chance(i, 21) * wide + time * speed, wide) - cells.x * scale_of * 1.5
		var y := (0.02 + 0.5 * MapPaint.chance(i, 22)) * maxf(top - 26.0 * scale_of, 10.0)
		var tint := tones[1].lerp(Color.WHITE, 0.35) if gloom == 0.0 else Color("59647f").darkened(0.12 * (i % 3))
		draw_texture_rect(texture, Rect2(Vector2(x, y).snapped(Vector2.ONE), cells * scale_of * by), false, Color(tint, 0.55 if gloom == 0.0 else 0.92))


func _draw_water() -> void:
	var sparks: Array = plan.sparks
	for i in sparks.size():
		var bright := sin(time * (0.8 + i % 5 * 0.2) + i * 2.4)
		if bright > 0.2:
			draw_rect(Rect2(at(sparks[i] + Vector2(sin(time * 0.5 + i) * 1.5, 0)), Vector2(3, 1) * scale_of), Color(0.85, 0.96, 1.0, (bright - 0.2) * 0.75))


func _draw_smoke(from: Vector2) -> void:
	for i in 4:
		var t := fposmod(time * 0.22 + i * 0.25, 1.0) if not Motion.calm else 0.2 + i * 0.2
		var drift := t * (14.0 if storm_is_on else 5.0)
		var px := 2.0 + t * 3.0
		draw_rect(Rect2(at(from + Vector2(drift + sin(t * 9.0 + i), -t * 18.0)), Vector2.ONE * px * scale_of), Color(0.85, 0.86, 0.95, 0.4 * (1.0 - t)))


# --- Names and weather -------------------------------------------------------

func _draw_labels() -> void:
	var signed := not Town.me().is_empty()
	var faded := {}
	for old: Control in _labels.get_children():
		faded[str(old.name)] = old.modulate.a
	UiTheme.clear(_labels)
	for name: String in plan.places:
		var text: String = NAMES.get(name, "")
		var icon := ""
		if name.begins_with("stall_"):
			text = Town.name_of(name.trim_prefix("stall_"))
		elif name == "cabin" and not signed:
			text = "Cabin"
		for good: String in HOMES:
			if HOMES[good] == name:
				icon = {"bloom": "bloom", "shortage": "shortage"}.get(Town.state.get("work", {}).get("weather", {}).get(good, {}).get("kind", ""), "")
		if text.length() > 14:
			text = text.left(13) + "…"
		var sign_of := PanelContainer.new()
		sign_of.mouse_filter = MOUSE_FILTER_IGNORE
		var style := UiTheme.box(Color(UiTheme.NIGHT, 0.8), Color(UiTheme.LINE_UP, 0.55), Color.TRANSPARENT, 0)
		style.set_corner_radius_all(4)
		style.content_margin_left = 6
		style.content_margin_right = 6
		sign_of.add_theme_stylebox_override("panel", style)
		var row := UiTheme.row(3)
		if icon != "":
			row.add_child(UiTheme.sprite(icon, 17))
		var word := UiTheme.word(text, 10 if scale_of < 1.9 else 12, UiTheme.TEXT, true)
		word.size_flags_vertical = SIZE_SHRINK_CENTER
		row.add_child(word)
		sign_of.add_child(row)
		sign_of.name = name
		sign_of.modulate.a = faded.get(name, 1.0)
		_labels.add_child(sign_of)
		var wide := sign_of.get_combined_minimum_size()
		sign_of.size = wide
		var foot := at(plan.places[name]) - Vector2(wide.x / 2.0, wide.y * 0.25)
		foot.x = clampf(foot.x, 2.0, maxf(2.0, size.x - wide.x - 2.0))
		foot.y = minf(foot.y, size.y - wide.y - 2.0)
		sign_of.position = foot.round()


## A name fades while a quib is in front of it.
func _make_room(passed: float) -> void:
	for sign_of: Control in _labels.get_children():
		var box := sign_of.get_rect().grow(-2.0)
		var is_covered := walkers.any(func(walker: MapWalker) -> bool:
			return Rect2(at(walker.at - Vector2(10, 22)), Vector2(20, 22) * scale_of).intersects(box))
		sign_of.modulate.a = move_toward(sign_of.modulate.a, 0.2 if is_covered else 1.0, passed * 4.0)


# --- Tapping -------------------------------------------------------------------

func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseMotion:
		mouse_default_cursor_shape = CURSOR_POINTING_HAND if what_is_at(event.position) != "" else CURSOR_ARROW
	if not event is InputEventMouseButton or event.button_index != MOUSE_BUTTON_LEFT:
		return
	var what := what_is_at(event.position)
	if event.pressed:
		_pressed = what
	else:
		if what != "" and what == _pressed:
			Sfx.play("tap")
			if what.begins_with("quib:"):
				quib_pressed.emit(what.trim_prefix("quib:").to_int())
			else:
				place_pressed.emit(what)
		_pressed = ""
	queue_redraw()


## The name of a place, "quib:7", or "". Quibs come first, because they are small.
func what_is_at(point: Vector2) -> String:
	var cell := (point - _origin) / scale_of
	var best := ""
	var near := maxf(13.0, 23.0 / scale_of)
	for walker in walkers:
		var away := (cell - walker.at + Vector2(0, 11)).length()
		if away < near:
			near = away
			best = "quib:%d" % int(walker.one.id)
	if best != "":
		return best
	# Buildings overlap a little. The one whose middle is nearest was meant.
	near = INF
	for thing in _things:
		if thing.name == "":
			continue
		var cells := MapPaint.picture(thing.picture).get_size()
		var box := Rect2(thing.at - Vector2(cells.x / 2.0, cells.y), cells + Vector2(0, 8))
		var away := cell.distance_to(box.get_center())
		if box.has_point(cell) and away < near:
			near = away
			best = thing.name
	return best
