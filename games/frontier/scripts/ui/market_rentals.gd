class_name MarketRentals
extends RefCounted
## Renting quibs: those that others offer, those that work for somebody else, and renting out one's own. The site checks everything again.

signal sheet_wanted(sheet: UiSheet)

const DAYS: Array[int] = [1, 3, 7, 14]
const SHARES: Array[int] = [0, 20, 30, 40, 50]

## A quib that the market should offer for rent as soon as it opens, or 0. The sheet about a quib sets this.
static var opens_with := 0

## What the player chose until now for the quib that they rent out. price: satoshis a day.
var days := 7
var share := 30
var price := 0


func draw(into: Control) -> void:
	var intro := LodgeWords.panel(into, "key", "Rent a quib")
	intro.add_child(LodgeWords.small("Let a quib of another player work for you, without buying one. When the time is up, it goes back to its owner by itself."))
	if _state().is_empty():
		intro.add_child(LodgeWords.small("Nobody can rent quibs here yet."))
		return
	if not Town.me().is_empty():
		intro.add_child(UiTheme.wide_button("Rent out a quib of yours", "Button", ask_which))
	for one: Dictionary in _state().get("rented", []):
		_draw_rented(into, one)
	for one: Dictionary in _state().get("lent", []):
		_draw_lent(into, one)
	var offers: Array = _state().get("offers", [])
	for one: Dictionary in offers.filter(func(one: Dictionary) -> bool: return one.is_mine):
		_draw_own(into, one)
	var others := sorted(offers)
	into.add_child(UiTheme.title("Quibs you can rent", 17))
	if others.is_empty():
		into.add_child(LodgeWords.small("Nobody offers a quib right now. Look again later."))
	elif Town.me().is_empty():
		into.add_child(LodgeWords.small("Sign in to rent one of them."))
	for one: Dictionary in others:
		_draw_offer(into, one)
	if opens_with:
		var id := opens_with
		opens_with = 0
		if can_offer(id):
			ask_terms(id)


static func _state() -> Dictionary:
	return Town.state.get("rentals", {})


## Those of others. The ones that cost no coins come first, because everybody can take them.
static func sorted(offers: Array) -> Array:
	var others := offers.filter(func(one: Dictionary) -> bool: return not one.is_mine)
	var is_free := func(one: Dictionary) -> bool: return Money.to_sats(one.price) == 0
	return others.filter(is_free) + others.filter(func(one: Dictionary) -> bool: return not is_free.call(one))


static func can_offer(id: int) -> bool:
	return _state().get("can_offer", []).any(func(one: Variant) -> bool: return int(one) == id)


## The lease of a quib that the player rented, or {}.
static func rented(id: int) -> Dictionary:
	for one: Dictionary in _state().get("rented", []):
		if int(one.resident) == id:
			return one
	return {}


# ---------- Words ----------

static func _days(count: int) -> String:
	return "1 day" if count == 1 else "%d days" % count


static func _about(one: Dictionary) -> String:
	return "%s, strength %d, best at %s" % [one.rarity if one.rarity else "Free helper", roundi(float(one.power)), Town.name_of(one.talent)]


## What it costs, one line for each part.
static func terms(one: Dictionary) -> String:
	var parts: Array[String] = []
	if int(one.share) > 0:
		parts.append("%d%% of what it brings goes to its owner" % int(one.share))
	if Money.to_sats(one.price) > 0:
		parts.append("%s a day" % LodgeWords.coins(one.price))
	return "\n".join(parts)


# ---------- Quibs at work for somebody else ----------

func _draw_rented(into: Control, one: Dictionary) -> void:
	var quib := Town.quib(int(one.resident))
	if quib.is_empty():
		return
	var column := UiTheme.column(8)
	column.add_child(LodgeWords.quib(quib, "Rented from player %d" % int(one.player)))
	column.add_child(LodgeWords.countdown(one.left, "It works for you for another %s", "It goes back to its owner now", UiTheme.GOLD))
	column.add_child(LodgeWords.small(terms(one)))
	column.add_child(UiTheme.wide_button("Give it back early", "Quiet", ask_return.bind(one, quib)))
	into.add_child(UiTheme.panel(column, UiTheme.GOLD))


