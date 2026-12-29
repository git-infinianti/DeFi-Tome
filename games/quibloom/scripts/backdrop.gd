class_name Backdrop extends Control
## A quiet garden at night: sky, far hills, trees and a small rise with a lantern on it.
## The hour colours it and the pet's light lights the lantern. Always dark enough for text on top.
## The shapes are small textures made once per size. After that only tints and a few rects change.

const CELL: float = 4.0        # screen units per pixel of the scenery
const COUNT: int = 34          # drifting lights
const RISE: float = 52.0       # how far below the middle the ground starts, so a pet stands on it
const STEPS: float = 12.0      # shades between the top and the foot of the sky
const GROUND_ROWS: int = 44
const FAR_ROWS: int = 26
const TREE_ROWS: int = 34

## Sky top, sky foot, far hills, trees, ground tint.
const NIGHT: Array[Color] = [Color("070816"), Color("1b1f4c"), Color("1d2350"), Color("10143a"), Color("56649c")]
const DAWN: Array[Color] = [Color("14173a"), Color("5a3553"), Color("3b2a50"), Color("241c3e"), Color("947f9e")]
const DAY: Array[Color] = [Color("13244a"), Color("2f5474"), Color("24465f"), Color("183247"), Color("a5bcae")]
const DUSK: Array[Color] = [Color("120f30"), Color("633048"), Color("3d2347"), Color("231736"), Color("8c6c92")]

const BAYER: Array[int] = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5]
const LANTERN: Array[String] = [
	"...pp...", "..pppp..", ".pppppp.", ".p....p.", ".p....p.", ".p....p.", ".p....p.", ".pppppp.",
	"..pppp..", "...pq...", "...pq...", "...pq...", "...pq...", "...pq...", "..ppqq..",
]

var hour: float = 12.0: set = _set_hour
var light_on: bool = true: set = _set_light_on

## Where the lantern stands, in scenery pixels from the middle.
var lantern_at: int = -36
## Hides what could be mistaken for a spark while the mini-game is on.
var bare: bool = false:
	set(v):
		bare = v
		queue_redraw()

var _time: float = 0.0
var _wait: float = 0.0
var _lamp: float = 1.0   # eases towards light_on
var _seed: PackedFloat32Array = PackedFloat32Array()
var _made_for: Vector2i = Vector2i.ZERO
var _sky: Texture2D
var _stars: Texture2D
var _far: Texture2D
var _trees: Texture2D
var _ground: Texture2D
var _blooms: Array[Vector3] = []   # x, row and kind of each glowing flower

static var _shared: Dictionary = {}


func _init() -> void:
	mouse_filter = Control.MOUSE_FILTER_IGNORE
	texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	texture_repeat = CanvasItem.TEXTURE_REPEAT_ENABLED
	var rng: RandomNumberGenerator = RandomNumberGenerator.new()
	rng.seed = 7
	for i: int in COUNT * 4:
		_seed.append(rng.randf())


func _set_hour(v: float) -> void:
	hour = fposmod(v, 24.0)
	queue_redraw()


func _set_light_on(v: bool) -> void:
	light_on = v
	queue_redraw()


## 0 at night, 1 around midday, easing through dawn and dusk.
func daylight() -> float:
	return smoothstep(5.0, 9.0, hour) * (1.0 - smoothstep(18.0, 22.0, hour))


func _process(delta: float) -> void:
	_time += delta
	_lamp = move_toward(_lamp, 1.0 if light_on else 0.0, delta * 2.5)
	_wait -= delta
	if _wait <= 0.0 and is_visible_in_tree():
		_wait = 0.1
		queue_redraw()


# --- Drawing ---------------------------------------------------------------

func _draw() -> void:
	if size.x < 1.0 or size.y < 1.0:
		return
	_make()
	var day: float = daylight()
	var tones: Array[Color] = _tones(day)
	var dim: float = 0.55 + 0.45 * _lamp
	var ground_y: float = _ground_y()
	draw_rect(Rect2(Vector2.ZERO, size), _dark(tones[0], dim))
	_layer(_sky, 0.0, _dark(tones[1], dim), size.x)
	_layer(_stars, 0.0, Color(1, 1, 1, (1.0 - day) * (0.5 + 0.2 * dim)))
	if not bare:
		_draw_sun_and_moon(day, dim, ground_y)
	_layer(_far, ground_y - 15.0 * CELL, _dark(tones[2], dim))
	_layer(_trees, ground_y - 25.0 * CELL, _dark(tones[3], dim))
	var tint: Color = _dark(tones[4], dim)
	_layer(_ground, ground_y, tint)
	var below: float = ground_y + GROUND_ROWS * CELL
	if below < size.y:
		draw_rect(Rect2(0, below, size.x, size.y - below), _earth(GROUND_ROWS) * tint)
	if not bare:
		_draw_blooms(ground_y, day)
	if not bare:
		_draw_lantern(ground_y, dim)
	_draw_lights(day)


