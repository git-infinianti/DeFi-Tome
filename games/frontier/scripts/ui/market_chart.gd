class_name MarketChart
extends Control
## The price of the last day as a small line. The lowest price is at the bottom and the highest on top.

var prices: PackedFloat64Array = []
var _color: Color


func _init(history: Array, now: String, color := UiTheme.TIDE, high := 30.0) -> void:
	for one: Variant in history + [now]:
		prices.append(str(one).to_float())
	_color = color
	custom_minimum_size.y = high
	mouse_filter = MOUSE_FILTER_IGNORE
	size_flags_horizontal = SIZE_EXPAND_FILL


func points() -> PackedVector2Array:
	var low := prices[0]
	var top := prices[0]
	for one in prices:
		low = minf(low, one)
		top = maxf(top, one)
	# A move of less than one percent should look small.
	var span := maxf(top - low, top * 0.01)
	var middle := (top + low) / 2.0
	var found: PackedVector2Array = []
	for i in prices.size():
		var y := 0.5 - ((prices[i] - middle) / span if span > 0.0 else 0.0)
		found.append(Vector2(3.0 + (size.x - 6.0) * i / (prices.size() - 1), 3.0 + (size.y - 6.0) * y))
	return found


func _draw() -> void:
	var line := points()
	var area := line.duplicate()
	area.append(Vector2(line[-1].x, size.y))
	area.append(Vector2(line[0].x, size.y))
	draw_colored_polygon(area, Color(_color, 0.13))
	draw_polyline(line, _color, 1.5, true)
	draw_rect(Rect2(line[-1] - Vector2(2, 2), Vector2(4, 4)), UiTheme.TEXT)
