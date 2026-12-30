class_name TableScreen
extends UiScreen
## The table around every game: chips, bets, the connection to the site and the result in words.
## The site decides every result (Tome/Lucky/api.py). Nothing here can change one: this only asks, waits and shows.

static var views := {
	"lucky-lanterns": SlotsView, "night-garden": SlotsView, "tide-pool": SlotsView, "starfall": SlotsView,
	"wheel": MoonWheelView, "light-drop": LightDropView, "scratch": ScratchView, "thorns": ThornsView,
	"blackjack": BlackjackView, "video-poker": VideoPokerView, "three-card": ThreeCardView, "baccarat": BaccaratView,
	"high-low": HighLowView,
}
const LEGENDS := {"wheel": "Wheel", "light-drop": "Risk", "thorns": "Thorns", "baccarat": "Bet on"}
const RETRIES: Array[float] = [0.6, 1.5, 3.0]
## A second tap this soon is a double tap and is not meant to skip anything.
const DOUBLE_TAP := 350

var info := {}
var view: GameView
## The answer of the site, or {} until the first one.
var state := {}
var round := {}
## "", "asking", "showing" or "lost".
var busy := "asking"
var bet := 0
var choice := ""
var word := ""
var _busy_since := 0
var _advice_open := false

var _result := UiTheme.label("", UiTheme.BODY, UiTheme.TEXT, true)
var _details := UiTheme.column(8)
var _notice := UiTheme.column(8)
var _notice_box := UiTheme.panel(_notice, UiTheme.WARN)
var _controls := UiTheme.column(8)
var _bet_box := UiTheme.column(8)
var _move_box := UiTheme.column(8)
var _bet_button: Button
var _less: Button
var _more: Button
var _quick := UiTheme.row(6)
var _choices := UiTheme.row(6)
var _play: Button
var _note := UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED, true)
var _scroll := UiScroll.new(8)


func _init(game: Dictionary) -> void:
	super()
	info = game
	title = info.name
	view = views[info.slug].new()
	view.rules = info.rules
	view.moved.connect(_move)
	view.offered.connect(_offer)
	view.gui_input.connect(_on_stage_input)
	if not info.choices.is_empty():
		choice = info.choices[0][0]


func _ready() -> void:
	_scroll.body.add_child(view)
	_scroll.body.add_child(_result)
	_scroll.body.add_child(_details)
	_scroll.body.add_child(_notice_box)
	add_child(_scroll)
	_result.custom_minimum_size.y = 44  # room for two lines, so that the picture keeps its size
	_notice_box.hide()
	var foot := UiTheme.margin(_controls, 12, 10)
	add_child(foot)
	resized.connect(func() -> void:
		var side := int(maxf(12.0, (size.x - UiTheme.WIDEST) / 2.0))
		foot.add_theme_constant_override("margin_left", side)
		foot.add_theme_constant_override("margin_right", side))
	_build_controls()
	_controls.hide()
	view.idle(choice)
	load_state()


func _build_controls() -> void:
	_controls.add_child(_bet_box)
	_controls.add_child(_move_box)
	_move_box.hide()
	if not info.choices.is_empty():
		var word_box := UiTheme.word(LEGENDS.get(info.slug, "Choose"), UiTheme.SMALL, UiTheme.MUTED)
		word_box.size_flags_vertical = SIZE_SHRINK_CENTER
		_choices.add_child(word_box)
		for one: Array in info.choices:
			var button := UiTheme.button(one[1], "Quiet", _choose.bind(one[0]))
			button.set_meta("value", one[0])
			button.size_flags_horizontal = SIZE_EXPAND_FILL
			button.custom_minimum_size.y = 40
			button.clip_text = true
			_choices.add_child(button)
		_bet_box.add_child(_choices)
	var row := UiTheme.row(6)
	_less = UiTheme.button("−", "Button", _step.bind(-1))
	_more = UiTheme.button("+", "Button", _step.bind(1))
	_bet_button = UiTheme.button("", "Quiet", _type_bet)
	_bet_button.size_flags_horizontal = SIZE_EXPAND_FILL
	_bet_button.add_theme_font_size_override("font_size", 17)
	_bet_button.add_theme_color_override("font_color", UiTheme.TEXT)
	for one: Control in [_less, _bet_button, _more]:
		row.add_child(one)
	_bet_box.add_child(row)
	_bet_box.add_child(_quick)
	_play = UiTheme.button(view.start_label(), "Primary", _begin)
	_play.custom_minimum_size.y = 54
	_bet_box.add_child(_play)
	_bet_box.add_child(_note)


