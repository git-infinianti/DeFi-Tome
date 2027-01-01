class_name MarketBoard
extends RefCounted
## The notice board: what players sell each other, and giving something away. The site checks everything again.

signal sheet_wanted(sheet: UiSheet)

const SPRITES := {"savings": "granary", "certificate": "scroll"}
## How much of a public address the board shows: its end, which is enough to tell players apart.
const SHOWN := 12


var _runes := RuneSheet.new()


func _init() -> void:
	_runes.sheet_wanted.connect(func(sheet: UiSheet) -> void: sheet_wanted.emit(sheet))


func draw(into: Control) -> void:
	var board: Dictionary = Town.state.get("board", {})
	var offers: Array = board.get("offers", [])
	if not Town.me().is_empty():
		var mine: String = board.get("address", "")
		var column := LodgeWords.panel(into, "scroll", "Your address" if mine else "You are player %d" % int(Town.me().id))
		if mine:
			column.add_child(address_button(mine, 0))
			column.add_child(LodgeWords.small("Others type its last %d characters to give you something. Tap it to see all of it. Here you can also sell what you have, at your own price." % SHOWN))
		else:
			column.add_child(LodgeWords.small("Tell others this number if they want to give you something. Here you can also sell what you have, at your own price."))
		var row := UiTheme.row(6)
		row.add_child(UiTheme.wide_button("Give something", "Button", ask_what.bind(true)))
		row.add_child(UiTheme.wide_button("Sell something", "Button", ask_what.bind(false)))
		column.add_child(row)
	if offers.is_empty():
		var empty := LodgeWords.panel(into, "map", "The board is empty")
		empty.add_child(LodgeWords.small("Nobody sells anything here right now."))
	for one: Dictionary in offers:
		_draw_offer(into, one)


func _draw_offer(into: Control, one: Dictionary) -> void:
	var column := UiTheme.column(8)
	var head := UiTheme.row(8)
	head.add_child(UiTheme.sprite(RuneWords.sprite(one.rune) if one.what == "rune" else _sprite(one.what), 34))
	var words := UiTheme.column(1)
	words.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	words.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	words.add_child(UiTheme.label(what_it_is(one), UiTheme.BODY))
	words.add_child(LodgeWords.small("Yours") if one.is_mine else address_button(one.get("address", ""), int(one.player), "From "))
	head.add_child(words)
	head.add_child(UiTheme.word(_price(one), 17, UiTheme.GOLD, true))
	column.add_child(head)
	var note := _note(one)
	if note != "":
		column.add_child(LodgeWords.small(note))
	if one.is_mine:
		column.add_child(UiTheme.wide_button("Take it down", "Quiet", take_down.bind(one)))
	elif not Town.me().is_empty():
		var buy_it := UiTheme.wide_button("Buy", "Primary", ask_buy.bind(one))
		buy_it.disabled = Town.has(one.get("money", "coin")) < Money.to_sats(one.price)
		column.add_child(buy_it)
	into.add_child(UiTheme.panel(column))


## The end of a public address, as the board shows it. A player without one goes by their number.
static func short(address: String, number: int, is_first := false) -> String:
	if address == "":
		return ("Player %d" if is_first else "player %d") % number
	return "…" + address.right(SHOWN) if address.length() > SHOWN else address


## The end of an address. Pointing at it shows all of it, and a tap opens all of it, to read or copy.
func address_button(address: String, number: int, before := "") -> Button:
	var b := UiTheme.button(before + short(address, number), "Quiet", show_address.bind(address) if address else Callable())
	b.tooltip_text = address
	b.alignment = HORIZONTAL_ALIGNMENT_LEFT
	b.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	return b


func show_address(address: String) -> void:
	var sheet := UiSheet.new("Address", "A public address on Evrmore. Its last %d characters are what the notice board shows." % SHOWN)
	var field := LineEdit.new()
	field.text = address
	field.editable = false
	field.alignment = HORIZONTAL_ALIGNMENT_CENTER
	field.custom_minimum_size.y = UiTheme.TOUCH
	sheet.body.add_child(field)
	sheet.add_button("Copy it", "Button", func() -> void:
		DisplayServer.clipboard_set(address)
		Town.told.emit("The address is copied.", true))
	sheet_wanted.emit(sheet)


static func _sprite(what: String) -> String:
	return "stall_" + what.trim_prefix("stall:") if what.begins_with("stall:") else SPRITES.get(what, what)


