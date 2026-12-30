class_name HoldemScreen
extends UiScreen
## One Hold'em table with other players: waiting for it to fill, the game, and how it ended.

const POLL := 1.5
const SLOW_POLL := 8.0
## The last cards stay on the table for a moment before the result.
const LINGER := 6.0

var table := 0
var told := {}
var _felt := HoldemFelt.new()
var _box := UiTheme.column(8)  # the felt or the list of players, in a scroll
var _scroll := UiScroll.new(8, 620.0)
var _controls := UiTheme.column(8)
var _is_sending := false
var _wait := 0.0
var _is_asking := false
var _raise := 0
var _raise_turn := -1
var _drawn := ""
var _lingers_until := 0
var _problem := ""
var _word := ""
var _pictures := {}


func _init(id: int) -> void:
	super()
	table = id
	title = "Hold'em"


func _ready() -> void:
	add_child(_scroll)
	_scroll.body.add_child(_felt)
	_scroll.body.add_child(_box)
	_felt.hide()
	var foot := UiTheme.margin(_controls, 12, 10)
	add_child(foot)
	resized.connect(func() -> void:
		var side := int(maxf(12.0, (size.x - UiTheme.WIDEST) / 2.0))
		foot.add_theme_constant_override("margin_left", side)
		foot.add_theme_constant_override("margin_right", side))
	look()


func _process(delta: float) -> void:
	_wait -= delta
	if _wait <= 0.0 and not _is_asking and not _is_sending and told.get("status") != "cancelled":
		look()


func on_shown() -> void:
	_wait = 0.0


func look() -> void:
	_is_asking = true
	var got: Dictionary = await Casino.site.ask("tables", "%d/?version=%d" % [table, int(told.get("version", -1))])
	_is_asking = false
	_wait = SLOW_POLL if told.get("status") == "finished" else POLL
	if got.has("gone"):
		_say_gone(got)
	elif got.get("table") is Dictionary and not _is_sending:
		_receive(got.table)


func send(what: String, more := {}) -> void:
	if _is_sending:
		return
	_is_sending = true
	_problem = ""
	_draw_controls()
	more["do"] = what
	var got: Dictionary = await Casino.site.ask("tables", "%d/" % table, more)
	_is_sending = false
	if got.has("gone"):
		_say_gone(got)
		return
	_problem = got.get("problem", "") if got.has("table") else "Your move may not have arrived. Check the table before you try again."
	if _problem != "":
		Sfx.play("refuse")
	if got.has("table"):
		_receive(got.table)
	_drawn = ""
	_draw_all()


func _say_gone(got: Dictionary) -> void:
	set_process(false)
	_felt.hide()
	UiTheme.clear(_controls)
	UiTheme.clear(_box)
	_box.add_child(UiTheme.panel(UiTheme.label(got.gone), UiTheme.WARN))
	if got.get("signIn") == true:
		_box.add_child(UiTheme.wide_button("Sign in", "Primary", Casino.go.bind("login")))


## Answers can overtake each other. An older one must not undo a newer one.
func _receive(next: Dictionary) -> void:
	if int(next.version) < int(told.get("version", -1)):
		return
	if next.get("unchanged") == true:
		_felt.set_clock(next.seconds_left)
		return
	var was: String = told.get("status", "")
	var had_turn: bool = told.get("choices") is Dictionary
	told = next
	title = told.name
	Casino.balance = Money.to_sats(told.balance)
	if was == "playing" and told.status in ["finished", "cancelled"]:
		_lingers_until = Time.get_ticks_msec() + int(LINGER * 1000)
		get_tree().create_timer(LINGER).timeout.connect(_draw_all)
	if told.choices is Dictionary and not had_turn:
		Sfx.play("turn")
	_felt.see = told
	_felt.set_clock(told.seconds_left)
	_fetch_pictures()
	_draw_all()


func _fetch_pictures() -> void:
	for player: String in told.quibs:
		var url: String = told.quibs[player].picture
		if _pictures.has(url) or not OS.has_feature("web"):
			continue
		_pictures[url] = true
		var request := HTTPRequest.new()
		add_child(request)
		request.request_completed.connect(func(_result: int, code: int, _headers: PackedStringArray, body: PackedByteArray) -> void:
			request.queue_free()
			var image := Image.new()
			if code == 200 and image.load_png_from_buffer(body) == OK:
				image.generate_mipmaps()
				_felt.pictures[player] = ImageTexture.create_from_image(image))
		request.request(Casino.site.address(url))


func _me() -> Dictionary:
	for seat: Dictionary in told.seats:
		if seat.is_you:
			return seat
	return {}


# ---------- Drawing ----------

