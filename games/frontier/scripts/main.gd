extends Control
## The frame around every screen: what the player has on top, the places below, and which screen is shown.

const ICONS := {"town": "cabin", "market": "stall_berry", "lodge": "lodge", "watch": "tower", "harbour": "harbour", "guilds": "guildhall", "runes": "workshop"}
const PLACES := {"town": "Town", "market": "Market", "lodge": "Lodge", "watch": "Tower", "harbour": "Harbour", "guilds": "Guilds", "runes": "Runes"}

var screen: UiScreen
var sheet: UiSheet
var place := ""
var _purse := UiTheme.row(10)
var _body := UiTheme.column(0)
var _places := UiTheme.row(2)
var _marks: Dictionary[String, Control] = {}
var _toast: Label
var _wait := 0.0


func _ready() -> void:
	theme = UiTheme.build()
	add_child(Backdrop.new())
	var all := UiTheme.column(0)
	all.set_anchors_preset(PRESET_FULL_RECT)
	add_child(all)
	all.add_child(_bar(_purse, SIDE_BOTTOM))
	_body.size_flags_vertical = SIZE_EXPAND_FILL
	all.add_child(_body)
	all.add_child(_bar(_places, SIDE_TOP, 3))
	_toast = UiTheme.title("", UiTheme.BODY, UiTheme.INK, true)
	_toast.set_anchors_and_offsets_preset(PRESET_TOP_WIDE)
	_toast.offset_left = 16
	_toast.offset_right = -16
	_toast.offset_top = 60
	_toast.visible = false
	add_child(_toast)
	Town.changed.connect(_draw_all)
	Town.told.connect(tell)
	Town.site.shown.connect(func(visible_now: bool) -> void:
		if visible_now:
			Town.fetch())
	_start()


func _bar(content: Control, line_at: Side, pad := 5) -> PanelContainer:
	var bar := UiTheme.panel(content)
	var style := UiTheme.box(Color("15132e"), UiTheme.LINE, Color.TRANSPARENT, pad)
	style.set_corner_radius_all(0)
	style.set_border_width_all(0)
	style.set_border_width(line_at, 1)
	bar.add_theme_stylebox_override("panel", style)
	return bar


func _start() -> void:
	UiTheme.clear(_body)
	var problem: String = await Town.fetch()
	if problem != "":
		var column := UiTheme.column(12)
		column.add_child(UiTheme.label(problem, UiTheme.BODY, UiTheme.TEXT, true))
		column.add_child(UiTheme.wide_button("Try again", "Primary", _start))
		_body.add_child(UiTheme.margin(column, 24, 60))
		return
	var at := Town.site.place()
	go(at if PLACES.has(at) else "town")


func go(where: String) -> void:
	if not PLACES.has(where):
		return
	var next: UiScreen
	match where:
		"market": next = MarketScreen.new()
		"lodge": next = LodgeScreen.new()
		"watch": next = WatchScreen.new()
		"harbour": next = HarbourScreen.new()
		"guilds": next = GuildsScreen.new()
		"runes": next = RunesScreen.new()
		_: next = TownScreen.new()
	UiTheme.clear(_body)
	place = where
	screen = next
	screen.go.connect(go)
	screen.sheet_wanted.connect(show_sheet)
	_body.add_child(screen)
	_draw_all()


func _draw_all() -> void:
	UiTheme.clear(_purse)
	if Town.me().is_empty():
		_purse.add_child(UiTheme.title("  " + str(Town.state.get("title", "")), 17))
		_purse.add_child(UiTheme.button("Sign in to play", "Primary", func() -> void: Town.site.go("login")))
	else:
		# With EVR there are five to fit next to each other on a phone.
		var is_tight := Town.has("evr") > 0
		_purse.add_theme_constant_override("separation", 5 if is_tight else 10)
		for unit in Town.UNITS:
			if unit == "evr" and Town.has(unit) == 0:
				continue
			var one := UiTheme.row(2 if is_tight else 4)
			one.size_flags_horizontal = SIZE_EXPAND_FILL
			one.add_child(UiTheme.sprite(unit, 18 if is_tight else 22))
			var amount := UiTheme.word(short(Town.has(unit)), UiTheme.SMALL, UiTheme.GOLD if unit == "coin" else UiTheme.TEXT, true)
			amount.size_flags_vertical = SIZE_SHRINK_CENTER
			one.add_child(amount)
			_purse.add_child(one)
		_purse.add_child(UiTheme.button("Wallet", "Quiet", func() -> void: Town.site.go("wharf")))
	_draw_places()
	if screen:
		screen.draw_state()


