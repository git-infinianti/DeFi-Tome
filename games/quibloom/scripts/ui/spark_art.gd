extends RefCounted
## Little pixel pictures for catch-the-spark. Each kind has its own outline, so
## colour is never the only clue. They are textures, which old phones draw fast.

const STAR: Array[String] = [
	"...o...",
	"...o...",
	"..###..",
	"oo#w#oo",
	"..###..",
	"...o...",
	"...o...",
]
## Bigger, with a hollow ring and eight rays.
const GOLD: Array[String] = [
	"......#......",
	"......#......",
	"..#..###..#..",
	"...#######...",
	"...##...##...",
	"..##..w..##..",
	"####.www.####",
	"..##..w..##..",
	"...##...##...",
	"...#######...",
	"..#..###..#..",
	"......#......",
	"......#......",
]
## A broken, flickering square.
const STATIC: Array = [
	[
		"##.###.##",
		"#.......#",
		"..##.##..",
		"#..###..#",
		"#...#...#",
		"#..###..#",
		"..##.##..",
		"#.......#",
		"##.###.##",
	], [
		".###.###.",
		"#.......#",
		"#.##.##.#",
		"...###...",
		"#...#...#",
		"...###...",
		"#.##.##.#",
		"#.......#",
		".###.###.",
	],
]
## What an ordinary spark looks like for each form. Only the golden spark is yellow.
const TINTS := {
	"minquib": [Color("ffe9d0"), Color("ffab8f"), Color("ff9ecb"), Color("a9c4ff")],
	"fernquib": [Color("e4ffc2"), Color("8fe08a"), Color("a9ecd0"), Color("ffc9a0")],
	"rosquib": [Color("ffdbe6"), Color("ff8fb0"), Color("e58fdc"), Color("ffc9a0")],
	"rillquib": [Color("d2fff6"), Color("6fe6d8"), Color("8fc4ff"), Color("c3a4ff")],
	"solquib": [Color("ffc9a0"), Color("ff9a6b"), Color("ff8a94"), Color("ffe0cc")],
	"lunquib": [Color("cdf5ff"), Color("6cc3ff"), Color("a9c4ff"), Color("86ecd2")],
	"dusquib": [Color("e3c4ff"), Color("b58cff"), Color("e58fdc"), Color("aab0ff")],
}
const GOLD_COLOR := Color("ffd23e")
const STATIC_COLOR := Color("a6a8be")

static var _made: Dictionary = {}


static func star() -> Texture2D:
	return _texture("star", STAR)


static func gold() -> Texture2D:
	return _texture("gold", GOLD)


static func crackle(frame: int) -> Texture2D:
	return _texture("static%d" % (frame % 2), STATIC[frame % 2])


## A soft round glow in chunky steps.
static func halo() -> Texture2D:
	if not _made.has("halo"):
		var img := Image.create_empty(13, 13, false, Image.FORMAT_RGBA8)
		for y in 13:
			for x in 13:
				var near := 1.0 - Vector2(x - 6, y - 6).length() / 6.8
				img.set_pixel(x, y, Color(1, 1, 1, ceilf(maxf(near, 0.0) * 5.0) / 5.0 * 0.32))
		_made["halo"] = ImageTexture.create_from_image(img)
	return _made["halo"]


## Draws a picture centred on `at`, `cell` screen units per pixel.
static func stamp(on: CanvasItem, tex: Texture2D, at: Vector2, cell: float, c: Color) -> void:
	var side := tex.get_size() * cell
	on.draw_texture_rect(tex, Rect2(at - side / 2.0, side), false, c)


static func tints(form: String) -> Array:
	var line: Variant = CreatureSprites.line_of(form)
	return line.SPARKS[form] if line else TINTS.get(form, TINTS["minquib"])


static func _texture(key: String, rows: Array) -> Texture2D:
	if not _made.has(key):
		var img := Image.create_empty(rows.size(), rows.size(), false, Image.FORMAT_RGBA8)
		for y in rows.size():
			for x in rows.size():
				match rows[y][x]:
					"#": img.set_pixel(x, y, Color(0.92, 0.92, 0.92))
					"o": img.set_pixel(x, y, Color(1, 1, 1, 0.7))
					"w": img.set_pixel(x, y, Color.WHITE)
		_made[key] = ImageTexture.create_from_image(img)
	return _made[key]
