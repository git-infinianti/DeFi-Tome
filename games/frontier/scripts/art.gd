class_name Art
extends RefCounted
## The pictures in art/sprites. They are small and get enlarged here once, so that every edge stays sharp at any size.
## Names: the goods are "coin", "berry", "timber" and "crystal", and each grown quib has a plain one, such as "solquib".

static var _sprites: Dictionary[String, Texture2D] = {}


static func sprite(name: String) -> Texture2D:
	if not _sprites.has(name):
		var path := "res://art/sprites/%s.png" % name
		if not ResourceLoader.exists(path):
			path = "res://art/sprites/star.png"
		_sprites[name] = enlarged((load(path) as Texture2D).get_image(), 6)
	return _sprites[name]


static func enlarged(image: Image, by: int) -> Texture2D:
	if image.is_compressed():
		image.decompress()
	image.convert(Image.FORMAT_RGBA8)
	image.fix_alpha_edges()
	image.resize(image.get_width() * by, image.get_height() * by, Image.INTERPOLATE_NEAREST)
	image.generate_mipmaps()
	return ImageTexture.create_from_image(image)
