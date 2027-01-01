class_name FeedSheet
extends FootSheet
## Who is hungry, and food for one quib or for all of them, up to a week ahead. The site says what each meal costs.

const DAYS: Array[int] = [1, 3, 7]
## With these jobs a quib gets its food where it is, so it only matters that it is hungry when it comes back.
const FED_THERE: Array[String] = ["guard", "standing_down", "scout", "voyage"]

## Which quib gets the food, or 0 for all.
var resident := 0


func _init(quib_wanted := 0) -> void:
	super("Feed your quibs")
	resident = quib_wanted
	draw_state()


func _ready() -> void:
	super()
	Town.changed.connect(draw_state)


func draw_state() -> void:
	var at := _scroll.scroll_vertical
	UiTheme.clear(body)
	UiTheme.clear(_foot)
	_foot.visible = false
	var eaters := all()
	if Town.me().is_empty():
		body.add_child(UiTheme.label("Sign in, and quibs of your own can live here."))
		return
	if food().is_empty():
		body.add_child(UiTheme.label("Nobody has to eat in this town."))
		return
	if eaters.is_empty():
		body.add_child(UiTheme.label("Your helper eats for free. Quibs of your own eat once a day, and you can feed them here."))
		return
	body.add_child(UiTheme.label(_about(), UiTheme.SMALL, UiTheme.MUTED))
	if eaters.size() == 1:
		resident = int(eaters[0].id)
	elif not eaters.any(func(one: Dictionary) -> bool: return int(one.id) == resident):
		resident = 0
	if eaters.size() > 1:
		body.add_child(_choice(0, UiTheme.sprite("lunch", 38), "All %d quibs" % eaters.size(), _hungry_words(hungry().size())))
	for one: Dictionary in eaters:
		body.add_child(_choice(int(one.id), UiTheme.picture(Town.picture(one), 40), one.name, _fed(one)))
	_meals()
	_foot.visible = true
	_scroll.set_deferred("scroll_vertical", at)


# ---------- What other screens ask too ----------

static func upkeep() -> Dictionary:
	return Town.state.upkeep if Town.state.get("upkeep") is Dictionary else {}


## {} where nobody has to eat.
static func food() -> Dictionary:
	return upkeep().food if upkeep().get("food") is Dictionary and not Town.me().is_empty() else {}


## When a quib gets hungry and what its food costs. {} for one that never has to eat.
static func of(one: Dictionary) -> Dictionary:
	return {} if food().is_empty() or one.is_empty() else upkeep().get("quibs", {}).get(str(int(one.id)), {})


## The quibs of the player that eat.
static func all() -> Array:
	return Town.me().get("residents", []).filter(func(one: Dictionary) -> bool: return not of(one).is_empty())


static func is_hungry(one: Dictionary) -> bool:
	return of(one).get("is_hungry", false) and one.job not in FED_THERE


static func hungry() -> Array:
	return all().filter(is_hungry)


## How much a hungry quib brings: "only half", "only 40%" or "nothing", or "" when it is no less than usual.
static func brings() -> String:
	var percent := roundi(float(food().get("hungry_percent", 100)))
	return "" if percent >= 100 else "nothing" if percent <= 0 else "only half" if percent == 50 else "only %d%%" % percent


## Feeds these quibs, "all" or a list of ids, and tells about it.
static func feed(residents: Variant, days: int) -> void:
	var name_was: String = Town.quib(residents[0]).get("name", "Your quib") if residents is Array else ""
	var done: Dictionary = await Town.do("feed", {"residents": residents, "days": days})
	if done.has("done"):
		Sfx.play("collect")
		Town.told.emit("%s enough to eat for %s. That was %s %s." % [name_was + " has" if name_was else "Your quibs have", _span(days),
			Money.text(done.get("cost", "0")), Town.name_of("berry")], true)


static func _span(days: int) -> String:
	return "1 day" if days == 1 else "%d days" % days


# ---------- Parts of the sheet ----------

