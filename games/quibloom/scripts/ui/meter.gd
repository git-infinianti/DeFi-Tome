class_name NeedMeter
extends VBoxContainer
## One need: icon, name, bar and value. Low is said in words, not only colour.

var need: String
var value_label: Label
var bar: ProgressBar


func _init(which := "food") -> void:
	need = which
	size_flags_horizontal = SIZE_EXPAND_FILL
	add_theme_constant_override("separation", 3)
	mouse_filter = MOUSE_FILTER_IGNORE
	var top := UiTheme.row(4)
	top.add_child(UiTheme.icon(need, 18))
	var l := UiTheme.label(need.capitalize(), UiTheme.SMALL, UiTheme.TEXT, false)
	l.autowrap_mode = TextServer.AUTOWRAP_OFF
	top.add_child(l)
	add_child(top)
	bar = ProgressBar.new()
	bar.show_percentage = false
	bar.custom_minimum_size = Vector2(0, 8)
	bar.add_theme_stylebox_override("fill", UiTheme.bar_fill(UiTheme.NEED_COLORS[need]))
	add_child(bar)
	value_label = UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED, false)
	value_label.autowrap_mode = TextServer.AUTOWRAP_OFF
	add_child(value_label)


func show_value(v: float) -> void:
	bar.value = v
	var low := v <= 30.0
	value_label.text = "Empty" if v <= 0.0 else ("Low %d" if low else "%d") % ceili(v)
	value_label.add_theme_color_override("font_color", UiTheme.WARN if low else UiTheme.MUTED)