func ask_return(one: Dictionary, quib: Dictionary) -> void:
	var sheet := UiSheet.new("Give it back early?", "%s goes back to player %d now. If it is out, it brings home what it found so far.%s" % [quib.name, int(one.player),
		" You get no coins back for the days that are left." if Money.to_sats(one.price) > 0 else " You can't use it for the days that are left."])
	sheet.add_button("Give it back", "Primary", func() -> void:
		var got: Dictionary = await Town.do("rent_return", {"lease": int(one.id)})
		if got.has("done"):
			Town.told.emit("%s is back with its owner." % quib.name, true))
	sheet_wanted.emit(sheet)


func _draw_lent(into: Control, one: Dictionary) -> void:
	var column := UiTheme.column(8)
	column.add_child(LodgeWords.quib(one.resident, "Your quib, works for player %d" % int(one.player)))
	column.add_child(LodgeWords.countdown(one.left, "It comes back to you by itself in %s", "It comes back to you now", UiTheme.TIDE))
	column.add_child(LodgeWords.small(terms(one).replace("its owner", "you")))
	if int(one.share) > 0:
		var brought := LodgeWords.goods(one.brought)
		column.add_child(LodgeWords.small("Your share until now: %s." % brought if brought else "Your share until now: nothing yet.", UiTheme.TEXT))
	if one.can_call_back:
		column.add_child(LodgeWords.small("It did not work for %s, so you can have it back now." % _days(int(_state().idle_days))))
		column.add_child(UiTheme.wide_button("Call it back", "Button", _call_back.bind(one)))
	into.add_child(UiTheme.panel(column))


func _call_back(one: Dictionary) -> void:
	var got: Dictionary = await Town.do("rent_call_back", {"lease": int(one.id)})
	if got.has("done"):
		Town.told.emit("%s is back with you." % one.resident.name, true)


# ---------- Offers ----------

func _draw_own(into: Control, one: Dictionary) -> void:
	var column := UiTheme.column(8)
	column.add_child(LodgeWords.quib(one.resident, "You offer it for up to %s" % _days(int(one.days))))
	column.add_child(UiTheme.label(terms(one).replace("its owner", "you"), UiTheme.SMALL, UiTheme.GOLD))
	if not one.is_ready:
		column.add_child(LodgeWords.small("Nobody sees this offer now, because the quib %s. It shows again when it is free." % (
			"is security for your loan" if one.resident.hold in ["pledged", "for_sale"] else "is busy"), UiTheme.WARN))
	column.add_child(UiTheme.wide_button("Take it down", "Quiet", take_down.bind(one)))
	into.add_child(UiTheme.panel(column))


func take_down(one: Dictionary) -> void:
	var got: Dictionary = await Town.do("rent_end", {"offer": int(one.id)})
	if got.has("done"):
		Town.told.emit("Nobody can rent it any more.", true)


func _draw_offer(into: Control, one: Dictionary) -> void:
	var column := UiTheme.column(8)
	column.add_child(LodgeWords.quib(one.resident, _about(one.resident)))
	var row := UiTheme.row(8)
	var words := UiTheme.column(1)
	words.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	words.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	words.add_child(UiTheme.label(terms(one), UiTheme.SMALL, UiTheme.GOLD))
	words.add_child(LodgeWords.small("From player %d, for up to %s" % [int(one.player), _days(int(one.days))]))
	if one.get("is_hungry", false):
		words.add_child(LodgeWords.small("It is hungry. Feed it first, or it brings less.", UiTheme.WARN))
	row.add_child(words)
	if not Town.me().is_empty():
		var rent := UiTheme.button("Rent", "Primary", ask_rent.bind(one))
		rent.name = "rent_%d" % int(one.id)
		rent.custom_minimum_size.x = 84
		rent.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(rent)
	column.add_child(row)
	into.add_child(UiTheme.panel(column))


# ---------- Renting one ----------

func ask_rent(one: Dictionary) -> void:
	var sheet := FootSheet.new("Rent this quib?")
	_draw_rent(sheet, one, mini(3, int(one.days)))
	sheet_wanted.emit(sheet)


