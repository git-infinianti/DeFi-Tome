class_name Burst
extends Control
## Chips and stars that fly up from a win. Purely for joy.

const LASTS := 1.3

var _bits: Array[Dictionary] = []
var _age := 0.0


static func over(view: Control, how_many: int) -> void:
	if Motion.calm:
		return
	var burst := Burst.new()
	for i in how_many:
		burst._bits.append({
			"art": ["chip", "star", "coin"][i % 3], "speed": Vector2(randf_range(-150, 150), randf_range(-330, -140)),
			"turn": randf_range(-4, 4), "px": randf_range(14, 26),
		})
	view.add_child(burst)


func _init() -> void:
	mouse_filter = MOUSE_FILTER_IGNORE
	set_anchors_preset(PRESET_FULL_RECT)


func _process(delta: float) -> void:
	_age += delta
	if _age > LASTS:
		queue_free()
	queue_redraw()


func _draw() -> void:
	for bit in _bits:
		var at: Vector2 = size * Vector2(0.5, 0.75) + bit.speed * _age + Vector2(0, 360) * _age * _age
		draw_set_transform(at, bit.turn * _age)
		draw_texture_rect(Art.sprite(bit.art), Rect2(-Vector2.ONE * bit.px / 2.0, Vector2.ONE * bit.px), false, Color(1, 1, 1, clampf((LASTS - _age) * 2.0, 0, 1)))
