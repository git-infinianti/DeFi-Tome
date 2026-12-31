class_name WatchScoutSheet
extends UiSheet
## The form for a scout: which quib goes, and what it says each good is worth. The site gives the first prices and the steps.

signal sent(resident: int, prices: Dictionary)

var chosen := 0
## Good -> satoshis for one.
var prices: Dictionary[String, int] = {}
var _scouts: Dictionary
var _quibs := UiTheme.column(6)
var _shown: Dictionary[String, Label] = {}
var _compared: Dictionary[String, Label] = {}
var _earns := UiTheme.label("", UiTheme.SMALL, UiTheme.TIDE)


func _init(scouts: Dictionary) -> void:
	super("Send a scout", "What will each good be worth when this round ends? Your quib tells the town, and is away until then.")
	_scouts = scouts
	body.add_child(Countdown.new(scouts.round.left, "The round ends in %s", "This round is over. Your report counts for the next one."))
	chosen = int(scouts.could[0].resident)
	body.add_child(_quibs)
	_draw_quibs()
	body.add_child(_earns)
	body.add_child(UiTheme.title("Your prices, in %s for one" % Town.name_of("coin"), UiTheme.BODY))
	for good in Town.GOODS:
		prices[good] = Money.to_sats(scouts.prices[good].guess)
		body.add_child(UiTheme.panel(_price(good), UiTheme.LINE, UiTheme.INPUT))
		_change(good, 0)
	body.add_child(UiTheme.title("What happens to your %s" % Town.name_of("coin"), UiTheme.BODY))
	var bond := "%s %s" % [Money.text(scouts.bond), Town.name_of("coin")]
	for one: Array in [
		["coin", "You put %s behind your report now." % bond],
		["star", "All prices within %d%% of the middle report: you get it back, and a reward on top." % scouts.close],
		["leaf", "Not that close: you get it back."],
		["storm", "One price more than %d%% off: you lose half of it to the players who were close." % scouts.far],
		["shield", "Fewer than %d players report, or the middle is far from the market: you get it back." % scouts.needed],
	]:
		var line := UiTheme.line(one[0], one[1])
		(line.get_child(1) as Label).add_theme_font_size_override("font_size", UiTheme.SMALL)
		body.add_child(line)
	var is_poor := Town.has("coin") < Money.to_sats(scouts.bond)
	if is_poor:
		body.add_child(UiTheme.label("You need %s for this." % bond, UiTheme.SMALL, UiTheme.WARN))
	var send := add_button("Send with " + bond, "Primary", func() -> void: sent.emit(chosen, typed()))
	send.disabled = is_poor


func typed() -> Dictionary:
	var texts := {}
	for good in Town.GOODS:
		texts[good] = Money.plain(prices[good])
	return texts


func _draw_quibs() -> void:
	UiTheme.clear(_quibs)
	for one: Dictionary in _scouts.could:
		var quib := Town.quib(int(one.resident))
		if quib.is_empty():
			continue
		var is_chosen := int(one.resident) == chosen
		var button := UiTheme.wide_button(quib.name, "Chosen" if is_chosen else "Quiet", func() -> void:
			chosen = int(one.resident)
			_draw_quibs())
		button.alignment = HORIZONTAL_ALIGNMENT_LEFT
		button.icon = Town.picture(quib)
		button.expand_icon = true
		button.add_theme_constant_override("icon_max_width", 30)
		_quibs.add_child(button)
		if is_chosen:
			_earns.text = "Its reward is up to %s %s if it is close. Quibs that leave early or are strong earn more." % [
				Money.text(one.earns), Town.name_of("coin")]


func _price(good: String) -> Control:
	var column := UiTheme.column(6)
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.add_child(UiTheme.title(Town.name_of(good), UiTheme.BODY))
	_compared[good] = UiTheme.label("", 11, UiTheme.MUTED)
	words.add_child(_compared[good])
	_shown[good] = UiTheme.word("", 19, UiTheme.GOLD, true)
	_shown[good].size_flags_vertical = SIZE_SHRINK_CENTER
	var top := UiTheme.row()
	top.add_child(UiTheme.sprite(good, 30))
	top.add_child(words)
	top.add_child(_shown[good])
	column.add_child(top)
	var steps := UiTheme.row(6)
	for by: int in [-5, -1, 1, 5]:
		var button := UiTheme.button("%+d%%" % by, "Button", _change.bind(good, by))
		button.name = "%s%s%d" % [good.capitalize(), "Up" if by > 0 else "Down", absi(by)]
		button.size_flags_horizontal = SIZE_EXPAND_FILL
		steps.add_child(button)
	column.add_child(steps)
	return column


func _change(good: String, by: int) -> void:
	var one: Dictionary = _scouts.prices[good]
	var step := Money.to_sats(one.step)
	prices[good] = clampi(prices[good] + by * step, Money.to_sats(one.least), Money.to_sats(one.most))
	_shown[good].text = WatchScreen.price(Money.plain(prices[good]))
	var off := roundi(float(prices[good] - Money.to_sats(one.guess)) / step)
	_compared[good].text = "As the market says now" if off == 0 else "%d%% %s the market" % [absi(off), "above" if off > 0 else "below"]
	_compared[good].add_theme_color_override("font_color", UiTheme.MUTED if absi(off) <= int(_scouts.close) else UiTheme.WARN)