func _draw_rent(sheet: FootSheet, one: Dictionary, chosen: int) -> void:
	UiTheme.clear(sheet.body)
	sheet.body.add_child(LodgeWords.quib(one.resident, _about(one.resident)))
	sheet.body.add_child(LodgeWords.small("For how long?"))
	var most := int(one.days)
	var lengths := DAYS.filter(func(count: int) -> bool: return count < most)
	sheet.body.add_child(_chips(lengths + [most], chosen, _days, func(count: int) -> void: _draw_rent(sheet, one, count)))
	var total := Money.to_sats(one.price) * chosen
	sheet.body.add_child(LodgeWords.fact("You pay now", LodgeWords.coins(Money.plain(total)) if total else "No coins", UiTheme.GOLD))
	sheet.body.add_child(LodgeWords.fact("Its owner gets", "%d%% of what it brings" % int(one.share) if int(one.share) else "Nothing of what it brings"))
	var rules := "It can gather and salvage for you, but not guard, scout or sail."
	if Town.state.get("upkeep", {}).get("food"):
		rules += " You feed it yourself%s." % (", and it is hungry now" if one.get("is_hungry", false) else "")
	sheet.body.add_child(LodgeWords.small(rules))
	sheet.body.add_child(LodgeWords.small("Its trips must end before the time is up. Then it goes back to its owner by itself."))
	var build: Dictionary = Town.state.get("build", {})
	var is_full := build.has("room") and int(build.used) >= int(build.room)
	if build.has("room"):
		sheet.body.add_child(LodgeWords.small("It needs a free place in your cabin, and yours is full. Make your cabin bigger first." if is_full
			else "It needs a free place in your cabin. %d of %d are free." % [int(build.room) - int(build.used), int(build.room)],
			UiTheme.WARN if is_full else UiTheme.MUTED))
	var is_poor := total > Town.has("coin")
	if is_poor:
		sheet.body.add_child(LodgeWords.small("You have only %s." % LodgeWords.coins(Money.plain(Town.has("coin"))), UiTheme.WARN))
	var rent := _foot_button(sheet, "Rent for %s" % (LodgeWords.coins(Money.plain(total)) if total else _days(chosen)), _rent.bind(one, chosen))
	rent.disabled = is_full or is_poor


func _rent(one: Dictionary, chosen: int) -> void:
	var got: Dictionary = await Town.do("rent_take", {"offer": int(one.id), "days": chosen})
	if got.has("resident"):
		Sfx.play("chip")
		Town.told.emit("%s works for you for %s. Send it out from the town." % [one.resident.name, _days(chosen)], true)


## The one button that stays in sight below everything else. It closes the sheet.
func _foot_button(sheet: FootSheet, text: String, action: Callable) -> Button:
	UiTheme.clear(sheet._foot)
	var button := UiTheme.wide_button(text, "Primary", func() -> void:
		sheet.close()
		action.call())
	sheet._foot.add_child(button)
	return button


## A row of choices. `words` makes the text of one.
func _chips(choices: Array, chosen: int, words: Callable, action: Callable) -> Control:
	var row := UiTheme.row(6)
	for one: int in choices:
		row.add_child(UiTheme.wide_button(words.call(one), "Chosen" if one == chosen else "Quiet", action.bind(one)))
	return row


# ---------- Renting out one's own ----------

func ask_which() -> void:
	var ids: Array = _state().get("can_offer", [])
	if ids.is_empty():
		_tell_why_none()
		return
	var sheet := UiSheet.new("Which quib?", "It works for another player for some days, and always comes back to you.")
	for id: Variant in ids:
		var one := Town.quib(int(id))
		if not one.is_empty():
			var choose := UiTheme.button("Choose", "Button", func() -> void:
				sheet.close()
				ask_terms(int(id)))
			sheet.body.add_child(LodgeWords.quib(one, _about(one) + _note(one), choose))
	sheet_wanted.emit(sheet)


## What is special about offering this quib now, as a line of its own.
static func _note(one: Dictionary) -> String:
	if is_offered(int(one.id)):
		return "\nOn offer already"
	return "\nBusy: %s" % one.job_name if one.job != "" else ""


static func is_offered(id: int) -> bool:
	return _state().get("offers", []).any(func(one: Dictionary) -> bool: return one.is_mine and int(one.resident.id) == id)


