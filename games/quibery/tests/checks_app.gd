extends "res://tests/checks_base.gd"
## The Quibery as a player sees it, with real answers of the site (tests/site.json).


func stand_in() -> Object:
	return site


func check_the_ledger_opens_first_with_what_the_clerks_report() -> void:
	var seen := texts()
	need("Since you were here" in seen, "the news since the last visit")
	need("Loan of EVR" in seen and "Health 1.08" in seen, "a loan that needs care")
	need("Quibery rate" in seen and "4.00%" in seen, "the Quibery rate the admins set")
	need("pay 6.25% a year on average" in seen, "what borrowers pay in the markets, next to it")
	need("Counter hand" in seen, "the rank on top")


func check_got_it_marks_the_news_as_read() -> void:
	await press("Got it")
	need(site.asked.back().body.get("do") == "seen", "seen is sent")


func check_the_board_takes_an_order_and_opens_its_page() -> void:
	await press("Orders")
	var seen := texts()
	need("Buy HARBOUR" in seen, "the teller's order")
	need("Town coin: Harbour Town" in seen, "which town the coin belongs to")
	need("Company coin: Apple Orchard" in seen, "which company the coin belongs to")
	need("Orders taken today: 1 of 3" in seen, "how many orders are left today")
	site.answers["take"] = func(body: Dictionary) -> Dictionary:
		return {"url": "/arcade/frontier/counting-house/swap/?pool=7", "order": body.order}
	need(await press("Take it"), "an order can be taken")
	var sent: Dictionary = site.asked.back().body
	need(sent.get("do") == "take" and sent.get("order") == "gap:7:day" and str(sent.get("key", "")) != "", "take is sent with the order and a key")
	need(site.went.back() == "/arcade/frontier/counting-house/swap/?pool=7", "the swap page opens")


func check_a_taken_order_can_be_done_or_dropped() -> void:
	await press("Orders")
	need(await press("Do it"), "do it")
	need(site.went.back() == "/arcade/frontier/counting-house/pools/open/", "its page opens")
	need(await press("Drop"), "drop")
	need(site.asked.back().body.get("do") == "drop", "drop is sent")


func check_a_refusal_is_told() -> void:
	await press("Orders")
	site.problem = "As counter hand, you can take 3 orders a day."
	await press("Take it")
	need(site.went.is_empty(), "no page opens after a refusal")
	need("3 orders a day" in texts(), "the reason is shown")


func check_clerks_sit_at_desks_and_rest() -> void:
	await press("Desks")
	var seen := texts()
	need("Skilled clerk" in seen or "New clerk" in seen, "the clerks with their skill")
	need("Opens at a higher rank" in seen, "a closed desk")
	need(await press("Let it rest"), "a clerk can rest")
	need(site.asked.back().body == {"do": "unseat", "desk": "teller", "key": site.asked.back().body.key}, "unseat is sent for its desk")


func check_a_free_desk_offers_the_quibs_in_the_wallet() -> void:
	site.state.clerks = site.state.clerks.filter(func(one: Dictionary) -> bool: return one.desk != "keeper")
	await Keep.fetch()
	await press("Desks")
	need(await press("Seat a clerk"), "a free desk")
	var seen := texts()
	need("now the teller" in seen, "a quib that is a clerk already says where")
	need(await press("Seat"), "a quib can be chosen")
	var sent: Dictionary = site.asked.back().body
	need(sent.get("do") == "seat" and sent.get("desk") == "keeper", "seat is sent for the free desk")


func check_the_ranks_show_what_is_still_to_go_and_the_seal() -> void:
	await press("Ranks")
	var seen := texts()
	need("Master of Coin" in seen, "every rank")
	need("Still to go:" in seen, "what the next rank still needs")
	need("The Quibery Seal" in seen, "the seal")
	need("Your record" in seen, "the record")
	await press("See the whole record")
	need(site.went.back().ends_with("/arcade/quibery/record/"), "the record opens")


func check_a_visitor_is_asked_to_sign_in() -> void:
	site.state = site.samples.visitor.duplicate(true)
	await Keep.fetch()
	await frames(4)
	main.go("ranks")
	await frames(4)
	need("How the Quibery works" in texts(), "what the game is")
	need(await press("Sign in"), "sign in")
	need(site.went.back().begins_with("/user/login") or site.went.back().contains("login"), "the sign-in page")


func check_a_lost_answer_is_tried_again_and_then_told() -> void:
	await press("Desks")
	site.down = true
	await press("Let it rest")
	need(site.asked.size() >= 3, "tried three times")
	need("did not answer" in texts(), "told")
