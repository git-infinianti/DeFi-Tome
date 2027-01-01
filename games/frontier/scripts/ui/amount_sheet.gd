class_name AmountSheet
extends UiSheet
## Keys to type an amount, so that no phone has to open its keyboard.

signal chosen(sats: int)

var typed := ""
var _least: int
var _most: int
var _shown := UiTheme.title("", 26, UiTheme.GOLD, true)
var _done: Button


func _init(heading: String, text: String, least: int, most: int, has_all := true) -> void:
	super(heading, text)
	_least = least
	_most = most
	body.add_child(_shown)
	var keys := GridContainer.new()
	keys.columns = 3
	keys.add_theme_constant_override("h_separation", 6)
	keys.add_theme_constant_override("v_separation", 6)
	for key: String in ["1", "2", "3", "4", "5", "6", "7", "8", "9", ".", "0", "Back"]:
		var button := UiTheme.button(key, "Button", press.bind(key))
		button.size_flags_horizontal = SIZE_EXPAND_FILL
		keys.add_child(button)
	body.add_child(keys)
	var row := UiTheme.row()
	var all := UiTheme.wide_button("All: " + Money.show(most), "Quiet", func() -> void:
		typed = Money.plain(_most)
		_look())
	_done = UiTheme.wide_button("Done", "Primary", func() -> void:
		var sats := Money.to_sats(typed)
		close()
		chosen.emit(sats))
	if has_all:
		row.add_child(all)
	else:
		all.free()
	row.add_child(_done)
	body.add_child(row)
	_look()


func press(key: String) -> void:
	if key == "Back":
		typed = typed.left(-1)
	elif key != "." or not typed.contains("."):
		if Money.to_sats(typed + key + ("0" if key == "." else "")) >= 0:
			typed += key
	_look()


func _unhandled_key_input(event: InputEvent) -> void:
	if not event.pressed:
		return
	var key := char(event.unicode).replace(",", ".")
	if event.keycode == KEY_BACKSPACE:
		press("Back")
	elif key != "" and key in "0123456789.":
		press(key)
	elif event.keycode == KEY_ENTER and not _done.disabled:
		_done.pressed.emit()
	else:
		return
	accept_event()


func _look() -> void:
	var sats := Money.to_sats(typed)
	_shown.text = typed if typed != "" else "0"
	_done.disabled = sats < _least or sats > _most
