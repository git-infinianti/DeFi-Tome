class_name FloorScreen
extends UiScreen
## The front room: the jackpot, the daily wheel, all games as cabinets and the Hold'em tables.

const GROUPS := [["slots", "Slot machines"], ["mini", "Mini games"], ["cards", "Card games"]]

var _scroll := UiScroll.new(12, 860.0)
var _grids: Array[GridContainer] = []
## Where to scroll to once everything stands.
var _tables: Control


func _init() -> void:
	super()
	title = Casino.floor.get("title", "Lucky Tome")


func _ready() -> void:
	add_child(_scroll)
	Casino.floor_changed.connect(_draw_all)
	resized.connect(_fit)
	_draw_all()


func on_shown() -> void:
	Casino.fetch()


func show_tables() -> void:
	await get_tree().process_frame
	await get_tree().process_frame
	if _tables:
		_scroll.scroll_vertical = int(_tables.position.y)


func _draw_all() -> void:
	var told := Casino.floor
	title = told.title
	var body := _scroll.body
	UiTheme.clear(body)
	_grids.clear()
	_tables = null
	if told.is_setting_up:
		_note("This casino is being set up. Try again in about a minute.")
	elif told.is_paused:
		_note("This casino is paused, so you can't bet right now. Your chips are safe, and you can still cash out.")
	if told.guest_from != "":
		body.add_child(UiTheme.label("You play here as a guest from %s." % told.guest_from, UiTheme.SMALL, UiTheme.MUTED, true))
	if Money.to_sats(told.jackpot) > 0:
		body.add_child(_jackpot(told))
	_first_step(told)
	if told.daily is Dictionary:
		body.add_child(_wheel(told.daily))
	if told.quib is Dictionary:
		body.add_child(_quib(told.quib))
	for group: Array in GROUPS:
		var games: Array = told.games.filter(func(one: Dictionary) -> bool: return one.kind == group[0])
		if games.is_empty():
			continue
		body.add_child(_heading(group[1], UiTheme.KINDS[group[0]]))
		var grid := GridContainer.new()
		grid.add_theme_constant_override("h_separation", 10)
		grid.add_theme_constant_override("v_separation", 10)
		for game: Dictionary in games:
			var cabinet := Cabinet.new(game)
			cabinet.pressed.connect(go.emit.bind(game.id))
			grid.add_child(cabinet)
		_grids.append(grid)
		body.add_child(grid)
	if told.holdem is Dictionary:
		_tables = _heading("Hold'em with other players", UiTheme.BLOOM)
		body.add_child(_tables)
		body.add_child(_holdem(told.holdem))
	for purse: Dictionary in told.purses:
		body.add_child(_line("You won %s %s." % [Money.text(purse.balance), purse.coin], "To my wallet", Casino.go.bind("cashier")))
	body.add_child(UiTheme.label("Every game gives back less than all players bet, so the longer you play, the more likely you are to lose. Play for fun, and only with what you can lose.", UiTheme.SMALL, UiTheme.MUTED, true))
	var links := HFlowContainer.new()
	links.alignment = FlowContainer.ALIGNMENT_CENTER
	links.add_theme_constant_override("h_separation", 6)
	links.add_theme_constant_override("v_separation", 6)
	for link: Array in [["Cashier", "cashier"], ["My rounds", "rounds"], ["Trophies", "trophies"], ["How chips work", "coin"], ["Limits and breaks", "limits"]]:
		if told.is_signed_in or link[1] in ["trophies", "coin"]:
			links.add_child(UiTheme.button(link[0], "Quiet", Casino.go.bind(link[1])))
	body.add_child(links)
	_fit()


func _fit() -> void:
	for grid in _grids:
		grid.columns = clampi(int(minf(size.x - 24.0, 860.0) / 172.0), 2, 5)


# ---------- What stands on the floor ----------

func _heading(text: String, color: Color) -> Control:
	return UiTheme.title(text, 17, color)


func _note(text: String) -> void:
	_scroll.body.add_child(UiTheme.panel(UiTheme.label(text), UiTheme.WARN))


## A sentence with a button beside it.
func _line(text: String, label: String, action: Callable, edge := UiTheme.LINE, kind := "Button") -> Control:
	var row := UiTheme.row(10)
	var words := UiTheme.label(text)
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	row.add_child(words)
	var button := UiTheme.button(label, kind, action)
	button.size_flags_vertical = SIZE_SHRINK_CENTER
	row.add_child(button)
	return UiTheme.panel(row, edge)


## What to do before the first bet, one thing at a time.
func _first_step(told: Dictionary) -> void:
	var body := _scroll.body
	if told.open_round is Dictionary:
		var open: Dictionary = told.open_round
		var place: String = "machine-%d" % int(open.machine) if open.machine != null else open.game
		body.add_child(_line("Your round of %s is still open." % open.name, "Go on", go.emit.bind(place), UiTheme.GOLD, "Primary"))
	elif not told.is_signed_in:
		body.add_child(_line("Have a look around. Every game shows its odds before you bet.", "Sign in", Casino.go.bind("login"), UiTheme.GOLD, "Primary"))
	elif Money.to_sats(told.balance) == 0 and not told.is_setting_up:
		body.add_child(_line("First, get some chips. One balance is good for every game here.", "Cashier", Casino.go.bind("cashier"), UiTheme.GOLD, "Primary"))