func _ground_y() -> float:
	return snappedf(size.y * 0.5 + RISE, CELL)


func _tones(day: float) -> Array[Color]:
	var edge: float = 1.0 - absf(day * 2.0 - 1.0)  # strongest at dawn and dusk
	var glow: Array[Color] = DAWN if hour < 13.0 else DUSK
	var out: Array[Color] = []
	for i: int in NIGHT.size():
		out.append(NIGHT[i].lerp(DAY[i], day).lerp(glow[i], edge * 0.85))
	return out


static func _dark(c: Color, k: float) -> Color:
	return Color(c.r * k, c.g * k, c.b * k)


## The whole texture in scenery pixels, or repeated up to `wide`.
func _layer(tex: Texture2D, y: float, tint: Color, wide: float = 0.0) -> void:
	var cells: Vector2 = tex.get_size()
	if wide > 0.0:
		cells.x = wide / CELL
	draw_texture_rect_region(tex, Rect2(Vector2(0, y), cells * CELL), Rect2(Vector2.ZERO, cells), tint)


## The moon crosses from 7 in the evening to 6 in the morning, a pale sun the rest of the day.
func _draw_sun_and_moon(day: float, dim: float, ground_y: float) -> void:
	var night: float = fposmod(hour - 18.5, 24.0) / 12.0
	if night < 1.0:
		var at: Vector2 = _arc(night, ground_y)
		var a: float = smoothstep(0.0, 0.12, night) * (1.0 - smoothstep(0.88, 1.0, night))
		_stamp("halo", at, Color(0.55, 0.65, 1.0, 0.30 * a))
		_stamp("moon", at, Color(0.80, 0.86, 1.0, 0.75 * a * dim))
	var noon: float = (hour - 6.0) / 13.0
	if noon > 0.0 and noon < 1.0:
		var at: Vector2 = _arc(noon, ground_y)
		var warm: Color = Color("ffc98f").lerp(Color("ffe7a0"), day)
		_stamp("halo", at, Color(warm, 0.26))
		_stamp("sun", at, Color(warm, 0.55 * dim))


func _arc(t: float, ground_y: float) -> Vector2:
	var high: float = sin(t * PI)
	return Vector2(size.x * lerpf(0.10, 0.90, t), ground_y - 50.0 - high * 130.0).snapped(Vector2.ONE * CELL)


func _stamp(what: String, at: Vector2, tint: Color) -> void:
	var tex: Texture2D = _disc(what)
	var side: Vector2 = tex.get_size() * CELL
	draw_texture_rect(tex, Rect2((at - side * 0.5).snapped(Vector2.ONE * CELL), side), false, tint)


## Flowers that keep a little light of their own, brighter after dark.
func _draw_blooms(ground_y: float, day: float) -> void:
	for i: int in _blooms.size():
		var b: Vector3 = _blooms[i]
		var c: Color = [Color("8fd0ff"), Color("ff9fd0"), Color("c3a4ff")][int(b.z)]
		var at: Vector2 = Vector2(b.x * CELL, ground_y + b.y * CELL)
		var a: float = (0.62 + 0.18 * sin(_time * 0.7 + float(i) * 1.9)) * (1.0 - 0.45 * day)
		draw_rect(Rect2(at + Vector2(0, CELL), Vector2(CELL, CELL * 2.0)), Color("2c5a5a"))
		draw_rect(Rect2(at - Vector2(CELL, CELL), Vector2.ONE * CELL * 3.0), Color(c, a * 0.16))
		draw_rect(Rect2(at - Vector2(CELL, 0), Vector2(CELL * 3.0, CELL)), Color(c, a * 0.8))
		draw_rect(Rect2(at - Vector2(0, CELL), Vector2.ONE * CELL), Color(c, a))


