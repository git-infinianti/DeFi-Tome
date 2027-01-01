extends Control
## The frame around every screen: the rank on top, the room behind, the four places below.

const PLACES := {"ledger": "Ledger", "orders": "Orders", "desks": "Desks", "ranks": "Ranks"}
const ICONS := {"ledger": "chest", "orders": "bell", "desks": "cabin", "ranks": "crown"}

var place := ""
var screen: QuiberyScreen
var _room := VaultRoom.new(true)
var _top := UiTheme.column(4)
var _body := MarginContainer.new()
var _places := UiTheme.row(2)
var _toast: Label


func _ready() -> void:
	theme = UiTheme.build()
	add_child(_room)
	var all := UiTheme.column(0)
	all.set_anchors_preset(PRESET_FULL_RECT)
	add_child(all)
	all.add_child(_bar(UiTheme.margin(_top, 12, 6), SIDE_BOTTOM))
	_body.size_flags_vertical = SIZE_EXPAND_FILL
	_body.mouse_filter = MOUSE_FILTER_IGNORE
	all.add_child(_body)
	all.add_child(_bar(_places, SIDE_TOP, 3))
	_toast = UiTheme.title("", UiTheme.BODY, UiTheme.INK, true)
	_toast.set_anchors_and_offsets_preset(PRESET_TOP_WIDE)
	_toast.offset_left = 16
	_toast.offset_right = -16
	_toast.offset_top = 70
	_toast.visible = false
	add_child(_toast)
	Keep.changed.connect(_draw_all)
	Keep.told.connect(tell)
	Keep.site.shown.connect(func(visible_now: bool) -> void:
		if visible_now:
			Keep.fetch())
	_start()


func _bar(content: Control, line_at: Side, pad := 5) -> PanelContainer:
	var bar := UiTheme.panel(content)
	var style := UiTheme.box(Color("15132e", 0.94), UiTheme.LINE, Color.TRANSPARENT, pad)
	style.set_corner_radius_all(0)
	style.set_border_width_all(0)
	style.set_border_width(line_at, 1)
	bar.add_theme_stylebox_override("panel", style)
	return bar


func _start() -> void:
	UiTheme.clear(_body)
	var problem: String = await Keep.fetch()
	if problem != "":
		var column := UiTheme.column(12)
		column.add_child(UiTheme.label(problem, UiTheme.BODY, UiTheme.TEXT, true))
		column.add_child(UiTheme.wide_button("Try again", "Primary", _start))
		_body.add_child(UiTheme.margin(column, 24, 60))
		return
	var at := Keep.site.place()
	go(at if PLACES.has(at) else ("ledger" if Keep.is_signed_in() else "ranks"))


func go(where: String) -> void:
	if not PLACES.has(where):
		return
	var next: QuiberyScreen
	match where:
		"orders": next = OrdersScreen.new()
		"desks": next = DesksScreen.new()
		"ranks": next = RanksScreen.new()
		_: next = LedgerScreen.new()
	UiTheme.clear(_body)
	place = where
	screen = next
	screen.go.connect(go)
	_body.add_child(screen)
	_draw_all()


func _draw_all() -> void:
	_draw_top()
	_draw_places()
	if screen:
		screen.draw_state()


func _draw_top() -> void:
	UiTheme.clear(_top)
	var state := Keep.state
	var head := UiTheme.row(8)
	head.add_child(UiTheme.sprite("coin", 28))
	var names := UiTheme.column(0)
	names.size_flags_horizontal = SIZE_EXPAND_FILL
	names.add_child(UiTheme.title("The Quibery", 19, UiTheme.GOLD))
	if not Keep.is_signed_in():
		names.add_child(UiTheme.label("A treasury run by your grown quibs.", UiTheme.SMALL, UiTheme.MUTED))
		head.add_child(names)
		head.add_child(UiTheme.button("Sign in", "Primary", Keep.go.bind("login")))
		_top.add_child(head)
		_room.rank = 0
		return
	var rank: Dictionary = state.get("rank", {})
	_room.rank = int(rank.get("number", 0))
	names.add_child(UiTheme.label("%s · %s" % [rank.get("name", ""), rank.get("room", "")], UiTheme.SMALL, UiTheme.TEXT))
	head.add_child(names)
	if str(state.get("quibery_rate", "")) != "":
		var rate := UiTheme.column(0)
		rate.add_child(UiTheme.word("Quibery rate", 11, UiTheme.MUTED))
		rate.add_child(UiTheme.word("%s%%" % state.quibery_rate, UiTheme.BODY, UiTheme.TIDE, true))
		head.add_child(rate)
	_top.add_child(head)
	var next: Variant = state.get("next_rank")
	if next is Dictionary:
		var bar := ProgressBar.new()
		bar.show_percentage = false
		bar.custom_minimum_size.y = 8
		bar.max_value = 1.0
		bar.value = progress_to(next)
		bar.mouse_filter = MOUSE_FILTER_IGNORE
		_top.add_child(bar)


## How far the player is towards a rank, from 0 to 1: the least of the four parts, so the bar never promises more than is there.
static func progress_to(rank: Dictionary) -> float:
	var have: Dictionary = Keep.state.get("progress", {})
	var needs: Dictionary = rank.get("needs", {})
	var least := 1.0
	for part: String in ["works", "days", "desks", "orders"]:
		var want := float(needs.get(part, 0))
		if want > 0:
			least = minf(least, float(have.get(part, 0)) / want)
	return clampf(least, 0.0, 1.0)


func _draw_places() -> void:
	if _places.get_child_count() == 0:
		for where: String in PLACES:
			var button := UiTheme.button(PLACES[where], "Place", go.bind(where))
			button.name = where
			button.icon = Art.sprite(ICONS[where])
			button.expand_icon = true
			button.icon_alignment = HORIZONTAL_ALIGNMENT_CENTER
			button.vertical_icon_alignment = VERTICAL_ALIGNMENT_TOP
			button.custom_minimum_size = Vector2(0, 58)
			button.size_flags_horizontal = SIZE_EXPAND_FILL
			button.add_theme_constant_override("icon_max_width", 24)
			_places.add_child(button)
	for button: Button in _places.get_children():
		button.theme_type_variation = &"PlaceChosen" if button.name == place else &"Place"
		var count := 0
		if button.name == "ledger":
			count = Keep.state.get("news", []).size()
		elif button.name == "orders":
			count = Keep.state.get("board", []).filter(func(one: Dictionary) -> bool: return not one.done).size()
		button.text = PLACES[button.name] + (" (%d)" % count if count > 0 else "")


func tell(text: String, is_good := true) -> void:
	_toast.text = text
	var style := UiTheme.box(UiTheme.GOLD if is_good else UiTheme.WARN, UiTheme.INK, Color(0, 0, 0, 0.4), 10)
	_toast.add_theme_stylebox_override("normal", style)
	_toast.visible = true
	if is_good:
		Sfx.play("coin")
	var shown_text := text
	await get_tree().create_timer(3.5).timeout
	if _toast.text == shown_text:
		_toast.visible = false
