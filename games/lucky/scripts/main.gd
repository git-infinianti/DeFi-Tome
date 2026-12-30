extends Control
## The frame around every screen: the bar on top, the questions that come first, and which screen is shown.

var screen: UiScreen
var sheet: UiSheet
var place := "floor"
var _bar := UiTheme.row(6)
var _back: Button
var _title := UiTheme.title("", 17)
var _balance := UiTheme.word("", 15, UiTheme.GOLD, true)
var _help: Button
var _sound: Button
var _body := UiTheme.column(0)


func _ready() -> void:
	theme = UiTheme.build()
	add_child(Backdrop.new())
	var all := UiTheme.column(0)
	all.set_anchors_preset(PRESET_FULL_RECT)
	add_child(all)
	var top := UiTheme.panel(_bar)
	var style := UiTheme.box(Color("1a1330"), UiTheme.LINE, Color.TRANSPARENT, 5)
	style.set_corner_radius_all(0)
	style.set_border_width_all(0)
	style.border_width_bottom = 1
	top.add_theme_stylebox_override("panel", style)
	all.add_child(top)
	_build_bar()
	_body.size_flags_vertical = SIZE_EXPAND_FILL
	all.add_child(_body)
	Casino.money_changed.connect(_draw_bar)
	Casino.site.shown.connect(func(visible_now: bool) -> void:
		if visible_now and screen:
			screen.on_shown())
	_start()


func _build_bar() -> void:
	_back = UiTheme.button("‹", "Quiet", go.bind("floor"))
	_title.max_lines_visible = 1
	_title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_title.autowrap_mode = TextServer.AUTOWRAP_OFF
	_title.clip_text = true
	_title.size_flags_vertical = SIZE_SHRINK_CENTER
	_help = UiTheme.button("?", "Quiet", _show_rules)
	_sound = UiTheme.button("", "Quiet", func() -> void:
		Sfx.enabled = not Sfx.enabled
		_draw_bar())
	var speaker := Control.new()
	speaker.set_anchors_preset(PRESET_FULL_RECT)
	speaker.mouse_filter = MOUSE_FILTER_IGNORE
	speaker.draw.connect(_draw_speaker.bind(speaker))
	_sound.add_child(speaker)
	var chips := UiTheme.row(4)
	chips.add_child(UiTheme.sprite("chip", 24))
	_balance.size_flags_vertical = SIZE_SHRINK_CENTER
	chips.add_child(_balance)
	for one: Control in [_back, _title, chips, _help, _sound]:
		_bar.add_child(one)
	for one: Button in [_back, _help, _sound]:
		one.custom_minimum_size = Vector2(38, 40)
	_draw_bar()


func _draw_bar() -> void:
	_back.visible = place != "floor"
	_title.text = "  " + screen.title if screen and place == "floor" else screen.title if screen else ""
	_balance.text = Money.show(Casino.balance)
	_balance.get_parent().visible = Casino.floor.get("is_signed_in", false)
	var is_game := screen is TableScreen
	_help.visible = is_game
	_sound.get_child(0).queue_redraw()


## A speaker, with waves while sound is on and a cross while it is off.
func _draw_speaker(on: Control) -> void:
	var at := on.size / 2.0 - Vector2(4, 0)
	var ink := UiTheme.GOLD if Sfx.enabled else UiTheme.MUTED
	on.draw_colored_polygon([at + Vector2(-8, -3), at + Vector2(-4, -3), at + Vector2(1, -8), at + Vector2(1, 8), at + Vector2(-4, 3), at + Vector2(-8, 3)], ink)
	if Sfx.enabled:
		on.draw_arc(at, 6.5, -0.8, 0.8, 8, ink, 1.8, true)
		on.draw_arc(at, 11.0, -0.8, 0.8, 10, ink, 1.8, true)
	else:
		on.draw_line(at + Vector2(5, -4), at + Vector2(12, 4), ink, 1.8, true)
		on.draw_line(at + Vector2(5, 4), at + Vector2(12, -4), ink, 1.8, true)


