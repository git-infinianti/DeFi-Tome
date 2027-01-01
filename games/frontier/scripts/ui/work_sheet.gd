class_name WorkSheet
extends FootSheet
## Sends quibs out to gather or to salvage, and brings them back. The site says what each choice would bring; nothing is counted here.

## Something that another sheet does, such as the land of a region: ("land", {"good": "timber"}).
signal wanted(what: String, data: Dictionary)

const HOURS: Array[int] = [1, 4, 8]
const LOOK_AGAIN := 20.0

var good := ""
var resident := 0
var hours := 4
var lunch := false
var _waited := 0.0


## good: chosen from the start, or "" for what the quib is best at. resident: which quib, or 0 for the best one that is free.
func _init(good_wanted := "", quib_wanted := 0) -> void:
	super("Send to work")
	good = good_wanted
	resident = quib_wanted
	hours = int(Town.recall("hours", 4))
	if hours not in HOURS:
		hours = 4
	draw_state()


func _ready() -> void:
	super()
	Town.changed.connect(draw_state)


## What a trip brings changes with the weather and with how many others are out.
func _process(delta: float) -> void:
	_waited += delta
	if _waited >= LOOK_AGAIN and not Town.busy:
		_waited = 0.0
		Town.fetch()


func draw_state() -> void:
	_waited = 0.0
	var at := _scroll.scroll_vertical
	UiTheme.clear(body)
	UiTheme.clear(_foot)
	_foot.visible = false
	var idle: Dictionary = _work().get("idle", {})
	var out: Dictionary = _work().get("out", {})
	if Town.me().is_empty():
		body.add_child(UiTheme.label("Sign in, and bring a quib that you raised to maturity in Quibloom. It starts working here." if Town.starts_grown()
			else "Sign in, and a town helper starts working for you at once. It is free."))
		return
	var shown := Town.quibs().filter(func(one: Dictionary) -> bool: return idle.has(_id(one)) or out.has(_id(one)))
	if shown.is_empty():
		body.add_child(UiTheme.label("None of your quibs is free right now. Quibs on guard, scouting or at sea can go when they are back."))
		return
	if not shown.any(func(one: Dictionary) -> bool: return int(one.id) == resident):
		resident = _best(shown, idle)
	_collect(out)
	_storm()
	_cover()
	body.add_child(_quibs(shown, out))
	var chosen := Town.quib(resident)
	body.add_child(_about(chosen))
	if out.has(_id(chosen)):
		_trip(chosen, out[_id(chosen)])
	else:
		_choices(chosen, idle[_id(chosen)])
	_scroll.set_deferred("scroll_vertical", at)


func _work() -> Dictionary:
	return Town.state.get("work", {})


func _id(one: Dictionary) -> String:
	return str(int(one.id))


## The free quib that brings the most of the good, or the strongest one. If all are out, the first.
func _best(shown: Array, idle: Dictionary) -> int:
	var best := 0
	var most := -1.0
	for one: Dictionary in shown:
		if idle.has(_id(one)):
			var brings := float(one.power) if good == "" else float(idle[_id(one)].trips[good][str(hours)].haul)
			if brings > most:
				best = int(one.id)
				most = brings
	return best if best else int(shown[0].id)


# ---------- Parts of the sheet ----------

func _collect(out: Dictionary) -> void:
	var back := out.values().filter(func(trip: Dictionary) -> bool: return trip.is_back)
	if back.is_empty():
		return
	var sums := {}
	for trip: Dictionary in back:
		sums[trip.good] = sums.get(trip.good, 0) + Money.to_sats(trip.sats)
	body.add_child(UiTheme.wide_button("Collect " + _list(sums), "Primary", _do.bind("collect_all", {})))


func _storm() -> void:
	var storm: Variant = _work().get("storm")
	if storm == null:
		return
	var column := UiTheme.column(2)
	column.size_flags_horizontal = SIZE_EXPAND_FILL
	var loses := _percent(storm.damage)
	if storm.is_on:
		column.add_child(Countdown.new(storm.left, "A storm is over the town for %s", "The storm is moving on", UiTheme.BODY, UiTheme.WARN))
		column.add_child(UiTheme.label("A trip that starts now brings %s less. The amounts below already count that." % loses, UiTheme.SMALL, UiTheme.MUTED))
	else:
		column.add_child(Countdown.new(storm.starts_in, "A storm comes in %s", "The storm is here", UiTheme.BODY, UiTheme.WARN))
		column.add_child(UiTheme.label("It takes %s of what quibs outside carry. They are never harmed." % loses, UiTheme.SMALL, UiTheme.MUTED))
	var row := UiTheme.row(10)
	row.add_child(UiTheme.sprite("storm", 36))
	row.add_child(column)
	body.add_child(UiTheme.panel(row, UiTheme.WARN, UiTheme.INPUT))


