class_name Art
extends RefCounted
## The pictures. They are 32 pixels wide and get enlarged here once, so that every edge stays sharp at any size.

const SUITS := {
	"H": [[1, 2, 6, 2], [0, 4, 5, 4], [0, 9], [0, 9], [1, 7], [2, 5], [3, 3], [4, 1]],
	"D": [[4, 1], [3, 3], [2, 5], [1, 7], [0, 9], [1, 7], [2, 5], [3, 3], [4, 1]],
	"S": [[4, 1], [3, 3], [2, 5], [1, 7], [0, 9], [0, 9], [1, 2, 4, 1, 6, 2], [3, 3], [2, 5]],
	"C": [[3, 3], [2, 5], [2, 5], [1, 1, 3, 3, 7, 1], [0, 9], [0, 9], [1, 2, 4, 1, 6, 2], [3, 3], [2, 5]],
}
const INKS := {"S": Color("1f1a33"), "H": Color("c4203f"), "D": Color("a85400"), "C": Color("14694a")}
const TINTS := {"S": Color("cfcbe4"), "H": Color("ffd3d6"), "D": Color("ffe0b8"), "C": Color("c4ecd6")}

static var _sprites: Dictionary[String, Texture2D] = {}
static var _suits: Dictionary[String, Texture2D] = {}


static func sprite(name: String) -> Texture2D:
	if not _sprites.has(name):
		var path := "res://art/sprites/%s.png" % name
		if not ResourceLoader.exists(path):
			path = "res://art/sprites/egg.png"
		var image: Image = (load(path) as Texture2D).get_image()
		_sprites[name] = enlarged(image, 6)
	return _sprites[name]


static func enlarged(image: Image, by: int) -> Texture2D:
	if image.is_compressed():
		image.decompress()
	image.convert(Image.FORMAT_RGBA8)
	image.fix_alpha_edges()
	image.resize(image.get_width() * by, image.get_height() * by, Image.INTERPOLATE_NEAREST)
	image.generate_mipmaps()
	return ImageTexture.create_from_image(image)


## The sign of a suit, in its colour. Its rows are pairs of where a stretch begins and how long it is.
static func suit(letter: String) -> Texture2D:
	if not _suits.has(letter):
		var rows: Array = SUITS[letter]
		var image := Image.create_empty(9, 9, false, Image.FORMAT_RGBA8)
		for y in rows.size():
			for i in range(0, rows[y].size(), 2):
				for x: int in rows[y][i + 1]:
					image.set_pixel(rows[y][i] + x, y, INKS[letter])
		_suits[letter] = enlarged(image, 12)
	return _suits[letter]
