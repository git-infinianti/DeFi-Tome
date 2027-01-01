extends "res://tests/checks_base.gd"
## The daycare: the tab of the market in a town with one, quiblings that grown quibs raise, and caretakers.


func _open() -> void:
	main.go("market")
	await frames()
	main.screen.show_tab("daycare")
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


func check_the_tab_is_only_there_with_a_daycare() -> void:
	main.go("market")
	await frames()
	need(await press("Daycare") == true, "a town with a daycare has the tab")
	need("Caretakers" in texts() and "1, each for 3 quiblings" in texts(), "how many look after quiblings")
	await _say(func(state: Dictionary) -> void: state.daycare = {"is_open": false})
	need(await press("Daycare") == false, "without one there is no such button")


func check_a_quibling_in_the_daycare() -> void:
	await _open()
	need("Your quiblings" in texts() and "With Sun Solquib" in texts(), "a quibling and its caretaker")
	need("Grown in" in texts(), "how much care it still needs")
	need("Raises sun-fed quibs. 40% skilled, 20% more a day" in texts(), "what the caretaker raises, and its skill")
	await press("Pay ahead")
	need("Its upkeep is 0.0565" in texts(main.sheet), "what a day costs")
	need(await press("1 day, 0.0565", main.sheet), "a day can be paid")
	need(_last()["do"] == "daycare_pay" and _last().resident == 6 and _last().days == 1, "a day is paid ahead")


func check_taking_it_home() -> void:
	await _open()
	await press("Take Fern Fernquib home")
	await press("Take home", main.sheet)
	need(_last()["do"] == "daycare_home" and _last().resident == 6, "it comes home")


func check_a_quibling_does_not_work() -> void:
	need(Town.quibs().all(func(one: Dictionary) -> bool: return int(one.id) != 6), "a quibling is not among the quibs that work")
	need(not Town.quib(6).is_empty(), "but the daycare finds it")


func check_a_quib_becomes_a_caretaker() -> void:
	await _open()
	need("Let a quib look after quiblings" in texts() and "Night Murkquib with a Scarf" in texts(), "a free quib")
	await press("Care", main.screen._list)
	need("up to 3 quiblings" in texts(main.sheet), "what it does, before")
	await press("Care", main.sheet)
	need(_last()["do"] == "daycare_care" and _last().resident == 4, "it looks after quiblings")
