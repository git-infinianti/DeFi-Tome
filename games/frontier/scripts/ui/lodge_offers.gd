class_name LodgeOffers
extends VBoxContainer
## The loans of others that are in trouble: quibs that can be bought, and debts that can be paid off for goods. Never says whose.

signal sheet_wanted(sheet: UiSheet)

const TALENTS := {"berry": "berries", "timber": "timber", "crystal": "crystals"}

var lodge: Dictionary


func _init() -> void:
	lodge = Town.state.get("lodge", {})
	add_theme_constant_override("separation", 10)
	mouse_filter = MOUSE_FILTER_IGNORE
	var others: Array = lodge.get("others", [])
	add_child(LodgeWords.small("Some loans in town are not covered well enough any more. Whoever helps to pay them back gets something for it."))
	if others.is_empty():
		var calm := LodgeWords.panel(self, "sun", "Nothing right now")
		calm.add_child(LodgeWords.small("All loans in town are fine. When prices fall, look here again."))
	for one: Dictionary in others:
		if one.status == "sale":
			_draw_sale(one)
		if one.can_pay_off:
			_draw_goods(one)


static func has_sale() -> bool:
	return Town.state.get("lodge", {}).get("others", []).any(func(one: Dictionary) -> bool: return one.status == "sale")


func _card(edge: Color) -> VBoxContainer:
	var column := UiTheme.column(8)
	add_child(UiTheme.panel(column, edge))
	return column


func _about_quib(quib: Dictionary) -> String:
	return "%s, strength %s, best at %s" % [quib.rarity, str(snappedf(float(quib.power), 1.0)).trim_suffix(".0"), TALENTS.get(quib.talent, quib.talent)]


func _draw_sale(one: Dictionary) -> void:
	var column := _card(UiTheme.BLOOM)
	var quib: Dictionary = one.resident
	column.add_child(LodgeWords.quib(quib, _about_quib(quib), LodgeWords.badge("For sale", UiTheme.BLOOM), 68))
	var price := UiTheme.row()
	price.add_child(UiTheme.sprite("coin", 24))
	price.add_child(UiTheme.title(LodgeWords.about(one.price), 20, UiTheme.GOLD))
	column.add_child(price)
	column.add_child(LodgeWords.countdown(one.left, "Falls to %s in %%s, unless somebody buys it first." % LodgeWords.about(one.low), "This is as low as it gets.", UiTheme.MUTED))
	if one.resident.job != "":
		column.add_child(LodgeWords.countdown(one.resident.left, "It is away and comes to your town in %s.", "It is on its way back.", UiTheme.MUTED))
	column.add_child(LodgeWords.small("One press and it is yours. The money pays back the loan behind it, the town keeps %d%%, and its former owner gets the rest." % int(lodge.sale_percent)))
	var why := ""
	if Town.me().is_empty():
		why = "Sign in to buy it."
	elif not lodge.has_room:
		why = "You have no room for another quib. Build a bigger cabin first."
	elif Town.has("coin") < Money.to_sats(one.price):
		why = "You have %s." % LodgeWords.coins(Money.plain(Town.has("coin")))
	var buy := UiTheme.wide_button("Buy for %s" % LodgeWords.about(one.price), "Primary", buy_quib.bind(one))
	buy.disabled = why != ""
	column.add_child(buy)
	if why != "":
		column.add_child(LodgeWords.small(why, UiTheme.WARN))


func _draw_goods(one: Dictionary) -> void:
	var column := _card(UiTheme.LINE)
	var head := UiTheme.row()
	for good: String in one.goods:
		head.add_child(UiTheme.sprite(good, 34))
	head.add_child(LodgeWords.two_lines("A loan of %s" % LodgeWords.about(one.owed), "Behind it: %s" % LodgeWords.goods(one.goods)))
	head.add_child(LodgeWords.badge("In trouble", UiTheme.WARN))
	column.add_child(head)
	column.add_child(LodgeWords.fact("You pay up to", LodgeWords.about(one.most_to_pay)))
	column.add_child(LodgeWords.fact("You get", LodgeWords.goods(one.gets), UiTheme.TIDE))
	column.add_child(LodgeWords.fact("Worth here right now", LodgeWords.about(one.gets_worth), UiTheme.GOLD))
	var button := UiTheme.wide_button("Pay off", "Button", ask_pay.bind(one))
	button.disabled = Town.me().is_empty() or Town.has("coin") <= 0
	column.add_child(button)
	if Town.me().is_empty():
		column.add_child(LodgeWords.small("Sign in to do this.", UiTheme.WARN))


## One press is enough. Nobody pays more than what the button said, apart from the interest of the last seconds.
func buy_quib(one: Dictionary) -> void:
	var got: Dictionary = await Town.do("buy_quib", {"loan": int(one.id), "most": one.most})
	if got.has("price"):
		Sfx.play("win")
		Town.told.emit("%s is yours. You paid %s." % [one.resident.name, LodgeWords.about(got.price)], true)


func ask_pay(one: Dictionary) -> void:
	var most := Money.to_sats(one.most_to_pay)
	var sheet := AmountSheet.new("Pay off a part", "You get goods worth %d%% of what you pay, by the price the lodge goes by. On the market you may get more or less for them." % int(lodge.goods_percent),
		1, mini(most, Town.has("coin")))
	sheet.chosen.connect(func(sats: int) -> void:
		var got: Dictionary = await Town.do("pay_off", {"loan": int(one.id), "amount": Money.plain(sats)})
		if got.has("goods"):
			Sfx.play("collect")
			Town.told.emit("You paid %s and got %s." % [LodgeWords.about(got.paid), LodgeWords.goods(got.goods)], true))
	sheet_wanted.emit(sheet)
