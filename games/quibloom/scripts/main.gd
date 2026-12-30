extends Control
## Picks the screen from the pet's state and owns the panels, back button and safe area.
## The state decides, not the event, so anything that happened while the app was closed is shown too.

const EDGE := 12.0
const NOTICE_MS := 5000

var backdrop: Backdrop
var safe: MarginContainer
var holder: Control
var screen: UiScreen
var screen_name := ""
var sheet: UiSheet
var notice: PanelContainer
var notice_label: Label
var seen_form := ""  # the grown form whose evolve moment the player has already seen
var _notice_until := 0


func _ready() -> void:
	theme = UiTheme.build()
	get_tree().quit_on_go_back = false
	backdrop = Backdrop.new()
	backdrop.set_anchors_preset(PRESET_FULL_RECT)
	backdrop.mouse_filter = MOUSE_FILTER_IGNORE
	add_child(backdrop)
	safe = MarginContainer.new()
	safe.set_anchors_preset(PRESET_FULL_RECT)
	safe.mouse_filter = MOUSE_FILTER_IGNORE
	add_child(safe)
	holder = Control.new()
	holder.mouse_filter = MOUSE_FILTER_IGNORE
	safe.add_child(holder)
	get_viewport().size_changed.connect(_apply_safe_area)
	_apply_safe_area()
	_add_notice()
	seen_form = _load_seen()
	Game.changed.connect(_on_changed)
	Game.event.connect(_on_event)
	Game.trouble.connect(_tell)
	var tick := Timer.new()
	tick.wait_time = 1.0
	tick.autostart = true
	tick.timeout.connect(_on_changed)
	add_child(tick)
	_on_changed()


# --- Which screen -----------------------------------------------------------

func _wanted() -> String:
	if not Game.known:
		return "loading"
	match Game.pet.stage:
		Pet.Stage.EGG: return "adopt" if Game.needs_quib or Game.is_making() else "hatch"
		Pet.Stage.GONE: return "adopt" if Game.is_making() else "gone"
		Pet.Stage.EVOLVED:
			if seen_form != Game.pet.form:
				return "evolve"
	return "home"


func _on_changed() -> void:
	if Game.known and Game.pet.stage in [Pet.Stage.EGG, Pet.Stage.BABY]:
		_set_seen("")
	_sync()
	screen.refresh()
	_update_backdrop()
	if sheet_open() and sheet is BagSheet:
		(sheet as BagSheet).refresh()
	elif sheet_open() and sheet is PaySheet:
		(sheet as PaySheet).refresh()
	_refresh_notice()


func _on_event(event: String) -> void:
	if event == "round_refused" and screen is SparkGame and not (screen as SparkGame).finished:
		_show(_wanted())
		return
	if not event in ["hatched", "evolved", "left"]:  # those screens play their own when they open
		Sfx.play("used" if event.begins_with("used_") else event)
	# The screen that was up when it happened hears of it first.
	if screen:
		screen.on_event(event)
	_on_changed()


func _sync() -> void:
	var want := _wanted()
	if want == screen_name:
		return
	if screen:
		if want == "home" and screen_name in ["collection", "spark"]:
			return
		# Leaving and new eggs never wait. A growth moment waits for the round to end.
		if want in ["home", "evolve"] and screen.is_busy():
			return
	_show(want)


func _show(target: String) -> void:
	close_sheet()
	if screen:
		screen.go.disconnect(_on_go)
		holder.remove_child(screen)
		screen.queue_free()
	screen_name = target
	match target:
		"loading": screen = LoadingScreen.new()
		"adopt": screen = AdoptScreen.new()
		"hatch": screen = HatchScreen.new()
		"evolve": screen = EvolveScreen.new()
		"gone": screen = GoneScreen.new()
		"collection": screen = CollectionScreen.new()
		"spark": screen = SparkGame.new()
		_: screen = HomeScreen.new()
	screen.go.connect(_on_go)
	holder.add_child(screen)
	screen.set_anchors_and_offsets_preset(PRESET_FULL_RECT)
	_update_backdrop()
	screen.modulate.a = 0.0
	screen.create_tween().tween_property(screen, "modulate:a", 1.0, 0.25)


