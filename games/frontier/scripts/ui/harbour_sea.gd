class_name HarbourSea
extends Control
## The sea at dusk: ships wait at the pier, sail to where they are going and come home again. Drawn in large pixels.

signal picked(ship: Dictionary)

const PIXEL := 3.0
const HIGH := 190.0
## Where each route lies: how far to the right, how far down, and how large a ship is there.
const LANES := {"near": [0.56, 0.86, 46.0], "misty": [0.76, 0.68, 38.0], "reef": [0.92, 0.53, 30.0]}
const LAND := {"near": Color("2f6b5c"), "misty": Color("4a4a7d"), "reef": Color("6b4560")}
const NAMES := {"near": "Near Isles", "misty": "Misty Deep", "reef": "Far Reef"}

var _waiting: Array = []
var _sailing: Array = []
var _time := 0.0
var _step := 0


func _init() -> void:
	custom_minimum_size.y = HIGH
	size_flags_horizontal = SIZE_EXPAND_FILL
	mouse_filter = MOUSE_FILTER_PASS
	clip_contents = true
	texture_filter = TEXTURE_FILTER_LINEAR_WITH_MIPMAPS


func show_ships(waiting: Array, sailing: Array) -> void:
	_waiting = waiting.slice(0, 3)
	_sailing = sailing.slice(0, 8)
	queue_redraw()


func _process(delta: float) -> void:
	_time += delta
	if _time < 0.16:
		return
	_time = 0.0
	if not Motion.calm:
		_step += 1
	queue_redraw()


func _draw() -> void:
	draw_sky(self, _step)
	for route: String in LANES:
		_island(route)
	draw_water(self, _step)
	for route: String in LANES:
		_name(route)
	# Far away first, so that near ships are in front.
	for route: String in ["reef", "misty", "near"]:
		for ship: Dictionary in _sailing:
			if ship.route == route:
				_ship(ship)
	draw_texture_rect(Art.sprite("harbour"), Rect2(-6, HIGH - 112, 104, 104), false)
	for ship: Dictionary in _waiting:
		_ship(ship)


static func draw_sky(on: Control, step: int) -> void:
	var colors := [Color("1a1740"), Color("2a2057"), Color("47306f"), Color("7a4a80"), Color("c47a86")]
	var horizon := on.size.y * 0.42
	for i in colors.size():
		on.draw_rect(Rect2(0, floorf(horizon * i / colors.size()), on.size.x, ceilf(horizon / colors.size()) + 1), colors[i])
	for i in 22:
		var at := Vector2(fposmod(i * 137.508, 100.0) / 100.0 * on.size.x, fposmod(i * 61.803, 100.0) / 100.0 * horizon * 0.62)
		on.draw_rect(Rect2(at.snappedf(PIXEL), Vector2.ONE * PIXEL * (0.67 if i % 5 else 1.0)), Color(UiTheme.TEXT, 0.25 + 0.5 * float((i + step / 6) % 4 == 0)))
	# The moon, in rows of pixels.
	var middle := Vector2(on.size.x * 0.36, horizon * 0.42).snappedf(PIXEL)
	for row in range(-4, 5):
		var half: int = [1, 3, 4, 4, 4, 4, 4, 3, 1][row + 4]
		on.draw_rect(Rect2(middle.x - half * PIXEL, middle.y + row * PIXEL, half * 2 * PIXEL, PIXEL), Color("ffe9b8"))
	on.draw_rect(Rect2(middle + Vector2(-2, -1) * PIXEL, Vector2(2, 2) * PIXEL), Color("ecd09a"))


static func draw_water(on: Control, step: int) -> void:
	var horizon := floorf(on.size.y * 0.42)
	var colors := [Color("3f5f9a"), Color("34528d"), Color("2b467f"), Color("243b70"), Color("1d3062")]
	var top := horizon
	for i in colors.size():
		var high := ceilf((on.size.y - horizon) * (0.08 + i * 0.06) / 1.0)
		on.draw_rect(Rect2(0, top, on.size.x, on.size.y - top), colors[i])
		top += high
	# Short waves that drift, larger and faster close by.
	for i in 46:
		var depth := fposmod(i * 0.618034, 1.0)
		var y := horizon + 4 + depth * (on.size.y - horizon - 8)
		var x := fposmod(i * 97.3 + step * (0.5 + depth * 1.6), on.size.x + 40.0) - 20.0
		var wide := roundf(2 + depth * 5) * PIXEL
		on.draw_rect(Rect2(Vector2(x, y).snappedf(PIXEL), Vector2(wide, PIXEL)), Color(UiTheme.TIDE if i % 3 else UiTheme.TEXT, 0.16 + depth * 0.18))
	# The path of the moon.
	for i in 9:
		var wide := (3 + (i * 5 + step / 2) % 4) * PIXEL
		on.draw_rect(Rect2(Vector2(on.size.x * 0.36 - wide / 2.0, horizon + 4 + i * 11).snappedf(PIXEL), Vector2(wide, PIXEL)), Color("ffe9b8", 0.34 - i * 0.03))


