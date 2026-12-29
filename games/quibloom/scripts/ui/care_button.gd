class_name CareButton
extends Button
## A big thumb button with an icon over a word.

var caption: Label
var _content: VBoxContainer


func _init(icon_name := "food", word := "Feed") -> void:
	custom_minimum_size = Vector2(0, 76)
	size_flags_horizontal = SIZE_EXPAND_FILL
	focus_mode = FOCUS_NONE
	accessibility_name = word
	_content = UiTheme.column(4)
	_content.set_anchors_preset(PRESET_FULL_RECT)
	_content.alignment = BoxContainer.ALIGNMENT_CENTER
	add_child(_content)
	_content.add_child(UiTheme.icon(icon_name, 32))
	caption = UiTheme.label(word, 14)
	caption.autowrap_mode = TextServer.AUTOWRAP_OFF
	_content.add_child(caption)


## Not useful right now. It stays tappable so the pet can say why.
func set_ready_look(ready_now: bool) -> void:
	_content.modulate.a = 1.0 if ready_now else 0.6
