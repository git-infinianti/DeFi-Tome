class_name Backdrop
extends Control
## The night behind the casino: a few stars, and lantern light from the floor.

const STARS := 46

var _time := 0.0


func _init() -> void:
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_IGNORE


func _process(delta: float) -> void:
	if Motion.calm:
		return
	_time += delta
	if Engine.get_process_frames() % 6 == 0:
		queue_redraw()


func _draw() -> void:
	var top := Color("17122b")
	var low := Color("2a1a42")
	draw_polygon([Vector2.ZERO, Vector2(size.x, 0), size, Vector2(0, size.y)], [top, top, low, low])
	for i in STARS:
		var at := Vector2(fposmod(i * 137.508, 100.0) / 100.0 * size.x, fposmod(i * 61.803, 100.0) / 100.0 * size.y * 0.8)
		var bright := 0.12 + 0.12 * sin(_time * (0.5 + i % 5 * 0.2) + i)
		draw_rect(Rect2(at.floor(), Vector2.ONE * (2.0 if i % 7 else 3.0)), Color(UiTheme.GOLD if i % 4 == 0 else UiTheme.TEXT, bright))
