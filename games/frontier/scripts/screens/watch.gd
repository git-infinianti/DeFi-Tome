class_name WatchScreen
extends UiScreen
## The tower: guards, who soften storms for wages, scouts, who say what things are worth, and storm insurance.

const RESULTS := {
	"close": ["Close to the middle", UiTheme.TIDE], "fair": ["Not quite close", UiTheme.MUTED],
	"wrong": ["Too far off", UiTheme.WARN], "void": ["Not judged", UiTheme.MUTED],
}

var tab := "guards"
var _tabs := UiTheme.row(6)
var _list := UiScroll.new(10)


func _init() -> void:
	super()
	title = "Watchtower"
	add_child(_list)


## Four digits of a price are enough to read: 0.03143 or 12.35.
static func price(text: Variant) -> String:
	var sats := maxi(0, Money.to_sats(text))
	var unit := roundi(pow(10.0, maxi(0, str(sats).length() - 4)))
	var parts := Money.plain(sats if sats >= 1000 * Money.SATS else roundi(float(sats) / unit) * unit).split(".")
	return Money.thousands(parts[0]) + ("." + parts[1].left(8) if parts.size() == 2 else "")


func draw_state() -> void:
	UiTheme.clear(_list.body)
	var watch: Dictionary = Town.state.get("watch", {})
	if not watch.has("guards"):
		_list.body.add_child(UiTheme.label("The tower is not open yet.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	_tabs = UiTheme.row(6)
	var insurance: Variant = Town.state.get("insurance")
	var tabs: Array = [["guards", "Guards", "shield"], ["scouts", "Scouts", "spyglass"]]
	if insurance is Dictionary:
		tabs.append(["insurance", "Insurance", "storm"])
	elif tab == "insurance":
		tab = "guards"
	for one: Array in tabs:
		var button := UiTheme.wide_button(one[1], "Chosen" if tab == one[0] else "Quiet", show_tab.bind(one[0]))
		button.icon = Art.sprite(one[2])
		button.add_theme_constant_override("icon_max_width", 24)
		_tabs.add_child(button)
	_list.body.add_child(_tabs)
	match tab:
		"guards": _draw_guards(watch.guards)
		"scouts": _draw_scouts(watch.scouts)
		"insurance": _draw_insurance(insurance)


func show_tab(next: String) -> void:
	tab = next
	_list.scroll_vertical = 0
	draw_state()


func _panel(sprite: String, heading: String) -> VBoxContainer:
	var column := UiTheme.column(8)
	var head := UiTheme.row()
	head.add_child(UiTheme.sprite(sprite, 30))
	var words := UiTheme.title(heading, 17)
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	head.add_child(words)
	column.add_child(head)
	_list.body.add_child(UiTheme.panel(column))
	return column


func _small(text: String, color := UiTheme.MUTED) -> Label:
	return UiTheme.label(text, UiTheme.SMALL, color)


func _coins(text: Variant) -> String:
	return "%s %s" % [Money.text(text), Town.name_of("coin")]


## An estimate, which two places are enough for.
func _about(text: Variant) -> String:
	var sats := Money.to_sats(text)
	return _coins(text if sats < Money.SATS else Money.plain(sats - sats % 1000000))


## A quib with its name, a line below it and something on the right.
func _quib(one: Dictionary, below: Control, right: Control = null) -> Control:
	var row := UiTheme.row(8)
	row.add_child(UiTheme.picture(Town.picture(one), 42))
	var words := UiTheme.column(1)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	words.add_child(UiTheme.label(one.name, UiTheme.SMALL))
	words.add_child(below)
	row.add_child(words)
	if right:
		right.size_flags_vertical = SIZE_SHRINK_CENTER
		row.add_child(right)
	return row


# ---------- Guards ----------

func _draw_guards(guards: Dictionary) -> void:
	var tower := _panel("shield", "Storm shield")
	tower.get_child(0).add_child(UiTheme.word("%s%%" % str(guards.shield).trim_suffix(".0"), 24, UiTheme.GOLD, true))
	tower.add_child(WatchBar.new(float(guards.shield) / 100.0, UiTheme.TIDE, float(guards.most_shield) / 100.0))
	tower.add_child(_small("When a storm hits, quibs that are out gathering lose a part of what they carry. "
		+ ("Right now nobody is on guard to prevent that." if int(guards.count) == 0 else
			"Right now guards prevent %s%% of that loss, for everyone in town." % str(guards.shield).trim_suffix(".0"))))
	tower.add_child(_small("%s on guard. More guards prevent more, up to %d%%." % [
		"1 quib is" if int(guards.count) == 1 else "%s quibs are" % Money.thousands(int(guards.count)), int(guards.most_shield)]))
	if Town.me().is_empty():
		_list.body.add_child(UiTheme.label("Sign in to send your own quibs on guard for wages.", UiTheme.BODY, UiTheme.MUTED, true))
	else:
		_draw_my_guards(guards)
	var pay := _panel("chest", "Where wages come from")
	pay.add_child(_small("The town chest. It pays all guards together about %s a day, shared by how strong they are. "
		% _about(guards.budget) + "Players fill the chest when they pay fees, so wages rise and fall with it. No new coins are made."))


func _draw_my_guards(guards: Dictionary) -> void:
	var mine := _panel("tower", "Your guards")
	var coming := Town.quibs().filter(func(one: Dictionary) -> bool: return one.job == "standing_down")
	if guards.mine.is_empty() and coming.is_empty():
		mine.add_child(_small("None of your quibs is on guard."))
	for one: Dictionary in guards.mine:
		var quib := Town.quib(int(one.resident))
		if quib.is_empty():
			continue
		mine.add_child(_quib(quib, _small("%s a day" % _about(one.a_day), UiTheme.TIDE),
			UiTheme.button("Stand down", "Quiet", _ask_stand_down.bind(quib, one))))
	for quib: Dictionary in coming:
		mine.add_child(_quib(quib, Countdown.new(quib.left, "Coming back, free in %s", "Back now")))
	if not guards.mine.is_empty():
		var due := Money.to_sats(guards.due)
		var collect := UiTheme.wide_button("Collect %s" % _coins(guards.due) if due else "Nothing to collect yet", "Primary", _collect)
		collect.disabled = due == 0
		mine.add_child(collect)
	var send := _panel("bell", "Send a quib on guard")
	if guards.could.is_empty():
		send.add_child(_small("No grown quib of yours is free right now. The town helper can only gather."))
	for one: Dictionary in guards.could:
		var quib := Town.quib(int(one.resident))
		if not quib.is_empty():
			send.add_child(_quib(quib, _small("About %s a day" % _about(one.a_day)),
				UiTheme.button("Guard", "Button", _ask_guard.bind(quib, one))))


func _ask_guard(quib: Dictionary, one: Dictionary) -> void:
	var hours := int(Town.state.watch.guards.leave_hours)
	var sheet := UiSheet.new("On guard?", "%s keeps watch until you call it back, and can do nothing else in that time." % quib.name)
	sheet.body.add_child(UiTheme.line("coin", "Wages of about %s a day. They change with the town chest and the number of guards." % _about(one.a_day)))
	sheet.body.add_child(UiTheme.line("lantern", "Coming back takes %d hours. It earns nothing in that time." % hours))
	sheet.add_button("Send on guard", "Primary", _do.bind("guard", {"resident": int(quib.id)}, "%s is on guard now." % quib.name))
	sheet_wanted.emit(sheet)


func _ask_stand_down(quib: Dictionary, one: Dictionary) -> void:
	var hours := int(Town.state.watch.guards.leave_hours)
	var sheet := UiSheet.new("Stand down?", "%s needs %d hours to come back. Until then it earns no wages and can't do anything else." % [quib.name, hours])
	sheet.body.add_child(UiTheme.line("coin", "What it has earned so far, about %s, is paid to you right away." % _coins(one.due)))
	sheet.add_button("Stand down, back in %d h" % hours, "Primary",
		_do.bind("stand_down", {"resident": int(quib.id)}, "%s is on its way back." % quib.name))
	sheet.add_button("Stay on guard", "Quiet")
	sheet_wanted.emit(sheet)


func _collect() -> void:
	var got: Dictionary = await Town.do("collect_wages")
	if got.has("wages"):
		Sfx.play("chip")
		Town.told.emit("You got %s." % _coins(got.wages), true)


func _do(what: String, data: Dictionary, told: String) -> void:
	if (await Town.do(what, data)).has("done"):
		Sfx.play("light")
		Town.told.emit(told, true)


# ---------- Scouts ----------

func _draw_scouts(scouts: Dictionary) -> void:
	_draw_prices(scouts)
	_draw_round(scouts)
	_draw_last(scouts)


func _draw_prices(scouts: Dictionary) -> void:
	var panel := _panel("scroll", "What the town goes by")
	for good in Town.GOODS:
		var one: Dictionary = scouts.prices[good]
		var words := UiTheme.column(1)
		words.size_flags_horizontal = SIZE_EXPAND_FILL
		words.add_child(UiTheme.title(Town.name_of(good), UiTheme.BODY))
		words.add_child(_small("No price yet" if one.market == null else "Market %s\nScouts %s" % [
			price(one.market), "silent" if one.scouted == null else price(one.scouted)]))
		var row := UiTheme.row()
		row.add_child(UiTheme.sprite(good, 34))
		row.add_child(words)
		var right := UiTheme.column(1)
		right.size_flags_vertical = SIZE_SHRINK_CENTER
		var safe := UiTheme.word("-" if one.safe == null else price(one.safe), 19, UiTheme.GOLD, true)
		safe.size_flags_horizontal = SIZE_SHRINK_END
		right.add_child(safe)
		if one.by != null:
			var from := UiTheme.word("from the market" if one.by == "market" else "scouts, limited" if one.is_limited else "from the scouts", 11, UiTheme.TIDE)
			from.size_flags_horizontal = SIZE_SHRINK_END
			right.add_child(from)
		row.add_child(right)
		panel.add_child(row)
	panel.add_child(_small("%s for one of each. The lodge uses these prices when somebody borrows. The market price is the average of the last hour. "
		% Town.name_of("coin") + "Scouts can only lower it, by at most %d%%, so nobody can borrow too much with a price that was pushed up for a moment."
		% int(scouts.reach)))
	if scouts.scouted_ago != null:
		panel.add_child(_small("The scouts reported %s ago. Their prices count for %s." % [
			Town.duration(maxf(1.0, float(scouts.scouted_ago) + Town.since())), Town.duration(scouts.good_for)]))


func _draw_round(scouts: Dictionary) -> void:
	var running: Dictionary = scouts.round
	var panel := _panel("spyglass", "This round")
	panel.add_child(Countdown.new(running.left, "Ends in %s", "Counting the reports", UiTheme.BODY, UiTheme.TEXT))
	panel.add_child(WatchBar.new(1.0 - float(Town.left(running.left)) / float(running.lasts), UiTheme.GOLD))
	var players := int(running.settlers)
	panel.add_child(_small("%s so far. %s Nobody can see a report before the round ends." % [
		"No reports" if players == 0 else "%d %s from %d %s" % [int(running.reports), "report" if int(running.reports) == 1 else "reports",
			players, "player" if players == 1 else "players"],
		"It takes %d players for a round to count." % int(scouts.needed) if players < int(scouts.needed) else "That is enough for the round to count."]))
	for one: Dictionary in running.mine:
		panel.add_child(_report(one, _small("Said %s" % _three(one.prices))))
	if Town.me().is_empty():
		panel.add_child(_small("Sign in to send your own quibs."))
		return
	panel.add_child(_small("Say what goods are worth. Being close to the middle of all reports pays a reward from the town chest. Being far off costs you coins."))
	var send := UiTheme.wide_button("Send a scout", "Primary", _ask_scout)
	var has_market: bool = Town.GOODS.all(func(good: String) -> bool: return scouts.prices[good].guess != null)
	send.disabled = scouts.could.is_empty() or not has_market
	panel.add_child(send)
	if scouts.could.is_empty():
		panel.add_child(_small("No grown quib of yours is free right now. The town helper can only gather."))
	elif not has_market:
		panel.add_child(_small("The market has no price for one of the goods yet."))


func _draw_last(scouts: Dictionary) -> void:
	var panel := _panel("map", "Last rounds")
	if scouts.last.is_empty():
		panel.add_child(_small("No round is over yet."))
	var is_first := true
	for one: Dictionary in scouts.last:
		if not is_first:
			var line := ColorRect.new()
			line.color = UiTheme.LINE
			line.custom_minimum_size.y = 1
			panel.add_child(line)
		is_first = false
		var players := int(one.settlers)
		var who := "1 player" if players == 1 else "%d players" % players
		panel.add_child(UiTheme.label("%s ago, %s" % [Town.duration(maxf(1.0, float(one.ago) + Town.since())), who], UiTheme.SMALL))
		if one.counted:
			panel.add_child(_prices_row(one.prices))
		else:
			panel.add_child(_small("Too few reports, so it did not count. Everyone got their coins back." if players < int(scouts.needed)
				else "There was no market price to compare with. Everyone got their coins back."))
		for report: Dictionary in one.mine:
			panel.add_child(_report(report, _result(report)))


func _prices_row(prices: Dictionary) -> Control:
	var row := UiTheme.row(6)
	for good in Town.GOODS:
		var one := UiTheme.row(4)
		one.size_flags_horizontal = SIZE_EXPAND_FILL
		one.add_child(UiTheme.sprite(good, 20))
		one.add_child(UiTheme.word(price(prices[good]), UiTheme.SMALL, UiTheme.GOLD, true))
		row.add_child(one)
	return row


func _three(prices: Dictionary) -> String:
	return ", ".join(Town.GOODS.map(func(good: String) -> String: return price(prices[good])))


func _report(one: Dictionary, below: Control) -> Control:
	var quib := Town.quib(int(one.resident))
	return _quib(quib if not quib.is_empty() else {"id": one.resident, "name": one.name, "form": one.form}, below)


func _result(report: Dictionary) -> Label:
	var words: Array = RESULTS.get(report.result, RESULTS.void)
	var text: String = words[0] + ". "
	if report.result == "wrong":
		text += "%s of %s came back." % [Money.text(report.back), _coins(report.bond)]
	elif Money.to_sats(report.earned) > 0:
		text += "You got %s back and earned %s." % [Money.text(report.back), _coins(report.earned)]
	else:
		text += "You got %s back." % _coins(report.back)
	return _small(text, words[1])


func _ask_scout() -> void:
	var sheet := WatchScoutSheet.new(Town.state.watch.scouts)
	sheet.sent.connect(func(resident: int, prices: Dictionary) -> void:
		_do("scout", {"resident": resident, "prices": prices}, "%s is out scouting." % Town.quib(resident).get("name", "Your quib")))
	sheet_wanted.emit(sheet)


# ---------- Storm insurance ----------

func _draw_insurance(insurance: Dictionary) -> void:
	var pool := _panel("storm", "The storm pool")
	pool.get_child(0).add_child(UiTheme.word(_coins(insurance.pool), UiTheme.BODY, UiTheme.GOLD, true))
	pool.add_child(UiTheme.line("coin", "Cover costs %s%% of its value now" % insurance.rate))
	pool.add_child(UiTheme.line("scroll", "Storms took %s%% of what trips needed in the last %d days" % [insurance.loss_ratio, int(insurance.look_back)]))
	pool.add_child(_small(("Players pay premiums into the pool, and it pays %d%% of what storms take from covered trips. " % int(insurance.cover))
		+ ("The rate follows what storms took, with %d%% more for the reserve" % int(insurance.load) if insurance.loaded
			else "The pool has a large reserve, so the rate follows what storms took, with nothing more")
		+ ", and is at least %s%%. The town chest never pays into it. When a storm's claims are more than the pool has, everybody gets the same part, and the rest is not paid." % (
			InsureSheet.show_rate(insurance.least, int(insurance.load) if insurance.loaded else 0))))
	if Town.me().is_empty():
		_list.body.add_child(UiTheme.label("Sign in to insure your trips.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	var mine: Dictionary = insurance.mine
	var cover := _panel("shield", "Your cover")
	if mine.policies.is_empty():
		cover.add_child(_small("Your trips are not insured."))
	for one: Dictionary in mine.policies:
		var words := UiTheme.column(1)
		words.add_child(UiTheme.label("%s of %s left" % [Money.text(one.left), _coins(one.value)], UiTheme.SMALL))
		if one.is_on:
			words.add_child(Countdown.new(float(one.ends_in), "Ends in %s", "Ended", 12, UiTheme.TIDE))
		else:
			words.add_child(Countdown.new(float(one.starts_in), "Starts in %s", "Starting", 12, UiTheme.MUTED))
		if Money.to_sats(one.paid) > 0:
			words.add_child(_small("It paid %s for storms." % _coins(one.paid), UiTheme.TIDE))
		cover.add_child(words)
	cover.add_child(_small("A policy covers the quibs that you have when you buy it. Cover starts %s after buying, so nobody can insure storms that the blocks already tell."
		% Town.duration(float(insurance.waits))))
	var buy := UiTheme.wide_button("Insure your trips", "Primary", _ask_insure.bind(insurance))
	buy.disabled = insurance.why_not != "" or mine.policies.size() >= int(insurance.most_open)
	cover.add_child(buy)
	if insurance.why_not != "":
		cover.add_child(_small(insurance.why_not, UiTheme.WARN))
	if not mine.claims.is_empty():
		var claims := _panel("chest", "What storms cost you lately")
		for one: Dictionary in mine.claims:
			var short := Money.to_sats(one.paid) < Money.to_sats(one.claimed)
			claims.add_child(UiTheme.line(one.good, "%s ago: lost %s, paid %s%s" % [Town.duration(maxf(1.0, float(one.ago) + Town.since())),
				_coins(one.lost), _coins(one.paid), " of %s, the pool was short" % Money.text(one.claimed) if short else ""]))


func _ask_insure(insurance: Dictionary) -> void:
	sheet_wanted.emit(InsureSheet.new(insurance))
