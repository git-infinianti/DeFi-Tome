class_name MapGlow
extends Control
## Light and weather over the map: lamps after dark, fireflies, the beam of the lighthouse, rain and lightning.

const DROPS := 80

var map: TownMap


func _init(of: TownMap) -> void:
	map = of
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_IGNORE
	texture_filter = TEXTURE_FILTER_LINEAR
	var mixed := CanvasItemMaterial.new()
	mixed.blend_mode = CanvasItemMaterial.BLEND_MODE_ADD
	material = mixed


func _draw() -> void:
	var s := map.scale_of
	var dark := MapPaint.lamplight(map.hour, map.gloom)
	if dark > 0.05:
		var flicker := 0.95 + 0.05 * sin(map.time * 3.1) * sin(map.time * 1.3)
		for lamp: Vector2 in map.plan.lamps:
			_halo(lamp - Vector2(0, 16), 0.85, Color(1.0, 0.72, 0.32, 0.4 * dark * flicker))
		for name: String in map.WINDOWS:
			var place: Vector2 = map.plan.places[name]
			for window: Vector3 in map.WINDOWS[name]:
				_halo(place + Vector2(window.x, window.y), window.z, Color(1.0, 0.7, 0.3, 0.32 * dark * flicker))
		_halo(map.plan.places.caves - Vector2(0, 14), 1.0, Color(0.5, 0.42, 1.0, 0.36 * dark))
		_beam(dark)
		if map.gloom < 0.5:
			_fireflies(dark)
	if map.storm_is_on:
		_rain()
		var flash := map.flash()
		if flash > 0.0:
			draw_rect(Rect2(Vector2.ZERO, size), Color(0.6, 0.68, 0.9, 0.3 * flash))
			_bolt(flash, s)


func _halo(at: Vector2, by: float, tint: Color) -> void:
	var texture := MapPaint.disc("halo")
	var side := texture.get_size() * map.scale_of * by
	draw_texture_rect(texture, Rect2(map.at(at) - side / 2.0, side), false, tint)


func _beam(dark: float) -> void:
	var from := map.at(map.plan.places.harbour + Vector2(-16, -41))
	var turn := 0.35 + sin(map.time * 0.35) * 0.5
	var far := 95.0 * map.scale_of
	var light := Color(1.0, 0.92, 0.65, 0.3 * dark)
	for side: float in [0.0, PI]:
		var a := from + Vector2.from_angle(side - turn * 0.6 - 0.09) * far
		var b := from + Vector2.from_angle(side - turn * 0.6 + 0.09) * far
		draw_polygon([from, a, b], [light, Color(light, 0.0), Color(light, 0.0)])


func _fireflies(dark: float) -> void:
	for i in 18:
		var x: float = (MapPaint.chance(i, 5) - 0.5) * map.plan.safe.x * 1.2 + sin(map.time * 0.4 + i) * 6.0
		var y: float = lerpf(map.plan.top + 40.0, map.plan.safe.y, MapPaint.chance(i, 6)) + sin(map.time * 0.6 + i * 2.0) * 5.0
		var bright := maxf(0.0, sin(map.time * 0.9 + i * 1.7)) * dark
		draw_rect(Rect2(map.at(Vector2(x, y)), Vector2.ONE * map.scale_of), Color(0.95, 1.0, 0.55, bright))
		draw_rect(Rect2(map.at(Vector2(x - 1, y - 1)), Vector2.ONE * map.scale_of * 3.0), Color(0.8, 1.0, 0.4, bright * 0.2))


## All drops in one go.
func _rain() -> void:
	var points := PackedVector2Array()
	var fall := Vector2(-0.35, 1.0)
	for i in DROPS:
		var speed := 420.0 + 260.0 * MapPaint.chance(i, 7)
		var y := fposmod(MapPaint.chance(i, 8) * size.y + map.time * speed, size.y + 40.0) - 20.0
		var x := fposmod(MapPaint.chance(i, 9) * size.x - (map.time * speed) * 0.35, size.x + 40.0) - 20.0
		points.append(Vector2(x, y))
		points.append(Vector2(x, y) + fall * (9.0 + 7.0 * MapPaint.chance(i, 10)))
	draw_multiline(points, Color(0.55, 0.72, 0.95, 0.42), maxf(1.0, map.scale_of * 0.6))


func _bolt(flash: float, s: float) -> void:
	var number := int(map.time / map.FLASH_EVERY)
	var x := (0.15 + 0.7 * MapPaint.chance(number, 11)) * size.x
	var y := 0.0
	var points := PackedVector2Array([Vector2(x, y)])
	var foot := map.at(Vector2(0, map.plan.top)).y
	var i := 0
	while y < foot:
		y += (6.0 + 6.0 * MapPaint.chance(number, i)) * s
		x += (MapPaint.chance(i, number) - 0.5) * 16.0 * s
		points.append(Vector2(x, y))
		i += 1
	draw_polyline(points, Color(0.9, 0.95, 1.0, flash), 1.6 * s)
