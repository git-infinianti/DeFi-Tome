extends "res://tests/checks_base.gd"


func _open(tab := "war") -> void:
	main.go("guilds")
	main.screen.open_tab(tab)
	await frames(4)


func _did(what: String) -> Dictionary:
	for i in range(site.asked.size() - 1, -1, -1):
		if site.asked[i].body.get("do") == what:
			return site.asked[i].body
	return {}


func check_map() -> void:
	await _open()
	var map: GuildMap = main.find_children("*", "GuildMap", true, false)[0]
	var found := {}
	for x in range(0, int(map.size.x), 6):
		for y in range(0, int(map.size.y), 6):
			found[map.region_at(Vector2(x, y))] = true
	need(found.size() == 6 and found.has("harbour"), "all five regions and the sea can be tapped")
	for i in GuildMap.KEYS.size():
		need(map.region_at(GuildMap.SPOTS[i] * map.size) == GuildMap.KEYS[i], GuildMap.KEYS[i] + " is under its crest")
	need(map.region_at(Vector2(-5, 9999)) == "", "nothing outside")
	for is_down: bool in [true, false]:
		var event := InputEventMouseButton.new()
		event.button_index = MOUSE_BUTTON_LEFT
		event.pressed = is_down
		event.position = GuildMap.SPOTS[2] * map.size
		map._gui_input(event)
	await frames()
	need("Held by Iron Lanterns" in texts(main.sheet), "a tap opens the card of the region")


func check_a_banner() -> void:
	await _open()
	main.screen.open_region("berry")
	await frames()
	var card := texts(main.sheet)
	need("Held by Sun Cats" in card and "86.1 Spark so far" in card and "Moon Owls (yours)" in card, "who holds it and who wins it")
	need("even if they have left" in card and "You can't lose it" in card, "what comes back and who is paid")
	await press("Strengthen your banner", main.sheet)
	need(main.sheet is AmountSheet and "come back in full" in texts(main.sheet), "asks how much")
	await press("4", main.sheet)
	await press("2", main.sheet)
	await press("Done", main.sheet)
	var body := _did("banner")
	need(body.get("region") == "berry" and body.get("coins") == "42" and body.get("from_treasury") == false, "sends the banner")
	main.screen.open_region("harbour")
	await frames()
	await press("Plant from the treasury", main.sheet)
	need("back in full, to the treasury" in texts(main.sheet), "the treasury gets its coins back")


func check_collect() -> void:
	site.answers["guild_collect"] = func(_body: Dictionary) -> Dictionary: return {"coins": "61.3"}
	await _open()
	await press("Collect")
	need("61.3 Spark are yours" in main._toast.text, "says what came")


func check_leading() -> void:
	await _open("guild")
	need("Treasury" in texts() and "You lead it." in texts(), "the guild")
	await press("Let them in")
	need(_did("guild_answer").get("yes") == true, "accepts")
	await press("No")
	need(_did("guild_answer").get("yes") == false, "declines")
	await press("People have to ask")
	need(_did("guild_open").get("open") == true, "opens")
	await press("Manage")
	await press("Make them the leader", main.sheet)
	need(int(_did("guild_promote").get("member", 0)) == 6, "promotes")
	await press("Manage")
	await press("Send them away", main.sheet)
	need(int(_did("guild_kick").get("member", 0)) == 6, "kicks")
	await press("Leave the guild")
	need("longest leads after you" in texts(main.sheet) and _did("guild_leave").is_empty(), "asks before leaving")
	await press("Leave", main.sheet)
	need(not _did("guild_leave").is_empty(), "leaves")


func check_joining() -> void:
	site.state.guilds.mine = null
	site.state.guilds.guilds[4].asked = true
	await Town.fetch()
	await _open()
	await press("Find one")
	need("Full" in texts() and "Take back" in texts(), "full guilds and requests")
	site.answers["guild_join"] = func(_body: Dictionary) -> Dictionary: return {"asked": true}
	await press("Ask")
	need(int(_did("guild_join").get("guild", 0)) == 1 and "Its leader decides" in main._toast.text, "asks")
	site.answers["guild_join"] = func(_body: Dictionary) -> Dictionary: return {"joined": true}
	await press("Join")
	need(int(_did("guild_join").get("guild", 0)) == 3 and "Welcome to Iron Lanterns" in main._toast.text, "joins")
	await press("Take back")
	need(int(_did("guild_withdraw").get("guild", 0)) == 2, "takes a request back")
	main.screen.open_region("berry")
	await frames()
	need("Only guilds can hold a region" in texts(main.sheet), "no banner without a guild")


