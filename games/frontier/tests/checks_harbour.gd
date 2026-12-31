extends "res://tests/checks_base.gd"


func _go(seen := true) -> void:
	if seen:
		Town.remember("harbour_seen", [1, 2])
	await Town.fetch()
	main.go("harbour")
	await frames(4)


func check_the_screen() -> void:
	await _go()
	var all := texts()
	for text: String in ["Velvet Anchor", "650 of 1,000 Spark", "Crew strength 268 of 800", "56.65", "109.61", "Home in", "Brave Turnip", "Captain's log", "A great find", "You are aboard with 100 Spark"]:
		need(text in all, text + " is on the screen")
	need(not is_instance_valid(main.sheet), "a result that was seen is not shown again")


func check_joining() -> void:
	site.answers["voyage_quote"] = func(body: Dictionary) -> Dictionary:
		return {"voyage": 6, "stake": body.coins, "danger": 8.0, "average": "19.72", "average_100": "98.64", "share": 73.1, "sails": false, "results": [
			{"name": "A small find", "chance": 50.6, "coins": "20.57", "goods": {"berry": "15.4", "timber": "7.2", "crystal": "1.5"}},
			{"name": "A good find", "chance": 27.6, "coins": "21.44", "goods": {"berry": "38.5", "timber": "18", "crystal": "3.8"}},
			{"name": "A great find", "chance": 13.8, "coins": "24.62", "goods": {"berry": "123.4", "timber": "57.8", "crystal": "12.2"}}]}
	site.answers["voyage_join"] = func(_body: Dictionary) -> Dictionary: return {"voyage": 6, "sailed": true}
	await _go()
	main.screen._join(6)
	await frames()
	need("Night Murkquib" in texts(main.sheet) and not "Town helper\n" in texts(main.sheet), "only own quibs that rest")
	need(not await press("Choose what", main.sheet), "nothing chosen yet")
	need("found only after the ship sailed" in texts(main.sheet), "what decides is told before paying")
	await press("Take along", main.sheet)
	need(site.asked[-1].body.do == "voyage_quote" and site.asked[-1].body.residents == [4], "the site is asked for the numbers")
	await press("Choose", main.sheet)
	var keys: AmountSheet = main.sheet.find_children("*", "Control", true, false).filter(func(one: Node) -> bool: return one is AmountSheet)[0]
	keys.press("2")
	keys.press("1")
	need(keys._done.disabled, "not more than there is room for")
	keys.press("Back")
	keys.press("0")
	keys._done.pressed.emit()
	await frames(4)
	need("You lose 20 Spark" in texts(main.sheet) and "On average 19.72 of your 20 Spark come back" in texts(main.sheet), "the numbers before joining")
	await press("Bring 20 Spark and 1 quib", main.sheet)
	var body: Dictionary = site.asked[-1].body
	need(body.do == "voyage_join" and body.coins == "20" and body.voyage == 6, "joining")
	need("sails" in main._toast.text and not is_instance_valid(main.sheet), "it is told and the sheet closes")


func check_a_refused_number() -> void:
	await _go()
	main.screen._join(6)
	await frames()
	site.problem = "This ship has all the crew that it can use."
	await press("Take along", main.sheet)
	need(main.sheet._quibs.is_empty() and "all the crew" in main._toast.text, "a refusal changes nothing")


func check_the_question() -> void:
	site.state.voyages.is_adult = false
	site.answers["voyage_adult"] = func(_body: Dictionary) -> Dictionary:
		site.state.voyages.is_adult = true
		return {}
	await _go()
	main.screen._join(6)
	await frames()
	await press("Choose", main.sheet)
	need("18 or older" in texts(main.sheet), "the question comes before coins")
	await press("Yes", main.sheet)
	need(site.asked[-1].body.yes == true and not "18 or older" in texts(main.sheet), "it is asked once")


func check_a_break() -> void:
	site.state.voyages["break"] = "You are taking a break from betting until Jan 5, 10:00 UTC."
	await _go()
	main.screen._join(6)
	await frames()
	need("taking a break" in texts(main.sheet) and not await press("Choose", main.sheet), "no coins during a break")


func check_opening() -> void:
	site.answers["voyage_open"] = func(_body: Dictionary) -> Dictionary: return {"voyage": 6}
	await _go()
	await press("Send out a ship")
	await press("Send a ship here", main.sheet)
	need(site.asked[-1].body.route == "near" and "Join Quiet Kettle" in texts(main.sheet), "a new ship asks what to bring")


func check_leaving() -> void:
	await _go()
	await press("Leave")
	await press("Leave the ship", main.sheet)
	need(site.asked[-1].body.do == "voyage_leave" and site.asked[-1].body.voyage == 5, "leaving")


func check_the_proof() -> void:
	await _go()
	main.screen._look(Town.state.voyages.log[0])
	await frames()
	need(texts(main.sheet).count("Fits") == 3 and not "Does not fit" in texts(main.sheet), "the draw can be checked")
	need("Share 31.85%" in texts(main.sheet) and "Player 3" in texts(main.sheet), "how it was split")
	var changed: Dictionary = Town.state.voyages.log[1].duplicate()
	changed.secret = "0"
	main.screen._look(changed)
	await frames()
	need("Does not fit" in texts(main.sheet), "a wrong secret is noticed")
	var drawn: Dictionary = Town.state.voyages.log[0].duplicate()
	drawn.merge({"commitment": "", "block": 1234567}, true)
	main.screen._look(drawn)
	await frames()
	need(texts(main.sheet).count("Fits") == 2 and "Hash of block 1234567" in texts(main.sheet), "a draw from a block can be checked")
	main.screen._look(Town.state.voyages.sailing[0])
	await frames()
	need("Block 1234567 did not exist yet" in texts(main.sheet), "what decides about a ship that is out")


func check_the_reveal() -> void:
	Town.remember("harbour_seen", [1])
	await _go(false)
	need(main.sheet is HarbourReveal and "+27.0987 Spark" in texts(main.sheet), "how it ended")
	await press("Good", main.sheet)
	await frames(4)
	need(not is_instance_valid(main.sheet) and 2 in Town.recall("harbour_seen"), "it is shown once")


func check_an_empty_harbour() -> void:
	for what: String in ["gathering", "sailing", "log"]:
		site.state.voyages[what] = []
	await _go()
	need("The pier is empty" in texts() and "No ship has come home" in texts(), "an empty harbour")
	site.state.me = null
	await Town.fetch()
	need("Sign in to join" in texts(), "without an account")