## Storm insurance: how much cover is left, or when it starts, and where to buy it.
func _cover() -> void:
	var insurance: Variant = Town.state.get("insurance")
	if not insurance is Dictionary or not insurance.get("mine") is Dictionary:
		return
	var mine: Dictionary = insurance.mine
	var words := UiTheme.column(1)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	var waiting: Array = mine.policies.filter(func(one: Dictionary) -> bool: return not one.is_on)
	if Money.to_sats(mine.left) > 0:
		words.add_child(UiTheme.label("Insured: %s %s of cover left" % [Money.text(mine.left), Town.name_of("coin")], UiTheme.SMALL, UiTheme.TIDE))
		words.add_child(UiTheme.label("Each trip uses it by its worth and hours, hit or not.", 12, UiTheme.MUTED))
	elif not waiting.is_empty():
		words.add_child(Countdown.new(float(waiting[0].starts_in), "Your storm cover starts in %s", "Your storm cover starts now", UiTheme.SMALL, UiTheme.TIDE))
	else:
		words.add_child(UiTheme.label("Your trips are not insured against storms.", UiTheme.SMALL, UiTheme.MUTED))
	var row := UiTheme.row(8)
	row.add_child(UiTheme.sprite("shield", 28))
	row.add_child(words)
	row.add_child(UiTheme.button("Insure", "Quiet", _insure))
	body.add_child(row)


func _insure() -> void:
	var main_node := get_parent()
	if main_node != null and main_node.has_method("show_sheet"):
		main_node.show_sheet(InsureSheet.new(Town.state.insurance))


## What insurance says about the trip that a quib is on now, or {}.
func _insured(one: Dictionary) -> Dictionary:
	var insurance: Variant = Town.state.get("insurance")
	if not insurance is Dictionary or not insurance.get("mine") is Dictionary:
		return {}
	return insurance.mine.trips.get(_id(one), {})


func _quibs(shown: Array, out: Dictionary) -> Control:
	var grid := GridContainer.new()
	grid.columns = 4
	grid.add_theme_constant_override("h_separation", 6)
	grid.add_theme_constant_override("v_separation", 6)
	for one: Dictionary in shown:
		var column := _tile(int(one.id) == resident, 80, func() -> void:
			resident = int(one.id)
			draw_state())
		column.add_child(UiTheme.picture(Town.picture(one), 42))
		var trip: Dictionary = out.get(_id(one), {})
		if trip.is_empty():
			column.add_child(_small("Hungry", UiTheme.WARN) if FeedSheet.is_hungry(one) else _small("Free", UiTheme.TIDE))
		elif trip.is_back:
			column.add_child(_small("Back", UiTheme.GOLD))
		else:
			var left := Countdown.new(float(one.left), "%s", "Back", 12)
			left.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
			left.ended.connect(Town.fetch)
			column.add_child(left)
		grid.add_child(column.get_parent().get_parent())
	return grid


func _about(one: Dictionary) -> Control:
	var column := UiTheme.column(1)
	column.add_child(UiTheme.title(one.name, UiTheme.BODY))
	var strength := "Strength %d" % roundi(float(one.power))
	column.add_child(UiTheme.label("%s, best at %s" % [strength, Town.name_of(one.talent)], UiTheme.SMALL, UiTheme.MUTED))
	return column


