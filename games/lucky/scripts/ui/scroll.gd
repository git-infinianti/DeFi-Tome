class_name UiScroll
extends ScrollContainer
## A list that a finger moves, in the middle of a wide screen. Things go into `body`.

var body: VBoxContainer
var _sides: MarginContainer
var _widest: float


func _init(gap := 12, widest := UiTheme.WIDEST) -> void:
	_widest = widest
	horizontal_scroll_mode = SCROLL_MODE_DISABLED
	size_flags_vertical = SIZE_EXPAND_FILL
	size_flags_horizontal = SIZE_EXPAND_FILL
	scroll_deadzone = 8
	body = UiTheme.column(gap)
	_sides = UiTheme.margin(body, 12, 12)
	_sides.size_flags_horizontal = SIZE_EXPAND_FILL
	_sides.size_flags_vertical = SIZE_EXPAND_FILL
	add_child(_sides)
	resized.connect(_fit)


func _fit() -> void:
	var side := int(maxf(12.0, (size.x - _widest) / 2.0))
	_sides.add_theme_constant_override("margin_left", side)
	_sides.add_theme_constant_override("margin_right", side)
