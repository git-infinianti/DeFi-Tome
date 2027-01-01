class_name DesksScreen
extends QuiberyScreen
## The five desks and their clerks. A clerk is a grown quib that stays in its owner's wallet; it can't also live in a town or
## work for a company on the Quib Exchange.

var _choosing := ""


func fill() -> void:
	if signed_out():
		return
	problems()
	for desk: Dictionary in Keep.state.get("desks", []):
		_desk(desk)
	note("A clerk learns only from real, confirmed work at its desk. Skill lets it find more orders, and a skilled lender warns "
		+ "sooner about your loans. It never brings coins by itself.")


func _desk(desk: Dictionary) -> void:
	var lines: Array = [str(desk.job)]
	var clerk := Keep.clerk_at(str(desk.id))
	if not desk.is_open:
		lines.append(UiTheme.label("Opens at a higher rank.", UiTheme.SMALL, UiTheme.WARN))
		card(str(desk.name), lines)
		return
	if clerk.is_empty():
		if _choosing == desk.id:
			lines += _choices(str(desk.id))
		else:
			lines.append(UiTheme.wide_button("Seat a clerk", "Primary", _choose.bind(str(desk.id))))
		card(str(desk.name), lines)
		return
	var who := UiTheme.row(10)
	who.add_child(UiTheme.sprite(str(clerk.get("form", "solquib")), 44))
	var words := UiTheme.column(2)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.add_child(UiTheme.title(str(clerk.name), UiTheme.BODY))
	words.add_child(UiTheme.label("%s · %s clerk" % [clerk.rarity, clerk.skill_name], UiTheme.SMALL, UiTheme.GOLD))
	var next: Variant = clerk.get("next_skill")
	var growth := count(int(clerk.works), "piece of work", "pieces of work")
	if next != null:
		growth += ", %d more to the next skill" % (int(next) - int(clerk.works))
	words.add_child(UiTheme.label(growth + ". Finds %s a day." % count(int(clerk.finds), "order"), UiTheme.SMALL, UiTheme.MUTED))
	who.add_child(words)
	lines.append(who)
	lines.append(UiTheme.wide_button("Let it rest", "Quiet", _rest.bind(str(desk.id))))
	card(str(desk.name), lines, UiTheme.GOLD)


func _choices(desk: String) -> Array:
	var found: Array = []
	var wallet: Array = Keep.state.get("wallet", [])
	if wallet.is_empty():
		found.append(UiTheme.label("No grown quib is in your wallet. Raise one in Quibloom, or take one out of a town.", UiTheme.SMALL, UiTheme.WARN))
		found.append(UiTheme.wide_button("Go to Quibloom", "Quiet", Keep.go.bind("quibloom")))
	for quib: Dictionary in wallet:
		var line := UiTheme.row(8)
		line.add_child(UiTheme.sprite(str(quib.get("form", "solquib")), 32))
		var text := "%s · %s" % [quib.name, quib.rarity]
		if str(quib.get("desk", "")) != "":
			text += " · now the %s" % Keep.desk_name(str(quib.desk)).to_lower()
		if str(quib.why_not) != "":
			text += "\n" + str(quib.why_not)
		line.add_child(UiTheme.label(text, UiTheme.SMALL, UiTheme.TEXT if str(quib.why_not) == "" else UiTheme.MUTED))
		var seat := UiTheme.button("Seat", "Primary", _seat.bind(desk, int(quib.id)))
		seat.disabled = str(quib.why_not) != ""
		line.add_child(seat)
		found.append(line)
	found.append(UiTheme.button("Not now", "Plain", _choose.bind("")))
	return found


func _choose(desk: String) -> void:
	_choosing = desk
	draw_state()


func _seat(desk: String, quib: int) -> void:
	_choosing = ""
	await Keep.do("seat", {"desk": desk, "quib": quib})


func _rest(desk: String) -> void:
	await Keep.do("unseat", {"desk": desk})