func _trip(one: Dictionary, trip: Dictionary) -> void:
	var column := UiTheme.column(8)
	column.add_child(UiTheme.line(trip.good, "%s %s" % [Money.text(trip.sats), Town.name_of(trip.good)]))
	if Money.to_sats(trip.lost) > 0:
		column.add_child(UiTheme.label("A storm took %s of it." % Money.text(trip.lost), UiTheme.SMALL, UiTheme.WARN))
	var cover := _insured(one)
	if not cover.is_empty():
		var coins := Town.name_of("coin")
		if Money.to_sats(cover.claimed) <= 0:
			column.add_child(UiTheme.label("Insured for %d%% of what it needs." % int(cover.part), UiTheme.SMALL, UiTheme.TIDE))
		elif Money.to_sats(cover.paid) < Money.to_sats(cover.claimed):
			column.add_child(UiTheme.label("Insurance paid %s %s of the %s it owed: the pool was short, and the rest is not paid." % [
				Money.text(cover.paid), coins, Money.text(cover.claimed)], UiTheme.SMALL, UiTheme.WARN))
		else:
			column.add_child(UiTheme.label("Insurance paid %s %s for the storm." % [Money.text(cover.paid), coins], UiTheme.SMALL, UiTheme.TIDE))
	if trip.is_back:
		column.add_child(UiTheme.wide_button("Collect", "Button", _do.bind("collect", {"resident": int(one.id)})))
	else:
		var left := Countdown.new(float(one.left), "Back in %s", "Back now")
		column.add_child(left)
		var bar := ProgressBar.new()
		bar.show_percentage = false
		bar.max_value = 1.0
		bar.custom_minimum_size.y = 10
		bar.mouse_filter = MOUSE_FILTER_IGNORE
		bar.add_theme_stylebox_override("background", UiTheme.box(UiTheme.INPUT, UiTheme.LINE_UP, Color.TRANSPARENT, 0))
		bar.add_theme_stylebox_override("fill", UiTheme.box(UiTheme.GOLD, UiTheme.GOLD, Color.TRANSPARENT, 0))
		bar.value = left.part(float(one.lasts))
		column.add_child(bar)
		column.add_child(UiTheme.wide_button("Call home now with %s" % Money.text(trip.so_far), "Quiet", _do.bind("call_home", {"resident": int(one.id)})))
		column.add_child(UiTheme.label("It then brings only what it has found so far. The rest stays in the wild.", UiTheme.SMALL, UiTheme.MUTED))
	body.add_child(UiTheme.panel(column, UiTheme.LINE_UP, UiTheme.RAISED))


func _choices(one: Dictionary, choice: Dictionary) -> void:
	if good not in Town.GOODS:
		good = one.talent
	if FeedSheet.is_hungry(one):
		_hungry(one)
	if choice.salvage != null:
		_salvage(choice.salvage)
	var most := _hours_left(one)
	if most < HOURS[0]:
		body.add_child(UiTheme.label("This quib is rented and goes back to its owner soon. There is no time left for a trip.", UiTheme.BODY))
		return
	if hours > most:
		hours = HOURS.filter(func(each: int) -> bool: return each <= most).max()
	var cards := UiTheme.row(6)
	for each: String in Town.GOODS:
		cards.add_child(_card(each, choice.trips[each][str(hours)]))
	body.add_child(cards)
	body.add_child(_weather(good))
	_land()
	var times := UiTheme.row(6)
	for each in HOURS:
		var button := UiTheme.button("%d hour%s" % [each, "" if each == 1 else "s"], "Chosen" if each == hours else "Quiet", func() -> void:
			hours = each
			Town.remember("hours", each)
			draw_state())
		button.size_flags_horizontal = SIZE_EXPAND_FILL
		button.disabled = each > most
		times.add_child(button)
	body.add_child(times)
	if most < HOURS[-1]:
		body.add_child(UiTheme.label("It is rented, and has to be back before its time is up.", UiTheme.SMALL, UiTheme.MUTED, true))
	var trip: Dictionary = choice.trips[good][str(hours)]
	if trip.has("lasts") and int(trip.lasts) < hours * 3600:
		body.add_child(UiTheme.label("With its rune of Haste it is back in %s." % Town.duration(trip.lasts), UiTheme.SMALL, UiTheme.TIDE))
	_lunch(trip)
	var brings: String = trip.with_lunch if lunch else trip.haul
	var send := UiTheme.wide_button("Send for %s %s" % [Money.text(brings), Town.name_of(good)], "Primary", _do.bind("gather",
		{"resident": resident, "good": good, "hours": hours, "lunch": lunch}))
	send.disabled = Money.to_sats(brings) <= 0
	_foot.add_child(send)
	_foot.visible = true
	body.add_child(UiTheme.label("This is fixed when it leaves. Only a storm can take some of it. Short trips bring a little more per hour.",
		UiTheme.SMALL, UiTheme.MUTED, true))


## The longest trip that a quib still has time for. Only a rented one has a limit.
func _hours_left(one: Dictionary) -> float:
	var lease := MarketRentals.rented(int(one.id))
	return 1000.0 if lease.is_empty() else float(Town.left(lease.left)) / 3600.0


