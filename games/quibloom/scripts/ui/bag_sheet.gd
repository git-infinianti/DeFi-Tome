class_name BagSheet
extends UiSheet
## The coins and the items: what each does, how many you hold, use and pick to buy.
## Everyday things come first, then the special items, then the time skips.

## A time skip was tapped. It needs a warning first.
signal skip_asked(id: String)
## The player wants to pay for what they picked.
signal pay_asked

const NOTE_MS := 4000
const PAGES: Array[String] = ["Everyday items", "Special items", "Time skips"]

var wallet_label: Label
var earned_label: Label
var collect_button: Button
var pay_button: Button
var rows: Dictionary[String, Dictionary] = {}  # count, about, use, buy, stepper, number
var pages: Array[VBoxContainer] = []
var page_button: Button
var _page := 0
var _note_id := ""
var _note_until := 0
var _collect_note_until := 0


## With `missing`, opens on that item and says how to get more.
func _init(bottom_inset := 12.0, missing := "") -> void:
	super("Bag", "", bottom_inset)
	body.add_theme_constant_override("separation", 8)
	body.add_child(_coins())
	for i in PAGES.size():
		var page := UiTheme.column(8)
		pages.append(page)
		body.add_child(page)
	for id: String in UiWords.ITEMS:
		var page := pages[_page_of(id)]
		page.add_child(_line())
		page.add_child(_item(id))
	body.add_child(_line())
	var foot := UiTheme.row(8)
	page_button = UiTheme.button("", "Button", func() -> void: _turn((_page + 1) % PAGES.size()))
	var close_button := UiTheme.button("Close", "Quiet", close)
	for b: Button in [page_button, close_button]:
		b.size_flags_horizontal = SIZE_EXPAND_FILL
		foot.add_child(b)
	body.add_child(foot)
	_turn(0 if missing == "" else _page_of(missing))
	refresh()
	if missing != "":
		_note(missing, UiWords.out_line(missing))


## What is in the wallet, and what is waiting to be collected or what the picked items cost, with the button for it.
func _coins() -> Control:
	var h := UiTheme.row(8)
	h.add_child(UiTheme.icon("spark", 27))
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.alignment = BoxContainer.ALIGNMENT_CENTER
	wallet_label = UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED)
	earned_label = UiTheme.label("", UiTheme.BODY, UiTheme.GLOW)
	for l: Label in [earned_label, wallet_label]:
		l.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
		l.autowrap_mode = TextServer.AUTOWRAP_OFF
		l.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
		words.add_child(l)
	h.add_child(words)
	collect_button = UiTheme.button("Collect", "Button", _on_collect)
	collect_button.custom_minimum_size.x = 80
	h.add_child(collect_button)
	pay_button = UiTheme.button("Buy", "Primary", pay_asked.emit)
	pay_button.custom_minimum_size.x = 80
	h.add_child(pay_button)
	return h


static func _page_of(id: String) -> int:
	if id in Game.BASICS:
		return 0
	return 2 if Game.SKIPS.has(id) else 1


## The button names the page that comes next.
func _turn(to: int) -> void:
	_page = to
	for i in pages.size():
		pages[i].visible = i == to
	page_button.text = PAGES[(to + 1) % PAGES.size()]


func _line() -> Control:
	var line := ColorRect.new()
	line.color = Color(UiTheme.LINE, 0.6)
	line.custom_minimum_size.y = 1
	line.mouse_filter = MOUSE_FILTER_IGNORE
	return line


func _item(id: String) -> Control:
	var v := UiTheme.column(3)
	var top := UiTheme.row(8)
	top.add_child(UiTheme.icon(id, 27))
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.alignment = BoxContainer.ALIGNMENT_CENTER
	var title := UiTheme.title(UiWords.item_name(id), UiTheme.BODY)
	var count := UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED)
	for l: Label in [title, count]:
		l.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
		l.autowrap_mode = TextServer.AUTOWRAP_OFF
		words.add_child(l)
	top.add_child(words)
	var use := UiTheme.button("Use", "Button", _on_use.bind(id))
	use.name = "use_" + id
	use.custom_minimum_size.x = 56
	use.accessibility_name = "Use %s" % UiWords.item_name(id).to_lower()
	top.add_child(use)
	var buy := _buy_button(id)
	buy.pressed.connect(_on_buy.bind(id))
	buy.name = "buy_" + id
	buy.accessibility_name = "Buy %s for %s" % [UiWords.item_name(id).to_lower(), UiWords.coins(Game.prices[id])]
	top.add_child(buy)
	var number := UiTheme.label("", UiTheme.BODY)
	number.custom_minimum_size.x = 24
	number.size_flags_vertical = SIZE_SHRINK_CENTER
	number.autowrap_mode = TextServer.AUTOWRAP_OFF
	var stepper := UiTheme.row(2)
	stepper.add_child(_step(id, -1))
	stepper.add_child(number)
	stepper.add_child(_step(id, 1))
	top.add_child(stepper)
	v.add_child(top)
	var about := UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED, false)
	v.add_child(about)
	rows[id] = {"count": count, "about": about, "use": use, "buy": buy, "stepper": stepper, "number": number}
	return v


