extends "res://tests/checks_base.gd"


func _open(tab := "borrow") -> void:
	main.go("lodge")
	await frames()
	main.screen.show_tab(tab)
	await frames()


## Changes what the site says, and lets the game fetch it.
func _say(change: Callable) -> void:
	change.call(site.state)
	await Town.fetch()
	await frames()


func _last(what := "") -> Dictionary:
	for i in range(site.asked.size() - 1, -1, -1):
		if site.asked[i].what == "act" and (what == "" or site.asked[i].body["do"] == what):
			return site.asked[i].body
	return {}


func _type(text: String) -> void:
	for key in text:
		main.sheet.press(key)


func _quote(more := {}) -> void:
	var quote := {"problem": "", "security": "700", "most": "350", "amount": "0", "is_too_much": false, "savings_are_short": false, "rate": "10",
		"used_percent": 50.0, "per_day": "0.095", "falls_below": {"berry": "0.0120004"}, "days": 1460, "trouble_at": "525"}
	quote.merge(more, true)
	site.answers["loan_quote"] = func(_body: Dictionary) -> Dictionary: return quote


func check_loans() -> void:
	await _open()
	var all := texts()
	need("You owe 61.2 Spark" in all and "41.2% of your security" in all, "a good loan")
	need(all.find("In trouble") < all.find("All good"), "what is in trouble comes first")
	need("Pay back at least 7.39 Spark" in all, "how to get out of trouble")
	need("Interest alone brings it there in about 8 years" in all, "what a loan with a quib has to fear")


func check_paying_back() -> void:
	await _open()
	site.answers["repay"] = func(body: Dictionary) -> Dictionary: return {"paid": body.get("amount", "152.9"), "is_paid": body.has("all")}
	await press("Pay back")
	_type("10.5")
	await press("Done", main.sheet)
	need(_last().loan == 14 and _last().amount == "10.5" and main._toast.text == "You paid back 10.5 Spark.", "a part is paid back")
	await press("Pay back")
	await press("All:", main.sheet)
	await press("Done", main.sheet)
	need(_last().get("all") == true and not _last().has("amount"), "everything, whatever it has grown to")
	need("security is yours again" in main._toast.text, "and it is told")


func check_a_redraw_while_a_sheet_is_open() -> void:
	await _open()
	site.answers["repay"] = func(body: Dictionary) -> Dictionary: return {"paid": body.amount, "is_paid": false}
	await press("Pay back")
	await Town.fetch()
	await frames(6)
	_type("3")
	await press("Done", main.sheet)
	await frames(6)
	need(_last()["do"] == "repay" and main._toast.text == "You paid back 3 Spark.", "the sheet still works")
	await frames(6)
	need(main.screen._old.is_empty(), "what was replaced is gone")


func check_adding_and_taking() -> void:
	await _open()
	await press("Add security")
	need("Night Murkquib" in texts(main.sheet) and "You have 14,320" in texts(main.sheet), "what could be added")
	await press("Add", main.sheet)
	need(_last() .get("do") == "add_security" and _last().resident == 2 and _last().loan == 14, "a quib is added")
	await press("Take back")
	need("Up to 107.77 of 200" in texts(main.sheet) and not "Peonquib" in texts(main.sheet), "only what is not needed can be taken")
	await press("Take", main.sheet)
	_type("7")
	await press("Done", main.sheet)
	need(_last()["do"] == "take_security" and _last().goods == {"crystal": "7"} and _last().loan == 11, "goods are taken back")


func check_the_form() -> void:
	_quote()
	await _open()
	await press("Take out another loan")
	var form: LodgeForm = main.screen.form
	need("Choose your security first." in texts(), "security comes first")
	await press("Choose")
	await frames(10)
	need(form.quib_id == 2 and _last().resident == 2 and "borrow up to 350 Spark" in texts(), "the site says how much a quib is good for")
	form.ask_goods("berry")
	await frames()
	_type("5000")
	await press("Done", main.sheet)
	await frames(10)
	need(_last().goods == {"berry": "5000"}, "goods are asked for too")
	await press("Most")
	await frames(10)
	need(form.amount == 350 * Money.SATS and _last().amount == "350", "the most")
	need("Berry falls below 0.012 (now 0.0194)" in texts() and "0.095 Spark" in texts(), "what it costs and what it has to fear")
	_quote({"most": "300"})
	form.pick_goods("berry", 0)
	await frames(12)
	need(form.amount == 300 * Money.SATS, "the most stays the most when the security changes")
	await Town.fetch()
	await frames()
	need(form.quib_id == 2 and "Borrow 300 Spark" in texts(), "a new state leaves the choice alone")
	site.answers["borrow"] = func(_body: Dictionary) -> Dictionary: return {"loan": 30, "borrowed": "300"}
	need(await press("Borrow 300"), "it can be borrowed")
	await frames(6)
	need(_last()["do"] == "borrow" and _last().amount == "300" and form.amount == 0 and not form.is_inside_tree(), "borrowed, and the form is closed")


