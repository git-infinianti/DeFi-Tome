class_name HarbourJoin
extends UiSheet
## What to bring aboard, with what it can come to before anything is given. The site works out every number (voyage_quote).

var _ship: int
var _coins := 0
var _quibs: Array[int] = []
var _quote := {}
var _problem := ""
var _asks_age := false


func _init(ship: int) -> void:
	_ship = ship
	super("Join " + ship_now().get("name", "the ship"))
	draw()


func ship_now() -> Dictionary:
	for one: Dictionary in Town.state.voyages.gathering:
		if int(one.id) == _ship:
			return one
	return {}


func draw() -> void:
	UiTheme.clear(body)
	var ship := ship_now()
	if ship.is_empty():
		body.add_child(UiTheme.label("This ship is not at the pier any more."))
		return
	if _asks_age:
		_draw_age()
		return
	body.add_child(UiTheme.label("If the ship comes home, you get your coins back and a share of what it found. If it fails, your coins are gone. Your quibs always come home.", UiTheme.SMALL, UiTheme.MUTED))
	_draw_coins(ship)
	_draw_quibs(ship)
	if _quote.is_empty():
		body.add_child(HarbourCards.odds(ship.odds))
	else:
		_draw_quote()
	var where: Dictionary = Town.state.voyages.lost_to
	body.add_child(UiTheme.label("Where lost coins go: %d%% to the wrecks, where later ships find them, %d%% to the town chest and %d%% to the harbour. All ships together bring home less than was sent." % [
		int(where.wrecks), int(where.chest), int(where.harbour)], 12, UiTheme.MUTED))
	var proof := UiTheme.label("The result follows from a secret that is already fixed. Its fingerprint: %s. When the ship is home, the secret is shown and you can check it." % ship.commitment, 11, UiTheme.MUTED)
	proof.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	body.add_child(proof)
	var is_none := _coins == 0 and _quibs.is_empty()
	var send := UiTheme.wide_button("Choose what to bring" if is_none else "Bring " + HarbourCards.brought(Money.plain(_coins), _quibs.size()), "Primary", _send)
	send.disabled = is_none
	body.add_child(send)


func _draw_coins(ship: Dictionary) -> void:
	var most := mini(Money.to_sats(ship.can_add), Town.has("coin"))
	var pause: String = Town.state.voyages.break
	var button := UiTheme.button("Choose" if _coins == 0 else "Change", "Button", _choose_coins.bind(most))
	button.custom_minimum_size.x = 88
	button.disabled = most <= 0 or pause != ""
	var text := "No coins" if _coins == 0 else HarbourCards.coins(Money.plain(_coins))
	body.add_child(UiTheme.line("coin", text, button))
	var note := "You can bring up to %s. No player can fill most of a ship alone." % HarbourCards.coins(Money.plain(most))
	if pause != "":
		note = pause
	elif Town.has("coin") == 0:
		note = "You have no coins here right now. Your quibs can still sail."
	elif most <= 0:
		note = "There is no room for more of your coins on this ship."
	body.add_child(UiTheme.label(note, 12, UiTheme.MUTED))


func _draw_quibs(ship: Dictionary) -> void:
	var free := Town.quibs(true).filter(func(one: Dictionary) -> bool: return not one.is_helper)
	if free.is_empty() or not ship.takes_quibs:
		body.add_child(UiTheme.line("solquib", "This ship has all the crew it can use." if free.size() else "None of your own quibs is resting right now. The town helper stays ashore."))
		return
	for one: Dictionary in free:
		var id := int(one.id)
		var is_in := id in _quibs
		var row := UiTheme.row(10)
		row.add_child(UiTheme.picture(Town.picture(one), 36))
		var words := UiTheme.column(0)
		words.size_flags_horizontal = SIZE_EXPAND_FILL
		words.size_flags_vertical = SIZE_SHRINK_CENTER
		words.add_child(UiTheme.label(one.name, UiTheme.SMALL))
		words.add_child(UiTheme.label("Strength " + HarbourCards.number(one.power), 12, UiTheme.MUTED))
		row.add_child(words)
		var button := UiTheme.button("Aboard" if is_in else "Take along", "Chosen" if is_in else "Button", _toggle.bind(id))
		button.custom_minimum_size.x = 88
		button.add_theme_font_size_override("font_size", UiTheme.SMALL)
		row.add_child(button)
		body.add_child(row)
	body.add_child(UiTheme.label("Your quibs are away for %d hours. A stronger crew makes the trip safer." % int(ship.hours), 12, UiTheme.MUTED))


