class_name RanksScreen
extends QuiberyScreen
## The ranks, what each needs and opens, the seal, and the record that proves it all.


func fill() -> void:
	var state := Keep.state
	if not Keep.is_signed_in():
		card("How the Quibery works", [
			"Your grown quibs run a treasury. Each day they find real chances: pools out of line with the fair price, "
			+ "loans in trouble, savings that pay well, prices to report. You act on them with real transactions and pay the "
			+ "network fee, and you earn what those transactions earn. Nothing is paid for playing.",
			UiTheme.wide_button("Sign in to open your vault", "Primary", Keep.go.bind("login")),
		])
	var have: Dictionary = state.get("progress", {})
	var mine := int(state.get("rank", {}).get("number", -1))
	if Keep.is_signed_in():
		note("So far: %s on %s at %s, and %s done." % [
			count(int(have.get("works", 0)), "piece of work", "pieces of work"), count(int(have.get("days", 0)), "day"),
			count(int(have.get("desks", 0)), "desk"), count(int(have.get("orders", 0)), "order")])
	for rank: Dictionary in state.get("ranks", []):
		_rank(rank, mine)
	if Keep.is_signed_in():
		_seal()
		var record: Dictionary = state.get("record", {})
		card("Your record", [
			"Every step in your vault is an entry that holds the fingerprint of the one before, so none can be changed or left out. "
			+ "Each piece of work is a transaction on the network. Anyone can replay it and get your rank.",
			"%d entries. Fingerprint %s…" % [int(record.get("entries", 0)), str(record.get("head", "")).left(16)],
			UiTheme.wide_button("See the whole record", "Quiet", Keep.go.bind("record")),
		])


func _rank(rank: Dictionary, mine: int) -> void:
	var number := int(rank.number)
	var needs: Dictionary = rank.needs
	var lines: Array = []
	if number > 0:
		var text := "Needs %d pieces of work on %d days at %d desks, and %d orders done" % [
			int(needs.works), int(needs.days), int(needs.desks), int(needs.orders)]
		for also: String in needs.get("also", []):
			text += ", and " + also
		lines.append(text + ".")
	var desks: Array = []
	for desk: String in rank.desks:
		desks.append(Keep.desk_name(desk))
	lines.append("Desks: %s. Orders a day: %d. Your room: %s." % [", ".join(desks), int(rank.orders_a_day), rank.room])
	if Keep.is_signed_in() and number == mine + 1 and rank.missing.size():
		lines.append(UiTheme.label("Still to go: " + ", ".join(rank.missing) + ".", UiTheme.SMALL, UiTheme.TEXT))
	if str(rank.get("sealed", "")) != "":
		lines.append(UiTheme.label("Sealed: " + str(rank.sealed), UiTheme.SMALL, UiTheme.GOLD))
	var heading := str(rank.name) + ("  · you are here" if number == mine else "")
	card(heading, lines, UiTheme.GOLD if number == mine else UiTheme.LINE)


func _seal() -> void:
	var state := Keep.state
	var lines: Array = [
		"A one-of-a-kind item in your wallet for each rank. Its details list the transactions behind the rank and your record's "
		+ "fingerprint, following the Evrmore metadata spec, so any site can check it. You pay %s EVR, which the network burns for "
		% str(state.get("seal_cost", "5")) + "every new one-of-a-kind item, and the network fee.",
	]
	for one: Dictionary in state.get("seals", []):
		lines.append("%s: %s (%s)" % [one.name, one.asset, "in your wallet" if one.status == "confirmed" else "waiting for the network"])
	if state.get("can_seal", false):
		lines.append(UiTheme.wide_button("Make my seal", "Primary", Keep.go.bind("seal")))
	card("The Quibery Seal", lines)
