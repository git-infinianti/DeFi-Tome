class_name Backdrop
extends Control
## The evening behind every screen but the town: stars, and far hills at the foot. Quiet enough for text on top.

const CELL := 2.0


func _init() -> void:
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_IGNORE
	texture_filter = TEXTURE_FILTER_NEAREST
	texture_repeat = TEXTURE_REPEAT_ENABLED


func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), Color("12122f"))
	draw_texture_rect_region(MapPaint.disc("sky"), Rect2(Vector2.ZERO, size), Rect2(0, 0.6, size.x / CELL, 94.8), Color("33285c"))
	for i in int(size.x * size.y / 4200.0):
		var at := Vector2(MapPaint.chance(i, 1), MapPaint.chance(i, 2) * 0.85) * size
		var tint := UiTheme.GOLD if i % 5 == 0 else UiTheme.TEXT
		draw_rect(Rect2(at.snapped(Vector2.ONE * CELL), Vector2.ONE * CELL), Color(tint, 0.08 + 0.22 * MapPaint.chance(i, 3)))
	var far := MapPaint.picture("far")
	var wide := maxf(size.x, far.get_width() * CELL)
	var high := far.get_height() * CELL
	draw_texture_rect(far, Rect2((size.x - wide) / 2.0, size.y - high - 40.0, wide, high), false, Color("251f4b"))
	draw_rect(Rect2(0, size.y - 41.0, size.x, 41.0), Color("251f4b"))