## It can go as it is, but a meal first is mostly worth it.
func _hungry(one: Dictionary) -> void:
	var cost := Money.to_sats(FeedSheet.of(one).ahead["1"])
	var can_pay := Town.has("berry") >= cost
	var less := FeedSheet.brings()
	var column := UiTheme.column(8)
	var row := UiTheme.row(10)
	row.add_child(UiTheme.sprite("lunch", 34))
	var words := UiTheme.column(1)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	words.add_child(UiTheme.title("It is hungry" + (" and brings %s" % less if less else ""), UiTheme.BODY, UiTheme.WARN))
	words.add_child(UiTheme.label("The amounts below count that." if can_pay and less else "It never comes to harm." if can_pay
		else "You have too little %s to feed it. Your helper never eats and can gather some." % Town.name_of("berry"), UiTheme.SMALL, UiTheme.MUTED))
	row.add_child(words)
	column.add_child(row)
	var button := UiTheme.wide_button("Feed it for 1 day: %s %s" % [Money.show(cost), Town.name_of("berry")], "Button", FeedSheet.feed.bind([int(one.id)], 1))
	button.disabled = not can_pay
	column.add_child(button)
	body.add_child(UiTheme.panel(column, UiTheme.WARN, UiTheme.INPUT))


func _card(each: String, trip: Dictionary) -> Control:
	var column := _tile(each == good, 116, func() -> void:
		good = each
		draw_state())
	column.add_child(UiTheme.sprite(each, 36))
	column.add_child(_small(Town.name_of(each), UiTheme.MUTED))
	column.add_child(_small(Money.text(trip.with_lunch if lunch else trip.haul), UiTheme.TEXT, 14, true))
	var worth: Variant = trip.lunch_worth if lunch else trip.worth
	if worth != null:
		var row := UiTheme.row(3)
		row.alignment = BoxContainer.ALIGNMENT_CENTER
		row.add_child(UiTheme.sprite("coin", 14))
		row.add_child(UiTheme.word(Money.text(worth), 12, UiTheme.GOLD))
		column.add_child(row)
	return column.get_parent().get_parent()


func _weather(each: String) -> Control:
	var now: Dictionary = _work().get("weather", {}).get(each, {})
	var said: String = {"bloom": "In bloom: trips bring %d%% more.", "shortage": "Scarce now: trips bring %d%% less."}.get(now.get("kind"), "Growing as usual.")
	if "%d" in said:
		said = said % absi(int(now.percent) - 100)
	var after: String = {"bloom": "in bloom", "shortage": "scarce"}.get(now.get("next"), "as usual")
	var row := UiTheme.row(8)
	row.add_child(UiTheme.sprite({"bloom": "bloom", "shortage": "shortage"}.get(now.get("kind"), "sun"), 28))
	var column := UiTheme.column(1)
	column.size_flags_horizontal = SIZE_EXPAND_FILL
	column.add_child(UiTheme.label(said, UiTheme.SMALL))
	column.add_child(Countdown.new(float(now.get("left", 0)), "In %s: most likely " + after, "The weather is changing", 12))
	row.add_child(column)
	return row


## The land of the region: what a plot there adds, and the way to the plots. Nothing where the town has no land.
func _land() -> void:
	var all := LandSheet.land()
	if all.is_empty():
		return
	var text := ("Your plot in %s: your own quibs bring %d%% more here." if LandSheet.owns(good)
		else "Own a plot in %s, and your own quibs bring %d%% more here.") % [LandSheet.region(good), int(all.percent)]
	var row := UiTheme.row(8)
	row.add_child(UiTheme.sprite("key" if LandSheet.owns(good) else "map", 28))
	var label := UiTheme.label(text, UiTheme.SMALL, UiTheme.GOLD if LandSheet.owns(good) else UiTheme.MUTED)
	label.size_flags_horizontal = SIZE_EXPAND_FILL
	row.add_child(label)
	row.add_child(UiTheme.button("Land", "Quiet", func() -> void: wanted.emit("land", {"good": good})))
	body.add_child(row)


