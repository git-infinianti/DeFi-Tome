extends "res://tests/checks_base.gd"


func _open(tab := "artisans") -> void:
	Town.remember("runes_seen", 9)
	main.go("runes")
	await frames()
	main.screen.show_tab(tab)
	await frames()


func _last() -> Dictionary:
	return site.asked[-1].body


func _type(text: String) -> void:
	for key in text:
		main.sheet.press(key)


func check_funding() -> void:
	await _open()
	need("42.5 EVR in town" in texts() and "Artisan, skill 17 of 30" in texts(), "money and skill")
	site.answers["rune_fund"] = func(_body: Dictionary) -> Dictionary: return {"craft": 5}
	need(await press("Fund", main.screen), "an idle quib can be funded")
	need("Common " in texts(main.sheet) and "%" in texts(main.sheet), "the chances are shown before paying")
	await press("Fund a small", main.sheet)
	_type("12.5")
	await press("Done", main.sheet)
	need("nobody promises" in texts(main.sheet) and "Common " in texts(main.sheet), "the risk once more")
	await press("Fund it with 12.5", main.sheet)
	need(_last().do == "rune_fund" and _last().resident == 4 and _last().size == "small" and _last().evr == "12.5", "funded")


func check_a_running_craft() -> void:
	await _open()
	site.answers["rune_call_off"] = func(_body: Dictionary) -> Dictionary: return {"done": true}
	need("It still looks for these goods" in texts() and "Done in 50 min" in texts(), "one looks, one works")
	await press("Call it off")
	await press("Call it off", main.sheet)
	need(_last().do == "rune_call_off", "called off")
	await press("How?")
	need("SHA-256" in texts(main.sheet), "how it was drawn")


func check_bringing_goods() -> void:
	await _open("wanted")
	site.answers["rune_deliver"] = func(body: Dictionary) -> Dictionary: return {"evr": "1", "amount": body.amount, "started": false}
	need("for player 31" in texts(), "who funded it")
	need(await press("Bring"), "goods can be brought")
	_type("10")
	await press("Done", main.sheet)
	need("You give 10 " in texts(main.sheet), "what for what")
	await press("Hand it over", main.sheet)
	need(_last().do == "rune_deliver" and _last().craft == 21 and _last().amount == "10" and _last().has("least"), "delivered")


func check_using_a_rune() -> void:
	await _open("runes")
	site.answers["rune_on"] = func(_body: Dictionary) -> Dictionary: return {"done": true}
	need("Used by Rose Peonquib" in texts() and "For sale at 15 EVR" in texts() and "Worn out" in texts(), "my runes")
	await press("Open")
	need("Move it to my wallet" in texts(main.sheet), "an unused one can leave")
	need(not "Join it" in texts(main.sheet), "the rarest can't be joined")
	await press("Give it to a quib", main.sheet)
	need(not "Town helper" in texts(main.sheet), "not the helper")
	await press("Give", main.sheet)
	need(_last().do == "rune_on" and _last().rune == 11 and _last().resident == 4, "on")


func check_selling_for_evr() -> void:
	await _open("runes")
	site.answers["board_offer"] = func(_body: Dictionary) -> Dictionary: return {"offer": 5}
	await press("Open")
	await press("Sell it", main.sheet)
	await press("For EVR", main.sheet)
	_type("80")
	await press("Done", main.sheet)
	need(_last().do == "board_offer" and _last().what == "rune" and _last().money == "evr" and _last().price == "80", "for sale")


func check_repairing() -> void:
	site.answers["rune_look"] = func(body: Dictionary) -> Dictionary: return {"rune": site.state.runes.mine.runes[3], "why_not": "", "lasts": 3600,
		"goods": {"timber": "40"}, "join": {"crystal": "10"}, "after": {"maker": 95, "good": 90, "poor": 75}, "artisans": [
			{"resident": 4, "name": "Night Murkquib", "form": "murkquib", "is_mine": true, "player": 1, "rank": "Apprentice", "is_maker": true, "good": 100, "better": 5, "price": "0"},
			{"resident": 40, "name": "Gray Peonquib", "form": "peonquib", "is_mine": false, "player": 31, "rank": "Master", "is_maker": false, "good": 82, "better": 0, "price": "25"}]}
	site.answers["rune_repair"] = func(_body: Dictionary) -> Dictionary: return {"repair": 1, "lasts": 3600}
	await _open("runes")
	RuneSheet.new()
	main.screen.runes.show_it(site.state.runes.mine.runes[3])
	await frames()
	need(not "Give it to a quib" in texts(main.sheet), "a worn out one can't be used")
	await press("Repair it", main.sheet)
	need("makes it better by accident" in texts(main.sheet) and "82% that it goes well" in texts(main.sheet), "who repairs how well")
	await press("Choose", main.sheet)
	need(_last().do == "rune_repair" and _last().rune == 14 and _last().resident == 4, "repaired")


func check_joining() -> void:
	site.answers["rune_look"] = func(_body: Dictionary) -> Dictionary: return {"artisans": [], "join": {"crystal": "10"}}
	site.answers["rune_join"] = func(_body: Dictionary) -> Dictionary: return {"rune": site.state.runes.mine.runes[4]}
	await _open("runes")
	main.screen.runes.show_it(site.state.runes.mine.runes[2])
	await frames()
	await press("Join it with", main.sheet)
	await press("Join", main.sheet)
	need("can't be undone" in texts(main.sheet), "asked once more")
	await press("Join them", main.sheet)
	need(_last().do == "rune_join" and _last().rune == 13 and _last().other == 14, "joined")


func check_the_reveal() -> void:
	Town.remember("runes_seen", 0)
	main.go("runes")
	await frames(12)
	need(main.sheet is RuneReveal and "It lasts for" in texts(main.sheet), "shown once")
	need(int(Town.recall("runes_seen", 0)) == 9, "remembered")


func check_the_board() -> void:
	main.go("market")
	await frames()
	main.screen.show_tab("board")
	await frames()
	site.answers["board_buy"] = func(_body: Dictionary) -> Dictionary: return {"paid": "30", "money": "evr"}
	need("30 EVR" in texts(), "a rune for EVR")
	for button: Node in main.screen.find_children("*", "Button", true, false):
		if button.text.begins_with("Buy") and "30 EVR" in texts(button.get_parent().get_parent()):
			button.pressed.emit()
			break
	await frames()
	need("30 EVR" in texts(main.sheet), "asked in EVR")
