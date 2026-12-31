class_name LodgeForm
extends VBoxContainer
## Taking out a loan in three steps: the security, the amount, and what it will mean. The site works out every number, again after
## each change. The form stays while the rest of the screen is drawn again, so that nothing chosen gets lost.

signal sheet_wanted(sheet: UiSheet)
signal borrowed

const PARTS := {"25%": 0.25, "50%": 0.5, "Most": 1.0}

var quib_id := 0
var goods: Dictionary[String, int] = {}
var amount := 0
## The last answer to loan_quote.
var quote := {}
var _part := ""
var _asking := false
var _again := false
var _security: VBoxContainer
var _amount: VBoxContainer
var _outcome: VBoxContainer


func _init() -> void:
	add_theme_constant_override("separation", 10)
	mouse_filter = MOUSE_FILTER_IGNORE
	_security = LodgeWords.panel(self, "key", "1. Choose your security")
	_amount = LodgeWords.panel(self, "coin", "2. How much?")
	_outcome = LodgeWords.panel(self, "scroll", "3. What it means")


## Draws it again after the town changed. What the player no longer has is not chosen any more.
func refresh() -> void:
	if quib_id and _pledgeable().filter(func(one: Dictionary) -> bool: return int(one.id) == quib_id).is_empty():
		quib_id = 0
		quote = {}
	for good: String in goods.keys():
		goods[good] = mini(goods[good], Town.has(good))
		if goods[good] <= 0:
			goods.erase(good)
	_draw_security()
	_draw_amount()
	_draw_outcome()


func pick_quib(id: int) -> void:
	quib_id = 0 if quib_id == id else id
	_changed()


func pick_goods(good: String, sats: int) -> void:
	goods[good] = sats
	if sats <= 0:
		goods.erase(good)
	_changed()


func pick_amount(sats: int, part := "") -> void:
	amount = sats
	_part = part
	_changed()


func _pledgeable() -> Array:
	return Town.state.get("lodge", {}).get("can_pledge", [])


func _has_security() -> bool:
	return quib_id > 0 or not goods.is_empty()


func _body() -> Dictionary:
	var some := {}
	for good in goods:
		some[good] = Money.plain(goods[good])
	return {"amount": Money.plain(amount), "resident": quib_id if quib_id else null, "goods": some}


func _changed() -> void:
	if not _has_security():
		quote = {}
		amount = 0
		refresh()
		return
	refresh()
	if _asking:
		_again = true
		return
	_asking = true
	while true:
		_again = false
		while Town.busy:
			await get_tree().process_frame
		var got: Dictionary = await Town.do("loan_quote", _body())
		if not is_inside_tree():
			_asking = false
			return
		if _again:
			continue
		quote = got
		# "Most" stays the most when the security changes.
		if _part != "" and got.has("most"):
			var sats := _part_of(_part)
			if sats != amount:
				amount = sats
				continue
		break
	_asking = false
	refresh()


func _part_of(part: String) -> int:
	var most := Money.to_sats(quote.get("most", "0"))
	return most if part == "Most" else floori(most * float(PARTS[part]) / Money.SATS) * Money.SATS if most >= 10 * Money.SATS else floori(most * float(PARTS[part]))


func _clear(column: VBoxContainer) -> void:
	for child in column.get_children().slice(1):
		column.remove_child(child)
		child.queue_free()


func _draw_security() -> void:
	_clear(_security)
	_security.add_child(LodgeWords.small("You keep it, but it stays in town until you pay back. If you don't, you can lose it. A quib still works in the meantime."))
	for one in _pledgeable():
		var is_chosen := int(one.id) == quib_id
		var button := UiTheme.button("Chosen" if is_chosen else "Choose", "Chosen" if is_chosen else "Quiet", pick_quib.bind(int(one.id)))
		button.custom_minimum_size.x = 76
		_security.add_child(LodgeWords.quib(Town.quib(int(one.id)), "Counts for %s" % LodgeWords.coins(one.worth), button))
	var prices: Dictionary = Town.state.lodge.prices
	for good in Town.GOODS:
		if Town.has(good) <= 0:
			continue
		var has_price: bool = prices.get(good) != null
		var button := UiTheme.button(Money.text(LodgeWords.whole(Money.plain(goods[good]))) if goods.has(good) else "Add", "Chosen" if goods.has(good) else "Quiet", ask_goods.bind(good))
		button.custom_minimum_size.x = 76
		button.disabled = not has_price
		_security.add_child(LodgeWords.good(good, "%s each, you have %s" % [WatchScreen.price(prices[good]), Money.text(LodgeWords.whole(Money.plain(Town.has(good))))]
			if has_price else "No price right now", button))
	if _security.get_child_count() == 2:
		_security.add_child(LodgeWords.small("You have no grown quib that is free and no goods yet. Send your helper to gather some first.", UiTheme.WARN))


