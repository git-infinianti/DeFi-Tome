class_name WheelDisc
extends Control
## A wheel with pieces of any width, for the Moon Wheel and the daily wheel.
## A piece is {start, end (degrees, clockwise from the top), color, text, sprite}.

var pieces: Array[Dictionary] = []: set = _set_pieces
var turned := 0.0: set = _set_turned
## The piece where it stopped, or -1.
var hit := -1: set = _set_hit
var _ticked := 0


func _init() -> void:
	mouse_filter = MOUSE_FILTER_IGNORE
	set_anchors_preset(PRESET_FULL_RECT)
	resized.connect(queue_redraw)


## Turns forward and stops with the pointer in the piece. at: where in the piece, from 0 to 1.
func spin_to(piece: int, at: float, turns: int, seconds: float) -> void:
	hit = -1
	var one := pieces[piece]
	var target := -lerpf(one.start, one.end, at)
	var from := fposmod(turned, 360.0)
	turned = from
	_ticked = 0
	var tween := create_tween()
	tween.tween_property(self, "turned", from + turns * 360.0 + fposmod(target - from, 360.0), seconds)\
		.set_trans(Tween.TRANS_QUART).set_ease(Tween.EASE_OUT)
	await Motion.run(tween)
	hit = piece


func rest_at(piece: int, at := 0.5) -> void:
	turned = -lerpf(pieces[piece].start, pieces[piece].end, at)
	hit = piece


func _set_pieces(value: Array[Dictionary]) -> void:
	pieces = value
	hit = -1
	queue_redraw()


func _set_hit(value: int) -> void:
	hit = value
	queue_redraw()


func _set_turned(value: float) -> void:
	turned = value
	@warning_ignore("integer_division")
	var tick := int(turned) / 24
	if tick != _ticked and not Motion.is_off() and is_inside_tree():
		_ticked = tick
		Sfx.play("tick")
	queue_redraw()


func _draw() -> void:
	var middle := size / 2.0 + Vector2(0, 5)
	var radius := minf(size.x, size.y - 10.0) / 2.0 - 9.0
	if radius < 20.0:
		return
	draw_circle(middle, radius + 9.0, Color("7a2f5e"), true, -1, true)
	draw_circle(middle, radius + 2.0, UiTheme.GOLD, true, -1, true)
	for i in 24:
		draw_circle(middle + Vector2.from_angle(TAU * i / 24.0) * (radius + 5.5), 1.7, Color("ffe9b0"))
	for i in pieces.size():
		_piece(middle, radius, pieces[i], Color(0, 0, 0, 0.0) if hit in [-1, i] else Color(0.05, 0.03, 0.12, 0.55))
	if hit >= 0:
		var points := _wedge(middle, radius, pieces[hit])
		points.append(points[0])
		draw_polyline(points, UiTheme.GOLD, 3.0, true)
	draw_circle(middle, radius * 0.24, Color("241b3f"), true, -1, true)
	draw_arc(middle, radius * 0.24, 0, TAU, 40, UiTheme.GOLD, 2.0, true)
	var moon := radius * 0.4
	draw_texture_rect(Art.sprite("lunquib"), Rect2(middle - Vector2.ONE * moon / 2.0, Vector2.ONE * moon), false)
	var top := middle - Vector2(0, radius)
	draw_colored_polygon([top + Vector2(-11, -13), top + Vector2(11, -13), top + Vector2(0, 11)], UiTheme.TEXT)
	draw_polyline([top + Vector2(-11, -13), top + Vector2(11, -13), top + Vector2(0, 11), top + Vector2(-11, -13)], UiTheme.INK, 1.5, true)


func _wedge(middle: Vector2, radius: float, one: Dictionary) -> PackedVector2Array:
	var points := PackedVector2Array([middle])
	var steps := maxi(2, ceili((one.end - one.start) / 5.0))
	for i in steps + 1:
		points.append(middle + Vector2.UP.rotated(deg_to_rad(lerpf(one.start, one.end, float(i) / steps) + turned)) * radius)
	return points


func _piece(middle: Vector2, radius: float, one: Dictionary, shade: Color) -> void:
	var points := _wedge(middle, radius, one)
	if one.end - one.start > 359.9:
		draw_circle(middle, radius, one.color)
	else:
		draw_colored_polygon(points, one.color)
		draw_line(points[0], points[1], Color(0.06, 0.03, 0.14, 0.8), 1.5, true)
	var wide := deg_to_rad(minf(one.end - one.start, 60.0)) * radius * 0.78
	draw_set_transform(middle, deg_to_rad((one.start + one.end) / 2.0 + turned))
	var y := -radius + 6.0
	var px := minf(radius * 0.26, wide * 0.8)
	if one.sprite != "" and px >= 9.0:
		draw_texture_rect(Art.sprite(one.sprite), Rect2(-px / 2.0, y, px, px), false)
		y += px + 1.0
	if one.text != "":
		var font := UiTheme.bold()
		var letters := clampi(int(radius * 0.105), 9, 17)
		var length := font.get_string_size(one.text, HORIZONTAL_ALIGNMENT_LEFT, -1, letters).x
		if length < wide * 0.96:
			draw_string(font, Vector2(-length / 2.0, y + letters), one.text, HORIZONTAL_ALIGNMENT_LEFT, -1, letters, Color.WHITE)
		elif one.sprite == "":
			# Along the piece where there is no room across it.
			draw_set_transform(middle, deg_to_rad((one.start + one.end) / 2.0 + turned - 90.0))
			draw_string(font, Vector2(radius - length - 8.0, letters * 0.36), one.text, HORIZONTAL_ALIGNMENT_LEFT, -1, letters, Color.WHITE)
	draw_set_transform(Vector2.ZERO)
	if shade.a > 0.0:
		draw_colored_polygon(points, shade)
