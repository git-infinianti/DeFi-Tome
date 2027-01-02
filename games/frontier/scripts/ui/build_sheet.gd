class_name BuildSheet
extends UiSheet
## What a player can build: what each building gives now and after the next level, and what that costs. Buildings wear out with use,
## and are repaired here too.

## "feed": the player wants to feed the quibs that live here. town.gd does it.
signal wanted(what: String, data: Dictionary)

const WHAT := {
	"cabin": ["Your quibs live here.", "Room for %s quibs", "Room for %d"],
	"cart": ["Your quibs carry more home from every trip.", "%s%% more from every trip", "%d%% more"],
	"shutters": ["Storms take less from what your quibs carry.", "Storms take %s%% less from you", "%d%% less"],
	"tools": ["Your quibs find more {timber} and {crystal}.", "%s%% more {timber} and {crystal} from every trip", "%d%% more"],
}


func _init() -> void:
	super("Build")
	draw_state()


func _ready() -> void:
	super()
	Town.changed.connect(draw_state)


func draw_state() -> void:
	var at := _scroll.scroll_vertical
	UiTheme.clear(body)
	_feeding()
	var wears := "" if wear().is_empty() else " With use they wear out and help less, but they never break. A repair or another level makes them as new."
	body.add_child(UiTheme.label("Buildings are yours for good.%s The %s and %s you pay grow back in the wild, and the %s goes to the town chest, which pays wages."
		% [wears, Town.name_of("timber"), Town.name_of("crystal"), Town.name_of("coin")], UiTheme.SMALL, UiTheme.MUTED))
	_repair_all()
	for one: Dictionary in Town.state.get("build", {}).get("buildings", []):
		body.add_child(_building(one))
	_scroll.set_deferred("scroll_vertical", at)


# ---------- Food and repairs ----------

## {} where nothing wears out.
static func wear() -> Dictionary:
	return FeedSheet.upkeep().wear if FeedSheet.upkeep().get("wear") is Dictionary and not Town.me().is_empty() else {}


## The condition of a building in percent. 100 also for what can't wear out.
static func condition(what: String) -> float:
	return float(wear().get("buildings", {}).get(what, {}).get("condition", 100))


func _feeding() -> void:
	if FeedSheet.all().is_empty():
		return
	var number := FeedSheet.hungry().size()
	var text := "Feed your quibs" + ("" if number == 0 else ": 1 is hungry" if number == 1 else ": %d are hungry" % number)
	body.add_child(UiTheme.wide_button(text, "Button", func() -> void: wanted.emit("feed", {})))


func _repair_all() -> void:
	var worn: Array = wear().get("buildings", {}).keys().filter(func(what: String) -> bool: return condition(what) < 100.0)
	if worn.size() < 2:
		return
	var column := UiTheme.column(6)
	_repair(column, "all", wear().all, "Repair everything")
	body.add_child(column)


## The button for a repair, and what is missing for it.
func _repair(column: Control, what: String, costs: Dictionary, text: String) -> void:
	var button := UiTheme.wide_button("%s for %s" % [text, _goods(costs.price)], "Button", _do_repair.bind(what, costs.price.get("coin", "0")))
	button.disabled = not costs.missing.is_empty()
	column.add_child(button)
	if button.disabled:
		column.add_child(UiTheme.label("For that you still need %s." % _goods(costs.missing), UiTheme.SMALL, UiTheme.WARN, true))


func _worn(column: Control, one: Dictionary) -> void:
	var now := condition(one.what)
	var row := UiTheme.row(10)
	var bar := ProgressBar.new()
	bar.show_percentage = false
	bar.value = now
	bar.custom_minimum_size.y = 10
	bar.size_flags_horizontal = SIZE_EXPAND_FILL
	bar.size_flags_vertical = SIZE_SHRINK_CENTER
	bar.mouse_filter = MOUSE_FILTER_IGNORE
	var color := UiTheme.TIDE if now >= 70.0 else UiTheme.GOLD if now >= 30.0 else UiTheme.WARN
	bar.add_theme_stylebox_override("fill", UiTheme.box(color, color, Color.TRANSPARENT, 0))
	row.add_child(bar)
	row.add_child(UiTheme.word("Worn: %d%% as good as new" % floori(now) if now < 100.0 else "As good as new", UiTheme.SMALL, color))
	column.add_child(row)
	if now < 100.0:
		_repair(column, one.what, wear().buildings[one.what], "Repair")


## What a building gives now, which is less when it is worn. Room never gets less, but in a worn cabin quibs eat more.
func _gives(one: Dictionary, form: String) -> String:
	var now := condition(one.what)
	if one.what == "cabin" or now >= 100.0:
		return "Now: %s%s" % [form % int(one.gives), "" if now >= 100.0 or FeedSheet.food().is_empty() else ". They eat more, because it is worn"]
	return "Now: %s, not %d%%" % [form % String.num(floorf(int(one.gives) * now / 10.0) / 10.0, 1).trim_suffix(".0"), int(one.gives)]


