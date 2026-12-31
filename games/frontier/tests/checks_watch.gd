extends "res://tests/checks_base.gd"


func _open(tab := "guards") -> void:
	main.go("watch")
	await frames()
	main.screen.show_tab(tab)
	await frames()


## Changes what the site says, and lets the game fetch it.
func _say(change: Callable) -> void:
	change.call(site.state)
	await Town.fetch()
	await frames()


func _last() -> Dictionary:
	for i in range(site.asked.size() - 1, -1, -1):
		if site.asked[i].what == "act":
			return site.asked[i].body
	return {}


func check_guards() -> void:
	await _open()
	need("41.6%" in texts() and "37 quibs are on guard" in texts(), "what the guards do is told")
	need("13.32 Spark a day" in texts(), "today's wage")
	site.answers["collect_wages"] = func(_body: Dictionary) -> Dictionary: return {"wages": "7.5"}
	need(await press("Collect 7.4821 Spark"), "wages can be collected")
	need(_last()["do"] == "collect_wages" and main._toast.text == "You got 7.5 Spark.", "and it is told")


func check_sending_and_calling_back() -> void:
	await _open()
	need(await press("Guard", main.screen._list) == true, "there are tabs and a button")
	main.screen._ask_guard(Town.quib(4), Town.state.watch.guards.could[0])
	await frames()
	need("Coming back takes 24 hours" in texts(main.sheet), "the way back is told before")
	await press("Send on guard", main.sheet)
	need(_last()["do"] == "guard" and _last().resident == 4, "it is sent")
	need(await press("Stand down"), "it can be called back")
	need("needs 24 hours" in texts(main.sheet) and "7.4821 Spark" in texts(main.sheet), "what that means is told before")
	need(site.asked.back().body.get("do") != "stand_down", "nothing happens before the answer")
	await press("Stand down, back in 24 h", main.sheet)
	need(_last()["do"] == "stand_down" and _last().resident == 3, "it is called back")


func check_coming_back() -> void:
	await _say(func(state: Dictionary) -> void:
		state.me.residents[2].merge({"job": "standing_down", "left": 7200, "lasts": 86400}, true)
		state.watch.guards.merge({"mine": [], "due": "0", "could": [], "count": 0, "shield": 0}, true))
	await _open()
	need("Coming back, free in" in texts() and "No grown quib of yours is free" in texts(), "a quib that stands down")
	need("nobody is on guard" in texts(), "no guards at all")


func check_scouts() -> void:
	await _open("scouts")
	need("from the scouts" in texts() and "from the market" in texts() and "scouts, limited" in texts(), "where each price comes from")
	need("Ends in 2 h" in texts() and "4 reports from 2 players" in texts(), "the round")
	need("Too far off. 2.5 of 5 Spark came back." in texts() and "earned 6.4118 Spark" in texts(), "how the reports did")
	need("Too few reports" in texts(), "a round that did not count")


func check_the_form() -> void:
	await _open("scouts")
	need(await press("Send a scout"), "the form opens")
	var sheet: WatchScoutSheet = main.sheet
	need(sheet.typed() == {"berry": "0.03143", "timber": "0.02551", "crystal": "0.2771"}, "it starts with the market")
	sheet.find_child("BerryUp5", true, false).pressed.emit()
	sheet.find_child("BerryUp1", true, false).pressed.emit()
	sheet.find_child("CrystalDown1", true, false).pressed.emit()
	need(sheet.typed() == {"berry": "0.0333158", "timber": "0.02551", "crystal": "0.274329"}, "the steps are exact")
	need("6% above the market" in texts(sheet) and "1% below the market" in texts(sheet), "how far it is off")
	for i in 60:
		sheet._change("timber", -5)
		sheet._change("crystal", 5)
	need(sheet.typed().timber == "0.00510268" and sheet.typed().crystal != "", "never further than the site takes")
	need("lose half" in texts(sheet), "the risk is told")
	await press("Send with 5 Spark", sheet)
	need(_last()["do"] == "scout" and _last().resident == 4 and _last().prices.berry == "0.0333158", "it is sent as text")


func check_without_coins_or_quibs() -> void:
	await _say(func(state: Dictionary) -> void: state.me.purse.coin = "4.99")
	await _open("scouts")
	await press("Send a scout")
	need("You need 5 Spark for this." in texts(main.sheet) and not await press("Send with", main.sheet), "too few coins")
	main.sheet.close()
	await _say(func(state: Dictionary) -> void: state.watch.scouts.could = [])
	need(not await press("Send a scout"), "no quib")


func check_strangers_and_an_empty_town() -> void:
	await _say(func(state: Dictionary) -> void:
		state.me = null
		state.watch.guards.merge({"mine": [], "due": "0", "could": []}, true)
		state.watch.scouts.merge({"last": [], "could": [], "scouted_ago": null}, true)
		for good: String in Town.GOODS:
			state.watch.scouts.prices[good] = {"safe": null, "market": null, "scouted": null, "by": null, "is_limited": false,
				"guess": null, "step": null, "least": null, "most": null})
	await _open()
	need("Sign in to send" in texts(), "guards without a player")
	main.screen.show_tab("scouts")
	need("Sign in to send" in texts() and "No price yet" in texts() and "No round is over yet." in texts(), "scouts without anything")
	await _say(func(state: Dictionary) -> void: state.watch = {})
	need("not open yet" in texts(), "no tower")


func check_prices_are_short() -> void:
	need(WatchScreen.price("0.03143371") == "0.03143" and WatchScreen.price("0.0051234") == "0.005123", "small prices keep four digits")
	need(WatchScreen.price("0.00001234") == "0.00001234" and WatchScreen.price("1234.5") == "1,234.5", "tiny and large ones")
	need(WatchScreen.price("12.3456") == "12.35" and WatchScreen.price("2") == "2", "and those between")