func is_busy() -> bool:
	return busy == "asking" or busy == "showing"


func on_accept() -> void:
	if busy != "":
		_quicker()
	elif is_open():
		for button in _move_box.find_children("*", "Button", true, false):
			if button.theme_type_variation == &"Primary" and not button.disabled:
				button.pressed.emit()
				return
	else:
		_begin()


func is_open() -> bool:
	return not round.is_empty() and not round.is_done


# ---------- The bet ----------

func need() -> int:
	var machine: Variant = state.get("machine")
	return maxi(1, Money.to_sats(machine.min_bet if machine is Dictionary else state.min_bet))


func highest() -> int:
	if info.machine != null:
		return Money.to_sats(state.machine.highest) if state.machine is Dictionary else 0
	return maxi(0, Money.to_sats(state.highest.get(info.slug, "0")))


## The most that can be bet now.
func cap() -> int:
	var step := maxi(1, Money.to_sats(state.step))
	@warning_ignore("integer_division")
	return mini(highest(), Money.to_sats(state.balance)) / step * step


func ladder() -> Array[int]:
	var steps: Array[float] = [1, 2, 3, 4, 5, 10, 15, 20, 25, 50, 75]
	var ten := 100.0
	while ten <= 1e10:
		for one: float in [1.0, 1.5, 2.0, 2.5, 5.0, 7.5]:
			steps.append(ten * one)
		ten *= 10.0
	var found: Array[int] = []
	for step in steps:
		# Counted in chips first, so that nothing grows past what a number can hold.
		if step * need() > cap() + 0.5:
			break
		found.append(need() * int(step))
	if not found.is_empty() and found[-1] != cap():
		found.append(cap())
	return found


func set_bet(sats: int, remembers := true) -> void:
	var step := maxi(1, Money.to_sats(state.step))
	@warning_ignore("integer_division")
	bet = maxi(need(), mini(cap(), sats / step * step))
	if remembers:
		Casino.remember("bet-" + info.id, Money.plain(bet))
	_draw_bet()
	if busy == "" and round.is_empty():
		view.bet = bet
		view.idle(choice)


func _step(way: int) -> void:
	if busy != "":
		return
	var next := need() if way < 0 else cap()
	var steps := ladder()
	if way < 0:
		steps.reverse()
	for one in steps:
		if (one - bet) * way > 0:
			next = one
			break
	set_bet(next)


func _type_bet() -> void:
	if busy != "":
		return
	var pad := AmountSheet.new("Your bet", "From %s to %s %s" % [Money.show(need()), Money.show(cap()), Casino.coin()], need(), cap())
	pad.chosen.connect(set_bet)
	sheet_wanted.emit(pad)


func _choose(value: String) -> void:
	if busy != "":
		return
	choice = value
	_draw_bet()
	if not is_open():
		round = {}
		_clear_result()
		view.bet = bet
		view.idle(choice)


func _draw_bet() -> void:
	var steps := ladder()
	_less.disabled = steps.is_empty() or steps[0] >= bet
	_more.disabled = steps.is_empty() or steps[-1] <= bet
	_bet_button.text = "%s %s" % [Money.show(bet), Casino.coin()]
	UiTheme.clear(_quick)
	for times: int in [1, 5, 10, 25, 50, 100, 500, 1000]:
		var one := times * need()
		if one > cap() or _quick.get_child_count() == 5:
			break
		var button := UiTheme.button(Money.show(one), "Chosen" if one == bet else "Quiet", func() -> void:
			if busy == "":
				set_bet(one))
		button.size_flags_horizontal = SIZE_EXPAND_FILL
		button.custom_minimum_size.y = 38
		_quick.add_child(button)
	for button: Control in _choices.get_children():
		if button is Button:
			button.theme_type_variation = &"Chosen" if button.get_meta("value") == choice else &"Quiet"
	_play.text = "%s for %s" % [view.start_label(), Money.show(bet)]
	_note.text = "Bets here: %s to %s" % [Money.show(need()), Money.show(highest())]


# ---------- What stands in the way of a new round ----------

