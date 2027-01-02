class_name LandSheet
extends UiSheet
## The plots of the meadow, the wood and the caves: who owns them, what they cost, and the land tax (Tome/Frontier/land.py).
## Opened from the work sheet of a region. The site decides everything; this only shows and asks.

## Another sheet in place of this one: the amount to pay or to say, or what to do with a plot of their own.
signal sheet_wanted(sheet: UiSheet)

const REGIONS := {"berry": "meadow", "timber": "wood", "crystal": "caves"}

var good := "berry"
var _rows := UiTheme.column(10)


func _init(good_wanted := "") -> void:
	super("Land")
	good = good_wanted if good_wanted in Town.GOODS else "berry"
	body.add_child(_rows)
	draw_state()


func _ready() -> void:
	super()
	Town.changed.connect(draw_state)


## The land part of the state, or {} where the town has none.
static func land() -> Dictionary:
	var found: Variant = Town.state.get("land")
	return found if found is Dictionary else {}


## Whether the player owns a plot in the region of this good.
static func owns(each: String) -> bool:
	var mine: Variant = land().get("mine")
	return mine is Dictionary and each in mine.goods


## An amount of the coin as it is, not rounded: prices here are paid to the last decimal.
static func coins(amount: Variant) -> String:
	return "%s %s" % [Money.text(amount), Town.name_of("coin")]


static func region(each: String) -> String:
	return "the " + str(land().get("regions", {}).get(each, {}).get("name", REGIONS.get(each, each)))


## "The wood"
static func _heading(text: String) -> String:
	return text.left(1).to_upper() + text.substr(1)


func pick(each: String) -> void:
	good = each
	draw_state()


func draw_state() -> void:
	UiTheme.clear(_rows)
	var all := land()
	if all.is_empty():
		_rows.add_child(UiTheme.label("This town has no land to own.", UiTheme.BODY, UiTheme.MUTED))
		return
	var tabs := UiTheme.row(6)
	for each: String in Town.GOODS:
		var button := UiTheme.button(_heading(region(each)), "Chosen" if each == good else "Quiet", pick.bind(each))
		button.size_flags_horizontal = SIZE_EXPAND_FILL
		tabs.add_child(button)
	_rows.add_child(tabs)
	_rows.add_child(UiTheme.label("Own a plot in %s and your own quibs bring %d%% more %s there. One plot in a region is enough." % [
		region(good), int(all.percent), Town.name_of(good).to_lower()], UiTheme.SMALL, UiTheme.MUTED))
	_mine(all)
	var plots := UiTheme.column(10)
	for plot: Dictionary in all.regions[good].plots:
		plots.add_child(_plot_row(plot, all))
	_rows.add_child(UiTheme.panel(plots))
	_rows.add_child(GuildLook.note(("Owners say what their plot is worth, and anybody can buy it for that at once. Land tax is %s%% of it each week, "
		+ "charged a day at a time. The owner gets the price less %d%% of transfer tax. After %d days of unpaid land tax the town takes a plot back "
		+ "and sells it, for less each day. %s") % [all.land_tax, int(all.transfer_tax), int(all.arrears_days),
		"Land tax goes to the treasury, which the budget shares out." if all.to == "treasury" else "Land tax goes to the chest of the town."]))


func _mine(all: Dictionary) -> void:
	if not all.mine is Dictionary:
		_rows.add_child(UiTheme.wide_button("Sign in to own land", "Primary", func() -> void: Town.site.go("login")))
		return
	var mine: Dictionary = all.mine
	if mine.plots.is_empty():
		_rows.add_child(UiTheme.label("You own no land yet. You can own up to %d plots." % int(all.most_plots), UiTheme.SMALL, UiTheme.MUTED))
		return
	var column := UiTheme.column(6)
	column.add_child(UiTheme.line("key", "You own %d of %d plots" % [mine.plots.size(), int(all.most_plots)]))
	column.add_child(UiTheme.line("coin", "Land tax", UiTheme.word("%s a day" % coins(mine.tax), UiTheme.BODY, UiTheme.GOLD, true)))
	if Money.to_sats(mine.arrears) > 0:
		column.add_child(UiTheme.label("You owe %s of land tax. It is taken from what you earn next, before anything else." % coins(mine.arrears),
			UiTheme.SMALL, UiTheme.WARN))
	_rows.add_child(UiTheme.panel(column, UiTheme.GOLD))


