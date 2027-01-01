class_name RuneSheet
extends RefCounted
## One rune of the player, and all that they can do with it.

signal sheet_wanted(sheet: UiSheet)


func show_it(rune: Dictionary) -> void:
	var sheet := UiSheet.new(rune.name)
	var top := UiTheme.row(12)
	top.add_child(UiTheme.sprite(RuneWords.sprite(rune), 84))
	var words := UiTheme.column(4)
	words.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	words.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	for line: String in rune.does:
		words.add_child(UiTheme.label(line))
	words.add_child(LodgeWords.small(RuneWords.hours(rune)))
	words.add_child(RuneWords.bar(rune))
	top.add_child(words)
	sheet.body.add_child(top)
	if rune.offer != null:
		sheet.body.add_child(UiTheme.line("scroll", "It is on the notice board for %s. Using it takes it down." % RuneWords.money(rune.offer.price, rune.offer.money)))
	if rune.on != null:
		var quib := Town.quib(int(rune.on))
		sheet.body.add_child(UiTheme.line("sun", "%s uses it." % quib.get("name", "A quib of yours")))
		var off := sheet.add_button("Take it off", "Primary", _do.bind("rune_off", {"rune": int(rune.id)}, "It is in your bag."))
		if quib.get("job", "") != "":
			off.disabled = true
			sheet.body.add_child(LodgeWords.small("You can take it off when the quib is done with its work."))
	else:
		if float(rune.left) > 0.0:
			sheet.add_button("Give it to a quib", "Primary", ask_quib.bind(rune))
		sheet.add_button("Sell it", "Button", func() -> void: ask_sell(rune))
		if float(rune.left) < float(rune.full):
			sheet.add_button("Repair it", "Button", ask_repair.bind(rune))
		if int(rune.level) < RuneWords.COLORS.size() - 1:
			sheet.add_button("Join it with another", "Button", ask_join.bind(rune))
		if rune.is_new:
			sheet.add_button("Move it to my wallet", "Button", func() -> void: Town.site.go("wharf"))
			sheet.body.add_child(LodgeWords.small("In a wallet it is an item of its own, which you can sell on the market of the site too. That works only while it was never used."))
	sheet_wanted.emit(sheet)


func _do(what: String, data: Dictionary, told: String) -> void:
	if (await Town.do(what, data)).has("done"):
		Sfx.play("light")
		Town.told.emit(told, true)


# ---------- Using it ----------

func ask_quib(rune: Dictionary) -> void:
	var sheet := UiSheet.new("Who should use it?", "It wears out while the quib does that job, and lasts as long as it is not needed.")
	var count := 0
	for quib: Dictionary in Town.quibs(true):
		var about := RuneWords.artisan(int(quib.id))
		if about.is_empty():
			continue
		count += 1
		var has := RuneWords.worn_by(int(quib.id))
		var free := int(about.places) - has.size()
		var give := UiTheme.button("Give", "Button", func() -> void:
			sheet.close()
			_do("rune_on", {"rune": int(rune.id), "resident": int(quib.id)}, "%s has it now." % quib.name))
		give.disabled = free < 1
		sheet.body.add_child(LodgeWords.quib(quib, "Room for %d more" % free if free > 0 else "Has no room for another", give))
	if count == 0:
		sheet.body.add_child(LodgeWords.small("No grown quib of yours is free right now. The town helper can't use runes."))
	sheet_wanted.emit(sheet)


# ---------- Selling it ----------

func ask_sell(rune: Dictionary) -> void:
	var thing := {"what": "rune", "rune": int(rune.id)}
	var sheet := UiSheet.new("Sell it for what?", "It goes on the notice board, and stays yours until somebody buys it. There is no fee.")
	for unit: String in ["evr", "coin"]:
		var button := sheet.add_button("For %s" % Town.name_of(unit), "Button", func() -> void: _ask_price(thing, rune, unit))
		if unit == "evr" and RuneWords.mine().get("owes", false):
			button.disabled = true
			sheet.body.add_child(LodgeWords.small("You have a loan, and what you sell has to pay it back first. So only %s for now." % Town.name_of("coin")))
	sheet_wanted.emit(sheet)


func _ask_price(thing: Dictionary, rune: Dictionary, unit: String) -> void:
	var sheet := AmountSheet.new("Your price in %s" % Town.name_of(unit), "For the %s." % rune.name, 1, 21000000000 * Money.SATS, false)
	sheet.chosen.connect(func(sats: int) -> void:
		var offer := thing.duplicate()
		offer.merge({"price": Money.plain(sats), "money": unit})
		if (await Town.do("board_offer", offer)).has("offer"):
			Sfx.play("chip")
			Town.told.emit("It is on the board for %s." % RuneWords.money(Money.plain(sats), unit), true))
	sheet_wanted.emit(sheet)


