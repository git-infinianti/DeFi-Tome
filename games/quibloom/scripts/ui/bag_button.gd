class_name BagButton
extends Button
## Opens the bag and shows how much is ready to collect.

var count_label: Label


func _init() -> void:
	theme_type_variation = &"Quiet"
	custom_minimum_size = Vector2(76, 52)
	focus_mode = FOCUS_NONE
	pressed.connect(func() -> void: Sfx.play("tap"))
	var v := UiTheme.column(1)
	v.set_anchors_preset(PRESET_FULL_RECT)
	v.alignment = BoxContainer.ALIGNMENT_CENTER
	var word := UiTheme.label("Bag", 14)
	word.autowrap_mode = TextServer.AUTOWRAP_OFF
	v.add_child(word)
	var h := UiTheme.row(4)
	h.alignment = BoxContainer.ALIGNMENT_CENTER
	h.add_child(UiTheme.icon("spark", 14))
	count_label = UiTheme.label("", UiTheme.SMALL, UiTheme.GLOW)
	count_label.autowrap_mode = TextServer.AUTOWRAP_OFF
	h.add_child(count_label)
	v.add_child(h)
	add_child(v)


func show_amount(amount: String) -> void:
	count_label.text = UiWords.brief(amount)
	accessibility_name = "Bag, %s to collect" % UiWords.coins(amount)
