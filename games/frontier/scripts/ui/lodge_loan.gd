class_name LodgeLoan
extends PanelContainer
## One loan of the player: how healthy it is, what it costs, what threatens it, and what they can do about it.

signal sheet_wanted(sheet: UiSheet)

const NAMES := {"good": "All good", "trouble": "In trouble", "sale": "Quib for sale"}

var loan: Dictionary


func _init(one: Dictionary) -> void:
	loan = one
	var color: Color = LodgeWords.COLORS[loan.status]
	add_theme_stylebox_override("panel", UiTheme.box(UiTheme.PANEL, UiTheme.LINE if loan.status == "good" else color))
	mouse_filter = MOUSE_FILTER_PASS
	var column := UiTheme.column(8)
	add_child(column)
	var head := UiTheme.row()
	head.add_child(_pictures())
	head.add_child(LodgeWords.two_lines("You owe %s" % LodgeWords.about(loan.owed),
		"%s borrowed, %s interest" % [Money.text(LodgeWords.whole(loan.borrowed)), Money.text(LodgeWords.whole(loan.interest))]))
	head.add_child(LodgeWords.badge(NAMES[loan.status], color))
	column.add_child(head)
	if loan.used_percent == null:
		column.add_child(LodgeWords.small("There is no market price for these goods right now. Until there is one, nothing happens to this loan.", UiTheme.WARN))
	else:
		_draw_health(column)
	_draw_danger(column, color)
	var buttons := UiTheme.row(6)
	buttons.add_child(UiTheme.wide_button("Pay back", "Quiet" if loan.status == "good" else "Primary", ask_repay))
	buttons.add_child(UiTheme.wide_button("Add security", "Quiet", ask_add))
	if _can_take():
		buttons.add_child(UiTheme.wide_button("Take back", "Quiet", ask_take))
	column.add_child(buttons)


func _pictures() -> Control:
	var both := UiTheme.row(2)
	if loan.resident != null:
		both.add_child(UiTheme.picture(Town.picture(Town.quib(int(loan.resident))), 44))
	for good: String in loan.goods:
		both.add_child(UiTheme.sprite(good, 24))
	return both


func _draw_health(column: VBoxContainer) -> void:
	column.add_child(LodgeBar.new(float(loan.used_percent), float(loan.borrow_percent), float(loan.limit_percent)))
	var parts: Array[String] = []
	if loan.resident != null:
		parts.append(str(Town.quib(int(loan.resident)).get("name", "Your quib")))
	if not loan.goods.is_empty():
		parts.append(LodgeWords.goods(loan.goods))
	column.add_child(LodgeWords.small("Your debt is %s of your security. Above %s it is in trouble." % [
		LodgeWords.percent(loan.used_percent), LodgeWords.percent(loan.limit_percent)], UiTheme.TEXT))
	column.add_child(LodgeWords.small("Security: %s, worth %s here." % [" with ".join(parts), LodgeWords.about(loan.security_worth)]))
	if loan.status == "good":
		column.add_child(LodgeWords.small("Costs about %s a day. %s" % [LodgeWords.about(loan.per_day), LodgeWords.trouble(loan)]))


func _draw_danger(column: VBoxContainer, color: Color) -> void:
	if loan.is_late:
		column.add_child(LodgeWords.small("The time for this loan is over. It is only safe again when all of it is paid.", color))
	elif loan.due != null:
		column.add_child(LodgeWords.small("Pay all of it back within %s." % LodgeWords.span(ceili(float(loan.due) / 86400.0)), UiTheme.MUTED))
	if loan.status == "good":
		if loan.get("is_close", false):
			column.add_child(LodgeWords.small("Close to trouble. %s Pay some back now, or add security." % (
				"After that, anyone can buy your quib at once." if loan.resident != null else "After that, others can take goods of yours."), UiTheme.WARN))
		return
	var least := LodgeWords.about(Money.plain(Money.to_sats(loan.get("to_be_good", "0")) + 1000000))
	match loan.status:
		"trouble":
			column.add_child(LodgeWords.small("Anyone can pay off a part of this loan now and take goods of yours for it, worth %d%% of what they pay. " % [
				int(Town.state.lodge.goods_percent)] + ("Pay it all back to stop that." if loan.is_late else "Pay back at least %s, or add security, to stop that." % least), color))
		"sale":
			column.add_child(LodgeWords.small("Anyone can buy your quib for %s right now. " % LodgeWords.about(loan.price)
				+ "After the savings are paid back and %d%% for the town, the rest of the price is yours." % int(Town.state.lodge.sale_percent), color))
			column.add_child(LodgeWords.countdown(loan.left, "The price still falls for %s, down to " + LodgeWords.about(loan.low).replace("%", "%%") + ".",
				"The price does not fall any further.", UiTheme.MUTED))
			column.add_child(LodgeWords.small("Until somebody buys it, paying all of it back stops the sale." if loan.is_late else "Until somebody buys it, paying back at least %s, or adding security, stops the sale." % least, UiTheme.TEXT))