func check_founding() -> void:
	site.state.guilds.mine = null
	await Town.fetch()
	await _open("guild")
	await press("Found a guild")
	var sheet: GuildFoundSheet = main.sheet
	for wrong: String in ["", "ab", "123", "Möon", "  a   ", "<b>"]:
		sheet.field.text = wrong
		sheet._look()
		need(sheet._done.disabled, "'%s' is no name" % wrong)
	sheet.field.text = " Snow  Foxes "
	sheet._pick(7)
	await press("Found it", sheet)
	need(_did("guild_found").get("name") == "Snow Foxes" and int(_did("guild_found").get("crest", 0)) == 7, "founds")


func check_council_and_past() -> void:
	await _open("council")
	need("Your vote" in texts() and "50% of the votes" in texts(), "the votes")
	await press("Vote")
	need(_did("vote").get("good") == "berry", "votes")
	await _open("past")
	need("Round 2" in texts() and "Won by nobody" in texts() and "to Moon Owls" in texts(), "past rounds")


func check_a_visitor_and_a_new_town() -> void:
	site.state.me = null
	site.state.guilds.merge({"mine": null, "banners": [], "to_collect": "0", "past": [], "guilds": []}, true)
	site.state.guilds.council.last = null
	for region: Dictionary in site.state.guilds.regions:
		region.merge({"holder": null, "stands": []}, true)
	await Town.fetch()
	for tab: String in GuildsScreen.TABS:
		await _open(tab)
		need(texts(main.screen).length() > 60, tab + " for a visitor")
	main.screen.open_region("berry")
	await frames()
	need("Nobody holds it" in texts(main.sheet) and await press("Sign in", main.sheet) and site.went == ["login"], "can sign in")
	site.state.guilds = {}
	await Town.fetch()
	need("no guilds in this town" in texts(), "a town without guilds")


func check_the_badge() -> void:
	await _open("guild")
	need(await press("Badge of the guild") and site.went == ["guild"], "opens the page of the badge")


func check_the_town_hall() -> void:
	await _open("hall")
	var seen := texts()
	need("Sales tax on each trade" in seen and "0.5%" in seen and "812 Spark" in seen, "the rates and the treasury")
	need("Public stores" in seen and "Roads, level 1 of 5" in seen and "3% more of every haul" in seen and "Not built yet" in seen, "lines and works")
	need("Your vote weighs 31.5" in seen and "12.5%" in seen, "what my vote weighs")
	await press("Vote on the budget")
	var sheet: HallSheet = main.sheet
	need(sheet != null and sheet.total() == 100, "the vote adds up to 100")
	sheet.change("roads", 2)
	need(int(sheet.split.roads) == 25 and int(sheet.split.reserve) == 10 and sheet.total() == 100, "what goes to roads comes from the chest")
	sheet.change("roads", 10)
	need(int(sheet.split.roads) == 35 and int(sheet.split.reserve) == 0, "never more than there is")
	sheet.change("sales", 20)
	sheet.change("income", -1)
	need(sheet.sales == 2.0 and sheet.income == 4, "rates stay within the limits")
	await press("Vote", sheet)
	var body := _did("budget_vote")
	need(body.get("sales_tax") == "2" and body.get("income_tax") == "4" and int(body.split.roads) == 35, "sends the vote")


func check_no_taxes() -> void:
	site.state.taxes = null
	await Town.fetch()
	await _open("hall")
	need("no taxes" in texts(), "a town without taxes says so")


func check_the_sales_tax_in_a_trade() -> void:
	var cases: Array = JSON.parse_string(FileAccess.get_file_as_string("res://tests/samples/taxed_cases.json"))
	var wrong := 0
	for one: Array in cases:
		var told := MarketMath.taxed(one[0].to_int(), one[1].to_int(), one[2], one[3].to_int(), one[4].to_int(), one[5].to_int())
		if [told.get, told.tax, told.fee] != [one[6].to_int(), one[7].to_int(), one[8].to_int()]:
			wrong += 1
	need(cases.size() == 200 and wrong == 0, "the game counts the tax like the site, but for %d" % wrong)