func _draw_all() -> void:
	if told.is_empty():
		return
	var is_over: bool = told.status in ["finished", "cancelled"] and Time.get_ticks_msec() >= _lingers_until
	_felt.visible = not told.board.is_empty() or told.status == "playing" or told.status == "finished" or (told.status == "cancelled" and not is_over)
	if is_over:
		_felt.visible = false
	# Redrawn only when something else is to be seen, so that nothing under a finger moves.
	var key := str([told.status, is_over, told.version if told.status != "playing" else told.log])
	if key != _drawn:
		_drawn = key
		UiTheme.clear(_box)
		if told.status in ["waiting", "confirming"]:
			_draw_waiting()
		elif is_over:
			_draw_end()
		else:
			_draw_log()
	_draw_controls()


func _coins(amount: Variant) -> String:
	return "%s %s" % [Money.text(amount), told.coin]


func _draw_waiting() -> void:
	_box.add_child(UiTheme.title("Waiting for players", 19))
	_box.add_child(UiTheme.label("%d of %d seats taken. Each player puts in %s, and the last one left wins it all: %s at a full table. The others lose what they put in." % [
		told.seats.size(), int(told.seat_count), _coins(told.buy_in), _coins(told.full_pot)], UiTheme.BODY, UiTheme.MUTED))
	for i in int(told.seat_count):
		var row := UiTheme.row(10)
		if i < told.seats.size():
			var seat: Dictionary = told.seats[i]
			row.add_child(UiTheme.sprite("chip", 26))
			row.add_child(UiTheme.title(seat.name + (" (you)" if seat.is_you else "") + (", host" if seat.name == told.host else ""), UiTheme.BODY))
		else:
			row.add_child(UiTheme.label("Free seat", UiTheme.BODY, UiTheme.MUTED))
		_box.add_child(UiTheme.panel(row))
	_box.add_child(UiTheme.label("The game starts when the table is full, or when %s it. You can leave until then, and your chips come back at once. After that they stay in until someone wins. If everyone stops playing, the pot is shared by the points that each still has." % (
		"you start" if told.is_host else told.host + " starts"), UiTheme.SMALL, UiTheme.MUTED))


func _draw_end() -> void:
	if told.status == "finished":
		var me := _me()
		var is_mine: bool = not me.is_empty() and me.name == told.winner
		var row := UiTheme.row(12)
		row.add_child(UiTheme.sprite("crown", 52))
		row.add_child(UiTheme.title("You won the game" if is_mine else told.winner + " won the game", 20, UiTheme.GOLD))
		_box.add_child(row)
		_box.add_child(UiTheme.label("%s put in %s and got the pot of %s.%s" % [told.winner, _coins(told.buy_in), _coins(told.pot_of_game),
			" You lost your %s." % _coins(told.buy_in) if not me.is_empty() and not is_mine else ""]))
		var seats: Array = told.seats.duplicate()
		seats.sort_custom(func(one: Dictionary, other: Dictionary) -> bool: return int(one.place if one.place else 0) < int(other.place if other.place else 0))
		for seat: Dictionary in seats:
			_box.add_child(UiTheme.label("%d. %s" % [int(seat.place if seat.place else 1), seat.name]))
	elif told.was_shared:
		_box.add_child(UiTheme.title("This table is closed", 19))
		_box.add_child(UiTheme.label("Everyone stopped playing, so nobody won. The pot was shared by the points that each player still had."))
		for share: Dictionary in told.shares:
			_box.add_child(UiTheme.label("%s: %s" % [share.name, _coins(share.amount)]))
	else:
		_box.add_child(UiTheme.title("This table is closed", 19))
		_box.add_child(UiTheme.label("The game never started. Everyone has their chips back."))
	if told.hand_number:
		_box.add_child(UiTheme.wide_button("See every hand and check the cards", "Quiet", Casino.site.go.bind(told.record)))


func _draw_log() -> void:
	var facts := "Hand %d. Blinds %s." % [int(told.hand_number), " and ".join(told.blinds.map(func(one: float) -> String: return Money.thousands(int(one))))]
	_box.add_child(UiTheme.label(facts + " The winner gets %s." % _coins(told.pot_of_game), UiTheme.SMALL, UiTheme.MUTED, true))
	for line: String in told.log.slice(-3):
		_box.add_child(UiTheme.label(line, UiTheme.SMALL, UiTheme.MUTED, true))