func _on_go(target: String) -> void:
	if target.begins_with("bag:"):  # out of this item
		_open_bag(target.trim_prefix("bag:"))
		return
	match target:
		"feed": _open_feed()
		"bag": _open_bag()
		"settings": _open_settings()
		"evolve_seen":
			_set_seen(Game.pet.form)
			_show(_wanted())
		"home": _show(_wanted())
		_: _show(target)


# --- Notices ----------------------------------------------------------------

## A line over everything else, for what the site has to say.
func _add_notice() -> void:
	var edge := MarginContainer.new()
	edge.set_anchors_preset(PRESET_TOP_WIDE)
	edge.mouse_filter = MOUSE_FILTER_IGNORE
	edge.z_index = 1
	for side: String in ["left", "top", "right"]:
		edge.add_theme_constant_override("margin_" + side, int(EDGE))
	add_child(edge)
	notice = PanelContainer.new()
	notice.mouse_filter = MOUSE_FILTER_IGNORE
	notice.add_theme_stylebox_override("panel", UiTheme.box(Color("35161c"), UiTheme.WARN, Color(UiTheme.WARN, 0.2), 12))
	notice_label = UiTheme.label("")
	notice.add_child(notice_label)
	notice.hide()
	edge.add_child(notice)


func _tell(line: String) -> void:
	notice_label.text = line
	_notice_until = Time.get_ticks_msec() + NOTICE_MS
	Sfx.play("refuse")
	_refresh_notice()


## No connection is worth saying for as long as it lasts.
func _refresh_notice() -> void:
	var off := Game.known and Game.lost != ""
	if off:
		notice_label.text = Game.lost
		_notice_until = 0
	notice.visible = off or Time.get_ticks_msec() < _notice_until


# --- Panels -----------------------------------------------------------------

func _open(title: String, text: String) -> UiSheet:
	return _put(UiSheet.new(title, text, _bottom_inset()))


func _put(panel: UiSheet) -> UiSheet:
	close_sheet()
	sheet = panel
	add_child(sheet)
	return sheet


func _bottom_inset() -> float:
	return float(safe.get_theme_constant("margin_bottom"))


func close_sheet() -> void:
	if is_instance_valid(sheet):
		sheet.close()
	sheet = null


func sheet_open() -> bool:
	return is_instance_valid(sheet) and not sheet.is_queued_for_deletion()


func _open_feed() -> void:
	var baby := Game.pet.stage == Pet.Stage.BABY
	var about := "What you feed it shapes how it grows." if baby else ""
	if Game.held("sun_drop") + Game.held("moon_drop") + Game.held("big_sun") + Game.held("big_moon") == 0:
		about = "You are out of drops. Tap one to see how to get more."
	var s := _open("Which drop?", about)
	var drops := UiTheme.row(10)
	drops.name = "Drops"
	for kind: String in ["sun", "moon"]:
		var id := kind + "_drop"
		var has := Game.held(id) > 0
		var b := _drop(id, "%s (%d)" % [UiWords.item_name(id), Game.held(id)], Game.feed.bind(kind) if has else _on_go.bind("bag:" + id), kind)
		b.set_ready_look(has)
		drops.add_child(b)
	s.body.add_child(drops)
	var big := UiTheme.row(10)
	big.name = "BigDrops"
	for id: String in ["big_sun", "big_moon"]:
		if Game.held(id) > 0:
			big.add_child(_drop(id, "%s (%d)" % [UiWords.item_name(id), Game.held(id)], Game.use.bind(id)))
	if big.get_child_count() > 0:
		s.body.add_child(UiTheme.label("From your bag. A big drop counts as two.", UiTheme.SMALL, UiTheme.MUTED))
		s.body.add_child(big)
	else:
		big.free()
	s.add_button("Not now", "Quiet", Callable())


func _drop(id: String, word: String, action: Callable, picture := "") -> CareButton:
	var b := CareButton.new(picture if picture != "" else id, word)
	b.custom_minimum_size.y = 96
	b.name = id
	b.pressed.connect(func() -> void:
		close_sheet()
		action.call())
	return b


func _open_settings() -> void:
	var s := _open("Settings", "")
	s.add_button("Sound: on" if Sfx.enabled else "Sound: off", "Button", func() -> void:
		Sfx.enabled = not Sfx.enabled
		_open_settings())
	if Game.can_reroll():
		s.add_button("Burn my quib for a new one", "Danger", Game.reroll)
	s.add_button("Close", "Quiet", Callable())


