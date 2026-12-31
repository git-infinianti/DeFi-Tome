class_name Countdown
extends Label
## A time that runs down by itself: Countdown.new(one.left, "Back in %s", "Back now").

## The time is up. The town is asked for its new state by main.gd.
signal ended

var _seconds: float
var _text: String
var _after: String
var _is_over := false


func _init(seconds: float, form := "%s", after := "Now", size_of := UiTheme.SMALL, color := UiTheme.MUTED) -> void:
	_seconds = seconds
	_text = form
	_after = after
	add_theme_font_size_override("font_size", size_of)
	add_theme_color_override("font_color", color)
	mouse_filter = MOUSE_FILTER_IGNORE
	_look()


## How much of `lasts` is over, from 0 to 1, for a bar.
func part(lasts: float) -> float:
	return clampf(1.0 - _left() / maxf(lasts, 1.0), 0.0, 1.0)


func _left() -> float:
	return _seconds - Town.since()


func _process(_delta: float) -> void:
	_look()


func _look() -> void:
	var now_left := _left()
	text = _text % Town.duration(now_left) if now_left > 0.0 else _after
	if now_left <= 0.0 and not _is_over:
		_is_over = true
		ended.emit()
