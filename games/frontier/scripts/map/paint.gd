class_name MapPaint
extends RefCounted
## What the layers of the map share: the pictures in art/map, small soft lights, and the colours of the hour.

## Top of the sky, foot of the sky, the hills, and the light on the ground.
const NIGHT: Array[Color] = [Color("0b0d2a"), Color("2f3278"), Color("3a3f86"), Color("7079bd")]
const DAWN: Array[Color] = [Color("35407f"), Color("f0a58c"), Color("8a74ab"), Color("d8b7c4")]
const DAY: Array[Color] = [Color("3b78cf"), Color("b4e4f7"), Color("86b4dc"), Color("fbf8f0")]
const DUSK: Array[Color] = [Color("2c2560"), Color("e97f6d"), Color("76508a"), Color("d79fa6")]
const STORM: Array[Color] = [Color("1b2138"), Color("48536c"), Color("3d4a64"), Color("76859f")]
const BAYER: Array[int] = [0, 8, 2, 10, 12, 4, 14, 6, 3, 11, 1, 9, 15, 7, 13, 5]
## Keeps every edge of the small pictures sharp, whatever size they are drawn at. Large pictures are left as they are.
const SHARP := "shader_type canvas_item;
varying vec4 tint;
void vertex() { tint = COLOR; }
void fragment() {
	vec2 cells = 1.0 / TEXTURE_PIXEL_SIZE;
	vec2 at = UV * cells;
	vec2 wide = max(fwidth(at), vec2(0.0001));
	vec2 seam = floor(at + 0.5);
	vec2 sharp = (seam + clamp((at - seam) / wide, -0.5, 0.5)) / cells;
	COLOR = texture(TEXTURE, wide.x < 1.0 ? sharp : UV) * tint;
}"

static var _made: Dictionary[String, Texture2D] = {}
static var _sharp: ShaderMaterial


static func sharp() -> ShaderMaterial:
	if _sharp == null:
		_sharp = ShaderMaterial.new()
		_sharp.shader = Shader.new()
		_sharp.shader.code = SHARP
	return _sharp


static func has(name: String) -> bool:
	return ResourceLoader.exists("res://art/map/%s.png" % name)


static func picture(name: String) -> Texture2D:
	if not _made.has(name):
		_made[name] = load("res://art/map/%s.png" % name)
	return _made[name]


## A round light, or the shadow under a quib, in steps like everything else. White, so that it can be tinted.
static func disc(name: String) -> Texture2D:
	if not _made.has(name):
		match name:
			"halo":
				_made[name] = _texture(41, 41, func(x: int, y: int) -> Color:
					var near := 1.0 - Vector2(x - 20, y - 20).length() / 20.5
					return Color(1, 1, 1, stepped(pow(maxf(near, 0.0), 1.5), x, y, 8.0)))
			"moon":
				_made[name] = _texture(15, 15, func(x: int, y: int) -> Color:
					if Vector2(x - 7, y - 7).length() > 7.3:
						return Color.TRANSPARENT
					var pit := Vector2(x - 5, y - 5).length() < 1.7 or Vector2(x - 9, y - 9).length() < 2.2 or Vector2(x - 10, y - 4).length() < 1.2
					return Color(0.74, 0.78, 0.92) if pit else (Color.WHITE if x + y < 15 else Color(0.87, 0.9, 0.98)))
			"sun":
				_made[name] = _texture(17, 17, func(x: int, y: int) -> Color:
					return Color.WHITE if Vector2(x - 8, y - 8).length() <= 8.3 else Color.TRANSPARENT)
			"shadow":
				_made[name] = _texture(18, 5, func(x: int, y: int) -> Color:
					return Color.WHITE if Vector2((x - 8.5) / 9.0, (y - 2.0) / 2.5).length() <= 1.0 else Color.TRANSPARENT)
			"sky":
				_made[name] = _texture(4, 96, func(x: int, y: int) -> Color:
					return Color(1, 1, 1, stepped(pow(y / 95.0, 1.3), x, y, 11.0)))
	return _made[name]


static func _texture(w: int, h: int, paint: Callable) -> Texture2D:
	var image := Image.create_empty(w, h, false, Image.FORMAT_RGBA8)
	for y in h:
		for x in w:
			image.set_pixel(x, y, paint.call(x, y))
	return ImageTexture.create_from_image(image)


## `v` in whole steps, with a checkered mix between two of them.
static func stepped(v: float, x: int, y: int, steps: float) -> float:
	var threshold := (BAYER[(y % 4) * 4 + x % 4] + 0.5) / 16.0
	return clampf(floorf(v * steps + threshold) / steps, 0.0, 1.0)


## 0 at night, 1 around midday.
static func daylight(hour: float) -> float:
	return smoothstep(5.0, 8.5, hour) * (1.0 - smoothstep(17.0, 21.5, hour))


## The four colours of an hour. gloom: 0 without a storm, up to 1.
static func tones(hour: float, gloom := 0.0) -> Array[Color]:
	var day := daylight(hour)
	var edge := 1.0 - absf(day * 2.0 - 1.0)
	var glow := DAWN if hour < 13.0 else DUSK
	var found: Array[Color] = []
	for i in NIGHT.size():
		found.append(NIGHT[i].lerp(DAY[i], day).lerp(glow[i], edge * 0.9).lerp(STORM[i], gloom * 0.85))
	return found


## How bright lamps and windows are.
static func lamplight(hour: float, gloom := 0.0) -> float:
	return clampf(1.0 - daylight(hour) * 1.25 + gloom * 0.7, 0.0, 1.0)


static func chance(x: float, y: float) -> float:
	return fposmod(sin(x * 12.9898 + y * 78.233) * 43758.5453, 1.0)
