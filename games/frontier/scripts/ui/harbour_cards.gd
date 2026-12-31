class_name HarbourCards
extends RefCounted
## The cards of the harbour, and the numbers on them. All amounts and chances come from the site.

const FIND_SPRITES: Array[String] = ["coin", "crystal", "chest"]


## 45.0 -> "45", 17.13 -> "17.13"
static func number(value: Variant) -> String:
	var text := "%.2f" % float(value)
	return text.rstrip("0").rstrip(".")


static func coins(amount: Variant) -> String:
	return "%s %s" % [Money.text(amount), Town.name_of("coin")]


## The same for what somebody got, without more digits than anybody reads. Never rounded up.
static func some(amount: Variant) -> String:
	return "%s %s" % [brief(amount), Town.name_of("coin")]


static func goods(found: Dictionary) -> Array[String]:
	var have: Array[String] = []
	for unit: String in Town.GOODS:
		if Money.to_sats(found.get(unit, "0")) > 0:
			have.append(unit)
	return have


## Small icons with amounts, for the goods of a treasure, and for its coins if asked.
static func goods_row(found: Dictionary, size_of := UiTheme.SMALL, with_coins := false) -> HFlowContainer:
	var row := HFlowContainer.new()
	row.add_theme_constant_override("h_separation", 12)
	row.add_theme_constant_override("v_separation", 2)
	row.mouse_filter = Control.MOUSE_FILTER_IGNORE
	for unit: String in (["coin"] if with_coins else []) + goods(found):
		var one := UiTheme.row(4)
		one.add_child(UiTheme.sprite(unit, 18))
		one.add_child(UiTheme.word(("+" if with_coins else "") + brief(found[unit]), size_of, UiTheme.GOLD if unit == "coin" else UiTheme.TEXT))
		row.add_child(one)
	return row


## An amount without more digits than anybody reads: 1,453, 14.4 or 0.0312.
static func brief(amount: Variant) -> String:
	var sats := maxi(0, Money.to_sats(amount))
	for step: Array in [[100 * Money.SATS, Money.SATS], [Money.SATS, 1000000]]:
		if sats >= step[0]:
			return Money.show(sats - sats % int(step[1]))
	return Money.show(sats)


## The honest numbers for 100 coins, side by side.
static func odds(found: Dictionary) -> VBoxContainer:
	var all := UiTheme.column(5)
	all.add_child(UiTheme.label("Of every 100 %s that sail" % Town.name_of("coin"), 12, UiTheme.MUTED))
	var row := UiTheme.row(6)
	row.add_child(_cell(number(found.danger) + "%", "chance to lose all", UiTheme.WARN))
	row.add_child(_cell(Money.text(found.average), "back on average", UiTheme.TEXT))
	row.add_child(_cell(Money.text(found.most), "back at most", UiTheme.GOLD))
	all.add_child(row)
	return all


static func _cell(value: String, text: String, color: Color) -> PanelContainer:
	var column := UiTheme.column(0)
	column.add_child(UiTheme.title(value, 18, color, true))
	column.add_child(UiTheme.label(text, 11, UiTheme.MUTED, true))
	var cell := UiTheme.panel(column, UiTheme.LINE, UiTheme.INPUT)
	cell.add_theme_stylebox_override("panel", UiTheme.box(UiTheme.INPUT, UiTheme.LINE, Color.TRANSPARENT, 6))
	cell.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return cell


static func _head(sprite: String, name: String, text: String, right: Control = null) -> HBoxContainer:
	var head := UiTheme.row(10)
	head.add_child(UiTheme.sprite(sprite, 44))
	var names := UiTheme.column(0)
	names.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	names.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	names.add_child(UiTheme.title(name, 17))
	names.add_child(UiTheme.label(text, UiTheme.SMALL, UiTheme.MUTED))
	head.add_child(names)
	if right:
		right.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		head.add_child(right)
	return head


static func _measure(sprite: String, text: String, filled: float, color: Color) -> HBoxContainer:
	var row := UiTheme.row(8)
	row.add_child(UiTheme.sprite(sprite, 20))
	var column := UiTheme.column(2)
	column.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	column.add_child(UiTheme.label(text, UiTheme.SMALL))
	column.add_child(HarbourBar.new(filled, color))
	row.add_child(column)
	return row


