class_name GuildMap
extends Control
## The five regions as an island in small pixels. Each has the colour and the crest of the guild that holds it. Tap one for more.

signal picked(region: String)

const KEYS: Array[String] = ["berry", "timber", "crystal", "lodge", "harbour"]
## Where the middle of each region is, and at last the town between them.
const SPOTS: Array[Vector2] = [
	Vector2(0.25, 0.25), Vector2(0.75, 0.25), Vector2(0.79, 0.64), Vector2(0.21, 0.64), Vector2(0.5, 0.8), Vector2(0.5, 0.45),
]
const LAND: Array[Color] = [Color("5a9a55"), Color("3a7350"), Color("6a6390"), Color("a5855a"), Color("bfa468"), Color("c9b389")]
const PIXEL := 3
const HIGH := 94
const TOWN := 5
const SEA := -1
## What grows and stands in each region: pixels from the top left, each letter a colour of PAINT.
const PAINT := {
	"g": Color("3f7f45"), "G": Color("6dbb5e"), "r": Color("e8506a"), "t": Color("6b4a35"), "d": Color("1f4d3a"), "D": Color("2f7350"),
	"c": Color("8fd8f5"), "C": Color("e2f7ff"), "v": Color("6a8fd8"), "w": Color("e8d9b8"), "R": Color("b8503f"), "k": Color("3a2a35"),
	"y": Color("ffd36b"), "b": Color("7a5236"),
}
const STAMPS := [
	[".GG.", "GrGG", "GGrg", ".gg."],
	["..D..", ".DDd.", "DDDdd", ".Ddd.", "DDDdd", "..t.."],
	[".C..", ".Cc.", "CCcv", "Cccv", "ccvv"],
	["..R..", ".RRR.", "RRRRR", "wwwyw", "wkwww"],
	["bbbbbb", "k....k"],
	["..R..", ".RRR.", "RRRRR", "wywww", "wwwkw"],
]

static var _noise: FastNoiseLite

var _regions: Array
var _wide := 0
## For each pixel the number of its region, or SEA.
var _areas := PackedInt32Array()
var _frames: Array[Texture2D] = []
var _frame := 0
var _waited := 0.0
var _pressed_at := Vector2.INF


func _init(regions: Array) -> void:
	_regions = regions
	custom_minimum_size.y = HIGH * PIXEL
	size_flags_horizontal = SIZE_EXPAND_FILL
	mouse_filter = MOUSE_FILTER_PASS
	mouse_default_cursor_shape = CURSOR_POINTING_HAND
	texture_filter = TEXTURE_FILTER_NEAREST
	resized.connect(_paint)
	if _noise == null:
		_noise = FastNoiseLite.new()
		_noise.seed = 11
		_noise.frequency = 0.06


func _process(delta: float) -> void:
	_waited += delta
	if _waited > 0.9 and not Motion.calm:
		_waited = 0.0
		_frame = 1 - _frame
		queue_redraw()


## A tap, but not a finger that scrolls the page.
func _gui_input(event: InputEvent) -> void:
	if not event is InputEventMouseButton or event.button_index != MOUSE_BUTTON_LEFT:
		return
	if event.pressed:
		_pressed_at = event.global_position
	elif _pressed_at.distance_to(event.global_position) < 12.0:
		var region := region_at(event.position)
		if region != "":
			Sfx.play("tap")
			picked.emit(region)


func region_at(point: Vector2) -> String:
	var x := floori(point.x / PIXEL)
	var y := floori(point.y / PIXEL)
	if x < 0 or y < 0 or x >= _wide or y >= HIGH:
		return ""
	var area := _areas[y * _wide + x]
	return KEYS[area] if area != SEA and area != TOWN else ""


func _region(area: int) -> Dictionary:
	for one: Dictionary in _regions:
		if area < TOWN and one.key == KEYS[area]:
			return one
	return {}


func _paint() -> void:
	var wide := floori(size.x / PIXEL)
	if wide < 20 or wide == _wide:
		return
	_wide = wide
	_areas.resize(wide * HIGH)
	for y in HIGH:
		for x in wide:
			_areas[y * wide + x] = _area_of(x, y)
	_frames = [_draw_land(0), _draw_land(1)]
	queue_redraw()


func _area_of(x: int, y: int) -> int:
	var at := Vector2(float(x) / _wide, float(y) / HIGH)
	var rough := _noise.get_noise_2d(x * 1.6, y * 1.6)
	var away := (at - Vector2(0.5, 0.5)).abs() * 2.0
	if pow(away.x, 4.0) + pow(away.y, 4.0) + rough * 0.3 > 0.84:
		return SEA
	var nearest := 0
	var best := INF
	var bent := at + Vector2(rough, _noise.get_noise_2d(x * 1.6 + 300.0, y * 1.6)) * 0.07
	for i in SPOTS.size():
		var far := (bent - SPOTS[i]).length() * (1.75 if i == TOWN else 1.0)
		if far < best:
			best = far
			nearest = i
	return nearest


func _area(x: int, y: int) -> int:
	return _areas[y * _wide + x] if x >= 0 and y >= 0 and x < _wide and y < HIGH else SEA