func _island(route: String) -> void:
	var at := _end(route)
	var rows: Array = {"near": [2, 5, 7, 9], "misty": [1, 2, 4, 5, 8], "reef": [1, 1, 3, 3, 6]}[route]
	var pixel: float = PIXEL * (LANES[route][2] / 38.0)
	for i in rows.size():
		draw_rect(Rect2(at.x - rows[i] * pixel, at.y - (rows.size() - i) * pixel * 2, rows[i] * 2 * pixel, pixel * 2 + 1), (LAND[route] as Color).lightened(0.22 - 0.05 * i))


## Islands stand in the water, so their lower part and their name are drawn over it.
func _name(route: String) -> void:
	_island(route)
	var at := _end(route)
	if route == "misty":
		for i in 4:
			var drift := sin((_step + i * 9) * 0.06) * 8.0
			draw_rect(Rect2(Vector2(at.x - 34 + i * 7 + drift, at.y - 16 + i * 5).snappedf(PIXEL), Vector2(46, PIXEL * 1.0)), Color(UiTheme.TEXT, 0.3))
	var font := ThemeDB.fallback_font
	var wide := font.get_string_size(NAMES[route], HORIZONTAL_ALIGNMENT_LEFT, -1, 10).x
	var left := minf(at.x - wide / 2.0, size.x - wide - 4.0)
	draw_string_outline(font, Vector2(left, at.y + 12), NAMES[route], HORIZONTAL_ALIGNMENT_LEFT, -1, 10, 4, Color("1d3062"))
	draw_string(font, Vector2(left, at.y + 12), NAMES[route], HORIZONTAL_ALIGNMENT_LEFT, -1, 10, UiTheme.TEXT)


func _end(route: String) -> Vector2:
	return Vector2(size.x * LANES[route][0], size.y * LANES[route][1])


## Where a ship is now, and whether it is on its way home.
func place_of(ship: Dictionary) -> Array:
	var waits := _waiting.find(ship)
	if waits >= 0:
		return [Vector2(104 + waits * 32, size.y - 20 + (waits % 2) * 6), false]
	var gone := clampf(1.0 - Town.left(ship.left) / maxf(ship.lasts, 1.0), 0.0, 1.0)
	var from := Vector2(100, size.y * lerpf(LANES[ship.route][1], 0.75, 0.4))
	return [from.lerp(_end(ship.route) - Vector2(LANES[ship.route][2] * 0.6, 0), 1.0 - absf(1.0 - 2.0 * gone)), gone > 0.5]


func _ship(ship: Dictionary) -> void:
	var found := place_of(ship)
	var px: float = 40.0 if ship.status == "gathering" else LANES[ship.route][2]
	var at: Vector2 = found[0] + Vector2(0, roundf(sin((_step + int(ship.id) * 7) * 0.35) * 1.5))
	draw_texture_rect(Art.sprite("ship"), Rect2(at.x - px / 2.0, at.y - px * 0.85, -px if found[1] else px, px), false)
	if ship.get("me") != null:
		draw_colored_polygon([Vector2(at.x - 5, at.y - px - 5), Vector2(at.x + 5, at.y - px - 5), Vector2(at.x, at.y - px + 1)], UiTheme.GOLD)


func _gui_input(event: InputEvent) -> void:
	if not (event is InputEventMouseButton and event.pressed and event.button_index == MOUSE_BUTTON_LEFT):
		return
	var best := {}
	var nearest := 34.0
	for ship: Dictionary in _waiting + _sailing:
		var away: float = (place_of(ship)[0] - Vector2(0, 14)).distance_to(event.position)
		if away < nearest:
			nearest = away
			best = ship
	if not best.is_empty():
		picked.emit(best)