func _plot_row(plot: Dictionary, all: Dictionary) -> Control:
	var text := ""
	var right: Control = null
	var locked := float(Town.left(plot.locked))
	if plot.mine:
		text = "Yours. Worth %s, land tax %s a day" % [coins(plot.value), coins(Money.plain(_day_tax(Money.to_sats(plot.value), all)))]
		if Money.to_sats(plot.arrears) > 0:
			text += "\nYou owe %s on it" % coins(plot.arrears)
			if plot.lost_in != null:
				text += ". The town takes it back in %s" % Town.duration(float(Town.left(plot.lost_in)))
		var column := UiTheme.column(6)
		column.add_child(GuildLook.entry(UiTheme.sprite("key", 30), "Plot %d" % int(plot.number), text, null, UiTheme.GOLD))
		var buttons := UiTheme.row(6)
		var again := float(Town.left(plot.value_in))
		var say := UiTheme.wide_button("Say what it is worth" if again <= 0.0 else "Worth again in %s" % Town.duration(again), "Button", value.bind(plot))
		say.disabled = again > 0.0
		buttons.add_child(say)
		buttons.add_child(UiTheme.button("Give back", "Quiet", give_back.bind(plot)))
		column.add_child(buttons)
		return column
	else:
		if plot.owner == null and plot.sale is Dictionary:
			text = "Taken back for unpaid tax. %s now, less each day until %s" % [coins(plot.price), coins(plot.sale.floor)]
		elif plot.owner == null:
			text = "The town sells it for %s" % coins(plot.price)
		else:
			text = "Player %d says it is worth %s" % [int(plot.owner), coins(plot.value)]
		if locked > 0.0:
			text += "\nChanged hands. Can be bought in %s" % Town.duration(locked)
		if all.mine is Dictionary:
			var button := UiTheme.button("Buy", "Primary", buy.bind(plot))
			button.disabled = locked > 0.0 or all.mine.plots.size() >= int(all.most_plots)
			right = button
	return GuildLook.entry(UiTheme.sprite(good, 30), "Plot %d" % int(plot.number), text, right)


## Land tax of a day on a value, as the site counts it.
static func _day_tax(sats: int, all: Dictionary) -> int:
	@warning_ignore("integer_division")
	return sats * roundi(str(all.land_tax).to_float() * 100.0) / 70000


## Asks what the plot will be worth, starting from what it costs.
func buy(plot: Dictionary) -> void:
	var all := land()
	var price := Money.to_sats(plot.price)
	var text := "It costs %s. Say what it is worth to you: anybody can buy it from you for that after a day, and land tax is %s%% of it each week." % [
		coins(plot.price), all.land_tax]
	var sheet := AmountSheet.new("Plot %d in %s" % [int(plot.number), region(good)], text, Money.to_sats(all.least), Money.to_sats(all.most), false)
	sheet.typed = Money.plain(clampi(price, Money.to_sats(all.least), Money.to_sats(all.most)))
	sheet._look()
	var where := region(good)
	sheet.chosen.connect(func(sats: int) -> void:
		var done: Dictionary = await Town.do("land_buy", {"plot": int(plot.id), "value": Money.plain(sats), "most": plot.price})
		if done.has("done"):
			Sfx.play("win")
			Town.told.emit("Plot %d in %s is yours." % [int(plot.number), where], true))
	sheet_wanted.emit(sheet)


func value(plot: Dictionary) -> void:
	var all := land()
	var sheet := AmountSheet.new("Worth of plot %d" % int(plot.number), "Land tax is %s%% of it each week. Each day is charged on the highest value of the day before." %
		all.land_tax, Money.to_sats(all.least), Money.to_sats(all.most), false)
	sheet.typed = str(plot.value)
	sheet._look()
	sheet.chosen.connect(func(sats: int) -> void:
		var done: Dictionary = await Town.do("land_value", {"plot": int(plot.id), "value": Money.plain(sats)})
		if done.has("done"):
			Sfx.play("chip")
			Town.told.emit("Plot %d is worth %s now. Land tax %s a day." % [int(plot.number), coins(done.value), coins(done.tax)], true))
	sheet_wanted.emit(sheet)


func give_back(plot: Dictionary) -> void:
	var sheet := UiSheet.new("Give plot %d back?" % int(plot.number), "It belongs to the town again, which sells it for %s. You get nothing for it. What you owe on it is paid first." %
		coins(land().first_price))
	sheet.add_button("Give it back", "Primary", func() -> void:
		var done: Dictionary = await Town.do("land_give_up", {"plot": int(plot.id)})
		if done.has("done"):
			Town.told.emit("Plot %d belongs to the town again." % int(plot.number), true))
	sheet.add_button("Keep it", "Quiet")
	sheet_wanted.emit(sheet)

