class_name LodgeBonds
extends RefCounted
## Town bonds: lending the town coins against its taxes, the bonds of the player, and what the Quibery buys and sells.

signal sheet_wanted(sheet: UiSheet)


func draw(into: Control) -> void:
	var bonds: Dictionary = Town.state.get("bonds", {})
	var mine: Array = bonds.get("mine", [])
	if not bonds.get("is_on", false) and mine.is_empty():
		return
	var column := LodgeWords.panel(into, "lodge", "Town bonds")
	for one: Dictionary in mine:
		column.add_child(_bond(one, bonds))
	column.add_child(LodgeWords.small("Lend the town coins for its roads, repairs and guards. It pays you a coupon every week and the whole amount at the end, "
		+ "from its taxes, before anything that taxpayers vote for. You can sell a bond on the notice board at any time."))
	var rate_label := "Town policy rate" if bonds.get("source", "") == "town_rules" else "Quibery rate"
	column.add_child(LodgeWords.fact(rate_label, LodgeWords.percent(bonds.get("reference", "0")) + " a year", UiTheme.TIDE))
	if bonds.get("source", "") == "town_rules":
		column.add_child(LodgeWords.small("This town sets its own reference rate. Other towns cannot change it."))
	column.add_child(LodgeWords.fact("The town owes", "%s of at most %s" % [LodgeWords.coins(bonds.get("owes", "0")), LodgeWords.coins(bonds.get("most", "0"))]))
	if bonds.get("is_late", false):
		column.add_child(LodgeWords.small("The town is behind with what it owes. Its taxes pay that first, oldest first, and it sells no new bonds until then.", UiTheme.WARN))
	var terms: Array = bonds.get("terms", [])
	for one: Dictionary in terms:
		var row := UiTheme.row(6)
		row.add_child(LodgeWords.two_lines("%d weeks" % int(one.weeks), "from %s a year" % LodgeWords.percent(one.rate), UiTheme.TIDE))
		var choose := UiTheme.button("Lend", "Button", ask.bind(one))
		choose.disabled = Town.has("coin") <= 0 or Money.to_sats(one.most) <= 0
		row.add_child(choose)
		column.add_child(row)
	if not bonds.get("is_late", false) and not terms.is_empty() and terms.all(func(one: Dictionary) -> bool: return Money.to_sats(one.most) <= 0):
		column.add_child(LodgeWords.small("The town owes all that its taxes allow right now. It can borrow again when it has paid some back or its taxes grow.", UiTheme.WARN))
	_draw_quibery(column, bonds.get("quibery", {}))


func _bond(one: Dictionary, bonds: Dictionary) -> Control:
	var inside := UiTheme.column(6)
	inside.add_child(LodgeWords.fact("Bond %d: %s" % [int(one.id), LodgeWords.coins(one.face)], LodgeWords.percent(one.rate) + " a year", UiTheme.TIDE))
	var left := int(one.weeks) - int(one.paid_weeks)
	var words := "All of it fell due." if left <= 0 else "It pays %s a week for %d more week%s, and %s at the end." % [
		LodgeWords.coins(one.coupon), left, "" if left == 1 else "s", LodgeWords.coins(one.face)]
	inside.add_child(LodgeWords.small(words))
	if one.is_late:
		inside.add_child(LodgeWords.small("The town owes you %s of it. You get that as soon as taxes come in." % LodgeWords.coins(one.owed), UiTheme.WARN))
	elif one.get("next") != null:
		inside.add_child(LodgeWords.countdown(one.next, "Next coupon in %s", "The coupon is due now", UiTheme.MUTED))
	if one.has("quibery_pays") and bonds.get("quibery", {}).get("trades", false):
		inside.add_child(UiTheme.wide_button("Sell to the Quibery for %s" % LodgeWords.coins(one.quibery_pays), "Quiet", ask_sell.bind(one)))
	return UiTheme.panel(inside, UiTheme.LINE, UiTheme.INPUT)


func _draw_quibery(column: VBoxContainer, quibery: Dictionary) -> void:
	if not quibery.get("trades", false):
		return
	column.add_child(LodgeWords.small("The Quibery steers what money costs here. It buys any bond at the price that earns %s a year, or the bond's own rate if that is higher, and sells its own at the price that earns %s. "
		% [LodgeWords.percent(quibery.buys_at), LodgeWords.percent(quibery.sells_at)] + "It trades only a part of its reserve each day."))
	for one: Dictionary in quibery.get("for_sale", []):
		var row := UiTheme.row(6)
		var left := int(one.weeks) - int(one.paid_weeks)
		row.add_child(LodgeWords.two_lines("%s, %d week%s left" % [LodgeWords.coins(one.face), left, "" if left == 1 else "s"], "for %s" % LodgeWords.coins(one.price), UiTheme.TIDE))
		var buy := UiTheme.button("Buy", "Button", ask_buy.bind(one))
		buy.disabled = Town.has("coin") < Money.to_sats(one.price) or Money.to_sats(quibery.left_today) < Money.to_sats(one.price)
		row.add_child(buy)
		column.add_child(row)


func ask(term: Dictionary) -> void:
	var sheet := AmountSheet.new("Lend for %d weeks" % int(term.weeks), "From %s a year, fixed on the day you lend. The more the town owes, the more it pays." % LodgeWords.percent(term.rate),
		1, mini(Town.has("coin"), Money.to_sats(term.most)))
	sheet.chosen.connect(func(sats: int) -> void:
		var got: Dictionary = await Town.do("buy_bond", {"amount": Money.plain(sats), "weeks": int(term.weeks)})
		if got.has("bond"):
			Sfx.play("chip")
			Town.told.emit("You lent %s at %s a year. It pays %s a week." % [LodgeWords.coins(got.lent), LodgeWords.percent(got.rate), LodgeWords.coins(got.coupon)], true))
	sheet_wanted.emit(sheet)


func ask_sell(one: Dictionary) -> void:
	var sheet := UiSheet.new("Sell bond %d?" % int(one.id), "The Quibery gives %s for it now, and gets what it still pays. Somebody on the notice board may give more." % LodgeWords.coins(one.quibery_pays))
	sheet.add_button("Sell for %s" % LodgeWords.coins(one.quibery_pays), "Primary", sell.bind(one))
	sheet_wanted.emit(sheet)


func ask_buy(one: Dictionary) -> void:
	var sheet := UiSheet.new("Buy this bond?", "It pays %s a week and %s at the end, %s in all. The Quibery asks %s." % [
		LodgeWords.coins(one.coupon), LodgeWords.coins(one.face), LodgeWords.coins(one.still_pays), LodgeWords.coins(one.price)])
	sheet.add_button("Buy for %s" % LodgeWords.coins(one.price), "Primary", buy.bind(one))
	sheet_wanted.emit(sheet)


func sell(one: Dictionary) -> void:
	var got: Dictionary = await Town.do("sell_bond", {"bond": int(one.id)})
	if got.has("price"):
		Sfx.play("collect")
		Town.told.emit("The Quibery paid %s." % LodgeWords.coins(got.price), true)


func buy(one: Dictionary) -> void:
	var got: Dictionary = await Town.do("buy_quibery_bond", {"bond": int(one.id)})
	if got.has("price"):
		Sfx.play("chip")
		Town.told.emit("You bought a bond for %s." % LodgeWords.coins(got.price), true)
