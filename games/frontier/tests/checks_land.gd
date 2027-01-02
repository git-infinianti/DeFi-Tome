extends "res://tests/checks_base.gd"


func _open(good := "timber") -> LandSheet:
	var sheet := LandSheet.new(good)
	sheet.sheet_wanted.connect(main.show_sheet)
	main.show_sheet(sheet)
	await frames(3)
	return sheet


func _did(what: String) -> Dictionary:
	for i in range(site.asked.size() - 1, -1, -1):
		if site.asked[i].body.get("do") == what:
			return site.asked[i].body
	return {}


func check_the_plots_of_a_region() -> void:
	var sheet := await _open()
	var seen := texts(sheet)
	need("The wood" in seen and "The meadow" in seen and "The caves" in seen, "the three regions")
	need("bring 10% more timber" in seen, "what a plot adds")
	need("You own 1 of 2 plots" in seen and "1 Spark a day" in seen, "my plots and their tax")
	need("You owe 2.5 Spark of land tax" in seen and "takes it back in" in seen, "what I owe, and when it is lost")
	need("Yours. Worth 350 Spark" in seen, "my plot")
	need("Player 9 says it is worth 1,200 Spark" in seen, "a plot of somebody else, by their number")
	need("Taken back for unpaid tax. 412.5 Spark now, less each day until 100 Spark" in seen, "a sale of the town")
	need("The town sells it for 100 Spark" in seen, "a plot of the town")
	need("2% of it each week" in seen and "to the treasury" in seen, "how it works")
	await press("The meadow", sheet)
	need(sheet.good == "berry" and "Can be bought in 1 h 30 min" in texts(sheet), "another region, and a plot that changed hands")


func check_buying_a_plot() -> void:
	site.state.land.mine.plots = []
	site.state.land.mine.goods = []
	await Town.fetch()
	var sheet := await _open()
	site.answers["land_buy"] = func(_body: Dictionary) -> Dictionary: return {"plot": 5, "price": "412.5", "tax": "1.2"}
	need(await press("Buy", sheet), "a plot can be bought")
	var amount: AmountSheet = main.sheet
	need(amount is AmountSheet and "It costs 412.5 Spark" in texts(amount) and amount.typed == "412.5", "asks what it is worth, from its price")
	await press("Back", amount)
	await press("Back", amount)
	await press("Back", amount)
	await press("Back", amount)
	await press("Back", amount)
	await press("5", amount)
	need(amount._done.disabled, "not below the least")
	await press("0", amount)
	await press("0", amount)
	await press("Done", amount)
	var body := _did("land_buy")
	need(int(body.get("plot", 0)) == 5 and body.get("value") == "500" and body.get("most") == "412.5", "sends the plot, its worth and the price seen")
	need("Plot 1 in the wood is yours" in main._toast.text, "says so")


func check_most_plots() -> void:
	site.state.land.mine.plots = [6, 11]
	await Town.fetch()
	var sheet := await _open()
	need(not await press("Buy", sheet), "nobody buys more than the most")


func check_my_plot() -> void:
	var sheet := await _open()
	site.answers["land_value"] = func(_body: Dictionary) -> Dictionary: return {"plot": 6, "value": "600", "tax": "1.7142"}
	await press("Say what it is worth", sheet)
	var amount: AmountSheet = main.sheet
	need(amount is AmountSheet and amount.typed == "350", "starts from what it is worth")
	await press("Back", amount)
	await press("Back", amount)
	await press("Back", amount)
	await press("6", amount)
	await press("0", amount)
	await press("0", amount)
	await press("Done", amount)
	need(_did("land_value").get("value") == "600", "sends the new worth")
	need("worth 600 Spark now" in main._toast.text, "says so")
	site.state.land.regions.timber.plots[1].value_in = 5000
	await Town.fetch()
	sheet = await _open()
	need("Worth again in 1 h 23 min" in texts(sheet) and not await press("Say what it is worth", sheet), "once a day")
	await press("Give back", sheet)
	need("You get nothing for it" in texts(main.sheet) and _did("land_give_up").is_empty(), "asks before giving it back")
	await press("Give it back", main.sheet)
	need(int(_did("land_give_up").get("plot", 0)) == 6, "gives it back")


func check_from_the_work_sheet() -> void:
	main.go("town")
	await frames(3)
	main.screen.do_it("work", {"good": "timber"})
	await frames(3)
	need(main.sheet is WorkSheet and "Your plot in the wood" in texts(main.sheet), "the work sheet tells of my plot")
	await press("Land", main.sheet)
	need(main.sheet is LandSheet and (main.sheet as LandSheet).good == "timber", "and opens the land of its region")
	main.screen.do_it("work", {"good": "crystal"})
	await frames(3)
	need("Own a plot in the caves" in texts(main.sheet), "or what a plot would add")


func check_no_land_and_a_visitor() -> void:
	site.state.land = null
	await Town.fetch()
	var sheet := await _open()
	need("no land to own" in texts(sheet), "a town without land")
	main.go("town")
	await frames(3)
	main.screen.do_it("work", {"good": "timber"})
	await frames(3)
	need(not "plot" in texts(main.sheet), "the work sheet says nothing of land")
	site.state = site._read("core")
	site.state.land = site._read("land")
	site.state.land.mine = null
	site.state.me = null
	await Town.fetch()
	sheet = await _open()
	need(await press("Sign in to own land", sheet) and site.went == ["login"], "a visitor can sign in")
