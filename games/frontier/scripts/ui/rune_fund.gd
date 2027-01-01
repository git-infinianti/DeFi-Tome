class_name RuneFund
extends RefCounted
## Everything about artisans that asks the player something: funding one, adding more, bringing goods.

signal sheet_wanted(sheet: UiSheet)


func ask_size(quib: Dictionary) -> void:
	var about := RuneWords.artisan(int(quib.id))
	var sheet := UiSheet.new("How grand a rune?", "%s buys goods from other players with your %s, and makes a rune of them for you. Which one comes out is a draw. These are the chances with its skill." % [
		quib.name, Town.name_of("evr")])
	for size: Dictionary in RuneWords.state().sizes:
		var column := UiTheme.column(6)
		column.add_child(LodgeWords.fact(size.name, "%d hours" % int(size.hours), UiTheme.GOLD))
		column.add_child(RuneWords.odds(about.odds[size.key]))
		var needs := RuneWords.goods(size.needs)
		column.add_child(needs)
		var hint := "From %s." % RuneWords.evr(size.least)
		if size.last != null:
			hint += " Others lately paid about %s." % RuneWords.evr(size.last)
		column.add_child(LodgeWords.small(hint))
		var choose := UiTheme.wide_button("Fund a %s" % str(size.name).to_lower(), "Primary", func() -> void:
			sheet.close()
			_ask_evr(quib, size))
		choose.disabled = Town.has("evr") < Money.to_sats(size.least)
		column.add_child(choose)
		sheet.body.add_child(UiTheme.panel(column))
	if Town.has("evr") < Money.to_sats(RuneWords.state().sizes[0].least):
		sheet.body.add_child(LodgeWords.small("You have %s in town. Bring some from your wallet first." % RuneWords.evr(Money.plain(Town.has("evr"))), UiTheme.WARN))
		sheet.add_button("Go to the wharf", "Button", func() -> void: Town.site.go("wharf"))
	sheet_wanted.emit(sheet)


func _ask_evr(quib: Dictionary, size: Dictionary) -> void:
	var sheet := AmountSheet.new("How much %s?" % Town.name_of("evr"), "At least %s. It offers all of it for the goods, so with more they come faster. More does not change the chances." % Money.text(size.least),
		Money.to_sats(size.least), Town.has("evr"))
	sheet.chosen.connect(_confirm.bind(quib, size))
	sheet_wanted.emit(sheet)


func _confirm(sats: int, quib: Dictionary, size: Dictionary) -> void:
	var evr := RuneWords.evr(Money.plain(sats))
	var sheet := UiSheet.new("Be its angel investor?")
	sheet.body.add_child(UiTheme.line("evr", "%s goes to whoever brings the goods. It is spent then. Until it has them all you can call it off, and what is left comes back." % evr))
	sheet.body.add_child(UiTheme.line("workshop", "Then %s works for %d hours. You get the rune, whatever it is. Most are plain ones, and nobody promises that one sells for what you paid." % [quib.name, int(size.hours)]))
	sheet.body.add_child(RuneWords.odds(RuneWords.artisan(int(quib.id)).odds[size.key]))
	sheet.add_button("Fund it with %s" % evr, "Primary", func() -> void:
		var got: Dictionary = await Town.do("rune_fund", {"resident": int(quib.id), "size": size.key, "evr": Money.plain(sats)})
		if got.has("craft"):
			Sfx.play("chip")
			Town.told.emit("%s is looking for goods now." % quib.name, true))
	sheet_wanted.emit(sheet)


func ask_more(craft: Dictionary) -> void:
	var sheet := AmountSheet.new("Add how much %s?" % Town.name_of("evr"), "It raises what %s pays for the goods that it still needs." % craft.name, 1, Town.has("evr"))
	sheet.chosen.connect(func(sats: int) -> void:
		if (await Town.do("rune_add", {"craft": int(craft.id), "evr": Money.plain(sats)})).has("done"):
			Sfx.play("chip")
			Town.told.emit("It pays more now.", true))
	sheet_wanted.emit(sheet)


func ask_call_off(craft: Dictionary) -> void:
	var sheet := UiSheet.new("Call it off?", "You get the goods that it bought already, and the %s that it did not spend." % Town.name_of("evr"))
	sheet.add_button("Call it off", "Primary", func() -> void:
		if (await Town.do("rune_call_off", {"craft": int(craft.id)})).has("done"):
			Town.told.emit("Everything that was left is yours again.", true))
	sheet.add_button("Let it go on", "Quiet")
	sheet_wanted.emit(sheet)


func ask_goods(craft: Dictionary, good: String) -> void:
	var wants: Dictionary = craft.wants[good]
	var missing := Money.to_sats(wants.missing)
	var sheet := AmountSheet.new("How much %s?" % Town.name_of(good), "It pays %s for all %s that it needs, and a part of that for less." % [RuneWords.evr(wants.evr), Money.text(wants.missing)],
		1, mini(missing, Town.has(good)))
	sheet.chosen.connect(func(sats: int) -> void:
		var gets := MarketMath.part(Money.to_sats(wants.evr), sats, missing)
		var ask := UiSheet.new("Hand it over?", "You give %s %s and get %s." % [Money.show(sats), Town.name_of(good), RuneWords.evr(Money.plain(gets))])
		ask.add_button("Hand it over", "Primary", deliver.bind(craft, good, sats, gets))
		sheet_wanted.emit(ask))
	sheet_wanted.emit(sheet)


func deliver(craft: Dictionary, good: String, sats: int, gets: int) -> void:
	var data := {"craft": int(craft.id), "good": good, "amount": Money.plain(sats)}
	if gets > 0:
		data["least"] = Money.plain(gets)
	var got: Dictionary = await Town.do("rune_deliver", data)
	if got.has("evr"):
		Sfx.play("chip")
		Town.told.emit("You got %s.%s" % [RuneWords.evr(got.evr), " That was all it needed, and it began to work." if got.started else ""], true)


## What an artisan asks for repairs of other players' runes.
func ask_price(quib: Dictionary, about: Dictionary) -> void:
	var sheet := UiSheet.new("Repair for others?", "Other players can then let %s repair their runes. They bring the goods and pay you for the work. It learns something each time." % quib.name)
	sheet.add_button("Set a price" if about.price == null else "Change the price", "Primary", func() -> void:
		var typed := AmountSheet.new("Your price in %s" % Town.name_of("coin"), "For one repair.", 1, 21000000000 * Money.SATS, false)
		typed.chosen.connect(func(sats: int) -> void: _set_price(quib, Money.plain(sats)))
		sheet_wanted.emit(typed))
	if about.price != null:
		sheet.add_button("Not for others any more", "Button", _set_price.bind(quib, ""))
	sheet_wanted.emit(sheet)


func _set_price(quib: Dictionary, price: String) -> void:
	if (await Town.do("rune_price", {"resident": int(quib.id), "price": price})).has("done"):
		Town.told.emit("%s repairs for %s now." % [quib.name, LodgeWords.coins(price)] if price != "" else "%s only works for you now." % quib.name, true)
