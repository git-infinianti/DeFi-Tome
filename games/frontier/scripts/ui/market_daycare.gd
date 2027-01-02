class_name MarketDaycare
extends RefCounted
## The daycare: grown quibs of any player raise eggs and baby quibs, in twice the time that they had left to grow in Quibloom, and a day.
## Owners pay the upkeep ahead in EVR, and it goes to the players whose quibs look after them.

signal sheet_wanted(sheet: UiSheet)

const RAISES := {"sun": "sun-fed quibs", "moon": "moon-fed quibs", "thin": "quibs like those raised with little care"}


static func is_there() -> bool:
	return bool(_state().get("is_open", false))


static func _state() -> Dictionary:
	return Town.state.get("daycare", {})


func draw(into: Control) -> void:
	var daycare := _state()
	var intro := LodgeWords.panel(into, "bloom", "Daycare")
	intro.add_child(LodgeWords.small("Grown quibs raise eggs and baby quibs here. A quibling takes twice the time that it had left to grow in Quibloom, and a day. You pay its upkeep ahead in %s, a little more than raising it yourself, and it goes to the players whose quibs look after it."
		% Town.name_of("evr")))
	var caretakers: Array = daycare.get("caretakers", [])
	intro.add_child(LodgeWords.fact("Caretakers", "%d, each for %d quiblings" % [caretakers.size(), int(daycare.get("places", 0))]))
	if Town.me().is_empty():
		intro.add_child(LodgeWords.small("Sign in to bring a quibling, or to let a quib of yours look after them."))
		return
	intro.add_child(LodgeWords.fact("Your %s in town" % Town.name_of("evr"), RuneWords.evr(Money.plain(Town.has("evr"))), UiTheme.GOLD))
	_draw_mine(into, daycare)
	_draw_caretakers(into, daycare, caretakers)
	_draw_free(into)


func _draw_mine(into: Control, daycare: Dictionary) -> void:
	var mine: Array = daycare.get("mine", []).filter(func(one: Dictionary) -> bool: return not Town.quib(int(one.resident)).is_empty())
	if mine.is_empty():
		return
	var column := LodgeWords.panel(into, "bloom", "Your quiblings")
	for one: Dictionary in mine:
		var quib := Town.quib(int(one.resident))
		var cared: bool = one.status == "cared"
		var below := "With %s" % one.caretaker_name if cared else "Waiting for a caretaker"
		var buttons := UiTheme.row(4)
		buttons.add_child(UiTheme.button("Pay ahead", "Button", ask_pay.bind(quib, one)))
		column.add_child(LodgeWords.quib(quib, below, buttons))
		if cared:
			column.add_child(LodgeWords.countdown(one.left, "Grown in %s of care", "Grown now", UiTheme.TIDE))
			if one.paid_for != null and float(one.paid_for) < float(one.left):
				column.add_child(LodgeWords.countdown(one.paid_for, "Paid for %s more", "Its upkeep is used up", UiTheme.WARN))
		else:
			column.add_child(LodgeWords.small("%s of care to go. Paid ahead: %s." % [Town.duration(float(one.left)), RuneWords.evr(one.ahead)]))
		column.add_child(UiTheme.wide_button("Take %s home" % quib.name, "Quiet", ask_home.bind(quib, one)))


func _draw_caretakers(into: Control, daycare: Dictionary, caretakers: Array) -> void:
	if caretakers.is_empty():
		return
	var column := LodgeWords.panel(into, "bell", "Caretakers")
	for one: Dictionary in caretakers:
		var skill := "new" if int(one.skill) == 0 else "%d%% skilled" % int(one.skill)
		var extra := "" if int(one.extra) == 0 else ", %d%% more a day" % int(one.extra)
		var right: Control = UiTheme.button("Stop", "Quiet", ask_stop.bind(one)) if one.is_mine else LodgeWords.badge("%d free" % int(one.room), UiTheme.TIDE if int(one.room) else UiTheme.MUTED)
		var quib := Town.quib(int(one.resident)) if one.is_mine else {"id": one.resident, "name": one.name, "form": one.form, "is_helper": false, "picture": ""}
		var about := "Raises %s. %s%s" % [RAISES.get(one.raises, RAISES.sun), skill.capitalize() if skill == "new" else skill, extra]
		if one.get("is_town", false):
			about = "Works for the town until a player's caretaker has room. Raises %s, at the price of a new caretaker. Its pay goes to the town." % RAISES.get(one.raises, RAISES.sun)
		column.add_child(LodgeWords.quib(quib, about, right))
	column.add_child(LodgeWords.small("A caretaker gets more skilled with each quibling that it raises, up to %d. A fully skilled one costs %d%% more a day, and the quibs that it raises are %d%% stronger while they live here."
		% [int(daycare.skilled), int(daycare.skill_fee), int(daycare.skill_power)]))


