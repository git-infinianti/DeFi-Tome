class_name GuildBar
extends Control
## A bar of small blocks, for how strong something is next to the strongest.

var _part: float
var _color: Color


func _init(part: float, color: Color, high := 12.0) -> void:
	_part = clampf(part, 0.0, 1.0)
	_color = color
	custom_minimum_size.y = high
	size_flags_horizontal = SIZE_EXPAND_FILL
	size_flags_vertical = SIZE_SHRINK_CENTER
	mouse_filter = MOUSE_FILTER_IGNORE


func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), UiTheme.INPUT)
	var inside := Rect2(2, 2, size.x - 4, size.y - 4)
	var end := inside.size.x * _part
	var x := 0.0
	while x < end:
		var wide := minf(6.0, end - x)
		draw_rect(Rect2(inside.position + Vector2(x, 0), Vector2(wide, inside.size.y)), _color)
		draw_rect(Rect2(inside.position + Vector2(x, 0), Vector2(wide, 2)), _color.lightened(0.35))
		draw_rect(Rect2(inside.position + Vector2(x, inside.size.y - 2), Vector2(wide, 2)), _color.darkened(0.3))
		x += 8.0
