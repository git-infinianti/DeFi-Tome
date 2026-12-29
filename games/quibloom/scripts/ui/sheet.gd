class_name UiSheet
extends Control
## A panel that rises from the bottom over a dimmed screen.

signal closed

var panel: PanelContainer
var body: VBoxContainer
var heading: String


func _init(title := "", text := "", bottom_inset := 12.0) -> void:
	heading = title
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_STOP
	theme = UiTheme.build()
	var dim := ColorRect.new()
	dim.color = Color(0.01, 0.01, 0.04, 0.72)
	dim.set_anchors_preset(PRESET_FULL_RECT)
	dim.mouse_filter = MOUSE_FILTER_IGNORE
	add_child(dim)
	panel = PanelContainer.new()
	panel.add_theme_stylebox_override("panel", UiTheme.box(UiTheme.PANEL, UiTheme.LINE, Color(UiTheme.NEED_COLORS.rest, 0.12), 16))
	panel.set_anchors_preset(PRESET_BOTTOM_WIDE)
	panel.grow_vertical = GROW_DIRECTION_BEGIN
	panel.offset_left = 12
	panel.offset_right = -12
	panel.offset_top = -bottom_inset
	panel.offset_bottom = -bottom_inset
	add_child(panel)
	body = UiTheme.column(10)
	panel.add_child(body)
	body.add_child(UiTheme.title(title, 20))
	if text != "":
		body.add_child(UiTheme.label(text, UiTheme.BODY, UiTheme.MUTED))


## A tap outside the panel closes it.
func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed:
		close()


func close() -> void:
	if is_queued_for_deletion():
		return
	closed.emit()
	queue_free()


func add_button(text: String, kind: String, action: Callable, closes := true) -> Button:
	var b := UiTheme.button(text, kind)
	b.pressed.connect(func() -> void:
		if closes:
			close()
		if action.is_valid():
			action.call())
	body.add_child(b)
	return b