func check_the_form_when_it_cannot_be() -> void:
	_quote({"problem": "Berry has no price right now."})
	await _open()
	main.screen.open_form()
	main.screen.form.pick_quib(4)
	await frames(10)
	need("Berry has no price right now." in texts() and not await press("Borrow "), "a problem is told and nothing can be borrowed")
	_quote({"is_too_much": true})
	main.screen.form.pick_amount(900 * Money.SATS)
	await frames(10)
	need(not await press("Borrow 900"), "too much can't be borrowed")
	await _say(func(state: Dictionary) -> void: state.lodge.can_pledge = [])
	need(main.screen.form.quib_id == 0, "a quib that is gone is not chosen any more")


func check_danger() -> void:
	await _say(func(state: Dictionary) -> void:
		state.lodge.loans[0].merge({"is_close": true}, true)
		state.lodge.loans[1].merge({"status": "sale", "left": 0, "price": "171.2", "low": "152.88", "most": "172"}, true))
	await _open()
	need("Close to trouble. After that, anyone can buy your quib at once." in texts(), "told early")
	need("Anyone can buy your quib for 171.2 Spark" in texts() and "does not fall any further" in texts(), "a sale")
	await _say(func(state: Dictionary) -> void: state.lodge.loans[0].merge({"used_percent": null}, true))
	need("no market price" in texts(), "no price")


func check_savings() -> void:
	await _open("savings")
	need("512.4" in texts() and "12.4 Spark" in texts() and "5.69%" in texts(), "what is there and what it earns")
	need("the loss is shared by all savers" in texts(), "the risk is told")
	site.answers["take_savings"] = func(_body: Dictionary) -> Dictionary: return {"taken": "512.40718332"}
	await press("Take out")
	await press("All:", main.sheet)
	await press("Done", main.sheet)
	need(_last().get("all") == true, "everything is taken out")
	site.answers["save"] = func(body: Dictionary) -> Dictionary: return {"saved": body.amount}
	await press("Put in")
	_type("20")
	await press("Done", main.sheet)
	need(_last().amount == "20" and main._toast.text == "You saved 20 Spark.", "coins are saved")
	await _say(func(state: Dictionary) -> void: state.granary.mine.merge({"worth": "400", "earned": "0", "lost": "100", "can_take": "30"}, true))
	need("Less than you put in, by" in texts() and "You can take out 30 Spark right now" in texts(), "a loss, and savings that are lent out")


func check_offers() -> void:
	await _open("offers")
	need("Rare, strength 143, best at timber" in texts() and "Falls to 391.44 Spark in 8 h" in texts(), "a quib for sale")
	need("5,062 Berry and 1,265 Timber" in texts() and "It is away and comes to your town in 5 h" in texts(), "goods, and one that is at sea")
	site.answers["buy_quib"] = func(_body: Dictionary) -> Dictionary: return {"price": "431.5", "resident": 77}
	await press("Buy for")
	need(_last().loan == 21 and _last().most == "432.20297122" and "is yours" in main._toast.text, "it is bought for at most what was agreed")
	site.answers["pay_off"] = func(_body: Dictionary) -> Dictionary: return {"paid": "100", "goods": {"berry": "3000"}}
	await press("Pay off")
	_type("100")
	await press("Done", main.sheet)
	need(_last().loan == 23 and _last().amount == "100" and "got 3,000 Berry" in main._toast.text, "a part is paid off")
	await _say(func(state: Dictionary) -> void: state.lodge.has_room = false)
	need("no room for another quib" in texts() and not await press("Buy for"), "no room")
	await _say(func(state: Dictionary) -> void: state.lodge.others = [])
	need("Nothing right now" in texts(), "nothing for sale")


func check_falling_prices_are_fetched_again() -> void:
	await _open("offers")
	var before: int = site.asked.size()
	main.screen._process(LodgeScreen.PRICES_AGAIN)
	await frames()
	need(site.asked.size() > before and site.asked.back().what == "state", "while a price falls")


func check_nobody() -> void:
	await _say(func(state: Dictionary) -> void:
		state.me = null
		state.granary.mine = null
		state.lodge.merge({"loans": [], "can_pledge": [], "has_room": false}, true))
	for tab: String in ["borrow", "savings", "offers"]:
		await _open(tab)
		need("ign in" in texts(main.screen), tab + " without a player")
