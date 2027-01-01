class_name OrdersScreen
extends QuiberyScreen
## The order board: real chances that the clerks found today. Taking one opens the page of the site where it is done, with the
## password, like every transaction. The site sees when it is done and counts it.

const TIES := {"town": "Town coin", "company": "Company coin"}


func fill() -> void:
	if signed_out():
		return
	var state := Keep.state
	problems()
	var taken := int(state.get("taken_today", 0))
	var most := int(state.get("orders_a_day", 0))
	note("Orders taken today: %d of %d. Each desk with a clerk finds orders; a more skilled clerk finds more." % [taken, most])
	var board: Array = state.get("board", [])
	if state.get("clerks", []).is_empty():
		card("No clerks yet", [
			"Orders are found by your clerks. Seat a grown quib from your wallet at a desk, and its orders show up here.",
			UiTheme.wide_button("Seat a clerk", "Primary", go.emit.bind("desks")),
		])
		return
	if board.is_empty():
		card("Nothing to do right now", [
			"Your clerks found no chances today. That is fine: nothing is out of line. Look again later, "
			+ "or seat clerks at more desks.",
		])
	for order: Dictionary in board:
		_order(order, taken < most)


func _order(order: Dictionary, can_take: bool) -> void:
	var lines: Array = []
	var head := UiTheme.row(6)
	head.add_child(UiTheme.word(Keep.desk_name(str(order.desk)), 11, UiTheme.MUTED))
	if str(order.get("tie", "")) != "":
		head.add_child(UiTheme.word("· %s: %s" % [TIES.get(order.tie, ""), order.tie_name], 11, UiTheme.TIDE))
	lines.append(head)
	lines.append(UiTheme.title(str(order.title), UiTheme.BODY))
	lines.append(str(order.why))
	lines.append(UiTheme.label("What you earn: " + str(order.earns), UiTheme.SMALL, UiTheme.TEXT))
	var buttons := UiTheme.row(8)
	if order.done:
		buttons.add_child(UiTheme.word("Done. It counts towards your rank.", UiTheme.SMALL, UiTheme.GOLD, true))
	elif order.taken:
		buttons.add_child(UiTheme.wide_button("Do it", "Primary", Keep.site.go.bind(str(order.url))))
		buttons.add_child(UiTheme.button("Drop", "Quiet", _drop.bind(str(order.id))))
	else:
		var take := UiTheme.wide_button("Take it", "Primary", _take.bind(str(order.id)))
		take.disabled = not can_take
		buttons.add_child(take)
	lines.append(buttons)
	card("", lines, UiTheme.GOLD if order.taken and not order.done else UiTheme.LINE)


func _take(id: String) -> void:
	var result := await Keep.do("take", {"order": id})
	if result.has("url"):
		Sfx.play("collect")
		Keep.site.go(str(result.url))


func _drop(id: String) -> void:
	await Keep.do("drop", {"order": id})