func _open_bag(missing := "") -> void:
	var bag := BagSheet.new(_bottom_inset(), missing)
	bag.skip_asked.connect(_confirm_skip)
	bag.pay_asked.connect(_open_pay)
	_put(bag)


func _open_pay() -> void:
	var pay := PaySheet.new(_bottom_inset())
	pay.back_asked.connect(_open_bag)
	_put(pay)
	Game.look_in_wallet()


## Says what the skip will do to this very pet. Losing it is then the player's own choice.
func _confirm_skip(id: String) -> void:
	var name_of_skip := UiWords.item_name(id)
	var s := _open("%s?" % name_of_skip, UiWords.skip_warning(Game.pet, id))
	var after := Game.pet.after_skip(Game.SKIPS[id] * 3600.0)
	if after.is_alive():
		var needs := UiTheme.row(12)
		needs.name = "After"
		for need in UiTheme.NEEDS:
			var meter := NeedMeter.new(need)
			meter.show_value(after.get(need))
			needs.add_child(meter)
		s.body.add_child(UiTheme.label("Needs after the skip", UiTheme.SMALL, UiTheme.MUTED))
		s.body.add_child(needs)
	s.add_button("Don't skip", "Primary", Callable())
	s.add_button(name_of_skip if after.is_alive() else "Skip and lose %s" % UiWords.pet_name(Game.pet), "Danger", Game.use.bind(id))


# --- Back button and system -------------------------------------------------

func _notification(what: int) -> void:
	match what:
		NOTIFICATION_WM_GO_BACK_REQUEST: go_back()
		NOTIFICATION_APPLICATION_FOCUS_IN: _apply_safe_area()


func _unhandled_key_input(event: InputEvent) -> void:
	if event.is_action_pressed("ui_cancel"):
		go_back()


## Returns false when there was nothing to close.
func go_back() -> bool:
	if sheet_open():
		close_sheet()
		return true
	match screen_name:
		"collection", "spark":
			if screen is SparkGame and (screen as SparkGame).stop():
				return true  # the round was in overtime, so it counts
			_show(_wanted())
			return true
		"evolve":
			_on_go("evolve_seen")
			return true
	return false


func _hour() -> float:
	return fposmod(Game.now() + Game.pet.utc_offset, 86400.0) / 3600.0


func _update_backdrop() -> void:
	backdrop.hour = _hour()
	backdrop.light_on = Game.pet.light_on
	backdrop.bare = screen is SparkGame


func _apply_safe_area() -> void:
	if not safe:
		return
	var window := Vector2(DisplayServer.window_get_size())
	var area := Rect2(Vector2.ZERO, window)
	if OS.has_feature("mobile"):
		area = Rect2(DisplayServer.get_display_safe_area())
	set_insets(insets_for(area, window, get_viewport_rect().size))


## Margins (left, top, right, bottom) in layout units for a safe area in window pixels.
static func insets_for(area: Rect2, window: Vector2, view: Vector2) -> Vector4:
	if window.x <= 0.0 or window.y <= 0.0 or area.size.x <= 0.0 or area.size.y <= 0.0:
		return Vector4(EDGE, EDGE, EDGE, EDGE)
	var k := view / window
	return Vector4(
		maxf(EDGE, area.position.x * k.x + 4.0), maxf(EDGE, area.position.y * k.y + 4.0),
		maxf(EDGE, (window.x - area.end.x) * k.x + 4.0), maxf(EDGE, (window.y - area.end.y) * k.y + 4.0))


func set_insets(m: Vector4) -> void:
	safe.add_theme_constant_override("margin_left", int(m.x))
	safe.add_theme_constant_override("margin_top", int(m.y))
	safe.add_theme_constant_override("margin_right", int(m.z))
	safe.add_theme_constant_override("margin_bottom", int(m.w))


# --- Remembering which evolve moment was seen -------------------------------

func _seen_path() -> String:
	var custom := OS.get_environment("QUIBLOOM_SAVE")
	return custom + ".ui" if custom != "" else "user://ui.txt"


func _load_seen() -> String:
	return FileAccess.get_file_as_string(_seen_path()).strip_edges() if FileAccess.file_exists(_seen_path()) else ""


func _set_seen(form: String) -> void:
	if form == seen_form:
		return
	seen_form = form
	var f := FileAccess.open(_seen_path(), FileAccess.WRITE)
	if f:
		f.store_string(form)
