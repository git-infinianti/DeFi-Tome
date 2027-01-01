class_name NextStep
extends PanelContainer
## The line over the places: the one thing that helps the player most right now, with one button for it.

## work_out() names what the button does. town.gd does it.
signal wanted(what: String, data: Dictionary)

const PLACE_OF := {"berry": "the meadow", "timber": "the wood", "crystal": "the caves"}
## Percent of a new building below which its repair is the next step.
const WORN_OUT := 30.0

var _made_of := ""


func _init() -> void:
	mouse_filter = MOUSE_FILTER_STOP
	custom_minimum_size.y = 62
	var style := UiTheme.box(Color("1d1838"), UiTheme.LINE, Color.TRANSPARENT, 7)
	style.set_corner_radius_all(0)
	style.set_border_width_all(0)
	style.border_width_top = 1
	style.content_margin_left = 10
	style.content_margin_right = 10
	add_theme_stylebox_override("panel", style)


## Draws the step again, but only when it is another one, so that a button never vanishes under a finger.
func draw_state() -> void:
	var step := work_out()
	# The rest of a time runs down by itself. It only matters when it jumps.
	var made_of := str([step.icon, step.text, step.button, step.what, step.data, roundi((step.get("left", 0.0) + Town.since()) / 5.0) if step.has("left") else 0])
	if made_of == _made_of:
		return
	_made_of = made_of
	UiTheme.clear(self)
	var all := UiTheme.row(10)
	add_child(all)
	all.add_child(UiTheme.sprite(step.icon, 34))
	var words: Label
	if step.has("left"):
		words = Countdown.new(step.left, step.text, step.get("after", "Back now."), 14, UiTheme.TEXT)
		words.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
		words.size_flags_horizontal = SIZE_EXPAND_FILL
	else:
		words = UiTheme.label(step.text, 14)
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	words.max_lines_visible = 3
	all.add_child(words)
	var button := UiTheme.button(step.button, "Primary", func() -> void: wanted.emit(step.what, step.data))
	button.add_theme_font_size_override("font_size", 15)
	button.custom_minimum_size.x = 84
	button.size_flags_vertical = SIZE_SHRINK_CENTER
	all.add_child(button)


## {icon, text, button, what, data}. With `left`, the text has a %s for a time that runs down.
static func work_out() -> Dictionary:
	if Town.me().is_empty():
		if Town.starts_grown():
			return _step("lantern", "Look around as long as you like. You start here with a quib that you raised to maturity in Quibloom.", "Sign in", "sign_in")
		return _step("lantern", "Look around as long as you like. Sign in and you get a free helper.", "Sign in", "sign_in")
	if not Town.has_started():
		return _step("solquib", "Raise a quib to maturity in Quibloom, move it to your wallet, and bring it here to start.", "Bring one", "wharf")
	var loan := _worst_loan()
	if not loan.is_empty():
		return loan
	var out := outside()
	var storm := StormBand.storm()
	if not storm.is_empty() and not out.is_empty():
		var who := _count(out, "is", "are")
		var them := "it" if out.size() == 1 else "them"
		return _step("storm", who + " outside in the storm. You can call %s home." % them if StormBand.is_on(storm)
			else who + " outside, and a storm comes. Call %s home or take the risk." % them, "Look", "outside")
	var back := back_home()
	if not back.is_empty():
		return _step("cart", _count(back, "is", "are") + " back with a full bag.", "Collect", "collect")
	var idle := Town.quibs(true)
	var meal := _hunger(idle, storm)
	if not meal.is_empty():
		return meal
	if not idle.is_empty():
		return _rest(idle, storm)
	var worn := _worn()
	if not worn.is_empty():
		return worn
	if _own().is_empty():
		return _step("solquib", "Bring a grown quib from your wallet. It gathers far more than a helper." if not Town.starts_grown()
			else "Bring a grown quib from your wallet, or rent the town helper at the wharf.", "Bring one", "wharf")
	if not out.is_empty():
		var first := INF
		for one in out:
			first = minf(first, float(one.left))
		return _step("sun", "Everybody is busy. The next one is back in %s.", "Market", "place", {"place": "market"}).merged(
			{"left": first, "after": "Somebody is back."})
	return _step("stall_berry", "Everybody has a job. See what your goods are worth.", "Market", "place", {"place": "market"})


static func _step(icon: String, text: String, button: String, what: String, data := {}) -> Dictionary:
	return {"icon": icon, "text": text, "button": button, "what": what, "data": data}


