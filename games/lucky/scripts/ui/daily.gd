class_name DailyScreen
extends UiScreen
## The daily wheel. The site decides where it stops (Tome/Lucky/daily.py).

const TURNS := 5
const LASTS := 4.4

var told := {}
var word := ""
var busy := false
var _scroll := UiScroll.new(10)
var _stage := Control.new()
var _disc := WheelDisc.new()
var _below := UiTheme.column(10)


func _init() -> void:
	super()
	title = "The daily wheel"


func _ready() -> void:
	add_child(_scroll)
	_stage.custom_minimum_size.y = 290
	_stage.mouse_filter = MOUSE_FILTER_PASS
	_stage.gui_input.connect(func(event: InputEvent) -> void:
		if busy and event is InputEventMouseButton and event.pressed:
			Motion.skip())
	_stage.add_child(_disc)
	_scroll.body.add_child(_stage)
	_scroll.body.add_child(_below)
	load_wheel()


func is_busy() -> bool:
	return busy


func on_shown() -> void:
	if not busy:
		load_wheel()


func on_accept() -> void:
	if busy:
		Motion.skip()
	elif told.get("can_spin") == true:
		_spin()


func load_wheel() -> void:
	var got: Dictionary = await Casino.site.ask("daily")
	if busy:
		return
	if got.get("ok") != true:
		UiTheme.clear(_below)
		_below.add_child(UiTheme.label(got.get("problem", got.get("gone", "The site can't be reached right now.")), UiTheme.BODY, UiTheme.TEXT, true))
		_below.add_child(UiTheme.wide_button("Try again", "Button", load_wheel))
		return
	told = got
	var pieces: Array[Dictionary] = []
	for one: Dictionary in told.pieces:
		var place: Dictionary = told.places[int(one.place)]
		pieces.append({"start": one.start, "end": one.end, "color": Color(one.tone), "text": "", "sprite": place.sprite, "place": int(one.place)})
	_disc.pieces = pieces
	if told.today is Dictionary:
		_disc.rest_at(_piece_of(int(told.today.place)))
	_draw_below()


func _piece_of(place: int) -> int:
	var found: Array[int] = []
	for i in _disc.pieces.size():
		if _disc.pieces[i].place == place:
			found.append(i)
	return found.pick_random() if not found.is_empty() else 0


func _spin() -> void:
	if busy or not told.get("can_spin"):
		return
	busy = true
	Motion.begin()
	UiTheme.clear(_below)
	_below.add_child(UiTheme.title("Spinning...", 17, UiTheme.TEXT, true))
	_scroll.scroll_vertical = 0
	var mine := word.strip_edges() if word.strip_edges() != "" else Casino.random_word()
	var got: Dictionary = await Casino.site.ask("spin", "", {"word": mine, "seen": told.seen})
	if got.get("ok") != true:
		busy = false
		await load_wheel()
		var text: String = got.get("problem", got.get("gone", "The connection dropped. If your spin reached the site, it is kept there for you."))
		_below.add_child(UiTheme.panel(UiTheme.label(text), UiTheme.WARN))
		_below.move_child(_below.get_child(-1), 0)
		return
	# Anywhere on a piece of the place, each spot as likely as the next, so that a near miss is only ever chance.
	await _disc.spin_to(_piece_of(int(got.place)), randf_range(0.06, 0.94), TURNS, LASTS)
	Casino.balance = Money.to_sats(got.balance)
	var kept := _disc.turned
	var hit := _disc.hit
	busy = false
	await load_wheel()
	_disc.turned = kept
	_disc.hit = hit
	if told.today is Dictionary:
		Sfx.play("big" if told.today.is_win else "end")
		if told.today.is_win:
			Burst.over(_stage, 36)


