class_name UiScreen
extends VBoxContainer
## Base for every screen: what is under the bar on top. main.gd answers the signals.

## To "floor", "daily", "holdem", "table-7" or a game such as "wheel" and "machine-3".
signal go(place: String)
signal sheet_wanted(sheet: UiSheet)

var title := ""


func _init() -> void:
	size_flags_vertical = SIZE_EXPAND_FILL
	size_flags_horizontal = SIZE_EXPAND_FILL
	add_theme_constant_override("separation", 0)


## The tab came back into view.
func on_shown() -> void:
	pass


## A key for the main button of the screen.
func on_accept() -> void:
	pass


## True when leaving now would hide a result that is just being shown.
func is_busy() -> bool:
	return false
