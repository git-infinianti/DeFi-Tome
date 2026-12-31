class_name UiSheet
extends Control
## A panel that rises from the bottom over a dimmed screen. What doesn't fit can be scrolled.

signal closed

var body: VBoxContainer
var _panel: PanelContainer
var _title: Label
var _scroll: ScrollContainer


func _init(title := "", text := "") -> void:
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_STOP
	theme = UiTheme.build()
	var dim := ColorRect.new()
	dim.color = Color(0.03, 0.02, 0.08, 0.78)
	dim.set_anchors_preset(PRESET_FULL_RECT)
	dim.mouse_filter = MOUSE_FILTER_IGNORE
	add_child(dim)
	_panel = PanelContainer.new()
	_panel.add_theme_stylebox_override("panel", UiTheme.box(UiTheme.PANEL, UiTheme.LINE_UP, Color(UiTheme.GOLD, 0.08), 14))
	add_child(_panel)
	var column := UiTheme.column(10)
	_panel.add_child(column)
	var head := UiTheme.row()
	_title = UiTheme.title(title, 19)
	_title.size_flags_vertical = SIZE_SHRINK_CENTER
	head.add_child(_title)
	head.add_child(UiTheme.button("Close", "Quiet", close))
	column.add_child(head)
	_scroll = ScrollContainer.new()
	_scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	_scroll.scroll_deadzone = 8
	column.add_child(_scroll)
	body = UiTheme.column(10)
	body.size_flags_horizontal = SIZE_EXPAND_FILL
	_scroll.add_child(body)
	if text != "":
		body.add_child(UiTheme.label(text, UiTheme.BODY, UiTheme.MUTED))
	resized.connect(_fit)
	body.minimum_size_changed.connect(_fit.call_deferred)


func _ready() -> void:
	_fit.call_deferred()


func _fit() -> void:
	var wide := minf(size.x - 16.0, UiTheme.WIDEST + 20.0)
	var most := size.y - 110.0
	_scroll.custom_minimum_size.y = minf(body.get_combined_minimum_size().y, most)
	_panel.size = Vector2(wide, 0)
	_panel.position = Vector2((size.x - wide) / 2.0, size.y - _panel.get_combined_minimum_size().y - 8.0)
	_panel.size = Vector2(wide, _panel.get_combined_minimum_size().y)


## A tap outside the panel closes it.
func _gui_input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed:
		close()


func close() -> void:
	if is_queued_for_deletion():
		return
	closed.emit()
	queue_free()


func add_button(text: String, kind: String, action := Callable(), closes := true) -> Button:
	var b := UiTheme.wide_button(text, kind)
	b.pressed.connect(func() -> void:
		if closes:
			close()
		if action.is_valid():
			action.call())
	body.add_child(b)
	return b