## What it comes to for this player.
func _draw_quote() -> void:
	var all := UiTheme.column(6)
	all.add_child(UiTheme.title("If it sails like this" if _quote.sails else "If the crew stayed like this", UiTheme.BODY))
	var has_coins := Money.to_sats(_quote.stake) > 0
	all.add_child(_result("storm", _quote.danger, "It fails. You lose %s." % HarbourCards.coins(_quote.stake) if has_coins else "It fails. You find nothing.", UiTheme.WARN))
	for i in _quote.results.size():
		var one: Dictionary = _quote.results[i]
		var text := "%s. You get %s back." % [one.name, HarbourCards.some(one.coins)] if has_coins else "%s. You get %s." % [one.name, HarbourCards.some(one.coins)]
		all.add_child(_result(HarbourCards.FIND_SPRITES[i], one.chance, text, UiTheme.TEXT))
		if HarbourCards.goods(one.goods).size():
			all.add_child(UiTheme.margin(HarbourCards.goods_row(one.goods, 12), 34))
	if has_coins:
		all.add_child(UiTheme.title("On average %s of your %s come back." % [HarbourCards.brief(_quote.average), HarbourCards.coins(_quote.stake)], UiTheme.SMALL, UiTheme.GOLD))
	all.add_child(UiTheme.label("Your share of a treasure: %s%%. All this can change until the ship sails, as others join or leave." % HarbourCards.number(_quote.share), 12, UiTheme.MUTED))
	body.add_child(UiTheme.panel(all, UiTheme.LINE_UP, UiTheme.INPUT))


func _result(sprite: String, chance: Variant, text: String, color: Color) -> HBoxContainer:
	var percent := UiTheme.word("%.1f%%" % float(chance), UiTheme.SMALL, color, true)
	return UiTheme.line(sprite, text, percent)


func _draw_age() -> void:
	body.add_child(UiTheme.title("Are you 18 or older?", 17))
	body.add_child(UiTheme.label("Coins on a ship can be lost by a draw, so this is only for adults. We ask once and remember it for your account."))
	body.add_child(UiTheme.wide_button("Yes, I'm 18 or older", "Primary", func() -> void:
		if (await Town.do("voyage_adult", {"yes": true})).has("done") and is_inside_tree():
			_asks_age = false
			draw()))
	body.add_child(UiTheme.wide_button("No, only my quibs will sail", "Quiet", func() -> void:
		_asks_age = false
		draw()))


func _choose_coins(most: int) -> void:
	if not Town.state.voyages.is_adult:
		_asks_age = true
		draw()
		return
	var keys := AmountSheet.new("How many coins?", "Only bring what you can do without. They are gone if the ship fails.", 1, most)
	keys.chosen.connect(func(sats: int) -> void: _change(sats, _quibs.duplicate()))
	add_child(keys)


func _toggle(id: int) -> void:
	var next := _quibs.duplicate()
	if id in next:
		next.erase(id)
	else:
		next.append(id)
	_change(_coins, next)


## Asks what that would come to. If the site refuses, everything stays as it was.
func _change(coins: int, quibs: Array[int]) -> void:
	if Town.busy:
		return
	var next := {}
	if coins > 0 or quibs.size():
		next = await Town.do("voyage_quote", _body(coins, quibs))
		if not is_inside_tree() or not next.has("results"):
			return
	_coins = coins
	_quibs = quibs
	_quote = next
	draw()


func _body(coins: int, quibs: Array[int]) -> Dictionary:
	return {"voyage": _ship, "coins": Money.plain(coins), "residents": quibs}


func _send() -> void:
	var name_of_ship: String = ship_now().get("name", "The ship")
	var got: Dictionary = await Town.do("voyage_join", _body(_coins, _quibs))
	if not got.has("done"):
		return
	Sfx.play("horn" if got.get("sailed", false) else "collect")
	Town.told.emit("%s sails! Safe journey." % name_of_ship if got.get("sailed", false) else "You are aboard %s." % name_of_ship, true)
	if is_inside_tree():
		close()