func _draw_land(frame: int) -> Texture2D:
	var image := Image.create_empty(_wide, HIGH, false, Image.FORMAT_RGBA8)
	var tints: Array[Color] = []
	for area in SPOTS.size():
		var holder: Variant = _region(area).get("holder")
		tints.append(GuildLook.colour(holder) if holder is Dictionary else Color.TRANSPARENT)
	for y in HIGH:
		for x in _wide:
			image.set_pixel(x, y, _pixel(x, y, tints, frame))
	_plant(image)
	return ImageTexture.create_from_image(image)


func _pixel(x: int, y: int, tints: Array[Color], frame: int) -> Color:
	var area := _area(x, y)
	if area == SEA:
		if _area(x, y - 1) != SEA:
			return Color("6b5a4a")  # the edge of the island
		for by: int in ([1, 2] if frame == 0 else [1, 2, 3]):
			if _area(x, y - by - 1) != SEA or _area(x - by, y) != SEA or _area(x + by, y) != SEA or _area(x, y + by) != SEA:
				return Color("8fd0e0") if by > 1 else Color("4f93b8")
		var wave := posmod(x + (y / 5) * 7 + frame * 2, 17) < 4 and y % 5 == 2
		return Color("4a86b5") if wave else Color("2f5f95") if y % 2 == 0 else Color("2c5a90")
	var near := 9
	for by: int in [1, 2]:
		for other: int in [_area(x - by, y), _area(x + by, y), _area(x, y - by), _area(x, y + by)]:
			if other != area:
				near = mini(near, by)
	# Between two regions the dark line is only on one side.
	var is_edge := near == 1 and (_area(x + 1, y) != area or _area(x, y + 1) != area or _area(x - 1, y) == SEA or _area(x, y - 1) == SEA)
	var ground := LAND[area].lightened(0.06) if _noise.get_noise_2d(x * 3.0, y * 5.0) > 0.12 else LAND[area]
	if (x * 7 + y * 13) % 23 == 0:
		ground = ground.darkened(0.12)
	var tint := tints[area]
	if is_edge:
		return Color("2a2038")
	if tint.a > 0.0:
		return tint.lightened(0.15) if near <= 2 else ground.lerp(tint, 0.38)
	return ground


## Bushes, trees, crystals and houses, away from the borders and from where the crests and names are.
func _plant(image: Image) -> void:
	var dice := RandomNumberGenerator.new()
	dice.seed = 5
	var taken: Array[Vector2] = []
	for i in 900:
		var x := dice.randi_range(2, _wide - 9)
		var y := dice.randi_range(2, HIGH - 9)
		var area := _area(x, y)
		if area == SEA:
			continue
		var stamp: Array = STAMPS[area]
		var free := true
		for corner: Vector2i in [Vector2i(-2, -2), Vector2i(7, -2), Vector2i(-2, 7), Vector2i(7, 7)]:
			free = free and _area(x + corner.x, y + corner.y) == area
		for other in taken:
			free = free and (absf(other.x - x) > 6.0 or absf(other.y - y) > 6.0)
		var middle := SPOTS[area] * Vector2(_wide, HIGH)
		if area != TOWN:
			free = free and (absf(x + 2.5 - middle.x) > 16.0 or absf(y + 1.0 - middle.y) > 13.0)
		if not free:
			continue
		taken.append(Vector2(x, y))
		for line in stamp.size():
			for n in (stamp[line] as String).length():
				var letter: String = stamp[line][n]
				if PAINT.has(letter):
					image.set_pixel(x + n, y + line, PAINT[letter])


func _draw() -> void:
	if _frames.is_empty():
		return
	draw_texture_rect(_frames[_frame], Rect2(0, 0, _wide * PIXEL, HIGH * PIXEL), false)
	for area in TOWN:
		var region := _region(area)
		if region.is_empty():
			continue
		var at := (SPOTS[area] * Vector2(_wide, HIGH) * PIXEL).floor()
		var holder: Variant = region.get("holder")
		var is_held: bool = holder is Dictionary and not holder.has_ended
		var crest := Art.sprite("crest_%d" % int(holder.crest)) if is_held else Art.sprite("flag")
		draw_texture_rect(crest, Rect2(at + Vector2(-18, -36), Vector2(36, 36)), false, Color.WHITE if is_held else Color(1, 1, 1, 0.75))
		if Money.to_sats(region.mine) > 0:
			draw_texture_rect(Art.sprite("banner"), Rect2(at + Vector2(16, -30), Vector2(26, 26)), false)
		_write(region.name, at + Vector2(0, 11), 12, UiTheme.TEXT)
		_write(str(holder.name) if is_held else "Free", at + Vector2(0, 24), 11, GuildLook.colour(holder).lightened(0.45) if is_held else UiTheme.GOLD)


func _write(text: String, at: Vector2, font_size: int, color: Color) -> void:
	var font := UiTheme.bold()
	var most := size.x * 0.31
	while text.length() > 3 and font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x > most:
		text = text.trim_suffix("...").left(-1).strip_edges() + "..."
	var from := at - Vector2(font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size).x / 2.0, 0)
	draw_string_outline(font, from, text, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size, 6, UiTheme.NIGHT)
	draw_string(font, from, text, HORIZONTAL_ALIGNMENT_LEFT, -1, font_size, color)
