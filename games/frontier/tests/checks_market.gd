extends "res://tests/checks_base.gd"


func _open() -> MarketScreen:
	main.go("market")
	await frames(4)
	return main.screen


func _last() -> Dictionary:
	return site.asked[-1].body


func check_counting() -> void:
	var cases: Array = JSON.parse_string(FileAccess.get_file_as_string("res://tests/samples/market_cases.json"))
	need(cases.size() == 400, "there are cases")
	var wrong := 0
	for one: Array in cases:
		var told := MarketMath.trade(one[0].to_int(), one[1].to_int(), one[2], one[3].to_int(), one[4].to_int())
		if [told.get, told.fee, told.coins, told.goods] != [one[5].to_int(), one[6].to_int(), one[7].to_int(), one[8].to_int()]:
			wrong += 1
		if MarketMath.part(one[9].to_int(), one[1].to_int(), one[0].to_int(), true) != one[10].to_int():
			wrong += 1
	need(wrong == 0, "the game counts like the site, but for %d" % wrong)
	need(MarketMath.least(1) == 1 and MarketMath.least(1000) == 990 and MarketMath.most(1000, 5000) == 1010 and MarketMath.most(1000, 1005) == 1005,
		"one percent of room")


func check_a_trade() -> void:
	var screen := await _open()
	need("How much?" in texts() and not await press("Buy", screen.find_children("*", "VBoxContainer", true, false)[-1]), "nothing to buy yet")
	await press("25%")
	need(screen.amount == 31262500000 and "You get" in texts(), "a quarter")
	var stall: Dictionary = Town.state.market.stalls.berry
	var told := MarketMath.trade(Money.to_sats(stall.coins), Money.to_sats(stall.goods), "buy", screen.amount, 100)
	site.answers["trade"] = func(_body: Dictionary) -> Dictionary:
		return {"get": Money.plain(told.get), "fee": "3.12"}
	screen._trade(told.get)
	await frames(6)
	need(_last().do == "trade" and _last().side == "buy" and _last().amount == "312.625", "what is sent")
	need(Money.to_sats(_last().least) == MarketMath.least(told.get), "the least is one percent below")
	need(screen.amount == 0 and "You got" in main._toast.text, "it is told")


func check_a_big_trade() -> void:
	var screen := await _open()
	screen.choose("crystal")
	screen._set_amount(100000000)
	await frames()
	need(not "a lot for this stall" in texts(), "no warning for a small one")
	screen._set_amount(125050000000)
	await frames()
	need("a lot for this stall" in texts(), "a warning for a big one")
	await press("Sell")
	need(screen.side == "sell" and screen.amount == 0, "the other side starts from nothing")


func check_typing() -> void:
	var screen := await _open()
	await press("How much?")
	main.sheet.press("7")
	await press("Done", main.sheet)
	need(screen.amount == 700000000, "a typed amount")


func check_a_share() -> void:
	var screen := await _open()
	need("You put in" in texts() and "Bonus from the town" in texts(), "the share is shown")
	await press("Collect")
	need(_last().do == "collect_stall" and _last().good == "berry", "collecting")
	await press("Take out")
	await press("50%", main.sheet)
	need(_last().do == "unstock" and _last().part == 50, "taking out")
	screen.choose("timber")
	await frames()
	need("Help stock this stall" in texts(), "what a share is")
	await press("Stock this stall")
	main.sheet.press("9")
	await press("Done", main.sheet)
	need("without a fee" in texts(main.sheet), "both amounts are confirmed first")
	await press("Put it in", main.sheet)
	need(_last().do == "stock" and _last().coins == "9" and Money.to_sats(_last().most_goods) <= Town.has("timber"), "stocking")


func check_the_list_stays() -> void:
	var screen := await _open()
	screen._list.scroll_vertical = 150
	await frames()
	var at: int = screen._list.scroll_vertical
	await Town.fetch()
	await frames(4)
	need(at > 0 and screen._list.scroll_vertical == at, "a new state does not scroll")


func check_without_much() -> void:
	site.state.me = null
	for one: Dictionary in site.state.market.stalls.values():
		one.mine = null
	await Town.fetch()
	await _open()
	need("Sign in to trade" in texts(), "a visitor")
	site.state.market.stalls = {}
	await Town.fetch()
	await frames()
	need("not open yet" in texts(), "no stalls")


func check_a_rune_of_trade() -> void:
	var screen := await _open()
	Town.state.market.fee_parts = 55
	screen._set_amount(1000000000)
	await frames()
	need("lowers the fee from 1% to 0.55%" in texts(), "what the rune saves")
