class_name StormBand
extends PanelContainer
## The warning over the map before and during a storm.

## A tap: what can be done now.
signal pressed

var _is_on := false


## The storm that the state tells of, or {} when none is near or it is over by now.
static func storm() -> Dictionary:
	var found: Variant = Town.state.get("work", {}).get("storm")
	if not found is Dictionary:
		return {}
	return {} if found.get("left") != null and Town.left(found.left) <= 0.0 else found


static func is_on(found: Dictionary) -> bool:
	return not found.is_empty() and (found.get("is_on") == true or Town.left(found.get("starts_in", 0)) <= 0.0)


## is_small: one line, for a low screen.
func _init(found: Dictionary, is_small := false) -> void:
	_is_on = is_on(found)
	mouse_filter = MOUSE_FILTER_STOP
	mouse_default_cursor_shape = CURSOR_POINTING_HAND
	var edge := UiTheme.WARN if not _is_on else Color("8fd0ff")
	add_theme_stylebox_override("panel", UiTheme.box(Color("1b2138e8"), edge, Color(edge, 0.18), 7))
	var row := UiTheme.row(8)
	add_child(row)
	row.add_child(UiTheme.sprite("storm", 22 if is_small else 34))
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	row.add_child(words)
	var damage := String.num(float(found.get("damage", 0.0)), 1).trim_suffix(".0")
	var more := ". Trips lose %s%%%%" % damage if is_small else ""
	var time := Countdown.new(found.get("left", 0.0) if _is_on else found.get("starts_in", 0.0),
		("Storm! Over in %s" if _is_on else "Storm in %s") + more, "The sky clears up" if _is_on else "The storm is here", 14 if is_small else UiTheme.BODY, edge)
	time.add_theme_font_override("font", UiTheme.bold())
	words.add_child(time)
	if not is_small:
		words.add_child(UiTheme.label("Quibs outside lose %s%% of their haul." % damage, UiTheme.SMALL, UiTheme.TEXT))


func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.button_index == MOUSE_BUTTON_LEFT and not event.pressed:
		Sfx.play("tap")
		pressed.emit()