## Burns while the pet's light is on.
func _draw_lantern(ground_y: float, dim: float) -> void:
	var wide: int = int(size.x / CELL)
	var x: int = maxi(3, wide / 2 + lantern_at)
	var at: Vector2 = Vector2(x, _hill(x + 4, wide) - 12) * CELL + Vector2(0, ground_y)
	var flicker: float = 0.94 + 0.06 * sin(_time * 3.1) * sin(_time * 1.3)
	if _lamp > 0.0:
		_stamp("halo", at + Vector2(4, 5) * CELL, Color(1.0, 0.80, 0.45, 0.42 * _lamp * flicker))
	draw_rect(Rect2(at + Vector2(2, 3) * CELL, Vector2(4, 4) * CELL), Color("1b1c36").lerp(Color("ffc870"), _lamp * 0.85 * flicker))
	draw_rect(Rect2(at + Vector2(3, 4) * CELL, Vector2(2, 3) * CELL), Color("23253f").lerp(Color("fff0c0"), _lamp * flicker))
	draw_texture_rect(_lantern(), Rect2(at, Vector2(8, LANTERN.size()) * CELL), false, _dark(Color.WHITE, dim))


func _draw_lights(day: float) -> void:
	for i: int in COUNT:
		var a: float = _seed[i * 4]
		var b: float = _seed[i * 4 + 1]
		var depth: float = _seed[i * 4 + 2]
		var y: float = fposmod(b - _time * (0.003 + 0.010 * depth), 1.0) * size.y
		var x: float = a * size.x + sin(_time * 0.25 + b * 20.0) * 8.0
		var px: float = 4.0 if depth > 0.86 else (3.0 if depth > 0.45 else 2.0)
		var tint: Color = Color("ffdca0") if i % 3 == 0 else (Color("9fd4ff") if i % 3 == 1 else Color("c3a4ff"))
		var twinkle: float = 0.5 + 0.5 * sin(_time * (0.5 + _seed[i * 4 + 3]) + a * 30.0)
		tint.a = (0.16 + 0.55 * twinkle * (0.4 + 0.6 * depth)) * (1.0 - 0.35 * day) * (0.55 + 0.45 * _lamp)
		draw_rect(Rect2(snappedf(x, 2.0), snappedf(y, 2.0), px, px), tint)


# --- Making the scenery ------------------------------------------------------

func _make() -> void:
	var cells: Vector2i = Vector2i((size / CELL).ceil())
	if cells == _made_for:
		return
	_made_for = cells
	var foot: int = int(_ground_y() / CELL) + 6
	_sky = _texture(4, foot, func(x: int, y: int) -> Color:
		return Color(1, 1, 1, _stepped(pow(float(y) / float(foot), 1.4), x, y, STEPS)))
	_stars = _texture(cells.x, foot - 10, func(x: int, y: int) -> Color:
		var h: float = _chance(x, y)
		if h < 0.9945:
			return Color.TRANSPARENT
		return Color(0.86, 0.90, 1.0, 0.25 + 0.65 * _chance(y, x + 7)))
	_far = _texture(cells.x, FAR_ROWS, func(x: int, y: int) -> Color:
		return Color.WHITE if y >= _ridge(x - cells.x / 2) else Color.TRANSPARENT)
	_trees = _texture(cells.x, TREE_ROWS, func(x: int, y: int) -> Color:
		return Color.WHITE if _is_tree(x - cells.x / 2, y) else Color.TRANSPARENT)
	_ground = _texture(cells.x, GROUND_ROWS, func(x: int, y: int) -> Color:
		return _grass(x, y, cells.x))
	_blooms.clear()
	for spot: Vector3 in [Vector3(-30, 14, 0), Vector3(-39, 8, 1), Vector3(-22, 19, 2), Vector3(25, 17, 1),
			Vector3(33, 10, 0), Vector3(40, 15, 2), Vector3(-58, 12, 0), Vector3(-70, 17, 2), Vector3(56, 12, 1), Vector3(72, 16, 0)]:
		var x: int = cells.x / 2 + int(spot.x)
		if x > 1 and x < cells.x - 2:
			_blooms.append(Vector3(x, spot.y, spot.z))


static func _texture(w: int, h: int, paint: Callable) -> Texture2D:
	var img: Image = Image.create_empty(maxi(w, 1), maxi(h, 1), false, Image.FORMAT_RGBA8)
	for y: int in h:
		for x: int in w:
			img.set_pixel(x, y, paint.call(x, y))
	return ImageTexture.create_from_image(img)


static func _chance(x: int, y: int) -> float:
	return fposmod(sin(float(x) * 12.9898 + float(y) * 78.233) * 43758.5453, 1.0)


## `v` in whole steps, with a checkered mix between two steps.
static func _stepped(v: float, x: int, y: int, steps: float) -> float:
	var threshold: float = (float(BAYER[(y % 4) * 4 + x % 4]) + 0.5) / 16.0
	return clampf(floorf(v * steps + threshold) / steps, 0.0, 1.0)


