class_name WatchBar
extends Control
## A flat bar in steps, like the bars of an old game. part and most go from 0 to 1. Behind `most` it can never be filled.

const STEPS := 30

var _part: float
var _most: float
var _color: Color


func _init(part: float, color := UiTheme.TIDE, most := 1.0) -> void:
	_part = part
	_most = most
	_color = color
	custom_minimum_size.y = 12
	size_flags_horizontal = SIZE_EXPAND_FILL
	mouse_filter = MOUSE_FILTER_IGNORE


func _draw() -> void:
	var wide := size.x / STEPS
	for i in STEPS:
		var place := Rect2(roundf(i * wide), 0, roundf(wide) - 2.0, size.y)
		if i < roundi(_part * STEPS):
			draw_rect(place, _color)
			draw_rect(Rect2(place.position, Vector2(place.size.x, 3)), _color.lightened(0.35))
		else:
			draw_rect(place, UiTheme.INPUT if i < roundi(_most * STEPS) else Color(UiTheme.INPUT, 0.35))