## A ship at the pier. joins and leaves: what the buttons do.
static func waiting(ship: Dictionary, joins: Callable, leaves: Callable) -> PanelContainer:
	var all := UiTheme.column(10)
	all.add_child(_head("ship", ship.name, "%s, %d hours at sea" % [ship.route_name, int(ship.hours)]))
	all.add_child(_measure("coin", "%s of %s" % [Money.text(ship.coins), coins(ship.goal)], float(ship.full) / 100.0, UiTheme.GOLD))
	all.add_child(_measure("solquib", "Crew strength %s of %s" % [number(ship.power), number(ship.need)], ship.power / maxf(ship.need, 1.0), UiTheme.TIDE))
	all.add_child(odds(ship.odds))
	all.add_child(Countdown.new(ship.left, "Sails when both are full. In %s it sails if they are half full, or everybody gets everything back.", "Deciding now whether it sails", 12))
	(all.get_child(-1) as Label).autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	var mine: Variant = ship.me
	if mine != null:
		all.add_child(UiTheme.label("You are aboard with " + brought(mine.coins, mine.quibs.size()) + ".", UiTheme.SMALL, UiTheme.GOLD))
	if not Town.me().is_empty():
		var row := UiTheme.row()
		if mine != null or ship.is_mine and int(ship.players) == 0:
			row.add_child(UiTheme.wide_button("Leave" if mine != null else "Send it away", "Quiet", leaves))
		row.add_child(UiTheme.wide_button("Join" if mine == null else "Bring more", "Primary", joins))
		all.add_child(row)
	return UiTheme.panel(all, UiTheme.GOLD if mine != null else UiTheme.LINE_UP)


static func brought(amount: Variant, quibs: int) -> String:
	var parts: Array[String] = []
	if Money.to_sats(amount) > 0:
		parts.append(coins(amount))
	if quibs > 0:
		parts.append("1 quib" if quibs == 1 else "%d quibs" % quibs)
	return " and ".join(parts) if parts.size() else "nothing yet"


static func at_sea(ship: Dictionary, opens: Callable) -> PanelContainer:
	var all := UiTheme.column(8)
	var clock := Countdown.new(ship.left, "Home in %s", "Coming in now", UiTheme.SMALL, UiTheme.TIDE)
	all.add_child(_head("ship", ship.name, ship.route_name, clock))
	all.add_child(HarbourBar.new(clock.part(ship.lasts), UiTheme.TIDE, clock, ship.lasts))
	var row := UiTheme.row()
	var text := "%s aboard. %s%% chance to lose them." % [coins(ship.coins), number(ship.odds.danger)]
	if ship.me != null:
		text = "You sent %s. Your share of a treasure is %s%%. %s%% chance to lose the coins." % [
			brought(ship.me.coins, int(ship.me.quibs)), number(ship.me.share), number(ship.odds.danger)]
	var words := UiTheme.label(text, UiTheme.SMALL, UiTheme.MUTED if ship.me == null else UiTheme.TEXT)
	words.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(words)
	row.add_child(UiTheme.button("Look", "Quiet", opens))
	all.add_child(row)
	return UiTheme.panel(all, UiTheme.GOLD if ship.me != null else UiTheme.LINE)


## One line of the captain's log.
static func over(ship: Dictionary, opens: Callable) -> PanelContainer:
	var sprite := "anchor"
	var result := "Did not fill. Everybody got everything back."
	var color := UiTheme.MUTED
	if ship.status == "back":
		sprite = FIND_SPRITES[int(ship.size)]
		result = "%s: %s" % [ship.find, some(ship.treasure.coin) if Money.to_sats(ship.treasure.coin) > 0 else "goods only"]
		color = UiTheme.GOLD
	elif ship.status == "lost":
		sprite = "storm"
		result = "Failed. %s went down." % coins(ship.coins)
		color = UiTheme.WARN
	var row := UiTheme.row(10)
	row.add_child(UiTheme.sprite(sprite, 34))
	var words := UiTheme.column(1)
	words.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	words.add_child(UiTheme.title(ship.name, UiTheme.BODY))
	words.add_child(UiTheme.label("%s, %s ago" % [ship.route_name, Town.duration(maxf(1.0, ship.ago))], 12, UiTheme.MUTED))
	words.add_child(UiTheme.label(result, UiTheme.SMALL, color))
	if ship.me != null and ship.status != "off":
		var mine := "You lost %s. Your quibs are safe." % coins(ship.me.coins) if Money.to_sats(ship.me.coins) > 0 else "Your quibs came home safe."
		if ship.status == "back":
			mine = "You found %s." % (some(ship.me.got.coin) + " and goods" if Money.to_sats(ship.me.got.coin) > 0 else "goods")
		words.add_child(UiTheme.label(mine, UiTheme.SMALL))
	row.add_child(words)
	if ship.status != "off":
		var look := UiTheme.button("Look", "Quiet", opens)
		look.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(look)
	return UiTheme.panel(row, UiTheme.LINE)


## A place that a ship can go to.
static func route(one: Dictionary, opens: Callable) -> PanelContainer:
	var all := UiTheme.column(8)
	all.add_child(_head({"near": "map", "misty": "spyglass", "reef": "anchor"}.get(one.key, "map"), one.name, one.about))
	all.add_child(UiTheme.label("Needs %s and a crew strength of %s. Gone for %d hours." % [coins(one.goal), number(one.crew), int(one.hours)], UiTheme.SMALL))
	all.add_child(odds(one.odds))
	if int(one.sailed) > 0:
		all.add_child(UiTheme.label("So far %d of %d ships failed." % [int(one.lost), int(one.sailed)], 12, UiTheme.MUTED))
	all.add_child(UiTheme.wide_button("Send a ship here", "Primary", opens))
	return UiTheme.panel(all, UiTheme.LINE_UP)
