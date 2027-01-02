extends "res://tests/checks_base.gd"
## Food for quibs and repairs of buildings, and towns that know neither.


func _open(sheet: UiSheet) -> UiSheet:
	main.show_sheet(sheet)
	await frames(3)
	return sheet


func _asked() -> Dictionary:
	return site.asked.filter(func(one: Dictionary) -> bool: return one.what == "act")[-1].body


## The site feeds: whoever gets food is not hungry any more.
func _feeds(body: Dictionary) -> Dictionary:
	var fed := 0
	for id: String in site.state.upkeep.quibs:
		if body.residents is String or id in body.residents.map(func(one: int) -> String: return str(one)):
			fed += 1
			site.state.upkeep.quibs[id].merge({"is_hungry": false, "left": body.days * 86400, "ahead": {"1": "0", "3": "282.6", "7": "847.8"}}, true)
	site.state.upkeep.food.hungry = 0
	return {"fed": fed, "cost": "480.75"}


func _meal(sheet: UiSheet, days: int) -> Button:
	return sheet.find_child("days_%d" % days, true, false)


func check_feeding_all() -> void:
	site.answers["feed"] = _feeds
	var sheet: FeedSheet = await _open(FeedSheet.new())
	need("All 3 quibs" in texts(sheet) and "1 is hungry" in texts(sheet) and "Fed for 2 d" in texts(sheet), "how everybody is")
	need("brings only half and can't guard" in texts(sheet) and "Town helper" not in texts(sheet), "what hunger does, and not for the helper")
	need("150.25 Berry" in texts(sheet) and "1,141.75 Berry" in texts(sheet), "what it costs")
	_meal(sheet, 3).pressed.emit()
	await frames(4)
	need(_asked().do == "feed" and _asked().residents is String and _asked().residents == "all" and _asked().days == 3, "what is sent")
	need("3 days. That was 480.75 Berry." in main._toast.text and "Nobody is hungry" in texts(sheet), "told and shown")


func check_feeding_one() -> void:
	site.answers["feed"] = _feeds
	var sheet: FeedSheet = await _open(FeedSheet.new(4))
	need("Feed Night Murkquib with a Scarf for" in texts(sheet) and "141.3 Berry" in texts(sheet), "one of them")
	_meal(sheet, 1).pressed.emit()
	await frames(4)
	need(_asked().residents == [4] and _asked().days == 1, "what is sent")
	need(_meal(sheet, 1).disabled and not _meal(sheet, 3).disabled and "enough food for 1 day already" in texts(sheet), "it is fed for a day")


func check_too_dear() -> void:
	site.state.me.purse.berry = "200"
	await Town.fetch()
	var sheet: FeedSheet = await _open(FeedSheet.new())
	need(not _meal(sheet, 1).disabled and _meal(sheet, 3).disabled and _meal(sheet, 7).disabled, "only what can be paid")
	need("You have 200 Berry, too little for 3 days." in texts(sheet), "why")


func check_working_hungry() -> void:
	site.answers["feed"] = _feeds
	var sheet: WorkSheet = await _open(WorkSheet.new("", 4))
	need("It is hungry and brings only half" in texts(sheet), "the warning")
	need(await press("Feed it for 1 day: 141.3 Berry", sheet), "feed it here")
	need(_asked().do == "feed" and _asked().residents == [4] and _asked().days == 1, "what is sent")
	need("hungry" not in texts(sheet).to_lower() and is_instance_valid(sheet) and "Send for" in texts(sheet), "and on with the trip")
	sheet = await _open(WorkSheet.new("", 1))
	need("It is hungry" not in texts(sheet), "the helper never is")
	site.state.upkeep = _hungry_again()
	site.state.me.purse.berry = "3"
	await Town.fetch()
	sheet = await _open(WorkSheet.new("", 4))
	need("too little Berry" in texts(sheet) and not await press("Feed it", sheet), "no berries")


func _hungry_again() -> Dictionary:
	return (load("res://tests/stand_in_site.gd") as GDScript).new().state.upkeep