## [sentence, label of the button, action], or [].
func obstacle() -> Array:
	var open: Variant = state.get("round")
	if open is Dictionary and not open.is_done and open.game != info.slug:
		var at := _place_of(open)
		return ["You left a round open in another game. Finish it first.", "Go to it", go.emit.bind(at)]
	var cashier := Casino.go.bind("cashier")
	var floor := go.emit.bind("floor")
	if state.is_paused:
		return ["This casino is closed for bets right now. Your chips are safe, and you can still cash out.", "Go to the cashier", cashier]
	if info.machine != null and not state.machine is Dictionary:
		return ["This machine has closed: its pool could no longer pay the biggest win. Your chips and all you won are safe.", "See the other games", floor]
	var have := Money.to_sats(state.balance)
	if have < need():
		var least := "%s %s" % [Money.show(need()), Casino.coin()]
		return ["You have less than the smallest bet, which is %s." % least if have else "You have no chips here yet. The smallest bet is %s." % least,
			"Go to the cashier", cashier]
	if highest() < need():
		return ["This machine is paused right now. Your chips are safe." if info.machine != null
			else "The bank is too low for this game right now. Your chips are safe. Try another game, or come back later.", "See the other games", floor]
	return []


func _place_of(open: Dictionary) -> String:
	var known: Variant = Casino.floor.get("open_round")
	if known is Dictionary and known.game == open.game and known.machine != null:
		return "machine-%d" % int(known.machine)
	return open.game


# ---------- Drawing ----------

func say(text: String, label := "", action := Callable()) -> void:
	UiTheme.clear(_notice)
	_notice_box.visible = text != ""
	if text == "":
		return
	_notice.add_child(UiTheme.label(text))
	if label != "":
		_notice.add_child(UiTheme.wide_button(label, "Primary", action))
	_scroll_to_end()


func _scroll_to_end() -> void:
	for i in 2:
		if not is_inside_tree():
			return
		await get_tree().process_frame
	if _notice_box.visible:
		_scroll.ensure_control_visible(_notice_box)


func _clear_result() -> void:
	_result.text = ""
	_result.add_theme_color_override("font_color", UiTheme.TEXT)
	_result.remove_theme_font_override("font")
	UiTheme.clear(_details)
	_scroll.scroll_vertical = 0


func _set_busy(next: String) -> void:
	if next != "" and busy == "":
		_busy_since = Time.get_ticks_msec()
	busy = next
	view.locked = next != ""
	_controls.modulate.a = 0.55 if next == "asking" else 1.0


func _draw_controls() -> void:
	var stop := [] if is_open() else obstacle()
	_controls.visible = is_open() or stop.is_empty()
	_bet_box.visible = not is_open() and stop.is_empty()
	_move_box.visible = is_open()
	if not stop.is_empty() and not _notice_box.visible:
		say(stop[0], stop[1], stop[2])
	if _bet_box.visible:
		set_bet(bet, false)
	if is_open():
		_draw_moves()


func _draw_moves() -> void:
	UiTheme.clear(_move_box)
	var all := view.moves(round)
	var row: HBoxContainer
	for one in all:
		# Two beside each other, and a main one over the whole width.
		var is_main: bool = one.get("is_main", false)
		if row == null or is_main or row.get_child_count() == 2:
			row = UiTheme.row(8)
			_move_box.add_child(row)
		var is_short: bool = Money.to_sats(round.bet) * int(one.get("needs", 0)) > Money.to_sats(state.balance)
		var note: String = "Not enough chips" if is_short else one.get("note", "")
		var button := UiTheme.wide_button(one.label + ("\n" + note if note != "" else ""), "Primary" if is_main else "Button", func() -> void:
			if busy != "":
				_quicker()
			else:
				_move(one.choose.call() if one.has("choose") else one.move))
		button.set_meta("move", str(one.move))
		button.disabled = is_short
		button.add_theme_font_size_override("font_size", 15)
		button.custom_minimum_size.y = 54
		row.add_child(button)
		if is_main:
			row = null
	var hint := view.advice(round)
	if hint != "":
		var ask := UiTheme.wide_button(hint if _advice_open else "What would a good player do?", "Plain")
		ask.add_theme_font_size_override("font_size", UiTheme.SMALL)
		ask.pressed.connect(func() -> void:
			_advice_open = not _advice_open
			_draw_moves())
		_move_box.add_child(ask)


## A button for while something is shown, such as the rest of a scratch card.
func _offer(label: String, action: Callable) -> void:
	_bet_box.hide()
	_controls.show()
	_move_box.show()
	UiTheme.clear(_move_box)
	if label != "":
		var button := UiTheme.wide_button(label, "Primary", action)
		button.custom_minimum_size.y = 54
		_move_box.add_child(button)