# ---------- Repairs ----------

func ask_repair(rune: Dictionary) -> void:
	var look: Dictionary = await Town.do("rune_look", {"rune": int(rune.id)})
	if not look.has("artisans"):
		return
	var sheet := UiSheet.new("Who should repair it?")
	if look.why_not != "":
		sheet.body.add_child(UiTheme.label(look.why_not))
		sheet_wanted.emit(sheet)
		return
	sheet.body.add_child(LodgeWords.small("It takes %s, and these goods:" % Town.duration(look.lasts)))
	sheet.body.add_child(RuneWords.goods(look.goods))
	var is_enough := RuneWords.has_goods(look.goods)
	if not is_enough:
		sheet.body.add_child(LodgeWords.small("You don't have all of that.", UiTheme.WARN))
	for one: Dictionary in look.artisans:
		var column := UiTheme.column(4)
		var price := "Yours" if one.is_mine else LodgeWords.coins(one.price)
		var take := UiTheme.button("Choose", "Primary" if one.is_maker else "Button", func() -> void:
			sheet.close()
			_repair(rune, one))
		take.disabled = not is_enough or Town.has("coin") < Money.to_sats(one.price)
		var quib := Town.quib(int(one.resident)) if one.is_mine else {"id": -int(one.resident), "name": one.name, "form": one.form}
		column.add_child(LodgeWords.quib(quib if not quib.is_empty() else one, "%s. %s" % [one.rank, price], take))
		if one.is_maker:
			column.add_child(LodgeWords.small("It made this rune, so it always repairs it well. With a chance of %d%% it makes it better by accident." % int(one.better), UiTheme.GOLD))
		else:
			column.add_child(LodgeWords.small("%d%% that it goes well" % int(one.good), UiTheme.TIDE if int(one.good) >= 75 else UiTheme.WARN))
		sheet.body.add_child(UiTheme.panel(column))
	if look.artisans.is_empty():
		sheet.body.add_child(LodgeWords.small("No artisan is free for it right now. Quibs of other players repair only when their owner offers that."))
	sheet.body.add_child(LodgeWords.small("Every repair makes a rune last a little less: by %d%% of a new one when its maker does it, by %d%% when another does it well, and by %d%% when it goes badly. Then it also gets only half of what is missing." % [
		100 - int(look.after.maker), 100 - int(look.after.good), 100 - int(look.after.poor)]))
	sheet_wanted.emit(sheet)


func _repair(rune: Dictionary, one: Dictionary) -> void:
	_do("rune_repair", {"rune": int(rune.id), "resident": int(one.resident), "most": one.price}, "%s is at work on it." % one.name)


# ---------- Joining two ----------

func ask_join(rune: Dictionary) -> void:
	var others := RuneWords.all(true).filter(func(one: Dictionary) -> bool: return one.level == rune.level and one.id != rune.id)
	var next: Dictionary = RuneWords.state().levels[int(rune.level) + 1]
	var sheet := UiSheet.new("Join it with which one?", "Two %s runes become one that is %s. It does what this one does, with %d%%. How long it lasts goes by how worn the two are. Both are gone then." % [
		str(rune.rarity).to_lower(), str(next.name).to_lower(), int(next.boost)])
	if others.is_empty():
		sheet.body.add_child(LodgeWords.small("You have no other %s rune that is free." % str(rune.rarity).to_lower(), UiTheme.WARN))
		sheet_wanted.emit(sheet)
		return
	var look: Dictionary = await Town.do("rune_look", {"rune": int(rune.id)})
	if not look.has("join"):
		return
	sheet.body.add_child(RuneWords.goods(look.join))
	var is_enough := RuneWords.has_goods(look.join)
	for one: Dictionary in others:
		var take := UiTheme.button("Join", "Button", func() -> void:
			sheet.close()
			_join(rune, one))
		take.disabled = not is_enough
		sheet.body.add_child(RuneWords.row(one, RuneWords.hours(one), take))
	sheet_wanted.emit(sheet)


func _join(rune: Dictionary, one: Dictionary) -> void:
	var sheet := UiSheet.new("Join them?", "The %s and the %s are gone then. This can't be undone." % [rune.name, one.name])
	sheet.add_button("Join them", "Primary", func() -> void:
		var got: Dictionary = await Town.do("rune_join", {"rune": int(rune.id), "other": int(one.id)})
		if got.has("rune"):
			Sfx.play("win")
			Town.told.emit("You have a %s now." % got.rune.name, true))
	sheet_wanted.emit(sheet)