# ---------- What can be done ----------

func ask_repay() -> void:
	var owed := Money.to_sats(loan.owed)
	var sheet := AmountSheet.new("Pay back", "You owe %s and have %s. When all is paid, your security comes back at once." % [
		LodgeWords.about(loan.owed), LodgeWords.coins(Money.plain(Town.has("coin")))], 1, mini(owed, Town.has("coin")))
	sheet.chosen.connect(func(sats: int) -> void:
		var data := {"loan": int(loan.id)}
		data.merge({"all": true} if sats >= owed else {"amount": Money.plain(sats)})
		var got: Dictionary = await Town.do("repay", data)
		if got.has("paid"):
			Sfx.play("chip")
			Town.told.emit("The loan is paid. Your security is yours again." if got.is_paid else "You paid back %s." % LodgeWords.coins(got.paid), true))
	sheet_wanted.emit(sheet)


func ask_add() -> void:
	var sheet := UiSheet.new("Add security", "More security makes a loan safer. You get it all back when the loan is paid.")
	if loan.resident == null:
		for one: Dictionary in Town.state.lodge.can_pledge:
			var quib := Town.quib(int(one.id))
			var add := UiTheme.button("Add", "Button", func() -> void:
				sheet.close()
				_send("add_security", {"resident": int(one.id)}, "Your loan is safer now."))
			sheet.body.add_child(LodgeWords.quib(quib, "Counts for %s" % LodgeWords.coins(one.worth), add))
	for good in Town.GOODS:
		if Town.has(good) > 0 and Town.state.lodge.prices.get(good) != null:
			sheet.body.add_child(LodgeWords.good(good, "You have %s" % Money.show(Town.has(good)),
				UiTheme.button("Add", "Button", _ask_goods.bind(good, Town.has(good), "add_security", "Add %s", "Your loan is safer now."))))
	if sheet.body.get_child_count() == 1:
		sheet.body.add_child(LodgeWords.small("You have nothing here that could be added. You can still pay some of the loan back.", UiTheme.WARN))
	sheet_wanted.emit(sheet)


func ask_take() -> void:
	var sheet := UiSheet.new("Take back security", "What is left has to be worth %s times what you owe." % str(snappedf(100.0 / float(loan.borrow_percent), 0.1)).trim_suffix(".0"))
	if loan.can_take_quib:
		sheet.body.add_child(LodgeWords.quib(Town.quib(int(loan.resident)), "Counts for %s" % LodgeWords.coins(loan.quib_worth),
			UiTheme.button("Take", "Button", func() -> void:
				sheet.close()
				_send("take_security", {"resident": true}, "It is yours again."))))
	for good: String in loan.can_take:
		var most := Money.to_sats(loan.can_take[good])
		if most > 0:
			sheet.body.add_child(LodgeWords.good(good, "Up to %s of %s" % [Money.show(most), Money.text(loan.goods[good])],
				UiTheme.button("Take", "Button", _ask_goods.bind(good, most, "take_security", "Take back %s", "It is yours again."))))
	sheet_wanted.emit(sheet)


func _can_take() -> bool:
	return loan.get("can_take_quib", false) or loan.get("can_take", {}).values().any(func(some: String) -> bool: return Money.to_sats(some) > 0)


func _ask_goods(good: String, most: int, what: String, heading: String, told: String) -> void:
	var sheet := AmountSheet.new(heading % Town.name_of(good), "One counts for %s %s right now." % [
		WatchScreen.price(Town.state.lodge.prices[good]), Town.name_of("coin")], 1, most)
	sheet.chosen.connect(func(sats: int) -> void: _send(what, {"goods": {good: Money.plain(sats)}}, told))
	sheet_wanted.emit(sheet)


func _send(what: String, data: Dictionary, told: String) -> void:
	data["loan"] = int(loan.id)
	if (await Town.do(what, data)).has("done"):
		Sfx.play("light")
		Town.told.emit(told, true)
