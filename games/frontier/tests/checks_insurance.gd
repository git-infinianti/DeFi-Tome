extends "res://tests/checks_base.gd"
## Storm insurance: the pool in the watchtower, buying cover, and what the work sheet says about it.


func _open_tower() -> void:
	main.go("watch")
	await frames()
	main.screen.show_tab("insurance")
	await frames()


func _say(change: Callable) -> void:
	change.call(site.state)
	await Town.fetch()
	await frames()


func _last() -> Dictionary:
	for i in range(site.asked.size() - 1, -1, -1):
		if site.asked[i].what == "act":
			return site.asked[i].body
	return {}


func check_the_pool() -> void:
	await _open_tower()
	var seen := texts()
	need("1,880.4 Spark" in seen and "Cover costs 11.53% of its value now" in seen, "the pool and the rate")
	need("Storms took 12.3% of what trips needed in the last 28 days" in seen, "the loss ratio")
	need("75%" in seen and "25% more for the reserve" in seen and "at least 1.25%" in seen, "the terms")
	need("12.5 of 40 Spark left" in seen and "It paid 3.1 Spark" in seen and "Starts in" in seen, "my policies")
	need("paid 0.45 Spark of 0.9, the pool was short" in seen, "a claim that the pool could not pay in full")


func check_buying() -> void:
	await _open_tower()
	need(await press("Insure your trips"), "there is a button")
	var sheet: InsureSheet = main.sheet
	need(sheet != null and sheet.days == 7 and sheet.value >= Money.SATS, "a week, and a value to start from")
	sheet.value = 40 * Money.SATS
	sheet.change("days", 5)
	sheet.change("value", -100)
	need(sheet.days == 7 and sheet.value == Money.SATS, "within the limits")
	sheet.value = 40 * Money.SATS
	sheet.change("days", -2)
	need(sheet.cost() == 461200000 and "Premium 4.612 Spark" in texts(sheet) and "Cover starts in 2 d" in texts(sheet), "the premium, and when cover starts")
	site.answers["insure"] = func(_body: Dictionary) -> Dictionary: return {"policy": 10, "premium": "4.612", "starts_in": 172800, "ends_in": 604800}
	need(await press("Buy cover for 4.612", sheet), "buy")
	var body := _last()
	need(body.get("do") == "insure" and body.get("value") == "40" and int(body.get("days")) == 5 and int(body.get("rate")) == 115300, "what is sent")
	need("insured for 40 Spark" in main._toast.text and "2 d" in main._toast.text, "told")


func check_the_premium_counts_like_the_site() -> void:
	# -(-value * millionths // 1000000) in Python.
	for one: Array in [[1, 1, 1], [123456789, 115300, 14234568], [1000000000000000, 999999, 999999000000000], [4000000000, 115300, 461200000], [999999, 1000000, 999999]]:
		need(InsureSheet.premium(one[0], one[1]) == one[2], "premium of %d at %d" % [one[0], one[1]])
	need(InsureSheet.show_rate("1", 25) == "1.25" and InsureSheet.show_rate("2", 0) == "2" and InsureSheet.show_rate("0.5", 20) == "0.6", "the least rate")


func check_no_buying_in_a_storm() -> void:
	await _say(func(state: Dictionary) -> void:
		state.insurance.why_not = "Nobody can buy cover while a storm or its warning is on. Come back when it has passed.")
	await _open_tower()
	need("while a storm or its warning is on" in texts(), "says why")
	need(not await press("Insure your trips"), "and the button is off")


func check_the_work_sheet() -> void:
	var sheet: WorkSheet = WorkSheet.new("", 2)
	main.show_sheet(sheet)
	await frames(3)
	need("Insured: 12.5 Spark of cover left" in texts(sheet), "cover that is left")
	need("Insurance paid 0.4575 Spark for the storm." in texts(sheet), "a storm loss that was paid")
	site.state.insurance.mine.trips["2"].paid = "0.2"
	await Town.fetch()
	await frames()
	need("Insurance paid 0.2 Spark of the 0.4575 it owed: the pool was short" in texts(main.sheet), "a short pool is told")
	need(await press("Insure", main.sheet) and main.sheet is InsureSheet, "the work sheet leads to insurance")


func check_a_trip_told_as_insured() -> void:
	var sheet: WorkSheet = WorkSheet.new()
	main.show_sheet(sheet)
	await frames(3)
	site.answers["gather"] = func(_body: Dictionary) -> Dictionary:
		site.state.work.idle.erase("4")
		return {"resident": 4, "good": "timber", "sats": "10", "lasts": 28800, "covered": 100}
	await press("Send for", sheet)
	need("Insured for 100%." in main._toast.text, "the trip is insured")


func check_cover_that_waits_and_none() -> void:
	await _say(func(state: Dictionary) -> void:
		state.insurance.mine.left = "0"
		state.insurance.mine.policies = [state.insurance.mine.policies[1]])
	var sheet: WorkSheet = WorkSheet.new("", 4)
	main.show_sheet(sheet)
	await frames(3)
	need("Your storm cover starts in" in texts(sheet), "cover that waits")
	await _say(func(state: Dictionary) -> void: state.insurance.mine.policies = [])
	need("not insured against storms" in texts(main.sheet), "no cover")


func check_a_town_without_insurance() -> void:
	await _say(func(state: Dictionary) -> void: state.insurance = null)
	main.go("watch")
	await frames()
	need("Insurance" not in texts(main.screen._tabs), "no tab")
	main.screen.show_tab("insurance")
	await frames()
	need(main.screen.tab == "guards", "back to the guards")
	var sheet: WorkSheet = WorkSheet.new()
	main.show_sheet(sheet)
	await frames(3)
	need("insured" not in texts(sheet).to_lower(), "the work sheet says nothing of it")
