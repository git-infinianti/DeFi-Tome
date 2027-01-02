extends "res://tests/checks_base.gd"


func _open() -> void:
	main.go("lodge")
	await frames()
	main.screen.show_tab("savings")
	await frames()


func _last(what := "") -> Dictionary:
	for i in range(site.asked.size() - 1, -1, -1):
		if site.asked[i].what == "act" and (what == "" or site.asked[i].body["do"] == what):
			return site.asked[i].body
	return {}


func check_what_a_player_sees() -> void:
	await _open()
	var seen := texts()
	need("Town bonds" in seen, "the panel is there")
	need("Bond 7: 1,000 Spark" in seen and "5.2% a year" in seen, "a bond and what it pays")
	need("It pays 0.9972 Spark a week for 11 more weeks" in seen, "the coupons to come")
	need("The town owes you 12.5 Spark of it" in seen and "All of it fell due." in seen, "a late bond says so")
	need("4% a year" in seen, "the Quibery rate")
	need("buys any bond at the price that earns 4.5% a year" in seen, "the corridor of the Quibery")


func check_lending() -> void:
	await _open()
	site.answers["buy_bond"] = func(body: Dictionary) -> Dictionary: return {"bond": 11, "lent": body.amount, "rate": "5.04", "coupon": "0.1"}
	need(await press("Lend"), "a term can be chosen")
	for key in "100":
		main.sheet.press(key)
	await press("Done", main.sheet)
	need(_last("buy_bond").amount == "100" and int(_last("buy_bond").weeks) == 4, "the shortest term is lent")
	need("You lent 100 Spark at 5.04% a year" in main._toast.text, "it says what it pays")


func check_selling_and_buying_at_the_quibery() -> void:
	await _open()
	site.answers["sell_bond"] = func(_body: Dictionary) -> Dictionary: return {"bond": 7, "price": "1003.12"}
	need(await press("Sell to the Quibery for 1,003.12 Spark"), "a bond can be sold to the Quibery")
	await press("Sell for", main.sheet)
	need(int(_last("sell_bond").bond) == 7, "the right bond is sold")
	site.answers["buy_quibery_bond"] = func(_body: Dictionary) -> Dictionary: return {"bond": 5, "price": "506.4"}
	need(await press("Buy"), "a bond of the Quibery can be bought")
	await press("Buy for", main.sheet)
	need(int(_last("buy_quibery_bond").bond) == 5, "the right bond is bought")


func check_a_town_without_bonds() -> void:
	site.state.bonds = {"is_on": false}
	await Town.fetch()
	await _open()
	need("Town bonds" not in texts(), "nothing is shown")