# ---------- The result in words ----------

func money_text() -> String:
	var put := Money.to_sats(round.staked)
	var back := Money.to_sats(round.paid)
	if back > 0 and not round.pays_chips:
		return "You bet %s %s and won %s %s." % [Money.show(put), Casino.coin(), Money.show(back), round.paid_coin]
	if back == 0:
		return "You lost your bet of %s." % Money.show(put)
	if back == put:
		return "You got your %s back." % Money.show(put)
	if back < put:
		return "You bet %s and got %s back: %s less." % [Money.show(put), Money.show(back), Money.show(put - back)]
	return "You won %s: %s more than you bet." % [Money.show(back), Money.show(back - put)]


func _draw_result(is_new: bool) -> void:
	_clear_result()
	_result.text = (view.verdict(round) + " " + money_text()).strip_edges()
	if round.is_win:
		_result.add_theme_color_override("font_color", UiTheme.GOLD)
		_result.add_theme_font_override("font", UiTheme.bold())
	if round.jackpot != null:
		_details.add_child(_prize("You won the jackpot of %s %s!" % [Money.text(round.jackpot), Casino.floor.get("evr", "EVR")],
			"Move it to your wallet at the cashier", "cashier"))
	if round.trophy is Dictionary:
		_details.add_child(_prize("This is a rare result: %s." % round.trophy.title, "See your trophies", "trophies"))
	if is_new and state.extras is Dictionary:
		for note: String in state.extras.get("notes", []):
			_details.add_child(UiTheme.label(note, UiTheme.BODY, UiTheme.BLOOM, true))
	var more := view.details(round)
	if more:
		_details.add_child(more)
	if is_new:
		if round.is_win:
			var is_big := round.jackpot != null or float(round.paid) >= 10.0 * float(round.staked) * float(str(round.rate))
			Sfx.play("big" if is_big else "win")
			Burst.over(view, 40 if is_big else 14)
		else:
			Sfx.play("end")


func _prize(text: String, label: String, where: String) -> Control:
	var body := UiTheme.column()
	var head := UiTheme.row()
	head.add_child(UiTheme.sprite("crown", 44))
	head.add_child(UiTheme.title(text, 17, UiTheme.GOLD))
	body.add_child(head)
	body.add_child(UiTheme.wide_button(label, "Quiet", Casino.go.bind(where)))
	return UiTheme.panel(body, UiTheme.GOLD)


func _prompt() -> void:
	_clear_result()
	_result.text = view.prompt(round)


# ---------- Asking the site ----------

func _ask(what: String, data := {}) -> Dictionary:
	if data.is_empty():
		return await Casino.site.ask(what, "" if info.machine == null else "?machine=%d" % int(info.machine))
	if info.machine != null:
		data.machine = int(info.machine)
	return await Casino.site.ask(what, "", data)


func _shut(got: Dictionary) -> void:
	if got.get("signIn") == true:
		say(got.gone, "Sign in", Casino.go.bind("login"))
	else:
		say(got.gone, "Reload", Casino.site.reload)
	_controls.hide()


func _set_round(next: Variant) -> void:
	round = next if next is Dictionary else {}
	view.bet = Money.to_sats(round.bet) if not round.is_empty() else bet
	view.rate = float(str(round.rate)) if not round.is_empty() else _machine_rate()


func _machine_rate() -> float:
	var machine: Variant = state.get("machine")
	return float(str(machine.rate)) if machine is Dictionary else 1.0


func _begin() -> void:
	if busy != "":
		_quicker()
		return
	if state.is_empty() or not _bet_box.visible:
		return
	set_bet(bet)
	_send("start", {"game": info.slug, "bet": Money.plain(bet), "choice": choice, "word": book_word()})


func _move(move: Variant) -> void:
	if busy == "" and is_open():
		_send("move", {"round": int(round.id), "count": int(round.count), "move": move})


func reveal() -> void:
	_send("reveal", {"reveal": true})


## The player's word for this row of rounds. The site keeps the first one until the secret is shown.
func book_word() -> String:
	var fixed: String = state.get("book", {}).get("word", "")
	if fixed != "":
		return fixed
	if word.strip_edges() == "":
		word = Casino.random_word()
	return word.strip_edges()


