class_name FootSheet
extends UiSheet
## A sheet with a part below what can be scrolled, so that its most important button is always there.

var _foot := UiTheme.column(8)


func _init(title := "") -> void:
	super(title)
	_scroll.get_parent().add_child(_foot)


func _fit() -> void:
	super()
	var room := size.y - 110.0 - (_foot.get_combined_minimum_size().y + 10.0 if _foot.visible else 0.0)
	if _scroll.custom_minimum_size.y > room:
		_scroll.custom_minimum_size.y = room
		var high := _panel.get_combined_minimum_size().y
		_panel.position.y = size.y - high - 8.0
		_panel.size = Vector2(_panel.size.x, high)


## Puts more than a text into a button.
func _fill(button: Button, content: Control, sides: int) -> void:
	var margin := UiTheme.margin(content, sides, 4)
	margin.set_anchors_preset(PRESET_FULL_RECT)
	button.add_child(margin)
