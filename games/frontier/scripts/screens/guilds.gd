class_name GuildsScreen
extends UiScreen
## The war for the regions, the player's guild, the council of the town and what happened before.

const TABS := {"war": "War", "guild": "Guild", "council": "Council", "hall": "Hall", "past": "Past"}

var tab := "war"
var _tabs := UiTheme.row(6)
var _list := UiScroll.new()


func _init() -> void:
	super()
	title = "Guilds"
	add_child(UiTheme.margin(_tabs, 12, 8))
	add_child(_list)


## Called at first and whenever Town.state is new.
func draw_state() -> void:
	var guilds: Dictionary = Town.state.get("guilds", {})
	UiTheme.clear(_tabs)
	for key: String in TABS:
		var text: String = TABS[key]
		if key == "guild" and guilds.get("mine") is Dictionary and guilds.mine.requests.size():
			text += " (%d)" % guilds.mine.requests.size()
		var button := UiTheme.button(text, "Chosen" if key == tab else "Quiet", open_tab.bind(key))
		button.size_flags_horizontal = SIZE_EXPAND_FILL
		_tabs.add_child(button)
	UiTheme.clear(_list.body)
	if guilds.is_empty():
		_add(UiTheme.label("There are no guilds in this town yet.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	match tab:
		"war": _draw_war(guilds)
		"guild": _draw_guild(guilds)
		"council": _draw_council(guilds)
		"hall": _draw_hall(Town.state.get("taxes"))
		"past": _draw_past(guilds)


func open_tab(key: String) -> void:
	tab = key
	_list.scroll_vertical = 0
	draw_state()


func _add(what: Control) -> void:
	_list.body.add_child(what)


## Does something and says so when it worked.
func _do(what: String, data := {}, text := "", sound := "chip") -> Dictionary:
	var result: Dictionary = await Town.do(what, data)
	if result.has("done") and text != "":
		Sfx.play(sound)
		Town.told.emit(text, true)
	return result


# ---------- The war ----------
func _draw_war(guilds: Dictionary) -> void:
	var war: Dictionary = guilds.war
	var head := UiTheme.row(8)
	head.add_child(UiTheme.title("Round %d" % int(war.round), 19))
	var clock := Countdown.new(war.left, "Ends in %s", "Being counted", UiTheme.BODY, UiTheme.GOLD)
	clock.size_flags_vertical = SIZE_SHRINK_CENTER
	head.add_child(clock)
	_add(head)
	if Money.to_sats(guilds.to_collect) > 0:
		_add(UiTheme.panel(GuildLook.entry(UiTheme.sprite("chest", 36), GuildLook.coins(guilds.to_collect), "Paid by regions that your banners won.",
			UiTheme.button("Collect", "Primary", _collect)), UiTheme.GOLD, Color("3a2f35")))
	var map := GuildMap.new(guilds.regions)
	map.picked.connect(open_region)
	_add(UiTheme.panel(map, UiTheme.LINE_UP))
	((map.get_parent() as PanelContainer).get_theme_stylebox("panel") as StyleBoxFlat).set_content_margin_all(1)
	_add(UiTheme.label("Tap a region to see who is winning it.", UiTheme.SMALL, UiTheme.MUTED, true))
	if not guilds.mine is Dictionary:
		_add(UiTheme.panel(GuildLook.entry(UiTheme.sprite("flag", 36), "You have no guild yet", "Join one to win regions together.",
			UiTheme.button("Find one", "Primary", open_tab.bind("guild"))), UiTheme.LINE_UP))
	if guilds.banners.size():
		_add(GuildLook.heading("Your banners"))
		var column := UiTheme.column(10)
		for one: Dictionary in guilds.banners:
			var row := GuildLook.entry(GuildLook.crest(one.guild, 32), "%s in %s" % [GuildLook.coins(one.coins), one.name], "")
			row.get_child(1).add_child(Countdown.new(one.left, "All of it is back in %s", "Coming back now"))
			column.add_child(row)
		_add(UiTheme.panel(column))
	_add(GuildLook.heading("How it works"))
	var steps := UiTheme.column(10)
	steps.add_child(UiTheme.line("coin", "Every trade, loan and failed expedition leaves a small fee. Each region collects one kind."))
	steps.add_child(UiTheme.line("banner", "Members lock coins in a region: a banner. The strongest guild holds the region in the next round and gets its fees."))
	steps.add_child(UiTheme.line("lock", "Nobody loses a banner. A day after the round every coin comes back, whether you won or not."))
	steps.add_child(UiTheme.line("chest", GuildRegionSheet.share_line(guilds)))
	_add(UiTheme.panel(steps))


func open_region(key: String) -> void:
	var guilds: Dictionary = Town.state.guilds
	for region: Dictionary in guilds.regions:
		if region.key == key:
			var sheet := GuildRegionSheet.new(region, guilds)
			sheet.plant.connect(_plant)
			sheet.find_guild.connect(open_tab.bind("guild"))
			sheet_wanted.emit(sheet)


func _plant(region: Dictionary, from_treasury: bool) -> void:
	var guilds: Dictionary = Town.state.guilds
	var most := Money.to_sats(guilds.mine.treasury) if from_treasury else Town.has("coin")
	var text := "How many %s? They are locked for %s and then come back in full, %s. You can add more, but not take them back sooner." % [
		Town.name_of("coin"), Town.duration(maxf(0.0, float(guilds.war.back) - Town.since())), "to the treasury" if from_treasury else "to you"]
	var sheet := AmountSheet.new("Banner for " + region.name, text, Money.to_sats(guilds.least), most)
	sheet.chosen.connect(func(sats: int) -> void:
		_do("banner", {"region": region.key, "coins": Money.plain(sats), "from_treasury": from_treasury},
			"Your banner flies in %s." % region.name, "win"))
	sheet_wanted.emit(sheet)


func _collect() -> void:
	var result: Dictionary = await _do("guild_collect")
	if result.has("coins"):
		Sfx.play("win")
		Town.told.emit("%s are yours." % GuildLook.coins(result.coins), true)


# ---------- Guilds ----------
func _draw_guild(guilds: Dictionary) -> void:
	if guilds.mine is Dictionary:
		_draw_mine(guilds, guilds.mine)
		_add(GuildLook.heading("All guilds"))
	else:
		_add(UiTheme.label("A guild is a team of up to %d players. Together they hold regions of the town and share what those bring." % int(guilds.most_members)))
		if Town.me().is_empty():
			_add(UiTheme.wide_button("Sign in to join", "Primary", func() -> void: Town.site.go("login")))
		else:
			_add(UiTheme.wide_button("Found a guild for %s" % GuildLook.coins(guilds.price), "Button", _found.bind(guilds.price)))
		_add(GuildLook.heading("Guilds to join"))
	if guilds.guilds.is_empty():
		_add(GuildLook.note("There are none yet. Be the first."))
	for one: Dictionary in guilds.guilds:
		_add(UiTheme.panel(_guild_row(one, guilds)))


func _guild_row(one: Dictionary, guilds: Dictionary) -> Control:
	var text := "%d of %d members, power %s" % [int(one.members), int(guilds.most_members), GuildLook.power(one.power)]
	if one.holds.size():
		text += "\nHolds " + ", ".join(PackedStringArray(one.holds))
	var right: Control = null
	if not guilds.mine is Dictionary and not Town.me().is_empty():
		if one.asked:
			right = UiTheme.button("Take back", "Quiet", _do.bind("guild_withdraw", {"guild": one.id}, "You no longer ask to join."))
		elif one.is_full:
			right = UiTheme.word("Full", UiTheme.SMALL, UiTheme.MUTED)
		else:
			right = UiTheme.button("Join" if one.is_open else "Ask", "Primary", _join.bind(one))
	if one.asked:
		text += "\nYou asked. The leader decides."
	return GuildLook.entry(GuildLook.crest(one, 42), one.name, text, right)


func _join(one: Dictionary) -> void:
	var result: Dictionary = await _do("guild_join", {"guild": one.id})
	if result.has("joined"):
		Sfx.play("win")
		Town.told.emit("Welcome to %s." % one.name, true)
	elif result.has("asked"):
		Town.told.emit("You asked %s. Its leader decides." % one.name, true)


func _found(price: String) -> void:
	if Town.has("coin") < Money.to_sats(price):
		Town.told.emit("Founding a guild costs %s." % GuildLook.coins(price), false)
		return
	var sheet := GuildFoundSheet.new(price)
	sheet.chosen.connect(func(called: String, crest: int) -> void:
		_do("guild_found", {"name": called, "crest": crest}, "%s is founded. You lead it." % called, "big"))
	sheet_wanted.emit(sheet)


func _draw_mine(guilds: Dictionary, mine: Dictionary) -> void:
	var column := UiTheme.column(10)
	column.add_child(GuildLook.entry(GuildLook.crest(mine, 64), mine.name, "%d of %d members. %s" % [
		mine.members.size(), int(guilds.most_members), "You lead it." if mine.is_leader else "Anybody can join." if mine.is_open else "The leader lets people in."],
		null, GuildLook.colour(mine).lightened(0.3)))
	(column.get_child(0).get_child(1).get_child(0) as Label).add_theme_font_size_override("font_size", 21)
	column.add_child(UiTheme.line("chest", "Treasury", UiTheme.word(GuildLook.coins(mine.treasury), UiTheme.BODY, UiTheme.GOLD, true)))
	column.add_child(UiTheme.line("shield", "Strength from quibs on guard", UiTheme.word(
		"+%s%%" % Money.show(roundi(float(mine.bonus) * 10.0) * 10000000), UiTheme.BODY, UiTheme.TIDE, true)))
	column.add_child(GuildLook.note("The treasury can only be used for banners of the guild. The leader can't take it."))
	if mine.is_leader:
		column.add_child(UiTheme.wide_button("Open to all. Tap to let people in yourself" if mine.is_open else "People have to ask. Tap to open to all", "Quiet",
			_do.bind("guild_open", {"open": not mine.is_open}, "People have to ask now." if mine.is_open else "Anybody can join now.")))
	column.add_child(UiTheme.wide_button("Badge of the guild", "Quiet", func() -> void: Town.site.go("guild")))
	_add(UiTheme.panel(column, GuildLook.colour(mine)))
	if mine.requests.size():
		_add(GuildLook.heading("They want to join"))
		for one: Dictionary in mine.requests:
			var asks := UiTheme.column(8)
			asks.add_child(GuildLook.entry(_face(one, 40), one.name, "Power %s" % GuildLook.power(one.power)))
			var buttons := UiTheme.row()
			buttons.add_child(UiTheme.wide_button("No", "Quiet", _do.bind("guild_answer", {"request": one.id, "yes": false}, "Sent away.")))
			buttons.add_child(UiTheme.wide_button("Let them in", "Primary", _do.bind("guild_answer", {"request": one.id, "yes": true}, "They are in.", "win")))
			asks.add_child(buttons)
			_add(UiTheme.panel(asks, UiTheme.GOLD))
	_add(GuildLook.heading("Members"))
	_add(GuildLook.note("Everybody is shown by their strongest quib."))
	var members := UiTheme.column(12)
	for one: Dictionary in mine.members:
		members.add_child(_member_row(one, mine))
	_add(UiTheme.panel(members))
	_add(UiTheme.wide_button("Leave the guild", "Quiet", _leave.bind(guilds, mine)))


func _face(one: Dictionary, px: float) -> TextureRect:
	return UiTheme.picture(Town.picture(one.quib), px)


func _member_row(one: Dictionary, mine: Dictionary) -> Control:
	var text := "Power %s" % GuildLook.power(one.power)
	if float(one.guard) > 0.0:
		text += ", %s on guard" % GuildLook.power(one.guard)
	if Money.to_sats(one.banners) > 0:
		text += "\n%s in banners" % GuildLook.coins(one.banners)
	var right: Control = null
	if mine.is_leader and not one.is_me:
		right = UiTheme.button("Manage", "Quiet", _manage.bind(one))
	elif one.is_leader:
		right = UiTheme.sprite("crown", 26)
	return GuildLook.entry(_face(one, 40), one.name + (" (you)" if one.is_me else ""), text, right, UiTheme.GOLD if one.is_me else UiTheme.TEXT)


func _manage(one: Dictionary) -> void:
	var sheet := UiSheet.new(one.name, "There is one leader. If you hand it over, you become a normal member.")
	sheet.add_button("Make them the leader", "Button", _do.bind("guild_promote", {"member": one.id}, "They lead the guild now."))
	sheet.body.add_child(GuildLook.note("Whoever is sent away keeps their banners, and what those have won. They can only come back if you let them in."))
	sheet.add_button("Send them away", "Quiet", _do.bind("guild_kick", {"member": one.id}, "They are no longer in your guild."))
	sheet_wanted.emit(sheet)


func _leave(_guilds: Dictionary, mine: Dictionary) -> void:
	var text := "Your banners stay where they are until their time is over. Then all of your coins come back, and you still get your part of what they won."
	if mine.members.size() == 1:
		text += " You are the last one here, so the guild ends and its treasury goes to the chest of the town."
	elif mine.is_leader:
		text += " Whoever has been here longest leads after you."
	var sheet := UiSheet.new("Leave %s?" % mine.name, text)
	sheet.add_button("Leave", "Primary", _do.bind("guild_leave", {}, "You left the guild."))
	sheet.add_button("Stay", "Quiet")
	sheet_wanted.emit(sheet)


# ---------- The council ----------
func _draw_council(guilds: Dictionary) -> void:
	var council: Dictionary = guilds.council
	var head := UiTheme.row(8)
	head.add_child(UiTheme.title("Which stall deserves a bonus?", 19))
	_add(head)
	_add(Countdown.new(council.left, "Counted in %s", "Being counted", UiTheme.BODY, UiTheme.GOLD))
	_add(UiTheme.label("Each week the chest of the town gives about %s to the people who stock the stalls. The votes decide which stall gets how much." %
		GuildLook.coins(council.budget)))
	for good: String in Town.GOODS:
		_add(_stall_row(good, council))
	if not Town.me().is_empty():
		if float(council.power) > 0.0:
			_add(UiTheme.line("shield", "Your vote weighs %s, the power of your quibs on guard." % GuildLook.power(council.power)))
		else:
			_add(UiTheme.panel(GuildLook.entry(UiTheme.sprite("shield", 36), "Your vote weighs nothing yet",
				"Only quibs on guard count, because they protect the town.", UiTheme.button("Tower", "Button", go.emit.bind("watch"))), UiTheme.LINE_UP))
	_add(GuildLook.note("Votes are weighed when the week ends, and everybody has one. You can change it until then. Each week starts anew."))
	if council.last is Dictionary:
		_add(GuildLook.heading("Last week"))
		var column := UiTheme.column(8)
		for good: String in Town.GOODS:
			column.add_child(UiTheme.line(good, Town.name_of(good) + " stall", UiTheme.word(GuildLook.coins(council.last[good]), UiTheme.BODY, UiTheme.GOLD, true)))
		_add(UiTheme.panel(column))


func _stall_row(good: String, council: Dictionary) -> Control:
	var is_mine: bool = council.mine == good
	var column := UiTheme.column(6)
	var right: Control = null
	if is_mine:
		right = UiTheme.word("Your vote", UiTheme.SMALL, UiTheme.GOLD, true)
	elif not Town.me().is_empty():
		right = UiTheme.button("Vote", "Button", _do.bind("vote", {"good": good}, "You voted for the %s stall." % Town.name_of(good).to_lower()))
	var part := float(council.votes[good].percent)
	column.add_child(GuildLook.entry(UiTheme.sprite("stall_" + good, 44), Town.name_of(good) + " stall", "%d%% of the votes" % floori(part), right))
	column.add_child(GuildBar.new(part / 100.0, UiTheme.GOLD if is_mine else UiTheme.LINE_UP))
	return UiTheme.panel(column, UiTheme.GOLD if is_mine else UiTheme.LINE)


# ---------- The town hall: taxes, the budget and public works ----------
const WORK_SPRITES := {"roads": "cart", "seawall": "shutters"}
const WORK_SAYS := {"roads": "%d%% more of every haul", "seawall": "%d%% less damage from storms"}


func _draw_hall(taxes: Variant) -> void:
	if not taxes is Dictionary:
		_add(UiTheme.label("This town has no taxes and no town budget.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	_add(UiTheme.title("What do taxes pay for?", 19))
	_add(Countdown.new(taxes.round.left, "The budget is counted in %s", "Being counted", UiTheme.BODY, UiTheme.GOLD))
	var rates := UiTheme.column(6)
	rates.add_child(UiTheme.line("coin", "Sales tax on each trade", UiTheme.word("%s%%" % taxes.sales_tax, UiTheme.BODY, UiTheme.GOLD, true)))
	rates.add_child(UiTheme.line("shield", "Income tax on wages, pay and rent", UiTheme.word("%s%%" % taxes.income_tax, UiTheme.BODY, UiTheme.GOLD, true)))
	rates.add_child(UiTheme.line("chest", "In the treasury this round", UiTheme.word(GuildLook.coins(taxes.treasury), UiTheme.BODY, UiTheme.GOLD, true)))
	_add(UiTheme.panel(rates))
	_add(GuildLook.heading("Where the treasury goes"))
	var lines := UiTheme.column(6)
	for pair: Array in taxes.lines:
		var key: String = pair[0]
		var part := str(taxes.split[key]).to_float()
		var has: String = "" if key == "reserve" else "  ·  has " + GuildLook.coins(taxes.funds[key])
		lines.add_child(GuildLook.entry(UiTheme.sprite(_line_sprite(key), 30), pair[1], "%s%%%s" % [String.num(part, 1).trim_suffix(".0"), has]))
		lines.add_child(GuildBar.new(part / 100.0, UiTheme.LINE_UP))
	_add(UiTheme.panel(lines))
	_add(GuildLook.heading("Public works"))
	var works := UiTheme.column(8)
	for key: String in taxes.works:
		var work: Dictionary = taxes.works[key]
		var says: String = (WORK_SAYS[key] % int(work.percent)) if int(work.level) > 0 else "Not built yet"
		var next: String = ("Next level: %s" % GuildLook.coins(work.next)) if work.next != null else "At its highest level"
		var name: String = "Roads" if key == "roads" else "Sea wall"
		works.add_child(GuildLook.entry(UiTheme.sprite(WORK_SPRITES[key], 36), "%s, level %d of %d" % [name, int(work.level), int(work.most)],
			"%s\n%s. Upkeep %s a round." % [says, next, GuildLook.coins(work.upkeep)]))
	_add(UiTheme.panel(works))
	if taxes.mine is Dictionary:
		var mine: Dictionary = taxes.mine
		if Money.to_sats(mine.weight) > 0:
			_add(UiTheme.line("star", "Your vote weighs %s of taxes, %s%% of all." % [GuildLook.coins(mine.weight), mine.share]))
		else:
			_add(UiTheme.label("Your vote weighs nothing yet. It weighs what you paid in taxes during the last %d rounds." % int(taxes.vote_rounds),
				UiTheme.SMALL, UiTheme.MUTED))
		_add(UiTheme.wide_button("Change your vote" if mine.vote is Dictionary else "Vote on the budget", "Primary", _open_vote.bind(taxes)))
	_add(GuildLook.note("A vote counts by the taxes that its player paid, so more accounts don't weigh more. Tax rates are the middle of the votes. "
		+ "With fewer than %d voters everything stays as it is. The chest is the town's own bank: the budget can never take from it." % int(taxes.least_voters)))
	if taxes.last is Dictionary:
		_add(GuildLook.heading("Last round"))
		var column := UiTheme.column(6)
		for pair: Array in taxes.lines:
			column.add_child(UiTheme.line(_line_sprite(pair[0]), pair[1], UiTheme.word(GuildLook.coins(taxes.last.spent[pair[0]]), UiTheme.BODY, UiTheme.GOLD, true)))
		_add(UiTheme.panel(column))


func _line_sprite(key: String) -> String:
	return {"buyback": "granary", "repairs": "hammer", "guards": "shield", "roads": "cart", "seawall": "shutters", "relief": "storm", "reserve": "chest"}.get(key, "coin")


func _open_vote(taxes: Dictionary) -> void:
	var sheet := HallSheet.new(taxes)
	sheet.voted.connect(func(body: Dictionary) -> void: _do("budget_vote", body, "You voted on the budget."))
	sheet_wanted.emit(sheet)


# ---------- Past rounds ----------
func _draw_past(guilds: Dictionary) -> void:
	if guilds.past.is_empty():
		_add(UiTheme.label("The first round is not over yet. Its winners will be here.", UiTheme.BODY, UiTheme.MUTED, true))
	for war: Dictionary in guilds.past:
		var head := UiTheme.row(8)
		head.add_child(GuildLook.heading("Round %d" % int(war.round)))
		var ago := UiTheme.word("%s ago" % Town.duration(float(war.ago) + Town.since()), UiTheme.SMALL, UiTheme.MUTED)
		ago.size_flags_vertical = SIZE_SHRINK_CENTER
		head.add_child(ago)
		_add(head)
		var column := UiTheme.column(10)
		for one: Dictionary in war.regions:
			var won: String = "Won by " + one.winner.name if one.winner is Dictionary else "Won by nobody"
			var paid := ""
			if Money.to_sats(one.paid) > 0:
				paid = "\n%s to %s" % [GuildLook.coins(one.paid), one.holder.name if one.holder is Dictionary else "the chest of the town"]
			column.add_child(GuildLook.entry(UiTheme.sprite(GuildLook.SPRITES[one.key], 32), one.name, won + paid,
				GuildLook.crest(one.winner, 32) if one.winner is Dictionary else null))
		_add(UiTheme.panel(column))
	if guilds.past.size():
		_add(GuildLook.note("Who wins a round holds the region in the next one. The fees go to whoever held it in that round."))
