extends "res://tests/checks_base.gd"
## Quibs for rent: the tab in the market, the sheet about a quib, and the map.


func _open() -> void:
	main.go("market")
	await frames()
	await press("Rent a quib", main.screen)


func _last() -> Dictionary:
	return site.asked.filter(func(one: Dictionary) -> bool: return one.what == "act")[-1].body


## Player 31 rented Pearl out to this player.
func _rent_one(price := "0") -> void:
	var pearl: Dictionary = site.state.rentals.offers[0].resident.duplicate(true)
	pearl.hold = "rented"
	site.state.me.residents.append(pearl)
	site.state.rentals.rented = [{"id": 17, "resident": 71, "player": 31, "price": price, "share": 30, "days": 7, "left": 200000, "lasts": 604800}]
	await Town.fetch()


func check_looking() -> void:
	await _open()
	var all := texts(main.screen)
	need("goes back to its owner by itself" in all, "what this is")
	need("Pearl Lunquib" in all and "Rare, strength 141, best at Crystal" in all and "30% of what it brings goes to its owner" in all, "an offer for a share")
	need("2.5 Spark a day" in all and "From player 40, for up to 3 days" in all, "an offer for coins")
	need("works for player 12" in all and "comes back to you by itself in 3 d" in all and "310.5 Berry and 4.2 Crystal" in all, "a quib that is lent out")
	need("Nobody sees this offer now, because the quib is security" in all, "an own offer that nobody sees")
	need("Call it back" not in all and "Give it back" not in all, "only what can be done")
	site.state.rentals.offers.reverse()
	await Town.fetch()
	all = texts(main.screen)
	need(all.find("Pearl") < all.find("Amber"), "what costs no coins comes first")


func check_renting() -> void:
	await _open()
	site.answers["rent_take"] = func(body: Dictionary) -> Dictionary: return {"resident": 71, "paid": "0", "days": body.days}
	await press("Rent", main.screen.find_child("rent_20", true, false).get_parent())
	need("7.5 Spark" in texts(main.sheet) and "1 of 4 are free" in texts(main.sheet) and "You feed it yourself" in texts(main.sheet), "what it costs and needs")
	await press("1 day", main.sheet)
	need(await press("Rent for 2.5 Spark", main.sheet), "the price follows the days")
	need(_last().do == "rent_take" and _last().offer == 20 and _last().days == 1, "rented")
	await press("Rent", main.screen.find_child("rent_21", true, false).get_parent())
	await press("7 days", main.sheet)
	need("No coins" in texts(main.sheet) and await press("Rent for 7 days", main.sheet), "for a share only")
	need(_last().offer == 21 and _last().days == 7 and "works for you for 7 days" in main._toast.text, "and told")


func check_what_stops_it() -> void:
	site.state.build.used = 4
	site.state.me.purse.coin = "1"
	await Town.fetch()
	await _open()
	await press("Rent", main.screen.find_child("rent_20", true, false).get_parent())
	need("yours is full" in texts(main.sheet) and "You have only 1 Spark" in texts(main.sheet), "no place and no coins")
	need(not await press("Rent for", main.sheet), "so it can't be rented")


func check_offering() -> void:
	await _open()
	site.answers["rent_offer"] = func(_body: Dictionary) -> Dictionary: return {"offer": 30}
	await press("Rent out a quib")
	await press("Choose", main.sheet)
	need("You get 30% of everything" in texts(main.sheet), "a share to begin with")
	await press("0%", main.sheet)
	need("you would get nothing" in texts(main.sheet) and not await press("Offer it", main.sheet), "not for nothing")
	await press("Set a price", main.sheet)
	for key in "2.5":
		main.sheet.press(key)
	await press("Done", main.sheet)
	need("You get 2.375 Spark for each day" in texts(main.sheet) and "keeps 5%" in texts(main.sheet), "what is left after the fee")
	await press("40%", main.sheet)
	await press("14 days", main.sheet)
	await press("Offer it", main.sheet)
	need(_last().do == "rent_offer" and _last().resident == 4 and _last().price == "2.5" and _last().share == 40 and _last().days == 14, "offered")
	await press("Rent out a quib")
	await press("Choose", main.sheet)
	await press("No price", main.sheet)
	await press("Offer it", main.sheet)
	need(_last().price == "0" and _last().share == 40, "a share only")
	site.state.rentals.can_offer = [2]
	site.state.rentals.offers[2].resident.id = 2
	await Town.fetch()
	await press("Rent out a quib")
	need("On offer already" in texts(main.sheet), "one that is offered")
	await press("Choose", main.sheet)
	need("take the place of the old ones" in texts(main.sheet) and "It is busy now" in texts(main.sheet), "can get other terms")
	await press("Offer it", main.sheet)
	need("when it is free" in main._toast.text, "a busy one waits")
	site.state.rentals.can_offer = []
	await Town.fetch()
	await press("Rent out a quib")
	need("None of your quibs can be rented out" in texts(main.sheet), "all are busy")
	site.state.rentals.lent = []
	site.state.me.residents = [site.state.me.residents[0]]
	await Town.fetch()
	await press("Rent out a quib")
	await press("Bring one", main.sheet)
	need(site.went == ["wharf"], "somebody with only a helper")