func _start() -> void:
	var problem: String = await Casino.fetch()
	if problem != "":
		UiTheme.clear(_body)
		var column := UiTheme.column(12)
		column.add_child(UiTheme.label(problem, UiTheme.BODY, UiTheme.TEXT, true))
		column.add_child(UiTheme.wide_button("Try again", "Primary", _start))
		_body.add_child(UiTheme.margin(column, 24, 60))
		return
	UiTheme.clear(_body)
	go(Casino.site.place())


## Shows a screen. A game first asks for what it needs: someone who is signed in and has said that they are an adult.
func go(where: String) -> void:
	if screen is TableScreen and screen.is_busy():
		if screen.busy == "showing":
			Motion.skip()
		return
	if where == "":
		where = "floor"
	var game := Casino.game(where)
	if (not game.is_empty() or where.begins_with("table-")) and not _may_play(where):
		if screen == null:
			go("floor")
		return
	var next: UiScreen
	if not game.is_empty():
		next = TableScreen.new(game)
	elif where == "daily" and Casino.floor.daily is Dictionary:
		next = DailyScreen.new()
	elif where.begins_with("table-"):
		next = HoldemScreen.new(where.trim_prefix("table-").to_int())
	else:
		if where not in ["floor", "holdem"]:
			_tell.call_deferred("This isn't open right now", "Here are the other games.")
		next = FloorScreen.new()
		if screen:
			Casino.fetch()
	if screen:
		_body.remove_child(screen)
		screen.queue_free()
	place = "floor" if next is FloorScreen else where
	screen = next
	screen.go.connect(go)
	screen.sheet_wanted.connect(show_sheet)
	_body.add_child(screen)
	if where == "holdem":
		screen.show_tables()
	_draw_bar()


func _process(_delta: float) -> void:
	if screen and _title.text.strip_edges() != screen.title:
		_draw_bar()


func _may_play(where: String) -> bool:
	if not Casino.floor.is_signed_in:
		var ask := UiSheet.new("Sign in to play", "You need an account on this site to play, because your chips are kept there for you.")
		ask.add_button("Sign in", "Primary", Casino.go.bind("login"))
		var game := Casino.game(where)
		if not game.is_empty():
			ask.add_button("See how it's played", "Button", func() -> void: show_sheet(RulesSheet.of(game)))
		show_sheet(ask)
		return false
	if not Casino.floor.is_adult:
		var ask := UiSheet.new("Are you 18 or older?", "Games with bets are only for adults. We ask this once and remember it for your account.")
		ask.add_button("Yes, I'm 18 or older", "Primary", func() -> void:
			if await Casino.confirm_adult():
				go(where)
			else:
				_tell("That didn't work", "The site can't be reached right now. Try again in a moment."))
		ask.add_button("No, go back", "Quiet")
		show_sheet(ask)
		return false
	return true


func _tell(heading: String, text: String) -> void:
	show_sheet(UiSheet.new(heading, text))


func show_sheet(next: UiSheet) -> void:
	if is_instance_valid(sheet):
		sheet.close()
	sheet = next
	add_child(sheet)


func _show_rules() -> void:
	if screen is TableScreen:
		var rules := RulesSheet.of(screen.info)
		if not screen.state.is_empty():
			rules.add_button("How you can tell it's fair", "Button", _show_fair)
			rules.body.move_child(rules.body.get_child(-1), 0)
		show_sheet(rules)


func _show_fair() -> void:
	if screen is TableScreen and not screen.state.is_empty():
		show_sheet(FairSheet.of(screen))


func _unhandled_key_input(event: InputEvent) -> void:
	if not event.pressed or event.echo:
		return
	if event.keycode == KEY_ESCAPE:
		if is_instance_valid(sheet):
			sheet.close()
		elif place != "floor":
			go("floor")
	elif event.keycode in [KEY_SPACE, KEY_ENTER] and not is_instance_valid(sheet) and screen:
		screen.on_accept()
