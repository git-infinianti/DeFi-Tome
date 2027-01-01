class_name RunesScreen
extends UiScreen
## Artisans that players fund, the runes that come of it, and goods that the artisans of all players buy.

const SEEN := "runes_seen"

var tab := "artisans"
var fund := RuneFund.new()
var runes := RuneSheet.new()
var _list := UiScroll.new(10)


func _init() -> void:
	super()
	title = "Runes"
	add_child(_list)
	for one: RefCounted in [fund, runes]:
		one.sheet_wanted.connect(func(sheet: UiSheet) -> void: sheet_wanted.emit(sheet))


func draw_state() -> void:
	UiTheme.clear(_list.body)
	if not RuneWords.state().has("sizes"):
		_list.body.add_child(UiTheme.label("The artisans are not here yet.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	var tabs := UiTheme.row(6)
	var wanted: Array = RuneWords.state().wanted
	for one: Array in [["artisans", "Artisans"], ["runes", "My runes"], ["wanted", "Goods wanted"]]:
		tabs.add_child(UiTheme.wide_button(one[1], "Chosen" if tab == one[0] else "Quiet", show_tab.bind(one[0])))
	_list.body.add_child(tabs)
	if tab == "wanted":
		_draw_wanted(wanted)
	elif Town.me().is_empty():
		_draw_kinds()
		_list.body.add_child(UiTheme.wide_button("Sign in to play", "Primary", func() -> void: Town.site.go("login")))
	elif tab == "runes":
		_draw_runes()
	else:
		_draw_artisans()
	_reveal.call_deferred()


func show_tab(next: String) -> void:
	tab = next
	_list.scroll_vertical = 0
	draw_state()


## Shows each rune that an artisan made once, the newest that the player has not seen.
func _reveal() -> void:
	if not is_inside_tree() or Town.me().is_empty():
		return
	var last := int(Town.recall(SEEN, 0))
	var fresh: Array = RuneWords.mine().last.filter(func(one: Dictionary) -> bool: return int(one.id) > last)
	if fresh.is_empty():
		return
	Town.remember(SEEN, fresh.map(func(one: Dictionary) -> int: return int(one.id)).max())
	sheet_wanted.emit(RuneReveal.new(fresh[0]))


# ---------- Artisans ----------

func _draw_artisans() -> void:
	var mine := RuneWords.mine()
	var purse := LodgeWords.panel(_list.body, "evr", "%s in town" % RuneWords.evr(Money.plain(Town.has("evr"))))
	purse.get_child(0).add_child(UiTheme.button("Bring more", "Quiet", func() -> void: Town.site.go("wharf")))
	purse.add_child(LodgeWords.small("Be an angel investor: fund one of your own quibs. It buys goods from other players with that and makes a rune, which makes a quib better at a job. The rune is yours to use or sell."))
	if mine.break != "":
		purse.add_child(LodgeWords.small(mine.break, UiTheme.WARN))
	for craft: Dictionary in mine.crafts:
		_draw_craft(craft)
	for one: Dictionary in mine.repairs:
		var panel := LodgeWords.panel(_list.body, "hammer", "%s repairs" % one.name)
		panel.add_child(RuneWords.row(one.rune, "%d%% that it goes well" % int(one.good) if not one.is_maker else "By the one that made it"))
		_time(panel, one)
	var artisans := LodgeWords.panel(_list.body, "workshop", "Your artisans")
	if mine.artisans.is_empty():
		artisans.add_child(LodgeWords.small("You have no grown quib in town. The town helper only gathers. Raise a quib in Quibloom and bring it here, or buy a rune on the notice board."))
	for about: Dictionary in mine.artisans:
		var quib := Town.quib(int(about.resident))
		if not quib.is_empty():
			_draw_artisan(artisans, about, quib)
	_draw_last(mine)


func _draw_artisan(into: Control, about: Dictionary, quib: Dictionary) -> void:
	var is_free: bool = quib.job == "" and quib.hold in ["", "pledged"]
	var start := UiTheme.button("Fund", "Primary", fund.ask_size.bind(quib))
	start.disabled = not is_free or RuneWords.mine().break != ""
	var skill := "%s, skill %d%s" % [about.rank, int(about.experience), "" if about.next == null else " of %d" % int(about.next)]
	into.add_child(LodgeWords.quib(quib, skill if is_free else "%s. %s" % [skill, quib.job_name], start))
	var price := "Repairs for others: %s" % ("no" if about.price == null else LodgeWords.coins(about.price))
	into.add_child(UiTheme.wide_button(price, "Quiet", fund.ask_price.bind(quib, about)))


func _draw_craft(craft: Dictionary) -> void:
	var panel := LodgeWords.panel(_list.body, "workshop", craft.size_name, UiTheme.GOLD)
	panel.add_child(LodgeWords.quib(_quib(craft), "Funded with %s" % RuneWords.evr(craft.funded)))
	if craft.status == "working":
		_time(panel, craft)
		return
	panel.add_child(LodgeWords.small("It still looks for these goods. Anybody can bring them, and you too."))
	_draw_wants(panel, craft)
	var row := UiTheme.row(6)
	var more := UiTheme.wide_button("Pay more", "Button", fund.ask_more.bind(craft))
	more.disabled = Town.has("evr") == 0
	row.add_child(more)
	row.add_child(UiTheme.wide_button("Call it off", "Quiet", fund.ask_call_off.bind(craft)))
	panel.add_child(row)


func _quib(one: Dictionary) -> Dictionary:
	var quib := Town.quib(int(one.get("resident", 0)))
	return quib if not quib.is_empty() else {"id": -1, "name": one.name, "form": one.form}


func _time(panel: Control, one: Dictionary) -> void:
	var time := LodgeWords.countdown(one.left, "Done in %s", "Waiting for a block of the network", UiTheme.GOLD)
	panel.add_child(time)
	panel.add_child(WatchBar.new(1.0 - time.part(one.lasts), UiTheme.GOLD))


func _draw_wants(panel: Control, craft: Dictionary) -> void:
	for good in Town.GOODS:
		if not craft.wants.has(good):
			continue
		var wants: Dictionary = craft.wants[good]
		var give := UiTheme.button("Bring", "Button", fund.ask_goods.bind(craft, good))
		give.disabled = Town.me().is_empty() or Town.has(good) == 0
		var row := LodgeWords.good(good, "%s for %s" % [Money.text(wants.missing), RuneWords.evr(wants.evr)], give)
		panel.add_child(row)


func _draw_last(mine: Dictionary) -> void:
	if mine.last.is_empty() and mine.last_repairs.is_empty():
		return
	var panel := LodgeWords.panel(_list.body, "scroll", "Made and repaired")
	for one: Dictionary in mine.last:
		panel.add_child(RuneWords.row(one.rune, "Made by %s, %s ago" % [one.name, _ago(one)], UiTheme.button("How?", "Quiet", _show_proof.bind(one, true)), 34.0))
	for one: Dictionary in mine.last_repairs:
		var words: Array = RuneWords.RESULTS[one.result]
		panel.add_child(RuneWords.row(one.rune, "%s. %s ago" % [words[0], _ago(one)], UiTheme.button("How?", "Quiet", _show_proof.bind(one, false)), 34.0))


func _ago(one: Dictionary) -> String:
	return Town.duration(maxf(1.0, float(one.ago) + Town.since()))


func _show_proof(one: Dictionary, is_craft: bool) -> void:
	var sheet := UiSheet.new("How it was drawn")
	if is_craft:
		sheet.body.add_child(LodgeWords.small("The chances when it began to work:"))
		sheet.body.add_child(RuneWords.odds(one.odds))
		sheet.body.add_child(LodgeWords.small(RuneWords.proof(one, "10000, goes through the chances from the left. The next 12 choose what it helps with.")))
	else:
		sheet.body.add_child(LodgeWords.small(RuneWords.proof(one, "100: below %d it is better than before, below %d it went well." % [int(one.better), int(one.good)])))
	sheet_wanted.emit(sheet)


# ---------- Runes ----------

func _draw_runes() -> void:
	var found: Array = RuneWords.mine().runes
	if found.is_empty():
		var empty := LodgeWords.panel(_list.body, "workshop", "You have no runes yet")
		empty.add_child(LodgeWords.small("Fund an artisan, or buy one from another player on the notice board of the market."))
		empty.add_child(UiTheme.wide_button("Go to the market", "Button", func() -> void: go.emit("market")))
	for one: Dictionary in found:
		var column := UiTheme.column(6)
		var right: Control = null
		if one.status != "here":
			right = LodgeWords.badge({"repair": "Repair", "leaving": "Leaving", "coming": "Coming"}.get(one.status, ""), UiTheme.MUTED)
		else:
			right = UiTheme.button("Open", "Button", runes.show_it.bind(one))
		var below: String = " ".join(one.does)
		if one.on != null:
			below += " Used by %s." % Town.quib(int(one.on)).get("name", "a quib of yours")
		elif one.offer != null:
			below += " For sale at %s." % RuneWords.money(one.offer.price, one.offer.money)
		column.add_child(RuneWords.row(one, below, right))
		column.add_child(RuneWords.bar(one))
		column.add_child(LodgeWords.small(RuneWords.hours(one)))
		_list.body.add_child(UiTheme.panel(column, RuneWords.COLORS[int(one.level)] if one.on != null else UiTheme.LINE))
	_draw_kinds()


func _draw_kinds() -> void:
	var panel := LodgeWords.panel(_list.body, "map", "What runes do")
	var kinds: Dictionary = RuneWords.state().kinds
	for kind: String in kinds:
		var row := UiTheme.row(8)
		row.add_child(UiTheme.sprite("rune_%s_2" % kind, 34))
		row.add_child(LodgeWords.two_lines(kinds[kind].name + " rune", kinds[kind].does[2]))
		panel.add_child(row)
	var levels: Array = RuneWords.state().levels
	var lines: Array[String] = []
	for one: Dictionary in levels:
		lines.append("%s %d%% for %d hours" % [one.name, int(one.boost), int(one.hours)])
	panel.add_child(LodgeWords.small("This is what rare ones do. The rarity decides how much a rune does, and how long it lasts: %s. The rarest do two things." % ", ".join(lines)))
	panel.add_child(LodgeWords.small("Runes have no effect in games with bets."))


# ---------- Goods wanted ----------

func _draw_wanted(wanted: Array) -> void:
	var others := wanted.filter(func(one: Dictionary) -> bool: return not one.is_mine)
	var panel := LodgeWords.panel(_list.body, "evr", "Artisans buy goods")
	panel.add_child(LodgeWords.small("They were funded by other players and pay with %s. You can move that to your wallet." % Town.name_of("evr") if others else
		"No artisan of another player needs anything right now."))
	for craft: Dictionary in others:
		var one := LodgeWords.panel(_list.body, craft.form, craft.name)
		one.add_child(LodgeWords.small("%s for player %d" % [craft.size_name, int(craft.player)]))
		_draw_wants(one, craft)