func _draw_below() -> void:
	UiTheme.clear(_below)
	var next := _next()
	if told.today is Dictionary:
		_below.add_child(_result(told.today))
		_below.add_child(UiTheme.label("That was your spin for today. " + next, UiTheme.SMALL, UiTheme.MUTED, true))
	elif told.closed != "":
		_below.add_child(UiTheme.panel(UiTheme.label(told.closed), UiTheme.WARN))
	elif told.obstacle is Dictionary:
		_obstacle(told.obstacle)
	else:
		var go_button := UiTheme.wide_button("Spin the wheel", "Primary", _spin)
		go_button.custom_minimum_size.y = 54
		_below.add_child(go_button)
		_below.add_child(UiTheme.label("One free spin a day. " + next, UiTheme.SMALL, UiTheme.MUTED, true))
	if told.claims:
		_below.add_child(UiTheme.wide_button("Have your quib made", "Primary", Casino.go.bind("daily")))
	_below.add_child(UiTheme.title("What you can win", 16))
	for row: Dictionary in told.rows:
		var line := UiTheme.row(8)
		var tone := ColorRect.new()
		tone.color = Color(row.tone)
		tone.custom_minimum_size = Vector2(6, 26)
		line.add_child(tone)
		line.add_child(UiTheme.sprite(row.sprite, 26))
		var words := UiTheme.label(row.words)
		words.size_flags_vertical = SIZE_SHRINK_CENTER
		line.add_child(words)
		var odds := UiTheme.word(", ".join(row.odds), UiTheme.SMALL, UiTheme.MUTED)
		odds.size_flags_vertical = SIZE_SHRINK_CENTER
		line.add_child(odds)
		_below.add_child(line)
	if told.has_quibs:
		_below.add_child(UiTheme.label("Whoever wins a quib has %d days to have it made, and pays for that as for any new quib: %s %s and a small network fee." % [int(told.claim_days), Money.text(told.quib_cost), Casino.floor.get("evr", "EVR")], UiTheme.SMALL, UiTheme.MUTED))
	elif told.no_quibs != "":
		_below.add_child(UiTheme.label(told.no_quibs, UiTheme.SMALL, UiTheme.MUTED))
	_below.add_child(UiTheme.wide_button("How you can tell it's fair", "Quiet", _fair))


func _result(today: Dictionary) -> Control:
	var row := UiTheme.row(12)
	row.add_child(UiTheme.sprite(today.sprite, 56))
	var words := UiTheme.column(4)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	if not today.is_win:
		words.add_child(UiTheme.title("Nothing this time.", 17))
		words.add_child(UiTheme.label("The spin cost you nothing.", UiTheme.SMALL, UiTheme.MUTED))
	else:
		words.add_child(UiTheme.title("You won %s%s." % ["a quib: " if today.is_quib else "", today.words], 17, UiTheme.GOLD))
		if today.is_quib:
			words.add_child(UiTheme.label("You won its level for certain. You can have it made within %d days." % int(told.claim_days), UiTheme.SMALL, UiTheme.MUTED))
		elif today.is_chips:
			words.add_child(UiTheme.label("It's in your balance here, good for every game.", UiTheme.SMALL, UiTheme.MUTED))
		else:
			words.add_child(UiTheme.label("It's kept for you here.", UiTheme.SMALL, UiTheme.MUTED))
			words.add_child(UiTheme.button("Move it to my wallet", "Quiet", Casino.go.bind("cashier")))
	row.add_child(words)
	return UiTheme.panel(row, UiTheme.GOLD if today.is_win else UiTheme.LINE)


func _obstacle(stop: Dictionary) -> void:
	var body := UiTheme.column()
	body.add_child(UiTheme.label(stop.text))
	if Casino.floor.is_signed_in and not Casino.floor.is_adult:
		body.add_child(UiTheme.wide_button("Yes, I'm 18 or older", "Primary", func() -> void:
			await Casino.confirm_adult()
			load_wheel()))
	elif stop.url != "":
		body.add_child(UiTheme.wide_button(stop.label, "Primary", Casino.site.go.bind(stop.url)))
	_below.add_child(UiTheme.panel(body, UiTheme.WARN))


## "The next one is after 2:00 AM your time."
func _next() -> String:
	var at: int = Time.get_unix_time_from_datetime_string(str(told.next).left(19)) + Time.get_time_zone_from_system().bias * 60
	var time := Time.get_datetime_dict_from_unix_time(at)
	return "New spins start at %02d:%02d your time." % [time.hour, time.minute]


func _fair() -> void:
	var sheet := UiSheet.new("How you can tell it's fair", "Before you spin, the site picks a secret and shows you its fingerprint, so it can't change the secret later. Your own word is mixed in, and the two together decide where the wheel stops.")
	if told.commitment != "":
		sheet.body.add_child(UiTheme.title("Fingerprint", UiTheme.SMALL, UiTheme.MUTED))
		var line := UiTheme.label(told.commitment, UiTheme.SMALL)
		line.autowrap_mode = TextServer.AUTOWRAP_ARBITRARY
		sheet.body.add_child(line)
		sheet.body.add_child(UiTheme.title("Your word", UiTheme.BODY))
		if word == "":
			word = Casino.random_word()
		var field := FairSheet.word_field(told.word if told.word != "" else word, told.word != "")
		field.text_changed.connect(func(text: String) -> void: word = text)
		sheet.body.add_child(field)
	sheet.add_button("See my earlier spins checked", "Button", Casino.go.bind("daily"))
	sheet_wanted.emit(sheet)
