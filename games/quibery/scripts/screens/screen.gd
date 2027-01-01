class_name QuiberyScreen
extends ScrollContainer
## What every screen is: a list that scrolls, drawn again from Keep.state each time it changes.

signal go(where: String)

var list := UiTheme.column(10)


func _init() -> void:
	size_flags_vertical = SIZE_EXPAND_FILL
	horizontal_scroll_mode = SCROLL_MODE_DISABLED
	mouse_filter = MOUSE_FILTER_PASS
	list.size_flags_horizontal = SIZE_EXPAND_FILL
	var wrap := UiTheme.margin(list, 12, 12)
	wrap.size_flags_horizontal = SIZE_EXPAND_FILL
	add_child(wrap)


func draw_state() -> void:
	UiTheme.clear(list)
	fill()


## Each screen puts its cards into list here.
func fill() -> void:
	pass


## A card with a title and lines of text below it.
func card(heading: String, lines: Array = [], edge := UiTheme.LINE) -> VBoxContainer:
	var body := UiTheme.column(6)
	if heading != "":
		body.add_child(UiTheme.title(heading, 17))
	for one: Variant in lines:
		if one is Control:
			body.add_child(one)
		elif str(one) != "":
			body.add_child(UiTheme.label(str(one), UiTheme.SMALL, UiTheme.MUTED))
	list.add_child(UiTheme.panel(body, edge, Color(UiTheme.PANEL, 0.92)))
	return body


func note(text: String, color := UiTheme.MUTED) -> void:
	list.add_child(UiTheme.label(text, UiTheme.SMALL, color))


func problems() -> void:
	var node_problem := str(Keep.state.get("node_problem", ""))
	if node_problem != "":
		card("The network can't be reached", [node_problem], UiTheme.WARN)
	for one: String in Keep.state.get("problems", []):
		note(one, UiTheme.WARN)


func signed_out() -> bool:
	if Keep.is_signed_in():
		return false
	card("Sign in to open your vault", [
		"Your grown quibs sit at desks and find real chances in the Counting House: swaps, pools, loans, savings and prices.",
		UiTheme.wide_button("Sign in", "Primary", Keep.go.bind("login")),
	])
	return true


## "1 day", "3 days".
static func count(number: int, one: String, many := "") -> String:
	return "%d %s" % [number, one if number == 1 else (many if many != "" else one + "s")]