func _lunch(trip: Dictionary) -> void:
	var can_pay := Town.has("berry") >= Money.to_sats(trip.lunch)
	if not can_pay:
		lunch = false
	var more := Money.show(Money.to_sats(trip.with_lunch) - Money.to_sats(trip.haul))
	var button := UiTheme.wide_button("", "Chosen" if lunch else "Quiet", func() -> void:
		lunch = not lunch
		draw_state())
	button.custom_minimum_size.y = 58
	button.disabled = not can_pay
	var row := UiTheme.row(8)
	row.add_child(UiTheme.sprite("lunch", 34))
	var column := UiTheme.column(0)
	column.size_flags_horizontal = SIZE_EXPAND_FILL
	column.size_flags_vertical = SIZE_SHRINK_CENTER
	column.add_child(UiTheme.title("Lunch is packed" if lunch else "Pack a lunch", UiTheme.SMALL, UiTheme.GOLD if lunch else UiTheme.TEXT))
	column.add_child(UiTheme.label("Costs %s %s, brings %s more" % [Money.text(trip.lunch), Town.name_of("berry"), more] if can_pay
		else "You need %s %s for it" % [Money.text(trip.lunch), Town.name_of("berry")], 12, UiTheme.MUTED))
	row.add_child(column)
	_fill(button, row, 8)
	body.add_child(button)


func _salvage(offer: Dictionary) -> void:
	var column := UiTheme.column(8)
	column.add_child(UiTheme.title("Salvage in the storm", UiTheme.BODY, UiTheme.GOLD))
	column.add_child(UiTheme.label("Brings three times what gathering does, and the storm takes nothing from it. It finds one of these:",
		UiTheme.SMALL, UiTheme.MUTED))
	var row := UiTheme.row(6)
	for each: String in Town.GOODS:
		var part := UiTheme.row(4)
		part.size_flags_horizontal = SIZE_EXPAND_FILL
		part.alignment = BoxContainer.ALIGNMENT_CENTER
		part.add_child(UiTheme.sprite(each, 22))
		part.add_child(UiTheme.word(Money.text(offer.hauls[each]), UiTheme.SMALL, UiTheme.TEXT, true))
		row.add_child(part)
	column.add_child(row)
	column.add_child(UiTheme.wide_button("Salvage, back in %s" % Town.duration(float(offer.lasts)), "Primary", _do.bind("salvage", {"resident": resident})))
	body.add_child(UiTheme.panel(column, UiTheme.GOLD, UiTheme.RAISED))


# ---------- Small things ----------

## A button with a column in it. Returns the column; its button is the parent of its parent.
func _tile(is_chosen: bool, height: float, action: Callable) -> VBoxContainer:
	var button := UiTheme.button("", "Chosen" if is_chosen else "Quiet", action)
	button.custom_minimum_size = Vector2(0, height)
	button.size_flags_horizontal = SIZE_EXPAND_FILL
	button.clip_contents = true
	var column := UiTheme.column(1)
	column.alignment = BoxContainer.ALIGNMENT_CENTER
	_fill(button, column, 4)
	return column


func _small(text: String, color: Color, size_of := 12, is_bold := false) -> Label:
	var label := UiTheme.label(text, size_of, color, true)
	label.autowrap_mode = TextServer.AUTOWRAP_OFF
	if is_bold:
		label.add_theme_font_override("font", UiTheme.bold())
	return label


func _percent(value: Variant) -> String:
	return "%s%%" % String.num(float(value), 1).trim_suffix(".0")


func _list(sums: Dictionary) -> String:
	var parts: PackedStringArray = []
	for unit: String in sums:
		parts.append("%s %s" % [Money.show(sums[unit]), Town.name_of(unit)])
	return ", ".join(parts)


func _do(what: String, data: Dictionary) -> void:
	var name_was: String = Town.quib(resident).get("name", "Your quib")
	var done: Dictionary = await Town.do(what, data)
	if not done.has("done"):
		return
	if done.has("got"):
		var sums := {}
		for unit: String in done.got:
			sums[unit] = Money.to_sats(done.got[unit])
		Sfx.play("collect")
		Town.told.emit("You got %s." % _list(sums), true)
	elif done.has("lasts"):
		Sfx.play("chip")
		Town.told.emit("%s is off to bring %s %s. Back in %s.%s" % [
			name_was, Money.text(done.sats), Town.name_of(done.good), Town.duration(float(done.lasts)),
			" Insured for %d%%." % int(done.covered) if done.has("covered") else ""], true)
		# On to the next one that is free, or done here.
		resident = 0
		if is_inside_tree():
			if _work().get("idle", {}).is_empty():
				close()
			else:
				draw_state()