func _jackpot(told: Dictionary) -> Control:
	var row := UiTheme.row(10)
	row.add_child(UiTheme.sprite("crown", 46))
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.add_child(UiTheme.title("Jackpot: %s %s" % [Money.text(told.jackpot), told.evr], 19, UiTheme.GOLD))
	words.add_child(UiTheme.label("Every slot machine can hit it. Each chip you bet is 1 chance in %s." % Money.thousands(int(told.jackpot_odds)), UiTheme.SMALL, UiTheme.MUTED))
	row.add_child(words)
	return UiTheme.panel(row, UiTheme.GOLD)


func _wheel(told: Dictionary) -> Control:
	var row := UiTheme.row(10)
	row.add_child(UiTheme.sprite("moon_drop", 40))
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.add_child(UiTheme.title("The daily wheel", 16))
	words.add_child(UiTheme.label("You had your spin for today." if told.is_done else told.closed if told.closed != "" else "One free spin a day.", UiTheme.SMALL, UiTheme.MUTED))
	row.add_child(words)
	var button := UiTheme.button("Spin" if told.can_spin else "Look", "Primary" if told.can_spin else "Button", go.emit.bind("daily"))
	button.size_flags_vertical = SIZE_SHRINK_CENTER
	row.add_child(button)
	return UiTheme.panel(row, UiTheme.TIDE)


func _quib(told: Dictionary) -> Control:
	var row := UiTheme.row(10)
	row.add_child(UiTheme.picture(Casino.quib_picture, 62) if Casino.quib_picture else UiTheme.sprite("egg", 50))
	var words := UiTheme.column(4)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	var coin := Casino.coin()
	if told.quib is Dictionary:
		words.add_child(UiTheme.title("%s is with you" % told.quib.name, 16))
		var more: String = " " + told.note if told.note != "" else "" if told.can_collect else " It keeps you company, and never changes your odds."
		words.add_child(UiTheme.label(told.quib.mood_text + more, UiTheme.SMALL, UiTheme.MUTED))
		var buttons := UiTheme.row(6)
		if told.can_collect:
			buttons.add_child(UiTheme.button("Collect %s %s" % [Money.text(told.chips), coin], "Chosen", _collect))
		buttons.add_child(UiTheme.button("Look after it", "Quiet", Casino.site.go.bind(told.quib.url)))
		words.add_child(buttons)
	else:
		words.add_child(UiTheme.title("Bring a quib", 16))
		words.add_child(UiTheme.label("A quib is a small pet with a look that nobody else has. It keeps you company here, and brings you %s %s on each day that it's well kept. It costs money to keep, so get one because you like it, not for the chips." % [Money.text(told.chips), coin], UiTheme.SMALL, UiTheme.MUTED))
		words.add_child(UiTheme.button("See " + told.garden.title, "Quiet", Casino.site.go.bind(told.garden.url)))
	row.add_child(words)
	return UiTheme.panel(row, UiTheme.BLOOM)


func _collect() -> void:
	var got: Dictionary = await Casino.site.ask("quib", "", {"collect": true})
	var text := "Your quib brought you %s %s." % [Money.text(got.get("amount", "0")), Casino.coin()]
	if got.get("ok") != true:
		text = got.get("problem", got.get("gone", "The site can't be reached right now. Try again."))
	else:
		Sfx.play("win")
	await Casino.fetch()
	sheet_wanted.emit(UiSheet.new("Your quib", text))


# ---------- Hold'em ----------

func _holdem(told: Dictionary) -> Control:
	var body := UiTheme.column(8)
	body.add_child(UiTheme.label("Everyone puts in the same number of chips, and the last player left wins them all. You play against people, and the casino keeps nothing.", UiTheme.SMALL, UiTheme.MUTED))
	for row: Dictionary in told.mine:
		body.add_child(_table_row(row, "Go to your seat", "Primary"))
	for row: Dictionary in told.free:
		body.add_child(_table_row(row, "Look", "Button"))
	if told.mine.is_empty() and told.free.is_empty():
		body.add_child(UiTheme.label("Nobody is waiting for a game right now."))
	if told.can_open:
		body.add_child(UiTheme.wide_button("Open a table", "Button", func() -> void:
			var sheet := NewTableSheet.new(told)
			sheet.opened.connect(func(table: int) -> void: go.emit("table-%d" % table))
			sheet_wanted.emit(sheet)))
	return UiTheme.panel(body, UiTheme.LINE)


func _table_row(row: Dictionary, label: String, kind: String) -> Control:
	var line := UiTheme.row(8)
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.add_child(UiTheme.title(row.name, UiTheme.BODY))
	words.add_child(UiTheme.label("%d of %d seats, buy-in %s %s" % [int(row.taken), int(row.seats), Money.text(row.buy_in), Casino.coin()], UiTheme.SMALL, UiTheme.MUTED))
	line.add_child(words)
	var button := UiTheme.button(label, kind, go.emit.bind("table-%d" % int(row.id)))
	button.size_flags_vertical = SIZE_SHRINK_CENTER
	line.add_child(button)
	return line