func _tell_why_none() -> void:
	var own: Array = Town.me().get("residents", []).filter(func(one: Dictionary) -> bool: return not one.is_helper and one.hold != "rented")
	var is_new: bool = own.is_empty() and _state().get("lent", []).is_empty()
	var sheet := UiSheet.new("Rent out a quib", "You need a grown quib of your own for this. Bring one from your wallet. Your free helper always stays with you." if is_new
		else "None of your quibs can be rented out right now. They are out of town, work for another player already, or are security for a loan.")
	if is_new:
		sheet.add_button("Bring one", "Primary", func() -> void: Town.site.go("wharf"))
	sheet_wanted.emit(sheet)


func ask_terms(id: int) -> void:
	var sheet := FootSheet.new("Rent it out")
	_draw_terms(sheet, id)
	sheet_wanted.emit(sheet)


func _draw_terms(sheet: FootSheet, id: int) -> void:
	var quib := Town.quib(id)
	if quib.is_empty():
		return
	UiTheme.clear(sheet.body)
	var again := func(what: String, value: int) -> void:
		set(what, value)
		_draw_terms(sheet, id)
	var most := int(_state().most_days)
	days = mini(days, most)
	sheet.body.add_child(LodgeWords.quib(quib, _about(quib)))
	if is_offered(id):
		sheet.body.add_child(LodgeWords.small("You offer it already. These terms take the place of the old ones.", UiTheme.WARN))
	if quib.job != "":
		sheet.body.add_child(LodgeWords.small("It is busy now. Others see the offer when it is free.", UiTheme.WARN))
	sheet.body.add_child(LodgeWords.small("Others can rent it for up to"))
	sheet.body.add_child(_chips(DAYS.filter(func(count: int) -> bool: return count <= most), days, _days, func(count: int) -> void: again.call("days", count)))
	sheet.body.add_child(LodgeWords.small("Your share of what it brings"))
	sheet.body.add_child(_chips(SHARES.filter(func(part: int) -> bool: return part <= int(_state().most_share)), share,
		func(part: int) -> String: return "%d%%" % part, func(part: int) -> void: again.call("share", part)))
	sheet.body.add_child(LodgeWords.small("A price in %s for each day, if you want one" % Town.name_of("coin")))
	var row := UiTheme.row(6)
	row.add_child(UiTheme.wide_button("%s a day" % LodgeWords.coins(Money.plain(price)) if price else "Set a price", "Chosen" if price else "Quiet", _ask_price.bind(id)))
	if price:
		row.add_child(UiTheme.wide_button("No price", "Quiet", func() -> void: again.call("price", 0)))
	sheet.body.add_child(row)
	sheet.body.add_child(UiTheme.label(_what_you_get(), UiTheme.SMALL, UiTheme.TEXT if price or share else UiTheme.WARN))
	sheet.body.add_child(LodgeWords.small("While somebody rents it, they feed it and you can't use it. It always comes back to you by itself."
		if Town.state.get("upkeep", {}).get("food") else "While somebody rents it, you can't use it. It always comes back to you by itself."))
	var done := _foot_button(sheet, "Offer it", _offer.bind(id))
	done.disabled = price == 0 and share == 0


func _what_you_get() -> String:
	var parts: Array[String] = []
	if share:
		parts.append("You get %d%% of everything it brings home." % share)
	if price:
		var fee := float(_state().fee)
		var gets := price - int(price * fee / 100.0)
		parts.append("You get %s for each day, all at once when somebody rents it.%s" % [LodgeWords.coins(Money.plain(gets)),
			" The town keeps %s." % LodgeWords.percent(_state().fee) if fee > 0.0 else ""])
	return "\n".join(parts) if parts else "Choose a share or set a price. Otherwise you would get nothing."


## The keys take the place of the terms, which come back afterwards.
func _ask_price(id: int) -> void:
	var sheet := AmountSheet.new("%s for each day" % Town.name_of("coin"), "", 1, 1000000 * Money.SATS, false)
	sheet.chosen.connect(func(sats: int) -> void: price = sats)
	sheet.closed.connect(func() -> void: ask_terms.call_deferred(id))
	sheet_wanted.emit(sheet)


func _offer(id: int) -> void:
	var quib := Town.quib(id)
	var got: Dictionary = await Town.do("rent_offer", {"resident": id, "price": Money.plain(price), "share": share, "days": days})
	if got.has("offer"):
		Sfx.play("chip")
		Town.told.emit(("Others can rent %s now." if quib.job == "" else "Others can rent %s when it is free.") % quib.name, true)
