class_name InsureSheet
extends UiSheet
## Buys storm insurance: so many coins of cover for some days. The premium is the value times the rate of the site, rounded up, as the
## site counts it (insurance.premium()).

const MILLION := 1000000
const STEPS: Array[int] = [1, 10, 100]

var value := 0  # satoshis of cover
var days := 7
var _insurance: Dictionary
var _rows := UiTheme.column(8)
var _buy: Button


func _init(insurance: Dictionary) -> void:
	super("Storm insurance", "Pays a part of what storms take from your trips. Only the pool of premiums pays, never the town chest.")
	_insurance = insurance
	days = int(insurance.most_days)
	value = suggested(days)
	body.add_child(_rows)
	_buy = add_button("Buy cover", "Primary", buy, false)
	_draw()


## What premium a value costs at a rate in millionths, rounded up, without counting past what an integer holds.
static func premium(sats: int, millionths: int) -> int:
	@warning_ignore_start("integer_division")
	return sats / MILLION * millionths + (sats % MILLION * millionths + MILLION - 1) / MILLION
	@warning_ignore_restore("integer_division")


## About what the trips of all my quibs need in so many days when they are out all the time: the best 8 hour trip of each, three a day.
static func suggested(for_days: int) -> int:
	var work: Dictionary = Town.state.get("work", {})
	var sats := 0
	for trips: Dictionary in work.get("idle", {}).values().map(func(one: Dictionary) -> Dictionary: return one.trips):
		var best := 0
		for good: String in trips:
			var worth: Variant = trips[good]["8"].get("worth")
			if worth != null:
				best = maxi(best, Money.to_sats(worth))
		sats += best
	for trip: Dictionary in work.get("out", {}).values():
		var price: Variant = Town.state.get("insurance", {}).get("prices", {}).get(trip.good)
		if price != null:
			sats += roundi(float(Money.to_sats(trip.sats)) * float(Money.to_sats(price)) / Money.SATS)
	@warning_ignore("integer_division")
	return maxi(Money.SATS, sats / Money.SATS * Money.SATS * 3 * for_days)


## The least rate with the load on top, as the site counts it: "1.25" for 1 and 25.
static func show_rate(least: Variant, load_percent: int) -> String:
	var text := String.num(str(least).to_float() * (100 + load_percent) / 100.0, 2)
	return text.trim_suffix(".0")


func cost() -> int:
	return premium(value, int(_insurance.millionths))


func change(what: String, by: int) -> void:
	if what == "days":
		days = clampi(days + by, 1, int(_insurance.most_days))
	else:
		value = maxi(Money.SATS, value + by * Money.SATS)
	_draw()


func _draw() -> void:
	UiTheme.clear(_rows)
	var head := UiTheme.row(6)
	var shown := UiTheme.title("%s %s" % [Money.show(value), Town.name_of("coin")], 24, UiTheme.GOLD, true)
	shown.size_flags_horizontal = SIZE_EXPAND_FILL
	head.add_child(shown)
	_rows.add_child(head)
	var steps := UiTheme.row(4)
	for step in STEPS:
		for sign_of: int in [-1, 1]:
			var button := UiTheme.button("%s%d" % ["+" if sign_of > 0 else "-", step], "Quiet", change.bind("value", sign_of * step))
			button.size_flags_horizontal = SIZE_EXPAND_FILL
			steps.add_child(button)
	_rows.add_child(steps)
	var row := UiTheme.row(6)
	var label := UiTheme.label("For %d %s" % [days, "day" if days == 1 else "days"], UiTheme.BODY)
	label.size_flags_horizontal = SIZE_EXPAND_FILL
	row.add_child(label)
	row.add_child(UiTheme.button("-", "Quiet", change.bind("days", -1)))
	row.add_child(UiTheme.button("+", "Quiet", change.bind("days", 1)))
	_rows.add_child(row)
	_rows.add_child(UiTheme.line("coin", "Premium %s %s, at %s%% of the cover" % [Money.show(cost()), Town.name_of("coin"), _insurance.rate]))
	_rows.add_child(UiTheme.line("lantern", "Cover starts in %s and lasts %d %s." % [Town.duration(float(_insurance.waits)), days, "day" if days == 1 else "days"]))
	_rows.add_child(UiTheme.label(("Pays %d%% of what a storm takes from a covered trip, at what the trip was worth when it left. " % int(_insurance.cover))
		+ "Every trip of the quibs that you have now uses it up while it is in force, hit or not: an 8 hour trip by all of its worth, "
		+ "a 1 hour trip by an eighth. If a storm's claims are more than the pool has, everybody gets the same part of theirs, and the rest is not paid.",
		UiTheme.SMALL, UiTheme.MUTED))
	var why: String = str(_insurance.get("why_not", ""))
	if why != "":
		_rows.add_child(UiTheme.label(why, UiTheme.SMALL, UiTheme.WARN))
	if _buy:
		_buy.text = "Buy cover for %s %s" % [Money.show(cost()), Town.name_of("coin")]
		_buy.disabled = why != "" or cost() > Town.has("coin")


func buy() -> void:
	var done: Dictionary = await Town.do("insure", {"value": Money.plain(value), "days": days, "rate": int(_insurance.millionths)})
	if done.has("done"):
		Sfx.play("chip")
		Town.told.emit("You are insured for %s %s. Cover starts in %s." % [Money.show(value), Town.name_of("coin"), Town.duration(float(done.get("starts_in", 0)))], true)
		close()
