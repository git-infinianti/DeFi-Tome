class_name UiScreen
extends VBoxContainer
## Base for every screen: what is between the bar on top and the places below. main.gd answers the signals.

## To another place: "town", "market", "lodge", "watch", "harbour", "guilds" or "runes".
signal go(place: String)
signal sheet_wanted(sheet: UiSheet)

var title := ""


func _init() -> void:
	size_flags_vertical = SIZE_EXPAND_FILL
	size_flags_horizontal = SIZE_EXPAND_FILL
	add_theme_constant_override("separation", 0)


## Draw everything from Town.state. Called at first and whenever that is new. A list that was scrolled should stay where it is.
func draw_state() -> void:
	pass