func check_repairs() -> void:
	var sheet: BuildSheet = await _open(BuildSheet.new())
	need("Worn: 42% as good as new" in texts(sheet) and "6.8% more from every trip, not 16%" in texts(sheet), "a worn cart")
	need("Room for 4 quibs. They eat more" in texts(sheet), "a worn cabin")
	need("For that you still need 23.95 Crystal." in texts(sheet), "what is missing")
	need(not await press("Repair everything", sheet) and not await press("Repair for 46 Timber and 120.2 Crystal", sheet), "too dear")
	need(await press("Repair for 2.6 Timber and 0.52 Crystal", sheet), "the cabin")
	need(_asked().do == "repair" and _asked().what == "cabin" and "Your cabin is as good as new again." in main._toast.text, "what is sent")
	site.state.upkeep.wear.all.missing = {}
	await Town.fetch()
	need(await press("Repair everything for 48.6 Timber and 120.72 Crystal", sheet) and _asked().what == "all", "everything")
	site.state.upkeep.wear.buildings.cabin = {"condition": 100, "price": {"timber": "0", "crystal": "0"}, "missing": {}}
	await Town.fetch()
	need("As good as new" in texts(sheet) and "Repair everything" not in texts(sheet), "one is enough")


func check_tools() -> void:
	var sheet: BuildSheet = await _open(BuildSheet.new())
	need("Your quibs find more Timber and Crystal." in texts(sheet), "what they are for")
	need(await press("Build level 1: 6% more", sheet) and _asked().what == "tools", "build")


func _in_town() -> void:
	Town.remember("intro_done", true)
	if is_instance_valid(main.sheet):
		main.sheet.close()
	site.state.work = {}
	site.state.lodge = {}
	main.go("town")
	await Town.fetch()
	await frames(3)


func check_next_step() -> void:
	await _in_town()
	need("1 quib is hungry and brings only half." in texts(main.screen), "hunger comes before sending")
	need(await press("Feed", main.screen) and main.sheet is FeedSheet, "the sheet for food")
	main.sheet.close()
	main.screen.enter("cabin")
	await frames(3)
	need(await press("Feed your quibs: 1 is hungry", main.sheet) and main.sheet is FeedSheet, "also from the cabin")
	main.sheet.close()
	site.state.me.purse.berry = "3"
	await Town.fetch()
	need("too little Berry. Send somebody to the meadow." in texts(main.screen), "no berries")
	# On guard it eats there.
	site.state.me.residents[3].job = "guard"
	await Town.fetch()
	need("hungry" not in texts(main.screen) and "Your helper is resting" in texts(main.screen), "on guard nobody is hungry")
	site.state.me.residents[0].job = "gather"
	site.state.me.residents[0].left = 900
	site.state.upkeep.wear.buildings.cart.condition = 12.5
	await Town.fetch()
	need("Your cart is worn out and hardly helps." in texts(main.screen), "a worn cart")
	need(await press("Repair", main.screen) and main.sheet is BuildSheet, "the sheet for repairs")


func check_an_older_town() -> void:
	for upkeep: Variant in [null, {}, {"food": null, "quibs": {}, "wear": null}]:
		if upkeep == null:
			site.state.erase("upkeep")
		else:
			site.state.upkeep = upkeep
		await _in_town()
		need("2 quibs are resting" in texts(main.screen), "the next step")
		main.screen.do_it("feed")
		await frames()
		need(not is_instance_valid(main.sheet), "no sheet for food")
		var said := texts(await _open(BuildSheet.new()))
		need("Feed" not in said and "Repair" not in said and "orn" not in said and "Now: 16% more from every trip" in said, "buildings as before")
		need("Nobody has to eat" in texts(await _open(FeedSheet.new())), "nothing to feed")


func check_a_guest() -> void:
	site.state.me = null
	await _in_town()
	need("Sign in" in texts(main.screen), "the next step")
	var said := texts(await _open(BuildSheet.new()))
	need("Feed" not in said and "Repair" not in said, "no food and no repairs")
	need("Sign in" in texts(await _open(FeedSheet.new())), "the sheet for food")


func check_local_food_fee() -> void:
	site.state.upkeep.food.coin_ahead = {"1": "1", "3": "2", "7": "4"}
	site.state.me.purse.coin = "2.1"
	site.answers["feed"] = _feeds
	await Town.fetch()
	var sheet: FeedSheet = await _open(FeedSheet.new())
	need("+ max 2.02 " in texts(sheet), "shows local coin maximum separately")
	need(not _meal(sheet, 3).disabled and _meal(sheet, 7).disabled, "coin service fee affects affordability")
	_meal(sheet, 3).pressed.emit()
	await frames(4)
	need(_asked().max_coin_fee == "2.02", "sends the displayed local coin maximum")
