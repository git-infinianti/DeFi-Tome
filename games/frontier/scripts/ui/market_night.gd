class_name MarketNight
extends RefCounted
## The Night Market: the casino of the town, where quibs work night shifts for tips, and where the rent of the casino goes.
## Moving coins to a seat at the casino happens on its page of the site.

signal sheet_wanted(sheet: UiSheet)


static func is_there() -> bool:
	return bool(_state().get("is_open", false))


static func _state() -> Dictionary:
	return Town.state.get("night", {})


func draw(into: Control) -> void:
	var night := _state()
	var intro := LodgeWords.panel(into, "lantern", str(night.get("name", "The night district")))
	intro.add_child(LodgeWords.small("The casino of this town pays in %s. Once a day it pays the town a part of what is bet there: %d%% for the guild that holds the Night Market, %d%% for the tip jar of quibs on a night shift, and the rest for the chest."
		% [Town.name_of("coin"), int(night.dues_percent), int(night.tips_percent)]))
	intro.add_child(LodgeWords.fact("In the tip jar", LodgeWords.coins(night.jar), UiTheme.GOLD))
	intro.add_child(LodgeWords.fact("On shift now", "%s quib%s" % [Money.thousands(int(night.on_shift)), "" if int(night.on_shift) == 1 else "s"]))
	intro.add_child(LodgeWords.fact("For the Night Market", LodgeWords.coins(night.dues)))
	if not Town.me().is_empty():
		intro.add_child(UiTheme.wide_button("Move coins to the casino", "Button", func() -> void: Town.site.go("casino")))
		_draw_mine(into, night)
		_draw_free(into, night)
	else:
		intro.add_child(LodgeWords.small("Sign in to send your own quibs on a night shift."))


func _draw_mine(into: Control, night: Dictionary) -> void:
	var mine: Array = night.get("mine", []).filter(func(one: Dictionary) -> bool: return not Town.quib(int(one.resident)).is_empty())
	if mine.is_empty():
		return
	var column := LodgeWords.panel(into, "lantern", "Your quibs on shift")
	for one: Dictionary in mine:
		var quib := Town.quib(int(one.resident))
		var right := UiTheme.button("Come back", "Quiet", ask_end.bind(quib, one))
		column.add_child(LodgeWords.quib(quib, "Tips so far: %s" % LodgeWords.coins(one.tips), right))
		if quib.left != null:
			column.add_child(LodgeWords.countdown(quib.left, "Shift over in %s", "Shift over now", UiTheme.TIDE))
	var due := Money.to_sats(night.to_collect)
	var collect := UiTheme.wide_button("Collect %s" % LodgeWords.coins(night.to_collect) if due else "No tips to collect yet", "Primary", collect_tips)
	collect.disabled = due == 0
	column.add_child(collect)


func _draw_free(into: Control, night: Dictionary) -> void:
	var column := LodgeWords.panel(into, "bell", "Send a quib on a night shift")
	var free := Town.quibs(true).filter(func(one: Dictionary) -> bool: return not one.is_helper and one.hold != "rented")
	if free.is_empty():
		column.add_child(LodgeWords.small("No grown quib of yours is free right now. The town helper can only gather."))
	for quib: Dictionary in free:
		column.add_child(LodgeWords.quib(quib, "About %s an hour" % LodgeWords.about(per_hour(quib)),
			UiTheme.button("Shift", "Button", ask_shift.bind(quib))))


## What a quib gets in an hour at the tips of now, in satoshis as text.
static func per_hour(quib: Dictionary) -> String:
	return Money.plain(roundi(Money.to_sats(_state().get("per_hour", "0")) * float(quib.power) / 100.0))


func ask_shift(quib: Dictionary) -> void:
	var sheet := UiSheet.new("Night shift?", "%s works at the casino and shares the tip jar with the other quibs on shift, hour by hour." % quib.name)
	sheet.body.add_child(UiTheme.line("coin", "About %s an hour now. It changes with the jar and the number of quibs on shift." % LodgeWords.about(per_hour(quib))))
	sheet.body.add_child(UiTheme.line("lantern", "It can come back at any time, with what it earned so far."))
	for hours: int in _state().get("hours", [4, 8]):
		sheet.add_button("%d hours" % hours, "Primary" if hours == 8 else "Button",
			_do.bind("night_shift", {"resident": int(quib.id), "hours": hours}, "%s is on a night shift now." % quib.name))
	sheet_wanted.emit(sheet)


func ask_end(quib: Dictionary, one: Dictionary) -> void:
	var sheet := UiSheet.new("Come back now?", "%s stops its shift and gets what it earned so far, about %s." % [quib.name, LodgeWords.coins(one.tips)])
	sheet.add_button("Come back", "Primary", _do.bind("night_end", {"resident": int(quib.id)}, "%s is back from its shift." % quib.name))
	sheet.add_button("Stay on shift", "Quiet")
	sheet_wanted.emit(sheet)


func collect_tips() -> void:
	var got: Dictionary = await Town.do("night_collect")
	if got.has("tips"):
		Sfx.play("chip")
		Town.told.emit("You got %s in tips." % LodgeWords.coins(got.tips), true)


func _do(what: String, data: Dictionary, told: String) -> void:
	if (await Town.do(what, data)).has("done"):
		Sfx.play("light")
		Town.told.emit(told, true)