func ask_goods(good: String) -> void:
	var sheet := AmountSheet.new("%s as security" % Town.name_of(good), "One counts for %s %s right now. That changes with the market." % [
		WatchScreen.price(Town.state.lodge.prices[good]), Town.name_of("coin")], 0, Town.has(good))
	sheet.chosen.connect(func(sats: int) -> void: pick_goods(good, sats))
	sheet_wanted.emit(sheet)


func _draw_amount() -> void:
	_clear(_amount)
	if not _has_security():
		_amount.add_child(LodgeWords.small("Choose your security first."))
		return
	if quote.get("problem", "") != "" or not quote.has("most"):
		_amount.add_child(LodgeWords.small(quote.get("problem", "Working it out..."), UiTheme.WARN if quote.has("problem") else UiTheme.MUTED))
		return
	_amount.add_child(LodgeWords.small("Your security counts for %s. You can borrow up to %s, which is %d%% of it." % [
		LodgeWords.coins(quote.security), LodgeWords.coins(quote.most), int(Town.state.lodge.borrow_percent)] if not quote.savings_are_short else
		"The savings that loans are paid from have only %s left right now." % LodgeWords.coins(quote.most)))
	var chips := UiTheme.row(6)
	for part: String in PARTS:
		chips.add_child(UiTheme.wide_button(part, "Chosen" if _part == part and amount else "Quiet", func() -> void: pick_amount(_part_of(part), part)))
	chips.add_child(UiTheme.wide_button("Type it" if _part != "" or not amount else Money.show(amount), "Chosen" if _part == "" and amount else "Quiet", ask_amount))
	for chip: Button in chips.get_children():
		chip.autowrap_mode = TextServer.AUTOWRAP_OFF
		chip.clip_text = true
		chip.disabled = Money.to_sats(quote.most) <= 0
	_amount.add_child(chips)


func ask_amount() -> void:
	var sheet := AmountSheet.new("How much?", "The more you borrow, the closer you are to trouble.", 1, Money.to_sats(quote.most))
	sheet.chosen.connect(pick_amount)
	sheet_wanted.emit(sheet)


func _draw_outcome() -> void:
	_clear(_outcome)
	var is_ready: bool = _has_security() and amount > 0 and quote.get("problem", "x") == ""
	if is_ready:
		_outcome.add_child(LodgeWords.fact("You get now", LodgeWords.coins(Money.plain(amount)), UiTheme.GOLD))
		_outcome.add_child(LodgeWords.fact("It costs about, each day", LodgeWords.about(quote.per_day)))
		_outcome.add_child(LodgeWords.fact("Interest a year, changes over time", LodgeWords.percent(quote.rate)))
		_outcome.add_child(LodgeBar.new(float(quote.used_percent), float(Town.state.lodge.borrow_percent), float(Town.state.lodge.limit_percent)))
		_outcome.add_child(LodgeWords.small("You would owe %s of your security. Above %d%% the loan is in trouble." % [
			LodgeWords.percent(quote.used_percent), int(Town.state.lodge.limit_percent)], UiTheme.TEXT))
		var trouble := LodgeWords.trouble(quote)
		if trouble != "":
			_outcome.add_child(LodgeWords.small(trouble, UiTheme.WARN))
		_outcome.add_child(LodgeWords.small(_what_then()))
	else:
		_outcome.add_child(LodgeWords.small("Here you will see what the loan costs and when it could get into trouble."))
	var button := UiTheme.wide_button("Borrow %s" % LodgeWords.coins(Money.plain(amount)) if is_ready else "Borrow", "Primary", borrow)
	button.disabled = not is_ready or _asking or quote.get("is_too_much", true)
	_outcome.add_child(button)


func _what_then() -> String:
	var parts: Array[String] = []
	if not goods.is_empty():
		parts.append("In trouble, others can pay off a part of the loan and take goods of yours for it.")
	if quib_id:
		parts.append("In trouble, your quib is for sale at once, and anyone can buy it unless you pay first.")
	var days := int(Town.state.lodge.loan_days)
	if days > 0:
		parts.append("Pay it all back within %s. After that it is in trouble too." % LodgeWords.span(days))
	var first := int(Town.state.lodge.repay_first)
	if first > 0:
		parts.append("Until the loan is paid, %s you earn in town goes to it first." % ("all" if first == 100 else "%d%% of what" % first))
	return " ".join(parts)


func borrow() -> void:
	var got: Dictionary = await Town.do("borrow", _body())
	if not got.has("borrowed"):
		return
	quib_id = 0
	goods = {}
	amount = 0
	_part = ""
	quote = {}
	Sfx.play("chip")
	Town.told.emit("You borrowed %s." % LodgeWords.coins(got.borrowed), true)
	borrowed.emit()