static func _price(one: Dictionary) -> String:
	return RuneWords.money(one.price, one.get("money", "coin"))


static func what_it_is(one: Dictionary) -> String:
	if one.what == "rune":
		return one.rune.name
	if one.what == "certificate":
		return "Certificate for %s" % LodgeWords.coins(one.certificate.saved)
	if one.what == "savings":
		return "Savings worth %s" % LodgeWords.about(one.worth)
	if one.what.begins_with("stall:"):
		return "Share of the %s stall" % Town.name_of(one.what.trim_prefix("stall:"))
	return "%s %s" % [Money.text(one.amount), Town.name_of(one.what)]


## What somebody should know before they pay.
static func _note(one: Dictionary) -> String:
	if one.what == "certificate":
		return LodgeFixed.promise(one.certificate)
	if one.what == "rune":
		return "%s %s." % [" ".join(one.rune.does), RuneWords.hours(one.rune)]
	if one.what.begins_with("stall:"):
		var good: String = one.what.trim_prefix("stall:")
		return "It holds %s and %s %s right now. That changes with the price." % [LodgeWords.about(one.worth.coin), Money.text(LodgeWords.whole(one.worth[good])), Town.name_of(good)]
	if Town.GOODS.has(one.what):
		var stall: Dictionary = Town.state.get("market", {}).get("stalls", {}).get(one.what, {})
		var each := float(Money.to_sats(one.price)) / maxf(1.0, float(Money.to_sats(one.amount)))
		return "%s for one. The stall says %s." % [WatchScreen.price(Money.plain(roundi(each * Money.SATS))), Money.text(stall.price)] if stall else ""
	return ""


func ask_buy(one: Dictionary) -> void:
	var sheet := UiSheet.new("Buy this?", "%s for %s. It is yours at once, and it can't be undone." % [what_it_is(one), _price(one)])
	sheet.add_button("Buy for %s" % _price(one), "Primary", func() -> void:
		var got: Dictionary = await Town.do("board_buy", {"offer": int(one.id)})
		if got.has("paid"):
			Sfx.play("chip")
			Town.told.emit("It is yours. You paid %s." % RuneWords.money(got.paid, got.get("money", "coin")), true))
	sheet_wanted.emit(sheet)


func take_down(one: Dictionary) -> void:
	var got: Dictionary = await Town.do("board_end", {"offer": int(one.id)})
	if got.has("done"):
		Town.told.emit("It is off the board, and still yours.", true)


# ---------- Giving and selling ----------

## is_gift: give it, else sell it.
func ask_what(is_gift: bool) -> void:
	var sheet := UiSheet.new("What do you want to give?" if is_gift else "What do you want to sell?", "" if is_gift else "It stays with you until somebody buys it.")
	var count := 0
	for unit: String in ["coin"] + Town.GOODS if is_gift else Town.GOODS:
		if Town.has(unit) > 0:
			count += 1
			sheet.add_button("%s, you have %s" % [Town.name_of(unit), Money.show(Town.has(unit))], "Button", _ask_amount.bind(is_gift, unit, Town.has(unit)))
	var savings: Variant = Town.state.get("granary", {}).get("mine")
	if savings is Dictionary and Money.to_sats(savings.worth) > 0:
		count += 1
		sheet.add_button("Savings, worth %s" % LodgeWords.about(savings.worth), "Button", _ask_amount.bind(is_gift, "savings", Money.to_sats(savings.worth)))
	var stalls: Dictionary = Town.state.get("market", {}).get("stalls", {})
	for good: String in stalls:
		var mine: Variant = stalls[good].get("mine")
		if mine is Dictionary and Money.to_sats(mine.coins) + Money.to_sats(mine.goods) > 0:
			count += 1
			sheet.add_button("Your share of the %s stall" % Town.name_of(good), "Button", _ask_part.bind(is_gift, good))
	for one: Dictionary in Town.state.get("certificates", {}).get("mine", []):
		count += 1
		sheet.add_button("Certificate for %s, %s" % [LodgeWords.coins(one.saved), LodgeFixed.when(one)], "Button",
			_go_on.bind(is_gift, {"what": "certificate", "certificate": int(one.id)}, "the certificate for %s" % LodgeWords.coins(one.saved)))
	for rune: Dictionary in RuneWords.all(true):
		if rune.offer == null or is_gift:
			count += 1
			sheet.add_button("%s, %s" % [rune.name, RuneWords.hours(rune).to_lower()], "Button",
				_go_on.bind(true, {"what": "rune", "rune": int(rune.id)}, "the %s" % rune.name) if is_gift else _runes.ask_sell.bind(rune))
	if count == 0:
		sheet.body.add_child(LodgeWords.small("You have nothing yet that you could hand on."))
	sheet_wanted.emit(sheet)