func _do_repair(what: String, coin_fee: String) -> void:
	var done: Dictionary = await Town.do("repair", {"what": what, "max_coin_fee": coin_fee})
	if done.has("done"):
		Sfx.play("build")
		Town.told.emit("%s as good as new again." % ("Everything is" if what == "all" else "Your %s %s" % [what, "are" if what.ends_with("s") else "is"]), true)


## "46 Timber and 120.2 Crystal"
func _goods(some: Dictionary) -> String:
	var parts: PackedStringArray = []
	for unit in Town.UNITS:
		if some.has(unit) and Money.to_sats(some[unit]) > 0:
			parts.append("%s %s" % [Money.text(some[unit]), Town.name_of(unit)])
	return parts[0] if parts.size() == 1 else ", ".join(parts.slice(0, -1)) + " and " + parts[-1] if parts else "free"


# ---------- One building ----------

func _building(one: Dictionary) -> Control:
	var names := {"timber": Town.name_of("timber"), "crystal": Town.name_of("crystal")}
	var texts: Array = WHAT.get(one.what, ["", "%s", "%d"]).map(func(text: String) -> String: return text.format(names))
	var column := UiTheme.column(8)
	var head := UiTheme.row(12)
	head.add_child(UiTheme.sprite(one.what, 56))
	var words := UiTheme.column(2)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	var top := UiTheme.row(8)
	top.add_child(UiTheme.title(one.name, 17))
	top.add_child(_pips(int(one.level), int(one.most)))
	words.add_child(top)
	words.add_child(UiTheme.label(texts[0], UiTheme.SMALL, UiTheme.MUTED))
	if int(one.gives) > 0:
		words.add_child(UiTheme.label(_gives(one, texts[1]), UiTheme.SMALL, UiTheme.TIDE))
	head.add_child(words)
	column.add_child(head)
	if wear().get("buildings", {}).has(one.what):
		_worn(column, one)
	if one.price == null:
		column.add_child(UiTheme.label("This is as good as it gets.", UiTheme.SMALL, UiTheme.GOLD, true))
		return UiTheme.panel(column, UiTheme.LINE, UiTheme.RAISED)
	if condition(one.what) < 100.0:
		# Above it is the repair, and below what the next level costs.
		var line := ColorRect.new()
		line.color = UiTheme.LINE
		line.custom_minimum_size.y = 1
		line.mouse_filter = MOUSE_FILTER_IGNORE
		column.add_child(line)
	var price := UiTheme.row(6)
	price.alignment = BoxContainer.ALIGNMENT_CENTER
	for unit: String in ["timber", "crystal", "coin"]:
		var part := UiTheme.row(4)
		part.size_flags_horizontal = SIZE_EXPAND_FILL
		part.alignment = BoxContainer.ALIGNMENT_CENTER
		part.add_child(UiTheme.sprite(unit, 20))
		var amount := UiTheme.word(Money.text(one.price[unit]), UiTheme.SMALL, UiTheme.WARN if one.missing.has(unit) else UiTheme.TEXT, true)
		amount.size_flags_vertical = SIZE_SHRINK_CENTER
		part.add_child(amount)
		price.add_child(part)
	column.add_child(price)
	var is_short: bool = not one.missing.is_empty()
	var button := UiTheme.wide_button("Build level %d: %s" % [int(one.level) + 1, texts[2] % int(one.next)], "Primary", _build.bind(one))
	button.disabled = is_short or Town.me().is_empty()
	button.add_theme_font_size_override("font_size", UiTheme.BODY)
	column.add_child(button)
	if Town.me().is_empty():
		column.add_child(UiTheme.label("Sign in to build.", UiTheme.SMALL, UiTheme.MUTED, true))
	elif is_short:
		column.add_child(UiTheme.label("For level %d you still need %s." % [int(one.level) + 1, _goods(one.missing)], UiTheme.SMALL, UiTheme.WARN, true))
	return UiTheme.panel(column, UiTheme.LINE_UP, UiTheme.RAISED)


func _pips(level: int, most: int) -> Control:
	var row := UiTheme.row(3)
	row.size_flags_vertical = SIZE_SHRINK_CENTER
	for i in most:
		var pip := Panel.new()
		pip.custom_minimum_size = Vector2(11, 11)
		var style := UiTheme.box(UiTheme.GOLD if i < level else UiTheme.INPUT, UiTheme.GOLD if i < level else UiTheme.LINE_UP, Color.TRANSPARENT, 0)
		style.set_corner_radius_all(2)
		pip.add_theme_stylebox_override("panel", style)
		pip.size_flags_vertical = SIZE_SHRINK_CENTER
		pip.mouse_filter = MOUSE_FILTER_IGNORE
		row.add_child(pip)
	return row


func _build(one: Dictionary) -> void:
	var done: Dictionary = await Town.do("build", {"what": one.what, "level": int(one.level) + 1})
	if done.has("done"):
		Sfx.play("build")
		Town.told.emit("%s: level %d is ready." % [one.name, int(one.level) + 1], true)
