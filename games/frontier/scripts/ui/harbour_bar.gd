class_name HarbourBar
extends Control
## How full something is, in blocks. With a Countdown it moves by itself.

var part := 0.0: set = _set_part
var _color: Color
var _clock: Countdown
var _lasts := 1.0


func _init(filled: float, color := UiTheme.TIDE, clock: Countdown = null, lasts := 1.0) -> void:
	_color = color
	_clock = clock
	_lasts = lasts
	part = filled
	custom_minimum_size.y = 12
	size_flags_horizontal = SIZE_EXPAND_FILL
	size_flags_vertical = SIZE_SHRINK_CENTER
	mouse_filter = MOUSE_FILTER_IGNORE


func _set_part(value: float) -> void:
	part = clampf(value, 0.0, 1.0)
	queue_redraw()


func _process(_delta: float) -> void:
	if is_instance_valid(_clock) and absf(_clock.part(_lasts) - part) > 0.002:
		part = _clock.part(_lasts)


func _draw() -> void:
	draw_rect(Rect2(Vector2.ZERO, size), UiTheme.LINE)
	draw_rect(Rect2(1, 1, size.x - 2, size.y - 2), UiTheme.INPUT)
	var blocks := maxi(1, floori((size.x - 4) / 8.0))
	var wide := (size.x - 4) / blocks
	# One that has begun shows a block, and only a full one shows them all.
	var full := blocks if part >= 1.0 else mini(blocks - 1, ceili(part * blocks))
	for i in full:
		draw_rect(Rect2(2 + i * wide, 3, wide - 2, size.y - 6), _color)
		draw_rect(Rect2(2 + i * wide, 3, wide - 2, 2), _color.lightened(0.35))
