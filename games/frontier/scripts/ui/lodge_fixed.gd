class_name LodgeFixed
extends RefCounted
## Savings for a fixed time: what the town offers, and the certificates of the player.

signal sheet_wanted(sheet: UiSheet)


func draw(into: Control) -> void:
	var fixed: Dictionary = Town.state.get("certificates", {})
	var terms: Array = fixed.get("terms", [])
	var mine: Array = fixed.get("mine", [])
	if terms.is_empty() and mine.is_empty():
		return
	var column := LodgeWords.panel(into, "scroll", "Fixed savings")
	for one: Dictionary in mine:
		column.add_child(_certificate(one))
	if terms.is_empty():
		return
	column.add_child(LodgeWords.small("Leave coins here for a fixed time and get a certificate. They are not lent to anybody, and all the interest is put aside on the first day. "
		+ "Whoever has the certificate at the end is paid, so you can also give it away or sell it."))
	for one: Dictionary in terms:
		var row := UiTheme.row(6)
		row.add_child(LodgeWords.two_lines("%d days" % int(one.days), "%s a year" % LodgeWords.percent(one.rate), UiTheme.TIDE))
		var choose := UiTheme.button("Choose", "Button", ask.bind(one))
		choose.disabled = Town.has("coin") <= 0 or Money.to_sats(one.most) <= 0
		row.add_child(choose)
		column.add_child(row)
	if terms.all(func(one: Dictionary) -> bool: return Money.to_sats(one.most) <= 0):
		column.add_child(LodgeWords.small("The chest can't promise more interest right now. Look again when other certificates were paid out.", UiTheme.WARN))


## "ends in 12 d 3 h"
static func when(one: Dictionary) -> String:
	return "can be paid out" if one.is_over else "ends in %s" % Town.duration(maxf(1.0, float(Town.left(one.left))))


static func promise(one: Dictionary) -> String:
	var all := Money.plain(Money.to_sats(one.saved) + Money.to_sats(one.interest))
	return "It pays %s now." % LodgeWords.coins(all) if one.is_over else "It pays %s at the end, and %s." % [LodgeWords.coins(all), when(one)]


func _certificate(one: Dictionary) -> Control:
	var inside := UiTheme.column(6)
	inside.add_child(LodgeWords.fact("%s for %d days" % [LodgeWords.coins(one.saved), int(one.days)], "+ " + LodgeWords.coins(one.interest), UiTheme.TIDE))
	inside.add_child(LodgeWords.small(promise(one)))
	inside.add_child(UiTheme.wide_button("Get paid" if one.is_over else "Get the coins back early", "Primary" if one.is_over else "Quiet", cash.bind(one) if one.is_over else ask_early.bind(one)))
	return UiTheme.panel(inside, UiTheme.LINE, UiTheme.INPUT)


func ask(term: Dictionary) -> void:
	var sheet := AmountSheet.new("Save for %d days" % int(term.days), "%s a year, fixed. If you take the coins back before the end, you get no interest." % LodgeWords.percent(term.rate),
		1, mini(Town.has("coin"), Money.to_sats(term.most)))
	sheet.chosen.connect(func(sats: int) -> void:
		var got: Dictionary = await Town.do("fix_savings", {"amount": Money.plain(sats), "days": int(term.days)})
		if got.has("certificate"):
			Sfx.play("chip")
			Town.told.emit("You saved %s and get %s more at the end." % [LodgeWords.coins(got.saved), LodgeWords.coins(got.interest)], true))
	sheet_wanted.emit(sheet)


func ask_early(one: Dictionary) -> void:
	var sheet := UiSheet.new("Get it back early?", "You get your %s back, but not the interest of %s. You could also sell the certificate on the notice board." % [LodgeWords.coins(one.saved), LodgeWords.coins(one.interest)])
	sheet.add_button("Take %s and no interest" % LodgeWords.coins(one.saved), "Primary", cash.bind(one, true))
	sheet_wanted.emit(sheet)


func cash(one: Dictionary, is_early := false) -> void:
	var body := {"certificate": int(one.id)}
	if is_early:
		body["early"] = true
	var got: Dictionary = await Town.do("cash_certificate", body)
	if got.has("paid"):
		Sfx.play("collect")
		Town.told.emit("You got %s." % LodgeWords.coins(got.paid), true)