func check_taking_down() -> void:
	await _open()
	await press("Take it down")
	need(_last().do == "rent_end" and _last().offer == 19, "off the offers")


func check_giving_back() -> void:
	await _rent_one("2")
	await _open()
	need("Rented from player 31" in texts() and "another 2 d 7 h" in texts(), "a quib that is rented")
	await press("Give it back early")
	need("You get no coins back" in texts(main.sheet) and site.asked[-1].what == "state", "asked first")
	await press("Give it back", main.sheet)
	need(_last().do == "rent_return" and _last().lease == 17, "given back")


func check_calling_back() -> void:
	site.state.rentals.lent[0].can_call_back = true
	await Town.fetch()
	await _open()
	need("did not work for 2 days" in texts() and await press("Call it back"), "it only rests there")
	need(_last().do == "rent_call_back" and _last().lease == 18, "called back")


func check_a_guest() -> void:
	site.state.me = null
	site.state.rentals.merge({"lent": [], "can_offer": []}, true)
	for one: Dictionary in site.state.rentals.offers:
		one.is_mine = false
	await Town.fetch()
	await _open()
	need("Pearl Lunquib" in texts() and "Sign in to rent one" in texts(), "a guest can look")
	need(not await press("Rent out") and main.screen.find_children("rent_*", "", true, false).is_empty(), "but not rent")


func check_an_older_site() -> void:
	for part: String in ["rentals", "upkeep", "build"]:
		site.state.erase(part)
	await Town.fetch()
	await _open()
	need("Nobody can rent quibs here yet" in texts(), "a site without rentals")
	main.show_sheet(QuibSheet.new(Town.quib(4)))
	await frames()
	need("Send it to work" in texts(main.sheet) and "Rent it out" not in texts(main.sheet) and "hungry" not in texts(main.sheet), "a quib there")


func check_the_sheet_of_a_quib() -> void:
	Town.remember("intro_done", true)
	main.go("town")
	await _rent_one()
	main.screen.show_quib(71)
	await frames()
	var all := texts(main.sheet)
	need("Rented from player 31, 2 d 7 h left" in all and "Send it to work" in all, "a rented quib")
	need("Guard or scout" not in all and "Set sail" not in all and "Rent it out" not in all, "and what it can't do")
	need(main.screen.map.walkers.any(func(one: MapWalker) -> bool: return one.sign_over == "key"), "its mark on the map")
	var asked_for: Array[String] = []
	var about := QuibSheet.new(Town.quib(4))
	about.wanted.connect(func(what: String, _data: Dictionary) -> void: asked_for.append(what))
	main.show_sheet(about)
	await frames()
	need("It is hungry" in texts(about), "a hungry quib")
	await press("Feed your quibs", about)
	need(asked_for == ["feed"], "can be fed")
	main.screen.show_quib(4)
	await frames()
	await press("Rent it out", main.sheet)
	need(main.place == "market" and "Night Murkquib" in texts(main.sheet) and "Offer it" in texts(main.sheet), "leads to its terms")
	main.sheet.close()
	main.go("market")
	await frames()
	need(main.screen.tab == "stalls" and not is_instance_valid(main.sheet), "only once")


func check_trips_that_still_fit() -> void:
	site.state.rentals.rented = [{"id": 30, "resident": 4, "player": 31, "price": "0", "share": 30, "days": 1, "left": 5 * 3600, "lasts": 86400}]
	site.state.me.residents[3].hold = "rented"
	await Town.fetch()
	main.show_sheet(WorkSheet.new("timber", 4))
	await frames()
	main.sheet.hours = 8
	main.sheet.draw_state()
	await frames()
	need(main.sheet.hours == 4 and not await press("8 hours", main.sheet) and "has to be back" in texts(main.sheet), "no trip that is too long")
	site.state.rentals.rented[0].left = 1800
	await Town.fetch()
	need("no time left" in texts(main.sheet) and not "Send for" in texts(main.sheet), "no time for any trip")


func check_a_hungry_offer() -> void:
	site.state.rentals.offers[0].is_hungry = true
	await Town.fetch()
	await _open()
	need("It is hungry. Feed it first" in texts(), "a hungry quib for rent")
