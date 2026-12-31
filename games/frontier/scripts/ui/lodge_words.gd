class_name LodgeWords
extends RefCounted
## Small things that every tab of the lodge needs.

const COLORS := {"good": UiTheme.TIDE, "trouble": UiTheme.WARN, "sale": UiTheme.BLOOM}


static func coins(text: Variant) -> String:
	return "%s %s" % [Money.text(text), Town.name_of("coin")]


## For what grows every second: two places are enough to read, and small amounts keep all.
static func about(text: Variant) -> String:
	var sats := Money.to_sats(text)
	return coins(text if sats < Money.SATS else Money.plain(sats - sats % 1000000))


## "4,000 Berry and 20 Crystal"
static func goods(some: Dictionary) -> String:
	var parts: Array[String] = []
	for good in Town.GOODS:
		if some.has(good) and Money.to_sats(some[good]) > 0:
			parts.append("%s %s" % [Money.text(whole(some[good])), Town.name_of(good)])
	return parts[0] if parts.size() == 1 else ", ".join(parts.slice(0, -1)) + " and " + parts[-1] if parts else ""


## Without the small change of a large amount, which nobody can read.
static func whole(text: Variant) -> String:
	var sats := maxi(0, Money.to_sats(text))
	return Money.plain(sats - sats % (Money.SATS if sats >= 1000 * Money.SATS else 1000000 if sats >= Money.SATS else 1))


static func percent(value: Variant) -> String:
	return str(value).trim_suffix(".0") + "%"


## What a loan has to fear, in one or two sentences. `from` is a loan or the answer to loan_quote.
static func trouble(from: Dictionary) -> String:
	var parts: Array[String] = []
	var prices: Dictionary = Town.state.lodge.held_prices
	for good in Town.GOODS:
		if from.get("falls_below", {}).has(good):
			parts.append("%s falls below %s (now %s)" % [Town.name_of(good), WatchScreen.price(from.falls_below[good]),
				"unknown" if prices.get(good) == null else WatchScreen.price(prices[good])])
	var text := "In trouble if %s. " % " or ".join(parts) if parts else ""
	if from.get("days") == null:
		return text.strip_edges()
	return text + ("Interest alone brings it there in about %s." % span(int(from.days)) if parts.is_empty() else
		"With steady prices, interest gets it there in about %s." % span(int(from.days)))


static func span(days: int) -> String:
	if days < 60:
		return "1 day" if days == 1 else "%d days" % days
	@warning_ignore("integer_division")
	return "%d months" % (days / 30) if days < 730 else "%d years" % (days / 365)


static func small(text: String, color := UiTheme.MUTED) -> Label:
	return UiTheme.label(text, UiTheme.SMALL, color)


static func quib(one: Dictionary, below: String, right: Control = null, px := 44.0, color := UiTheme.MUTED) -> HBoxContainer:
	var row := UiTheme.row(8)
	row.add_child(UiTheme.picture(Town.picture(one), px))
	row.add_child(two_lines(one.name, below, color))
	if right:
		right.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(right)
	return row


static func good(unit: String, below: String, right: Control = null) -> HBoxContainer:
	var row := UiTheme.row(8)
	var icon := UiTheme.sprite(unit, 32)
	icon.custom_minimum_size.x = 44
	row.add_child(icon)
	row.add_child(two_lines(Town.name_of(unit), below))
	if right:
		right.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(right)
	return row


static func two_lines(first: String, second: String, color := UiTheme.MUTED) -> VBoxContainer:
	var words := UiTheme.column(1)
	words.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	words.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	words.add_child(UiTheme.label(first, UiTheme.BODY))
	words.add_child(small(second, color))
	return words


## A name on the left and a number on the right.
static func fact(name: String, value: String, color := UiTheme.TEXT) -> HBoxContainer:
	var row := UiTheme.row(8)
	row.add_child(small(name))
	var number := UiTheme.word(value, UiTheme.BODY, color, true)
	if value.length() > 26:
		number = UiTheme.title(value, UiTheme.BODY, color)
		number.horizontal_alignment = HORIZONTAL_ALIGNMENT_RIGHT
		number.size_flags_stretch_ratio = 3.0
	number.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(number)
	return row


## A panel with a picture and a heading. More can be put into the column that comes back, and into its first row.
static func panel(into: Control, sprite: String, heading: String, edge := UiTheme.LINE) -> VBoxContainer:
	var column := UiTheme.column(8)
	var head := UiTheme.row()
	head.add_child(UiTheme.sprite(sprite, 30))
	var words := UiTheme.title(heading, 17)
	words.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	head.add_child(words)
	column.add_child(head)
	into.add_child(UiTheme.panel(column, edge))
	return column


## A short word in a coloured frame.
static func badge(text: String, color: Color) -> PanelContainer:
	var frame := PanelContainer.new()
	var style := UiTheme.box(Color(color, 0.16), color, Color.TRANSPARENT, 5)
	style.content_margin_top = 1
	style.content_margin_bottom = 2
	frame.add_theme_stylebox_override("panel", style)
	frame.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	frame.mouse_filter = Control.MOUSE_FILTER_IGNORE
	frame.add_child(UiTheme.word(text, 12, color, true))
	return frame


## Fetches the town as soon as the time is up, because then something is different.
static func countdown(seconds: Variant, form: String, after: String, color := UiTheme.WARN) -> Countdown:
	var one := Countdown.new(float(seconds), form, after, UiTheme.SMALL, color)
	one.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	one.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	one.ended.connect(Town.fetch)
	return one