func _about() -> String:
	var less := brings()
	return "A quib eats once a day. A hungry one %scan't guard, scout or sail, but no quib is ever harmed. The %s grows back in the wild. Helpers eat for free." % [
		"brings %s and " % less if less else "", Town.name_of("berry")]


func _hungry_words(number: int) -> Label:
	if number == 0:
		return LodgeWords.small("Nobody is hungry", UiTheme.TIDE)
	return LodgeWords.small("1 is hungry" if number == 1 else "%d are hungry" % number, UiTheme.WARN)


func _fed(one: Dictionary) -> Label:
	if is_hungry(one):
		return LodgeWords.small("Hungry", UiTheme.WARN)
	if Town.left(of(one).left) <= 0.0:
		return LodgeWords.small("Eats at its work", UiTheme.TIDE)
	var time := Countdown.new(float(of(one).left), "Fed for %s", "Hungry soon", UiTheme.SMALL, UiTheme.TIDE)
	time.ended.connect(Town.fetch)
	return time


func _choice(id: int, icon: Control, text: String, below: Label) -> Button:
	var button := UiTheme.button("", "Chosen" if id == resident else "Quiet", func() -> void:
		resident = id
		draw_state())
	button.custom_minimum_size.y = 54
	button.clip_contents = true
	var row := UiTheme.row(10)
	row.add_child(icon)
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	var title := UiTheme.label(text, UiTheme.BODY, UiTheme.GOLD if id == resident else UiTheme.TEXT)
	title.autowrap_mode = TextServer.AUTOWRAP_OFF
	title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	words.add_child(title)
	words.add_child(below)
	row.add_child(words)
	_fill(button, row, 10)
	return button


## A button for each number of days, and why one of them can't be pressed.
func _meals() -> void:
	var costs: Dictionary = food().ahead if resident == 0 else of(Town.quib(resident)).ahead
	var who := "all of them" if resident == 0 else str(Town.quib(resident).name)
	var title := UiTheme.title("Feed %s for" % who, UiTheme.BODY)
	title.autowrap_mode = TextServer.AUTOWRAP_OFF
	title.text_overrun_behavior = TextServer.OVERRUN_TRIM_ELLIPSIS
	_foot.add_child(title)
	var row := UiTheme.row(6)
	var fed := 0
	var dear := 0
	for days in DAYS:
		var cost := Money.to_sats(costs.get(str(days), "0"))
		if cost <= 0:
			fed = days
		elif cost > Town.has("berry") and dear == 0:
			dear = days
		row.add_child(_meal(days, cost))
	_foot.add_child(row)
	var why := ""
	if fed == DAYS[-1]:
		why = "There is enough food for %s already. More can't be given ahead." % _span(fed)
	elif fed > 0:
		why = "There is enough food for %s already." % _span(fed)
	if dear > 0:
		why += " You have %s %s, too little for %s." % [Money.show(Town.has("berry")), Town.name_of("berry"), _span(dear)]
	if why != "":
		_foot.add_child(UiTheme.label(why.strip_edges(), UiTheme.SMALL, UiTheme.WARN if dear > 0 else UiTheme.MUTED, true))


func _meal(days: int, cost: int) -> Button:
	var button := UiTheme.button("", "Primary", feed.bind("all" if resident == 0 else [resident], days))
	button.name = "days_%d" % days
	button.custom_minimum_size = Vector2(0, 58)
	button.size_flags_horizontal = SIZE_EXPAND_FILL
	button.disabled = cost <= 0 or cost > Town.has("berry")
	var color := UiTheme.MUTED if button.disabled else UiTheme.INK
	var column := UiTheme.column(0)
	column.alignment = BoxContainer.ALIGNMENT_CENTER
	column.add_child(UiTheme.title(_span(days), UiTheme.BODY, color, true))
	var price := UiTheme.label("Fed" if cost <= 0 else "%s %s" % [Money.show(cost), Town.name_of("berry")], 12, color, true)
	price.autowrap_mode = TextServer.AUTOWRAP_OFF
	column.add_child(price)
	_fill(button, column, 2)
	return button