func _send(what: String, data: Dictionary) -> void:
	if busy != "" or state.is_empty():
		return
	var before := {"round": round, "state": state}
	Motion.begin()
	say("")
	_set_busy("asking")
	if what == "start":
		Sfx.play("chip")
		_clear_result()
		_set_round(null)
		Casino.balance = Money.to_sats(state.balance) - bet
		view.idle(choice)
		view.pending()
	var got: Dictionary = await _ask(what, data)
	if got.has("gone"):
		_set_busy("lost")
		_shut(got)
		if round.is_empty():
			view.idle(choice)
	elif not got.has("balance"):
		await _recover(what, before)
	else:
		await _take(got, what)


func _take(answer: Dictionary, what: String) -> void:
	state = answer
	Casino.floor.is_paused = answer.is_paused
	var next: Variant = answer.round if answer.round is Dictionary and answer.round.game == info.slug else null
	if answer.get("revealed") is Dictionary:
		word = ""
		sheet_wanted.emit(FairSheet.revealed(answer.revealed))
	var now := Money.to_sats(answer.balance)
	if answer.get("ok") == false or next == null or what == "state" or what == "reveal":
		# Nothing new happened. Show how things stand.
		var kept: Variant = next if next != null else (round if what in ["reveal", "move"] and not round.is_empty() else null)
		_set_round(kept)
		if kept != null:
			await view.show_round(round, false)
			if round.is_done:
				_draw_result(false)
			else:
				_prompt()
		else:
			_clear_result()
			view.idle(choice)
		Casino.balance = now
		if answer.get("problem", "") != "":
			Sfx.play("refuse")
			say(answer.problem)
		_set_busy("")
		_draw_controls()
		return
	_set_round(next)
	_set_busy("showing")
	# The balance would tell the result before the table does.
	Casino.balance = now - (Money.to_sats(round.paid) if round.is_done and round.pays_chips else 0)
	await view.show_round(round, true)
	Casino.balance = now
	if round.is_done:
		_draw_result(true)
	else:
		_prompt()
	_set_busy("")
	_draw_controls()


## The answer didn't come. The round is safe on the site, so find out what became of it.
func _recover(what: String, before: Dictionary) -> void:
	_set_busy("lost")
	say("The connection dropped. Looking up how your round stands...")
	for delay in RETRIES:
		await get_tree().create_timer(delay).timeout
		var got: Dictionary = await _ask("state")
		if got.has("gone"):
			_shut(got)
			return
		if got.has("balance"):
			await _found(got, what, before)
			return
	say("The site can't be reached. Nothing is lost: your round and your chips are kept there.", "Try again", _recover.bind(what, before))


func _found(answer: Dictionary, what: String, before: Dictionary) -> void:
	var old: Dictionary = before.state
	var has_moved: bool = answer.book.commitment != old.book.commitment or answer.book.rounds != old.book.rounds
	var is_over: bool = not answer.round is Dictionary and (what == "move" or has_moved)
	round = {}
	say("")
	await _take(answer, "state")
	if what == "reveal":
		say("The new row of rounds has started." if has_moved else "Nothing was changed. Try again.")
	elif is_over:
		say("The connection was gone for a moment, but your round was played to the end. Your balance is up to date.",
			"See how it went", Casino.go.bind("rounds"))
	elif answer.round is Dictionary:
		say("You're back. Here is your round as it stands.")
	else:
		say("Your bet didn't reach the site, so nothing was bet.")


func load_state() -> void:
	_set_busy("asking")
	var got: Dictionary = await _ask("state")
	if got.has("gone"):
		_shut(got)
		return
	if not got.has("balance"):
		say("The site can't be reached right now. If you have an open round, it's kept there for you.", "Try again", load_state)
		return
	say("")
	state = got
	var last := Money.to_sats(Casino.recall("bet-" + info.id, ""))
	set_bet(last if last > 0 else need(), false)
	await _take(state, "state")
	if is_open():
		_result.text = "You left this round open. " + _result.text


func on_shown() -> void:
	if busy == "" and not state.is_empty() and not is_open():
		var got: Dictionary = await _ask("state")
		# Chips may have come in while the player was at the cashier.
		if busy == "" and got.has("balance"):
			state = got
			Casino.balance = Money.to_sats(got.balance)
			say("")
			_draw_controls()


# ---------- What people press ----------

func _quicker() -> void:
	if busy == "showing" and Time.get_ticks_msec() - _busy_since > DOUBLE_TAP:
		Motion.skip()


func _on_stage_input(event: InputEvent) -> void:
	if busy == "showing" and event is InputEventMouseButton and event.pressed and not view is ScratchView:
		_quicker()