## The places below stay as they are, so that no tap gets lost. Only the chosen one changes, and the dot of the lodge.
func _draw_places() -> void:
	if _places.get_child_count() == 0:
		for where: String in PLACES:
			var button := UiTheme.button(PLACES[where], "Place", go.bind(where))
			button.name = where
			button.icon = Art.sprite(ICONS[where])
			button.expand_icon = true
			button.icon_alignment = HORIZONTAL_ALIGNMENT_CENTER
			button.vertical_icon_alignment = VERTICAL_ALIGNMENT_TOP
			button.texture_filter = TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
			button.size_flags_horizontal = SIZE_EXPAND_FILL
			button.custom_minimum_size = Vector2(0, 54)
			var dot := Panel.new()
			dot.add_theme_stylebox_override("panel", UiTheme.box(UiTheme.WARN, UiTheme.INK, Color(UiTheme.WARN, 0.5), 0))
			dot.mouse_filter = MOUSE_FILTER_IGNORE
			dot.set_anchors_and_offsets_preset(PRESET_CENTER_TOP)
			dot.offset_left = 9
			dot.offset_right = 19
			dot.offset_top = 4
			dot.offset_bottom = 14
			button.add_child(dot)
			_marks[where] = dot
			_places.add_child(button)
	var loans: Variant = Town.state.get("lodge", {}).get("loans", [])
	for button: Button in _places.get_children():
		button.theme_type_variation = &"PlaceChosen" if button.name == place else &"Place"
		_marks[str(button.name)].visible = button.name == "lodge" and loans is Array and loans.any(
			func(loan: Dictionary) -> bool: return loan.get("status", "good") != "good")


## An amount that fits in the bar: 950, 96.2, 12.5k or 3.2M.
static func short(sats: int) -> String:
	var whole := float(sats) / Money.SATS
	if whole >= 1e6:
		return "%.1fM" % (floorf(whole / 1e5) / 10.0)
	if whole >= 1e4:
		return "%.1fk" % (floorf(whole / 100.0) / 10.0)
	return Money.thousands(floori(whole)) if whole >= 100.0 else Money.show(floori(whole * 10.0) * 10000000) if whole >= 10.0 else Money.show(floori(whole * 100.0) * 1000000)


func _process(delta: float) -> void:
	_wait += delta
	if Town.state.is_empty() or Town.busy or is_instance_valid(sheet):
		return
	# Sooner when something ends, such as a quib that comes home.
	var due := false
	for one: Dictionary in Town.me().get("residents", []):
		due = due or one.left != null and Town.left(one.left) <= 0.0
	if _wait >= (4.0 if due else Town.LOOK_AGAIN):
		_wait = 0.0
		Town.fetch()


func tell(text: String, is_good := true) -> void:
	if is_good and Town.to_loans != "":
		text += " %s of it paid back your loan." % LodgeWords.about(Town.to_loans)
	Town.to_loans = ""
	_toast.text = text
	var style := UiTheme.box(UiTheme.GOLD if is_good else UiTheme.WARN, UiTheme.INK, Color(UiTheme.NIGHT, 0.6), 10)
	_toast.add_theme_stylebox_override("normal", style)
	_toast.visible = true
	_toast.modulate.a = 1.0
	move_child(_toast, -1)
	var tween := create_tween()
	tween.tween_interval(1.5 + text.length() * 0.05)
	tween.tween_property(_toast, "modulate:a", 0.0, 0.3)
	tween.tween_callback(func() -> void: _toast.visible = false)


func show_sheet(next: UiSheet) -> void:
	if is_instance_valid(sheet):
		sheet.close()
	sheet = next
	add_child(sheet)


func _unhandled_key_input(event: InputEvent) -> void:
	if event.pressed and not event.echo and event.keycode == KEY_ESCAPE and is_instance_valid(sheet):
		sheet.close()
