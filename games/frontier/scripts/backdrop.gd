class_name Backdrop
extends Control
## The evening sky behind every screen but the town.


func _init() -> void:
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_IGNORE


func _draw() -> void:
	var top := Color("131533")
	var low := Color("2b2350")
	draw_polygon([Vector2.ZERO, Vector2(size.x, 0), size, Vector2(0, size.y)], [top, top, low, low])
	for i in 40:
		var at := Vector2(fposmod(i * 137.508, 100.0) / 100.0 * size.x, fposmod(i * 61.803, 100.0) / 100.0 * size.y * 0.8)
		draw_rect(Rect2(at.floor(), Vector2.ONE * (2.0 if i % 7 else 3.0)), Color(UiTheme.GOLD if i % 4 == 0 else UiTheme.TEXT, 0.2))
