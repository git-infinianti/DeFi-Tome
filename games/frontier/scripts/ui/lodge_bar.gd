class_name LodgeBar
extends Control
## How much of a whole is used, in steps like the bar of an old game, with a line where trouble begins. All in percent.

const STEPS := 30
const BAD := Color("ff7a7a")

var _used: float
var _fine: float
var _limit: float


## Up to `fine` it is calm, up to `limit` it is a warning, and above that it is bad.
func _init(used: float, fine: float, limit: float) -> void:
	_used = used
	_fine = fine
	_limit = limit
	custom_minimum_size.y = 18
	size_flags_horizontal = SIZE_EXPAND_FILL
	mouse_filter = MOUSE_FILTER_IGNORE


func color() -> Color:
	return BAD if _used > _limit else UiTheme.GOLD if _used > _fine + 0.1 else UiTheme.TIDE


func _draw() -> void:
	var wide := size.x / STEPS
	var fill := color()
	for i in STEPS:
		var place := Rect2(roundf(i * wide), 3, roundf(wide) - 2.0, size.y - 6)
		if i < roundi(minf(_used, 100.0) / 100.0 * STEPS) or i == 0 and _used > 0.0:
			draw_rect(place, fill)
			draw_rect(Rect2(place.position, Vector2(place.size.x, 3)), fill.lightened(0.35))
		else:
			draw_rect(place, UiTheme.INPUT if i < roundi(_limit / 100.0 * STEPS) else Color("4a1f3a"))
	var line := roundf(_limit / 100.0 * STEPS) * wide - 2.0
	draw_rect(Rect2(roundf(line), 0, 2, size.y), UiTheme.TEXT)
