extends "res://tests/checks_base.gd"


func _open(sheet: UiSheet) -> UiSheet:
	main.show_sheet(sheet)
	await frames(3)
	return sheet


func _asked() -> Dictionary:
	return site.asked.filter(func(one: Dictionary) -> bool: return one.what == "act")[-1].body


func check_choosing() -> void:
	var sheet: WorkSheet = await _open(WorkSheet.new())
	need(sheet.resident == 4 and sheet.good == "timber", "the strongest free quib, for what it is best at")
	var trips: Dictionary = site.state.work.idle["4"].trips
	need("Send for %s Timber" % Money.text(trips.timber["4"].haul) in texts(sheet), "what the trip brings")
	need(await press("8 hours", sheet), "hours")
	need("Send for %s Timber" % Money.text(trips.timber["8"].haul) in texts(sheet), "what a longer trip brings")
	sheet.lunch = true
	sheet.good = "berry"
	sheet.draw_state()
	need("Lunch is packed" in texts(sheet) and "In bloom: trips bring 50% more." in texts(sheet), "lunch and weather")
	need("A storm comes in" in texts(sheet) and "22.2%" in texts(sheet), "the warning")
	site.answers["gather"] = func(_body: Dictionary) -> Dictionary:
		site.state.work.idle.erase("4")
		return {"resident": 4, "good": "berry", "sats": "614.4984", "lasts": 28800}
	need(await press("Send for", sheet), "send")
	var sent := _asked()
	need(sent.do == "gather" and sent.resident == 4 and sent.good == "berry" and sent.hours == 8 and sent.lunch, "what is sent")
	need("614.4984 Berry" in main._toast.text and sheet.resident == 1, "told, and on to the next quib")
	Town.remember("hours", 4)


func check_a_good_and_a_quib() -> void:
	var sheet: WorkSheet = await _open(WorkSheet.new("crystal", 1))
	need(sheet.good == "crystal" and sheet.resident == 1 and "Scarce now: trips bring 60% less." in texts(sheet), "as asked")
	sheet = await _open(WorkSheet.new("crystal"))
	need(sheet.resident == 4, "the best for crystal")
	sheet = await _open(WorkSheet.new("berry", 999))
	need(sheet.resident == 4, "an unknown quib")


func check_calling_home() -> void:
	var sheet: WorkSheet = await _open(WorkSheet.new("", 2))
	need("Back in" in texts(sheet), "it is out")
	need(await press("Call home now", sheet), "call home")
	need(_asked().do == "call_home" and _asked().resident == 2, "what is sent")


func check_collecting() -> void:
	site.state.work.out["2"].is_back = true
	await Town.fetch()
	var sheet: WorkSheet = await _open(WorkSheet.new())
	site.answers["collect_all"] = func(_body: Dictionary) -> Dictionary: return {"got": {"crystal": "20.5"}}
	need(await press("Collect " + Money.text(site.state.work.out["2"].sats) + " Crystal", sheet), "collect")
	need("20.5 Crystal" in main._toast.text, "what came")


func check_salvage() -> void:
	site.state.work.storm.is_on = true
	site.state.work.idle["4"].salvage = {"lasts": 1500, "hauls": {"berry": "111", "timber": "22", "crystal": "3.5"}}
	await Town.fetch()
	var sheet: WorkSheet = await _open(WorkSheet.new())
	need("A storm is over the town" in texts(sheet) and "111" in texts(sheet), "salvage is offered")
	need(await press("Salvage, back in 25 min", sheet) and _asked().do == "salvage", "salvage")
	await press("Salvage", sheet)


func check_nobody_free() -> void:
	site.state.work.idle = {}
	site.state.work.out = {}
	await Town.fetch()
	need("None of your quibs is free" in texts(await _open(WorkSheet.new())), "nobody")
	site.state.me = null
	await Town.fetch()
	need("Sign in" in texts(await _open(WorkSheet.new())), "a guest")
	need("Sign in to build" in texts(await _open(BuildSheet.new())), "a guest can't build")


func check_building() -> void:
	var sheet: BuildSheet = await _open(BuildSheet.new())
	need("Room for 4 quibs" in texts(sheet) and "6.8% more from every trip, not 16%" in texts(sheet), "what they give")
	need("For level 2 you still need 13.75 Crystal." in texts(sheet), "what is missing")
	need(await press("Build level 1: 15% less", sheet), "build")
	need(_asked().do == "build" and _asked().what == "shutters" and _asked().level == 1, "what is sent")
	need("Shutters: level 1" in main._toast.text, "told")