## Top row of the far hills, `x` from the middle.
static func _ridge(x: int) -> float:
	return 8.0 + sin(float(x) * 0.075 + 1.0) * 5.0 + sin(float(x) * 0.19) * 1.6


## Round garden trees and thin cypresses, kept low behind the pet in the middle.
static func _is_tree(x: int, y: int) -> bool:
	if y >= 27 + int(sin(float(x) * 0.3) * 1.5):
		return true
	for t: Vector3 in [Vector3(-43, 9, 7), Vector3(-31, 17, 5), Vector3(-22, 21, 4), Vector3(24, 20, 4), Vector3(41, 11, 7),
			Vector3(-60, 14, 7), Vector3(-76, 10, 8), Vector3(61, 15, 6), Vector3(78, 10, 8), Vector3(-95, 14, 7), Vector3(97, 13, 7)]:
		var d: Vector2 = Vector2(float(x) - t.x, (float(y) - t.y) * 1.1)
		var bumpy: float = t.z + sin(atan2(d.y, d.x) * 5.0 + t.x) * 0.8
		if d.length() < bumpy or (absf(d.x) < 1.0 and float(y) > t.y):
			return true
	for c: Vector3 in [Vector3(32, 7, 2.6), Vector3(-37, 11, 2.2), Vector3(52, 8, 2.8), Vector3(-52, 9, 2.6), Vector3(-86, 7, 2.8), Vector3(88, 9, 2.6)]:
		var down: float = (float(y) - c.y) / 18.0
		if down >= 0.0 and absf(float(x) - c.x) < c.z * sin(clampf(down * 0.75 + 0.12, 0.0, 1.0) * PI):
			return true
	return false


## Rows from the top of the ground texture down to the grass: a low rise in the middle.
static func _hill(x: int, wide: int) -> int:
	var from_mid: float = absf(float(x) - float(wide) * 0.5) / 45.0
	return 3 + int(roundf(minf(from_mid * from_mid, 1.6) * 4.0 + sin(float(x) * 0.21) * 0.6))


static func _earth(row: int) -> Color:
	return Color("4d9a86").lerp(Color("1c2442"), clampf(float(row) / 34.0, 0.0, 1.0))


static func _grass(x: int, y: int, wide: int) -> Color:
	var top: int = _hill(x, wide)
	var blade: float = _chance(x, 3)
	if y < top:
		return Color("58ad8e") if y >= top - (2 if blade > 0.86 else (1 if blade > 0.55 else 0)) else Color.TRANSPARENT
	if y == top:
		return Color("7fd6a8") if blade < 0.8 else Color("9fe8bd")
	var deep: float = _stepped(clampf(float(y - top) / 34.0, 0.0, 1.0), x, y, 9.0)
	var c: Color = Color("4d9a86").lerp(Color("1c2442"), pow(deep, 0.7))
	# Small tufts further down.
	if y - top < 26 and _chance(x / 3, y / 2) > 0.94 and (x + y) % 2 == 0:
		c = c.lightened(0.16)
	return c


static func _disc(what: String) -> Texture2D:
	if not _shared.has(what):
		match what:
			"moon":
				_shared[what] = _texture(13, 13, func(x: int, y: int) -> Color:
					if Vector2(x - 6, y - 6).length() > 6.4:
						return Color.TRANSPARENT
					var pit: bool = Vector2(x - 4, y - 4).length() < 1.6 or Vector2(x - 8, y - 8).length() < 2.1 or Vector2(x - 9, y - 3).length() < 1.1
					return Color(0.72, 0.76, 0.90) if pit else (Color.WHITE if x + y < 13 else Color(0.86, 0.89, 0.97)))
			"sun":
				_shared[what] = _texture(13, 13, func(x: int, y: int) -> Color:
					return Color(1, 1, 1, 1) if Vector2(x - 6, y - 6).length() <= 6.4 else Color.TRANSPARENT)
			"halo":
				_shared[what] = _texture(41, 41, func(x: int, y: int) -> Color:
					var near: float = 1.0 - Vector2(x - 20, y - 20).length() / 20.5
					return Color(1, 1, 1, _stepped(pow(maxf(near, 0.0), 1.5), x, y, 7.0)) if near > 0.0 else Color.TRANSPARENT)
	return _shared[what]


static func _lantern() -> Texture2D:
	if not _shared.has("lantern"):
		_shared["lantern"] = _texture(8, LANTERN.size(), func(x: int, y: int) -> Color:
			match LANTERN[y][x]:
				"p": return Color("454a7c") if x < 4 else Color("343866")
				"q": return Color("282b52")
			return Color.TRANSPARENT)
	return _shared["lantern"]