## One less or one more to buy.
func _step(id: String, by: int) -> Button:
	var b := UiTheme.button("−" if by < 0 else "+", "Button", _on_step.bind(id, by))
	b.name = "less" if by < 0 else "more"
	b.accessibility_name = "One %s: %s" % [b.name, UiWords.item_name(id).to_lower()]
	return b


## A long price goes on a line of its own.
func _buy_button(id: String) -> Button:
	var price: String = Game.prices[id]
	var long := UiWords.ITEMS.keys().any(func(other: String) -> bool: return _page_of(other) == _page_of(id) and Game.prices[other].length() > 3)
	var b := UiTheme.button("Buy " + price)
	b.custom_minimum_size.x = 88 if long else 72  # the prices line up
	if price.length() > 5:
		b.text = "Buy\n" + UiWords.brief(price, 10)
		b.add_theme_font_size_override("font_size", UiTheme.SMALL)
		b.add_theme_constant_override("line_spacing", -4)
		for state: String in ["normal", "hover", "pressed", "hover_pressed"]:
			var box: StyleBox = UiTheme.build().get_stylebox(state, "Button").duplicate()
			box.set_content_margin_all(4)
			b.add_theme_stylebox_override(state, box)
	return b


func refresh() -> void:
	var picking := not Game.order().is_empty()
	earned_label.text = "Total: %s" % UiWords.coins(UiWords.order_total()) if picking else "To collect: %s" % UiWords.coins(Game.earned)
	collect_button.visible = not picking
	pay_button.visible = picking
	if Time.get_ticks_msec() >= _collect_note_until:
		wallet_label.text = "Wallet: %s" % ("not known yet" if Game.wallet == "" else Game.wallet)
	collect_button.modulate.a = 1.0 if _enough() else 0.5
	for id in rows:
		var row := rows[id]
		row.count.text = "You have %d" % Game.held(id)
		# Dimmed buttons stay tappable, so a tap can say why.
		row.use.modulate.a = 1.0 if UiWords.use_problem(id) == "" else 0.5
		row.buy.modulate.a = 1.0 if UiWords.buy_problem(id) == "" and not UiWords.too_dear(id) else 0.5
		var n := Game.picked(id)
		row.number.text = str(n)
		row.stepper.visible = n > 0
		row.use.visible = n == 0  # there is no room for both
		row.buy.visible = n == 0
		if id == _note_id and Time.get_ticks_msec() < _note_until:
			continue
		var now := "%d for %s" % [n, UiWords.coins(UiWords.price_of(id, n))] if n > 0 else UiWords.item_status(id)
		row.about.text = now if now != "" else UiWords.ITEMS[id][1]
		row.about.add_theme_color_override("font_color", UiTheme.GLOW if now != "" else UiTheme.MUTED)


## Says something in the item's own line for a moment.
func _note(id: String, text: String) -> void:
	_note_id = id
	_note_until = Time.get_ticks_msec() + NOTE_MS
	refresh()
	rows[id].about.text = text
	rows[id].about.add_theme_color_override("font_color", UiTheme.WARN)


func _on_buy(id: String) -> void:
	var problem := UiWords.buy_problem(id)
	if problem != "":
		Sfx.play("refuse")
		_note(id, problem)
		return
	_note_id = ""
	Game.pick(id, 1)
	refresh()


func _on_step(id: String, by: int) -> void:
	if by > 0 and Game.picked(id) >= Game.room(id):
		Sfx.play("refuse")
		_note(id, "You can hold %d of these at most." % Game.most(id))
		return
	_note_id = ""
	Game.pick(id, Game.picked(id) + by)
	refresh()


func _enough() -> bool:
	return Game.earned.to_float() >= Game.min_collect.to_float()


func _on_collect() -> void:
	if _enough():
		Game.collect()
		return
	Sfx.play("refuse")
	_collect_note_until = Time.get_ticks_msec() + NOTE_MS
	wallet_label.text = "You can collect from %s on" % Game.min_collect


func _on_use(id: String) -> void:
	_note_id = ""
	if Game.SKIPS.has(id) and UiWords.use_problem(id) == "":
		skip_asked.emit(id)
	elif not Game.use(id):
		Sfx.play("refuse")
		_note(id, UiWords.use_problem(id))
	elif not id in ["spark_net", "night_timer"]:
		close()  # so the pet can be seen enjoying it