func _ask_amount(is_gift: bool, what: String, most: int) -> void:
	var name_of := "savings" if what == "savings" else Town.name_of(what)
	var sheet := AmountSheet.new("How much %s?" % name_of, "", 1, most)
	sheet.chosen.connect(func(sats: int) -> void:
		var thing := {"what": what, "all": true} if what == "savings" and sats == most else {"what": what, "amount": Money.plain(sats)}
		_go_on(is_gift, thing, "%s %s" % [Money.show(sats), name_of]))
	sheet_wanted.emit(sheet)


func _ask_part(is_gift: bool, good: String) -> void:
	var sheet := UiSheet.new("How much of your share?", "Fees that it earned until now are in it. A bonus that you did not collect yet stays yours.")
	for part: int in [25, 50, 100]:
		sheet.add_button("All of it" if part == 100 else "%d%%" % part, "Button",
			_go_on.bind(is_gift, {"what": "stall:" + good, "part": part}, "%d%% of your share of the %s stall" % [part, Town.name_of(good)]))
	sheet_wanted.emit(sheet)


func _go_on(is_gift: bool, thing: Dictionary, words: String) -> void:
	if is_gift:
		_ask_player(thing, words)
	else:
		_ask_price(thing, words)


func _ask_price(thing: Dictionary, words: String) -> void:
	var sheet := AmountSheet.new("Your price in %s" % Town.name_of("coin"), "For %s, all together." % words, 1, 21000000000 * Money.SATS, false)
	sheet.chosen.connect(func(sats: int) -> void:
		var offer := thing.duplicate()
		offer["price"] = Money.plain(sats)
		var got: Dictionary = await Town.do("board_offer", offer)
		if got.has("offer"):
			Sfx.play("chip")
			Town.told.emit("It is on the board for %s." % LodgeWords.coins(Money.plain(sats)), true))
	sheet_wanted.emit(sheet)


func _ask_player(thing: Dictionary, words: String) -> void:
	var sheet := UiSheet.new("Who gets it?", "Type the last %d characters of their address, as the notice board shows them, or all of it." % SHOWN)
	var field := LineEdit.new()
	field.placeholder_text = "Their address"
	field.max_length = 64
	field.alignment = HORIZONTAL_ALIGNMENT_CENTER
	field.custom_minimum_size.y = UiTheme.TOUCH
	sheet.body.add_child(field)
	sheet.set_meta("field", field)
	var go := sheet.add_button("Find them", "Primary", func() -> void:
		var typed := field.text.strip_edges().trim_prefix("…")
		var who: Dictionary = await Town.do("look_up_player", {"player": typed})
		if who.has("player"):
			_ask_gift(thing, words, who))
	go.disabled = true
	field.text_changed.connect(func(text: String) -> void: go.disabled = text.strip_edges().trim_prefix("…").length() < SHOWN)
	sheet_wanted.emit(sheet)


func _ask_gift(thing: Dictionary, words: String, who: Dictionary) -> void:
	var quibs := int(who.quibs)
	var known := "%s, with %s in town." % ["In the guild %s" % who.guild if who.guild else "In no guild", "no quib of their own" if quibs == 0 else "1 quib" if quibs == 1 else "%d quibs" % quibs]
	var address: String = who.get("address", "")
	var sheet := UiSheet.new("Give it to %s?" % short(address, int(who.player)), "%s You give away %s and get nothing for it. This can't be undone." % [known, words])
	if address:
		sheet.body.add_child(LodgeWords.small("Their whole address: %s" % address))
	sheet.add_button("Give it away", "Primary", func() -> void:
		var gift := thing.duplicate()
		gift["player"] = address if address else int(who.player)
		var got: Dictionary = await Town.do("give", gift)
		if got.has("player"):
			Sfx.play("chip")
			Town.told.emit("%s has it now." % short(got.get("address", ""), int(got.player), true), true))
	sheet_wanted.emit(sheet)
