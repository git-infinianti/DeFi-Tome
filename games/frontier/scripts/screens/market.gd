class_name MarketScreen
extends UiScreen
## The three stalls: what things cost, buying and selling, and owning a share of a stall. And the notice board of the players,
## quibs for rent, in a town with a casino the Night Market, and in a town with a daycare the daycare.

## A trade that moves the price by more percent than this gets a warning.
const BIG_MOVE := 5.0

var good := "berry"
var side := "buy"
## What the player wants to give, in satoshis: coins to buy, goods to sell.
var amount := 0
var tab := "stalls"
## The tab to open with, such as "night", set by whatever sends the player here. It counts once.
static var opens_tab := ""
var board := MarketBoard.new()
var rentals := MarketRentals.new()
var night := MarketNight.new()
var daycare := MarketDaycare.new()
var _list := UiScroll.new(10)


func _init() -> void:
	super()
	title = "Market"
	add_child(_list)
	for part: RefCounted in [board, rentals, night, daycare]:
		part.sheet_wanted.connect(func(sheet: UiSheet) -> void: sheet_wanted.emit(sheet))
	if MarketRentals.opens_with:
		tab = "rent"
	elif opens_tab != "":
		tab = opens_tab
	opens_tab = ""


## Called at first and whenever Town.state is new.
func draw_state() -> void:
	UiTheme.clear(_list.body)
	var tabs := UiTheme.row(6)
	var all := [["stalls", "Stalls"], ["board", "Notice board"], ["rent", "Rent a quib"]]
	if MarketNight.is_there():
		all.append(["night", "Night"])
	elif tab == "night":
		tab = "stalls"
	if MarketDaycare.is_there():
		all.append(["daycare", "Daycare"])
	elif tab == "daycare":
		tab = "stalls"
	for one: Array in all:
		tabs.add_child(UiTheme.wide_button(one[1], "Chosen" if tab == one[0] else "Quiet", show_tab.bind(one[0])))
	_list.body.add_child(tabs)
	if tab == "night":
		night.draw(_list.body)
		return
	if tab == "daycare":
		daycare.draw(_list.body)
		return
	if tab == "board":
		board.draw(_list.body)
		return
	if tab == "rent":
		rentals.draw(_list.body)
		return
	var stalls: Dictionary = Town.state.get("market", {}).get("stalls", {})
	if stalls.is_empty():
		_list.body.add_child(UiTheme.label("The stalls are not open yet.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	if not stalls.has(good):
		good = stalls.keys()[0]
	var cards := UiTheme.row(6)
	for one: String in Town.GOODS:
		if stalls.has(one):
			cards.add_child(_card(one, stalls[one]))
	_list.body.add_child(cards)
	_list.body.add_child(UiTheme.panel(_trade_panel(stalls[good])))
	_list.body.add_child(UiTheme.panel(_share_panel(stalls[good])))


# ---------- The stalls ----------

func _card(one: String, stall: Dictionary) -> Button:
	var is_chosen := one == good
	var card := UiTheme.button("", "Chosen" if is_chosen else "Cabinet", choose.bind(one))
	card.name = "Stall" + one
	card.size_flags_horizontal = SIZE_EXPAND_FILL
	card.size_flags_stretch_ratio = 1.0
	var inside := UiTheme.column(2)
	inside.add_child(UiTheme.sprite("stall_" + one, 52))
	inside.add_child(_short(Town.name_of(one), UiTheme.BODY, UiTheme.TEXT, true))
	inside.add_child(_short(Money.text(stall.price), 17, UiTheme.GOLD, true))
	inside.add_child(_short(Town.name_of("coin") + " each", 11, UiTheme.MUTED))
	inside.add_child(MarketChart.new(stall.history, stall.price, UiTheme.GOLD if is_chosen else UiTheme.TIDE))
	var change := str(stall.change).to_float()
	var words := "No change today" if change == 0.0 else "%s%s%% today" % ["+" if change > 0.0 else "", stall.change]
	inside.add_child(_short(words, 11, UiTheme.TIDE if change > 0.0 else UiTheme.WARN if change < 0.0 else UiTheme.MUTED))
	var room := UiTheme.margin(inside, 5, 7)
	room.set_anchors_preset(PRESET_FULL_RECT)
	card.add_child(room)
	card.custom_minimum_size = Vector2(0, room.get_combined_minimum_size().y)
	room.minimum_size_changed.connect(func() -> void: card.custom_minimum_size.y = room.get_combined_minimum_size().y)
	return card


## One centred line that is cut with dots when there is no room.
func _short(text: String, size_of: int, color: Color, is_bold := false) -> Label:
	var label := UiTheme.word(text, size_of, color, is_bold)
	label.size_flags_horizontal = SIZE_EXPAND_FILL
	label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	label.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	return label


func show_tab(next: String) -> void:
	tab = next
	_list.scroll_vertical = 0
	draw_state()


func choose(one: String) -> void:
	good = one
	amount = 0
	draw_state()


# ---------- Trade ----------

func _trade_panel(stall: Dictionary) -> Control:
	var panel := UiTheme.column(8)
	var sides := UiTheme.row(6)
	for one: Array in [["buy", "Buy "], ["sell", "Sell "]]:
		var button := UiTheme.wide_button(one[1] + Town.name_of(good), "Chosen" if side == one[0] else "Quiet", _choose_side.bind(one[0]))
		sides.add_child(button)
	panel.add_child(sides)
	if Town.me().is_empty():
		panel.add_child(UiTheme.label("Sign in to trade here.", UiTheme.BODY, UiTheme.MUTED, true))
		return panel
	var gives := "coin" if side == "buy" else good
	var gets := good if side == "buy" else "coin"
	var has := Town.has(gives)
	amount = mini(amount, has)
	if has == 0:
		panel.add_child(UiTheme.label("You have no %s yet. %s" % [Town.name_of(gives), "Sell something that your quibs gathered." if side == "buy"
			else "Send a quib to gather some."], UiTheme.BODY, UiTheme.MUTED))
		return panel

	var parts := UiTheme.row(6)
	var typed := UiTheme.button(("Give " + Money.show(amount)) if amount else "How much?", "Button", _type_amount.bind(gives))
	typed.icon = Art.sprite(gives)
	typed.expand_icon = true
	typed.add_theme_constant_override("icon_max_width", 22)
	typed.size_flags_horizontal = SIZE_EXPAND_FILL
	typed.clip_text = true
	parts.add_child(typed)
	for percent: int in [25, 50, 100]:
		var share := MarketMath.part(has, percent, 100)
		var button := UiTheme.button("%d%%" % percent, "Chosen" if amount and amount == share else "Quiet", _set_amount.bind(share))
		button.disabled = share == 0
		parts.add_child(button)
	panel.add_child(parts)

	if amount == 0:
		panel.add_child(UiTheme.label("You have %s %s. Choose how much of it you want to give." % [Money.show(has), Town.name_of(gives)],
			UiTheme.SMALL, UiTheme.MUTED))
		panel.add_child(_primary("", Callable()))
		return panel
	var coins := Money.to_sats(stall.coins)
	var goods := Money.to_sats(stall.goods)
	var taxes: Variant = Town.state.get("taxes")
	var tax_parts := int(taxes.sales_parts) if taxes is Dictionary else 0
	var told := MarketMath.taxed(coins, goods, side, amount, int(Town.state.market.fee_parts), tax_parts)
	if told.get <= 0:
		panel.add_child(UiTheme.label("That is too little. You would get nothing for it.", UiTheme.SMALL, UiTheme.WARN))
		panel.add_child(_primary("", Callable()))
		return panel
	var moves := MarketMath.moves(coins, goods, told)
	panel.add_child(UiTheme.line(gets, "You get", UiTheme.word("%s %s" % [Money.show(told.get), Town.name_of(gets)], 17, UiTheme.GOLD, true)))
	panel.add_child(_fact("Fee, already counted", "%s %s" % [Money.show(told.fee), Town.name_of("coin")]))
	if told.tax > 0:
		panel.add_child(_fact("Sales tax of %s%%, already counted" % taxes.sales_tax, "%s %s" % [Money.show(told.tax), Town.name_of("coin")]))
	var full := int(Town.state.market.get("full_fee_parts", 0))
	if int(Town.state.market.fee_parts) < full:
		panel.add_child(UiTheme.label("Your rune of Trade lowers the fee from %s%% to %s%%." % [String.num(full / 100.0, 2).trim_suffix(".0"), String.num(int(Town.state.market.fee_parts) / 100.0, 2).trim_suffix(".0")], UiTheme.SMALL, UiTheme.TIDE))
	panel.add_child(_fact("Your trade moves the price", _percent(moves), UiTheme.WARN if moves > BIG_MOVE else UiTheme.TEXT))
	if moves > BIG_MOVE:
		panel.add_child(UiTheme.label("This is a lot for this stall. The more you trade at once, the worse your price gets. "
			+ "A smaller trade gets a better one.", UiTheme.SMALL, UiTheme.WARN))
	panel.add_child(_primary(("Buy " if side == "buy" else "Sell ") + Town.name_of(good), _trade.bind(told.get)))
	return panel


func _primary(text: String, action: Callable) -> Button:
	var button := UiTheme.wide_button(text if text != "" else ("Buy" if side == "buy" else "Sell"), "Primary", action)
	button.disabled = text == ""
	return button


func _fact(text: String, value: String, color := UiTheme.TEXT) -> Control:
	var row := UiTheme.row()
	var label := UiTheme.label(text, UiTheme.SMALL, UiTheme.MUTED)
	row.add_child(label)
	row.add_child(UiTheme.word(value, UiTheme.SMALL, color))
	return row


func _percent(value: float) -> String:
	return "less than 0.01%" if value < 0.01 else "by %.2f%%" % value if value < 10.0 else "by %.0f%%" % value


func _choose_side(next: String) -> void:
	side = next
	amount = 0
	draw_state()


func _set_amount(sats: int) -> void:
	amount = sats
	draw_state()


func _type_amount(gives: String) -> void:
	var sheet := AmountSheet.new("How much %s?" % Town.name_of(gives), "", 1, Town.has(gives))
	sheet.chosen.connect(_set_amount)
	sheet_wanted.emit(sheet)


## shown: what the player saw that they get.
func _trade(shown: int) -> void:
	var gets := good if side == "buy" else "coin"
	var got: Dictionary = await Town.do("trade", {
		"good": good, "side": side, "amount": Money.plain(amount), "least": Money.plain(MarketMath.least(shown)),
	})
	if got.has("get"):
		Sfx.play("chip")
		Town.told.emit("You got %s %s." % [Money.text(got.get), Town.name_of(gets)], true)
		_set_amount(0)


# ---------- Your stall share ----------

func _share_panel(stall: Dictionary) -> Control:
	var panel := UiTheme.column(8)
	var name_now := Town.name_of(good)
	var coin := Town.name_of("coin")
	panel.add_child(UiTheme.title("Your share of the %s stall" % name_now, 17))
	var mine: Dictionary = stall.mine if stall.get("mine") is Dictionary else {}
	if mine.is_empty():
		panel.add_child(UiTheme.label("Help stock this stall and own a part of it. Every trade pays a fee of %s%%. " % Town.state.market.fee
			+ "Most of it stays in the stall, for everyone who owns a share.", UiTheme.SMALL, UiTheme.MUTED))
	else:
		if Money.to_sats(mine.coins) + Money.to_sats(mine.goods) > 0:
			panel.add_child(_fact("You own", mine.percent + "% of the stall"))
			panel.add_child(_both("You put in", mine.coins_in, mine.goods_in))
			panel.add_child(_both("It is now", mine.coins, mine.goods))
			panel.add_child(_fact("Worth now", "%s %s" % [Money.text(mine.worth), coin], UiTheme.GOLD))
			panel.add_child(_fact("If you had kept it all", "%s %s" % [Money.text(mine.kept), coin]))
			panel.add_child(_fact("Fees earned, part of the worth", "%s %s" % [Money.text(mine.fees), coin], UiTheme.TIDE))
		if Money.to_sats(mine.bonus) > 0:
			var collect := UiTheme.button("Collect", "Chosen", _collect)
			panel.add_child(UiTheme.line("coin", "Bonus from the town: %s %s" % [Money.text(mine.bonus), coin], collect))
	if Money.to_sats(stall.bonus_left) > 0:
		panel.add_child(UiTheme.label("A bonus of %s %s is still on its way to all shares of this stall, within a week. The part for the town's own shares goes back to its chest." % [Money.text(stall.bonus_left), coin],
			UiTheme.SMALL, UiTheme.TIDE))
	if not Town.me().is_empty():
		var buttons := UiTheme.row(6)
		var add := UiTheme.wide_button("Add" if mine else "Stock this stall", "Button", _ask_stock)
		add.disabled = _most_coins(stall) == 0
		buttons.add_child(add)
		if mine and Money.to_sats(mine.coins) + Money.to_sats(mine.goods) > 0:
			buttons.add_child(UiTheme.wide_button("Take out", "Button", _ask_unstock))
		panel.add_child(buttons)
		if add.disabled:
			panel.add_child(UiTheme.label("You need both %s and %s for this." % [coin, name_now], UiTheme.SMALL, UiTheme.MUTED))
	panel.add_child(UiTheme.label(_risk(), UiTheme.SMALL, UiTheme.MUTED))
	return panel


func _risk() -> String:
	var name_now := Town.name_of(good)
	var coin := Town.name_of("coin")
	return ("The risk: if %s becomes scarce, you end up with more %s and less %s. If its price falls, you end up with more %s and less %s. "
		+ "Either way your share can be worth less than if you had kept both. The fees make up for some of that, or all of it, but nobody can promise that.") % [
		name_now, coin, name_now, name_now, coin]


func _both(text: String, coins: String, goods: String) -> Control:
	var row := UiTheme.row(4)
	row.add_child(UiTheme.label(text, UiTheme.SMALL, UiTheme.MUTED))
	for one: Array in [["coin", coins], [good, goods]]:
		row.add_child(UiTheme.sprite(one[0], 16))
		row.add_child(UiTheme.word(Money.text(one[1]), UiTheme.SMALL))
	return row


## As many coins as the player has goods for.
func _most_coins(stall: Dictionary) -> int:
	var for_goods := MarketMath.part(Town.has(good), Money.to_sats(stall.coins), Money.to_sats(stall.goods))
	return Town.has("coin") if for_goods < 0 else mini(Town.has("coin"), for_goods)


func _ask_stock() -> void:
	var stall: Dictionary = Town.state.market.stalls[good]
	var sheet := AmountSheet.new("How much %s?" % Town.name_of("coin"),
		"%s of the same value goes in with it, from what you have." % Town.name_of(good), 1, _most_coins(stall))
	sheet.chosen.connect(_confirm_stock)
	sheet_wanted.emit(sheet)


func _confirm_stock(coins: int) -> void:
	var stall: Dictionary = Town.state.market.stalls[good]
	var goods := MarketMath.part(coins, Money.to_sats(stall.goods), Money.to_sats(stall.coins), true)
	var sheet := UiSheet.new("Stock the %s stall" % Town.name_of(good))
	for one: Array in [["coin", coins], [good, goods]]:
		sheet.body.add_child(UiTheme.line(one[0], Town.name_of(one[0]), UiTheme.word(Money.show(one[1]), 17, UiTheme.GOLD, true)))
	sheet.body.add_child(UiTheme.label("You can take your share out at any time, without a fee.", UiTheme.SMALL))
	sheet.body.add_child(UiTheme.label(_risk(), UiTheme.SMALL, UiTheme.MUTED))
	sheet.add_button("Put it in", "Primary", _stock.bind(good, coins, MarketMath.most(goods, Town.has(good))))
	sheet_wanted.emit(sheet)


func _stock(which: String, coins: int, most_goods: int) -> void:
	var got: Dictionary = await Town.do("stock", {"good": which, "coins": Money.plain(coins), "most_goods": Money.plain(most_goods)})
	if got.has("coins"):
		Sfx.play("chip")
		Town.told.emit("You own a part of the %s stall." % Town.name_of(which), true)


func _ask_unstock() -> void:
	var mine: Dictionary = Town.state.market.stalls[good].mine
	var sheet := UiSheet.new("Take out", "You get your part of what lies in the stall now, in both. There is no fee.")
	for percent: int in [25, 50, 100]:
		var coins := Money.show(MarketMath.part(Money.to_sats(mine.coins), percent, 100))
		var goods := Money.show(MarketMath.part(Money.to_sats(mine.goods), percent, 100))
		sheet.add_button("%s: about %s %s and %s %s" % ["All" if percent == 100 else "%d%%" % percent, coins, Town.name_of("coin"),
			goods, Town.name_of(good)], "Button", _unstock.bind(good, percent))
	sheet_wanted.emit(sheet)


func _unstock(which: String, percent: int) -> void:
	var got: Dictionary = await Town.do("unstock", {"good": which, "part": percent})
	if got.has("coins"):
		Sfx.play("chip")
		Town.told.emit("You took out %s %s and %s %s." % [Money.text(got.coins), Town.name_of("coin"), Money.text(got.goods), Town.name_of(which)], true)


func _collect() -> void:
	var got: Dictionary = await Town.do("collect_stall", {"good": good})
	if got.has("coins"):
		Sfx.play("win")
		Town.told.emit("You collected %s %s." % [Money.text(got.coins), Town.name_of("coin")], true)