func _draw_free(into: Control) -> void:
	var column := LodgeWords.panel(into, "bell", "Let a quib look after quiblings")
	var free := Town.quibs(true).filter(func(one: Dictionary) -> bool: return not one.is_helper and one.hold != "rented")
	if free.is_empty():
		column.add_child(LodgeWords.small("No grown quib of yours is free right now. The town helper can only gather."))
	for quib: Dictionary in free:
		column.add_child(LodgeWords.quib(quib, "Earns the upkeep of the quiblings it raises", UiTheme.button("Care", "Button", ask_care.bind(quib))))


func ask_care(quib: Dictionary) -> void:
	var sheet := UiSheet.new("Look after quiblings?", "%s looks after up to %d quiblings of any player, and you get their upkeep for each second of care." % [quib.name, int(_state().get("places", 0))])
	sheet.body.add_child(UiTheme.line("bloom", "The quiblings that it raises grow up like it did: sun-fed, moon-fed, or like a quib raised with little care."))
	sheet.body.add_child(UiTheme.line("lantern", "It can stop at any time. Its quiblings then wait for another caretaker."))
	sheet.add_button("Care", "Primary", _do.bind("daycare_care", {"resident": int(quib.id)}, "%s looks after quiblings now." % quib.name))
	sheet.add_button("Not now", "Quiet")
	sheet_wanted.emit(sheet)


func ask_stop(one: Dictionary) -> void:
	var sheet := UiSheet.new("Stop caring?", "%s stops, and gets the upkeep up to now. Its quiblings wait for another caretaker, with the care that they had." % one.name)
	sheet.add_button("Stop", "Primary", _do.bind("daycare_stop", {"resident": int(one.resident)}, "%s is resting now." % one.name))
	sheet.add_button("Go on caring", "Quiet")
	sheet_wanted.emit(sheet)


func ask_pay(quib: Dictionary, one: Dictionary) -> void:
	var a_day := Money.to_sats(str(one.price))
	var service := Money.to_sats(_state().get("coin_service", "0"))
	var sheet := UiSheet.new("Pay ahead?", "%s needs %s more of care. Its upkeep is %s a day now." % [quib.name, Town.duration(float(one.left)), RuneWords.evr(one.price)])
	sheet.body.add_child(UiTheme.line("evr", "From your %s in town. What is not used comes back when it is grown or you take it home." % Town.name_of("evr")))
	if service > 0:
		sheet.body.add_child(UiTheme.line("coin", "Each payment also costs %s in a local, non-refundable service fee." % LodgeWords.coins(Money.plain(service))))
	var all_days := mini(int(_state().get("days", 60)), ceili(float(one.left) / 86400.0))
	var choices: Array[int] = []
	for days: int in [1, 3, all_days]:
		if days >= 1 and days <= all_days and days not in choices:
			choices.append(days)
	for days: int in choices:
		var words := "All %d days" % days if days == all_days and days > 3 else LodgeWords.span(days)
		var button := sheet.add_button("%s, %s" % [words, RuneWords.evr(Money.plain(a_day * days))], "Primary" if days == all_days else "Button",
			_do.bind("daycare_pay", {"resident": int(quib.id), "days": days, "max_coin_fee": Money.plain(service)}, "The upkeep of %s is paid ahead." % quib.name))
		button.disabled = Town.has("evr") < a_day * days or Town.has("coin") < service
	sheet.add_button("Not now", "Quiet")
	sheet_wanted.emit(sheet)


func ask_home(quib: Dictionary, one: Dictionary) -> void:
	var sheet := UiSheet.new("Take it home?", "%s comes back to your cabin, still a quibling, and keeps the care that it had. What was paid ahead and not used comes back to you." % quib.name)
	sheet.add_button("Take home", "Primary", _do.bind("daycare_home", {"resident": int(quib.id)}, "%s is back in your cabin." % quib.name))
	sheet.add_button("Leave it there", "Quiet")
	sheet_wanted.emit(sheet)


func _do(what: String, data: Dictionary, told: String) -> void:
	if (await Town.do(what, data)).has("done"):
		Sfx.play("light")
		Town.told.emit(told, true)
