class_name LedgerScreen
extends QuiberyScreen
## What the clerks report: what happened since the last visit, and what the player holds in the Counting House now.

const NEWS := {
	"work": "Work done", "done": "Order finished", "unseat": "A clerk left its desk", "seal": "Seal made",
}


func fill() -> void:
	if signed_out():
		return
	var state := Keep.state
	var room := VaultRoom.new()
	room.custom_minimum_size.y = 190
	room.rank = int(state.get("rank", {}).get("number", 0))
	for clerk: Dictionary in state.get("clerks", []):
		room.clerks.append(str(clerk.get("form", "solquib")))
	list.add_child(UiTheme.panel(room, UiTheme.LINE, Color.TRANSPARENT))
	problems()
	var news: Array = state.get("news", [])
	if news.size():
		var lines: Array = []
		for one: Dictionary in news.slice(maxi(0, news.size() - 8)):
			lines.append(_news_line(one))
		if news.size() > 8:
			lines.append("And %d more in your record." % (news.size() - 8))
		lines.append(UiTheme.wide_button("Got it", "Quiet", _seen))
		card("Since you were here", lines, UiTheme.GOLD)
	for name: String in state.get("left", []):
		note("%s is no longer in your wallet, so it left its desk." % name, UiTheme.WARN)
	var rows: Array = state.get("ledger", [])
	if rows.is_empty() and str(state.get("node_problem", "")) == "":
		card("Nothing in the Counting House yet", [
			"Your clerks report here on what you hold: shares of pools, coins you lent, loans and savings certificates. "
			+ "Seat a clerk at a desk and take an order to start.",
			UiTheme.wide_button("Seat a clerk", "Primary", go.emit.bind("desks")),
		])
	for row: Dictionary in rows:
		var body := card(row.title, [row.words], UiTheme.WARN if row.alert else UiTheme.LINE)
		body.get_child(0).add_theme_color_override("font_color", UiTheme.WARN if row.alert else UiTheme.TEXT)
	if str(state.get("quibery_rate", "")) != "":
		var words: Array = [
			"The Quibery is the central bank of the quib games. Its admins set this rate, and town savings, town loans, "
			+ "fixed savings and Quibloom interest follow it, each with a margin of its own. Every change is written down for anyone to check.",
		]
		if str(state.get("rate_note", "")) != "":
			words.append(str(state.rate_note))
		if str(state.get("market_rate", "")) != "":
			words.append("Borrowers here pay %s%% a year on average now: savings above the Quibery rate pay well, loans above it cost a lot." % state.market_rate)
		card("The Quibery rate: %s%% a year" % state.quibery_rate, words)
	note("Everything here is read from the Evrmore network. Your shares, receipts, loan tickets and certificates stay in your own wallet.")


func _news_line(one: Dictionary) -> Control:
	var words := str(one.get("summary", ""))
	var kind := str(one.kind)
	if kind == "done":
		words = "An order you took is done."
	elif kind == "unseat":
		words = "%s: %s" % [Keep.desk_name(str(one.data.get("desk", ""))), str(one.data.get("why", "")).replace("_", " ")]
	elif kind == "seal":
		words = "Your seal is in your wallet."
	var line := UiTheme.row(6)
	line.add_child(UiTheme.sprite("coin" if kind == "work" else ("crown" if kind == "seal" else "bell"), 18))
	var text := UiTheme.label("%s. %s" % [NEWS.get(kind, kind), words], UiTheme.SMALL, UiTheme.TEXT)
	line.add_child(text)
	return line


func _seen() -> void:
	await Keep.do("seen")
