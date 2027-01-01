extends "res://tests/checks_base.gd"
## The Night Market: the tab of the market in a town with a casino, and quibs on a night shift.


func _open() -> void:
	main.go("market")
	await frames()
	main.screen.show_tab("night")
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


func check_the_tab_is_only_there_with_a_casino() -> void:
	main.go("market")
	await frames()
	need(await press("Night") == true, "a town with a casino has the tab")
	need("Night Garden" in texts() and "1,200 Spark" in texts(), "the casino and its tip jar")
	need("30% for the guild that holds the Night Market" in texts(), "where the rent goes")
	await _say(func(state: Dictionary) -> void: state.night = {"is_open": false})
	need(not "Night Garden" in texts() and "Stalls" in texts(), "without one the tab is gone, and the stalls are shown")
	need(await press("Night") == false, "and there is no such button")


func check_sending_a_quib_on_shift() -> void:
	await _open()
	need("Night Murkquib with a Scarf" in texts() and "About 0.4905 Spark an hour" in texts(), "a free quib and what it would get")
	need(not "Town helper" in texts(), "the helper only gathers")
	await press("Shift", main.screen._list)
	need("shares the tip jar" in texts(main.sheet), "what a shift is, before")
	await press("8 hours", main.sheet)
	need(_last()["do"] == "night_shift" and _last().resident == 4 and _last().hours == 8, "it is sent for 8 hours")


func check_coming_back_and_tips() -> void:
	await _say(func(state: Dictionary) -> void:
		state.me.residents[3].merge({"job": "shift", "job_name": "On a night shift", "left": 21600, "lasts": 28800}, true)
		state.night.mine = [{"resident": 4, "tips": "0.9997"}]
		state.night.to_collect = "0.9997")
	await _open()
	need("Tips so far: 0.9997 Spark" in texts() and "Shift over in" in texts(), "a quib on shift")
	site.answers["night_collect"] = func(_body: Dictionary) -> Dictionary: return {"tips": "0.9997"}
	need(await press("Collect 0.9997 Spark"), "tips can be collected")
	need(_last()["do"] == "night_collect" and main._toast.text == "You got 0.9997 Spark in tips.", "and it is told")
	need(await press("Come back"), "it can come back")
	await press("Come back", main.sheet)
	need(_last()["do"] == "night_end" and _last().resident == 4, "it comes back")


func check_the_casino_is_one_tap_away() -> void:
	await _open()
	await press("Move coins to the casino")
	need(site.went.back() == "casino", "the page of the night district opens")
