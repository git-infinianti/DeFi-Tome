class_name LodgeSavings
extends VBoxContainer
## The savings tab: what the player has there, what it earns and from whom, and what can go wrong.

signal sheet_wanted(sheet: UiSheet)

var granary: Dictionary


func _init() -> void:
	granary = Town.state.get("granary", {})
	add_theme_constant_override("separation", 10)
	mouse_filter = MOUSE_FILTER_IGNORE
	if not granary.has("saved"):
		add_child(UiTheme.label("The savings are not open yet.", UiTheme.BODY, UiTheme.MUTED, true))
		return
	if granary.mine != null:
		_draw_mine(granary.mine)
	else:
		add_child(UiTheme.label("Sign in to save coins of your own.", UiTheme.BODY, UiTheme.MUTED, true))
	_draw_all()
	_draw_risk()


func _draw_mine(mine: Dictionary) -> void:
	var column := LodgeWords.panel(self, "granary", "Your savings")
	var worth := Money.to_sats(mine.worth)
	column.get_child(0).add_child(UiTheme.word(Money.text(LodgeWords.whole(mine.worth)), 22, UiTheme.GOLD, true))
	if worth > 0:
		if Money.to_sats(mine.lost) > 0:
			column.add_child(LodgeWords.fact("Less than you put in, by", LodgeWords.about(mine.lost), UiTheme.WARN))
		else:
			column.add_child(LodgeWords.fact("Earned so far", LodgeWords.about(mine.earned), UiTheme.TIDE))
		column.add_child(LodgeWords.fact("Earns now, each day", LodgeWords.about(mine.per_day)))
	else:
		column.add_child(LodgeWords.small("Put in coins that you don't need right now. They are lent to other players, and you get a part of the interest that those pay."))
	var row := UiTheme.row(6)
	var put := UiTheme.wide_button("Put in", "Primary", ask_save)
	put.disabled = Town.has("coin") <= 0
	row.add_child(put)
	var take := UiTheme.wide_button("Take out", "Button", ask_take)
	take.disabled = Money.to_sats(mine.can_take) <= 0
	row.add_child(take)
	column.add_child(row)
	if worth > Money.to_sats(mine.can_take):
		column.add_child(LodgeWords.small("You can take out %s right now. The rest is lent out and comes back as loans are paid." % LodgeWords.coins(mine.can_take), UiTheme.WARN))


func _draw_all() -> void:
	var column := LodgeWords.panel(self, "chest", "Everybody's savings")
	column.add_child(LodgeWords.fact("Savers get now, a year", LodgeWords.percent(granary.saver_rate), UiTheme.TIDE))
	column.add_child(LodgeWords.fact("Borrowers pay now, a year", LodgeWords.percent(granary.rate)))
	column.add_child(LodgeBar.new(float(granary.lent_percent), float(granary.full_percent), float(granary.full_percent)))
	column.add_child(LodgeWords.small("%s of %s is lent out (%s)." % [Money.text(LodgeWords.whole(granary.lent)), LodgeWords.about(granary.saved),
		LodgeWords.percent(granary.lent_percent)], UiTheme.TEXT))
	column.add_child(LodgeWords.small("The more is lent out, the higher the interest: %s with nothing lent, %s at the line, %s when all is lent." % [
		LodgeWords.percent(granary.rates[0]), LodgeWords.percent(granary.rates[1]), LodgeWords.percent(granary.rates[2])]))
	column.add_child(LodgeWords.small("Every coin of interest is paid by a borrower. Savers get %d%% of it, the town keeps %d%%. The town saves here too: %s." % [
		100 - int(granary.cut_percent), int(granary.cut_percent), LodgeWords.about(granary.by_town)]))


func _draw_risk() -> void:
	var column := LodgeWords.panel(self, "lantern", "Good to know")
	column.add_child(LodgeWords.small("Every loan has security worth more than the loan. If prices fall so fast that the security no longer covers it, the loss is shared by all savers. Nobody makes up for it."))
	column.add_child(LodgeWords.small("Lost that way so far: %s." % ("nothing" if Money.to_sats(granary.lost) == 0 else LodgeWords.about(granary.lost)), UiTheme.TEXT))


func ask_save() -> void:
	var sheet := AmountSheet.new("Put into savings", "You can take it out again whenever enough is not lent out. Right now savers get %s a year." % LodgeWords.percent(granary.saver_rate),
		1, Town.has("coin"))
	sheet.chosen.connect(func(sats: int) -> void:
		var got: Dictionary = await Town.do("save", {"amount": Money.plain(sats)})
		if got.has("saved"):
			Sfx.play("chip")
			Town.told.emit("You saved %s." % LodgeWords.coins(got.saved), true))
	sheet_wanted.emit(sheet)


func ask_take() -> void:
	var most := Money.to_sats(granary.mine.can_take)
	var is_all := most == Money.to_sats(granary.mine.worth)
	var sheet := AmountSheet.new("Take out of savings", "It is in your purse at once." if is_all else "The rest is lent out right now.", 1, most)
	sheet.chosen.connect(func(sats: int) -> void:
		var got: Dictionary = await Town.do("take_savings", {"all": true} if is_all and sats == most else {"amount": Money.plain(sats)})
		if got.has("taken"):
			Sfx.play("chip")
			Town.told.emit("You took out %s." % LodgeWords.coins(got.taken), true))
	sheet_wanted.emit(sheet)