## Quibs that are out gathering and not back yet.
static func outside() -> Array:
	return Town.quibs().filter(func(one: Dictionary) -> bool: return one.job in ["gather", "salvage"] and one.left != null and Town.left(one.left) > 0.0)


static func back_home() -> Array:
	return Town.quibs().filter(func(one: Dictionary) -> bool: return one.job in ["gather", "salvage"] and one.left != null and Town.left(one.left) <= 0.0)


static func _own() -> Array:
	return Town.me().get("residents", []).filter(func(one: Dictionary) -> bool: return not one.is_helper)


static func _count(some: Array, singular: String, plural: String) -> String:
	if some.size() == 1:
		return ("Your helper " if some[0].is_helper else "1 quib ") + singular
	return "%d quibs %s" % [some.size(), plural]


## A loan that needs the player, the most pressing first.
static func _worst_loan() -> Dictionary:
	var found := {}
	var loans: Variant = Town.state.get("lodge", {}).get("loans", [])
	for status: String in ["sale", "trouble", "good"]:
		for loan: Dictionary in loans if loans is Array else []:
			if not found.is_empty() or loan.get("status") != status:
				continue
			match status:
				"sale": found = _step("bell", "Your quib is for sale. Pay your loan before somebody buys it.", "Pay", "place", {"place": "lodge"})
				"good":
					if loan.get("is_close", false):
						found = _step("bell", "A loan of yours is close to trouble. Pay some back now.", "Look", "place", {"place": "lodge"})
				_: found = _step("bell", "Your loan needs you. Pay some back or add to what secures it.", "Look", "place", {"place": "lodge"})
	return found


## Somebody is hungry. Without food for even one of them, somebody free should gather some.
static func _hunger(idle: Array, storm: Dictionary) -> Dictionary:
	var hungry := FeedSheet.hungry()
	if hungry.is_empty():
		return {}
	var who := _count(hungry, "is hungry", "are hungry")
	if hungry.any(func(one: Dictionary) -> bool: return Money.to_sats(FeedSheet.of(one).ahead["1"]) <= Town.has("berry")):
		var less := FeedSheet.brings()
		return _step("lunch", who + (" and %s %s." % ["brings" if hungry.size() == 1 else "bring", less] if less else "."), "Feed", "feed")
	if idle.is_empty() or not storm.is_empty():
		return {}
	return _step("lunch", "%s, and you have too little %s. Send somebody to %s." % [who, Town.name_of("berry"), PLACE_OF.berry], "Send", "work", {"good": "berry"})


## The building that needs a repair most, when it hardly helps any more.
static func _worn() -> Dictionary:
	var worst := ""
	var lowest := WORN_OUT
	for what: String in BuildSheet.wear().get("buildings", {}):
		if BuildSheet.condition(what) < lowest and not (what == "cabin" and FeedSheet.food().is_empty()):
			worst = what
			lowest = BuildSheet.condition(what)
	if worst == "":
		return {}
	var is_many := worst.ends_with("s")
	return _step(worst, "Your %s %s worn out%s A repair makes %s as new." % [worst, "are" if is_many else "is",
		", so your quibs eat more." if worst == "cabin" else " and hardly %s." % ("help" if is_many else "helps"), "them" if is_many else "it"], "Repair", "build")


## Somebody rests. Names the good with the best weather, or else what that quib is best at.
static func _rest(idle: Array, storm: Dictionary) -> Dictionary:
	var one: Dictionary = idle[0]
	for other: Dictionary in idle:
		if float(other.power) > float(one.power):
			one = other
	var who := "Your helper is" if one.is_helper else "A quib is" if idle.size() == 1 else "%d quibs are" % idle.size()
	if StormBand.is_on(storm):
		if one.is_helper:
			return _step("storm", "Your helper waits for the storm to end. See the prices meanwhile.", "Market", "place", {"place": "market"})
		return _step("storm", who + " resting. The storm scatters goods that %s can pick up." % ("it" if idle.size() == 1 else "they"), "Send", "work", {"resident": int(one.id)})
	if not storm.is_empty():
		return _step("storm", who + " safe at home. A storm comes soon, so a trip now could lose some of its haul.", "Work", "work", {"resident": int(one.id)})
	var good: String = one.get("talent", "berry")
	var reason := ""
	for other in Town.GOODS:
		if Town.state.get("work", {}).get("weather", {}).get(other, {}).get("kind", "") == "bloom":
			good = other
			reason = " There is plenty now."
	return _step(good, "%s resting. Send %s to %s.%s" % [who, "it" if who.ends_with("is") else "them", PLACE_OF.get(good, "work"), reason],
		"Send", "work", {"good": good, "resident": int(one.id)})