func _draw_controls() -> void:
	UiTheme.clear(_controls)
	if told.is_empty():
		return
	if _problem != "":
		_controls.add_child(UiTheme.label(_problem, UiTheme.BODY, UiTheme.WARN, true))
	var me := _me()
	if told.status == "waiting":
		_draw_seat_buttons(me)
	elif told.status == "playing" and not me.is_empty():
		if me.away and not me.place:
			_controls.add_child(UiTheme.label("You missed two turns, so the table isn't waiting for you.", UiTheme.BODY, UiTheme.TEXT, true))
			_controls.add_child(UiTheme.wide_button("I'm back", "Primary", send.bind("back")))
		elif told.choices is Dictionary:
			_draw_moves(told.choices)
		elif told.your_hand != "":
			_controls.add_child(UiTheme.label("You have %s." % told.your_hand, UiTheme.BODY, UiTheme.TEXT, true))
	_controls.modulate.a = 0.55 if _is_sending else 1.0


func _draw_seat_buttons(me: Dictionary) -> void:
	if me.is_empty():
		if told.seats.size() < int(told.seat_count):
			if _word == "":
				_word = Casino.random_word()
			var row := UiTheme.row()
			var about := UiTheme.label("Your lucky word helps shuffle the cards. Everyone can see it after the game.", 12, UiTheme.MUTED)
			var field := FairSheet.word_field(_word)
			field.size_flags_horizontal = SIZE_EXPAND_FILL
			field.text_changed.connect(func(text: String) -> void: _word = text)
			row.add_child(about)
			row.add_child(field)
			_controls.add_child(row)
			_controls.add_child(UiTheme.wide_button("Put in %s and join" % _coins(told.buy_in), "Primary", func() -> void: send("join", {"word": _word})))
		return
	if told.is_host:
		var start := UiTheme.wide_button("Start the game", "Primary", send.bind("start"))
		start.disabled = told.seats.size() < 2
		_controls.add_child(start)
	var row := UiTheme.row()
	row.add_child(UiTheme.wide_button("Copy the invite link", "Button", func() -> void:
		Casino.site.copy(told.link)
		sheet_wanted.emit(UiSheet.new("Invite people", "The link is copied. Send it to anyone with an account on this site:\n" + told.link))))
	row.add_child(UiTheme.wide_button("Leave", "Quiet", send.bind("leave")))
	if told.is_host:
		row.add_child(UiTheme.wide_button("Close", "Quiet", send.bind("close")))
	_controls.add_child(row)


func _draw_moves(choices: Dictionary) -> void:
	if told.your_hand != "":
		_controls.add_child(UiTheme.label("You have %s." % told.your_hand, UiTheme.SMALL, UiTheme.MUTED, true))
	var raise_button := UiTheme.wide_button("", "Primary", func() -> void: _act("raise"))
	if choices.can_raise:
		var low := int(choices.min_raise_to)
		var high := int(choices.max_raise_to)
		if _raise_turn != int(told.turn):
			_raise_turn = int(told.turn)
			_raise = low
		var slider := HSlider.new()
		slider.min_value = low
		slider.max_value = high
		slider.step = 1
		slider.value = _raise
		slider.custom_minimum_size.y = 30
		slider.value_changed.connect(func(value: float) -> void:
			_raise = int(value)
			_label_raise(raise_button, choices))
		var quick := UiTheme.row(6)
		var call_now := float(choices.to_call)
		var by := func(part: float) -> int: return roundi(choices.bet + call_now + (choices.pot + call_now) * part)
		for one: Array in [["Smallest", low], ["Half pot", by.call(0.5)], ["Pot", by.call(1.0)], ["All in", high]]:
			var button := UiTheme.wide_button(one[0], "Quiet", func() -> void: slider.value = clampi(one[1], low, high))
			button.custom_minimum_size.y = 36
			quick.add_child(button)
		_controls.add_child(quick)
		_controls.add_child(slider)
	var row := UiTheme.row()
	row.add_child(UiTheme.wide_button("Fold", "Button", func() -> void: _act("fold")))
	row.add_child(UiTheme.wide_button("Check" if choices.can_check else "Call " + Money.thousands(int(choices.to_call)), "Button", func() -> void:
		_act("check" if choices.can_check else "call")))
	if choices.can_raise:
		_label_raise(raise_button, choices)
		row.add_child(raise_button)
	for button: Button in row.get_children():
		button.custom_minimum_size.y = 52
		button.add_theme_font_size_override("font_size", 15)
	_controls.add_child(row)


func _label_raise(button: Button, choices: Dictionary) -> void:
	var verb := "Bet" if choices.is_first_bet else "Raise to"
	button.text = "%s %s" % ["All in," if _raise >= int(choices.max_raise_to) else verb, Money.thousands(_raise)]


func _act(what: String) -> void:
	var data := {"turn": int(told.turn)}
	if what == "raise":
		data.amount = _raise
	send(what, data)
