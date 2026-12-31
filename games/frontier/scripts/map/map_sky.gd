class_name MapSky
extends Control
## What hardly ever changes: sky, hills and the ground. Drawn again only when the hour, the size or the storm does.

var map: TownMap


func _init(of: TownMap) -> void:
	map = of
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_IGNORE
	texture_filter = TEXTURE_FILTER_LINEAR
	texture_repeat = TEXTURE_REPEAT_ENABLED
	material = MapPaint.sharp()


func _draw() -> void:
	if size.x < 1.0 or size.y < 1.0:
		return
	var tones := MapPaint.tones(map.hour, map.gloom)
	var s := map.scale_of
	var horizon := map.at(Vector2(0, map.plan.top)).y
	draw_rect(Rect2(Vector2.ZERO, size), tones[0])
	draw_texture_rect_region(MapPaint.disc("sky"), Rect2(0, 0, size.x, horizon + 6.0 * s), Rect2(0, 0.6, size.x / s, 94.8), tones[1])
	_stars(horizon, (1.0 - MapPaint.daylight(map.hour)) * (1.0 - map.gloom))
	_sun_and_moon(horizon)
	var far := MapPaint.picture("far")
	var cells := far.get_size()
	draw_texture_rect(far, Rect2(Vector2((size.x - cells.x * s) / 2.0, horizon - 38.0 * s), cells * s), false, tones[2])
	var scenery := MapPaint.picture("wide" if map.is_wide else "tall")
	var corner := map.at(Vector2(-map.plan.full.x / 2.0, 0))
	draw_texture_rect(scenery, Rect2(corner, map.plan.full * s), false, tones[3])
	# Where the picture ends, on a very tall screen.
	var below: float = corner.y + map.plan.full.y * s
	if below < size.y:
		draw_rect(Rect2(0, below, size.x, size.y - below), Color("1c4a4c") * tones[3])


func _stars(horizon: float, strength: float) -> void:
	if strength <= 0.05:
		return
	for i in int(size.x / 6.0):
		var at := Vector2(MapPaint.chance(i, 1) * size.x, pow(MapPaint.chance(i, 2), 1.3) * horizon)
		var px := map.scale_of * (1.0 if i % 6 else 1.6)
		draw_rect(Rect2(at.snapped(Vector2.ONE * map.scale_of), Vector2.ONE * px), Color(0.9, 0.93, 1.0, (0.25 + 0.6 * MapPaint.chance(i, 3)) * strength))


## The moon crosses from the evening to the morning, the sun the rest of the day.
func _sun_and_moon(horizon: float) -> void:
	var clear := 1.0 - map.gloom
	var night := fposmod(map.hour - 18.5, 24.0) / 12.0
	if night < 1.0:
		var shown := smoothstep(0.0, 0.1, night) * (1.0 - smoothstep(0.9, 1.0, night)) * clear
		_stamp("halo", _arc(night, horizon), 1.0, Color(0.6, 0.7, 1.0, 0.35 * shown))
		_stamp("moon", _arc(night, horizon), 1.0, Color(0.93, 0.95, 1.0, shown))
	var noon := (map.hour - 6.0) / 13.0
	if noon > 0.0 and noon < 1.0:
		_stamp("halo", _arc(noon, horizon), 1.3, Color(1.0, 0.9, 0.6, 0.6 * clear))
		_stamp("sun", _arc(noon, horizon), 1.0, Color(1.0, 0.95, 0.72, clear))


func _arc(t: float, horizon: float) -> Vector2:
	return Vector2(size.x * lerpf(0.12, 0.88, t), horizon - (12.0 + sin(t * PI) * 24.0) * map.scale_of).snapped(Vector2.ONE * map.scale_of)


func _stamp(what: String, at: Vector2, by: float, tint: Color) -> void:
	var texture := MapPaint.disc(what)
	var side := texture.get_size() * map.scale_of * by
	draw_texture_rect(texture, Rect2(at - side / 2.0, side), false, tint)
