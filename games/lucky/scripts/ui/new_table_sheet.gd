class_name NewTableSheet
extends UiSheet
## The choices for a new Hold'em table.

signal opened(table: int)

var _seats := 2
var _seconds := 30
var _buy_in: String
var _name := LineEdit.new()
var _problem := UiTheme.label("", UiTheme.BODY, UiTheme.WARN)
var _go: Button


func _init(told: Dictionary) -> void:
	super("Open a table", "Your own buy-in goes on the table right away. It comes back if the game never starts.")
	_buy_in = told.usual
	body.add_child(UiTheme.title("Buy-in for each player", UiTheme.BODY))
	var row := UiTheme.row(6)
	var least := Money.to_sats(told.least)
	var amounts: Array[int] = []
	for times: int in [1, 5, 10, 50, 100]:
		if times * least <= Casino.balance:
			amounts.append(times * least)
	for sats in amounts:
		row.add_child(_option(Money.show(sats), Money.plain(sats) == _buy_in, func() -> void: _buy_in = Money.plain(sats)))
	body.add_child(row)
	body.add_child(UiTheme.title("Seats", UiTheme.BODY))
	row = UiTheme.row(6)
	for seats: float in told.seats:
		row.add_child(_option(str(int(seats)), int(seats) == _seats, func() -> void: _seats = int(seats)))
	body.add_child(row)
	body.add_child(UiTheme.title("Seconds for each turn", UiTheme.BODY))
	row = UiTheme.row(6)
	for seconds: float in told.turns:
		row.add_child(_option(str(int(seconds)), int(seconds) == _seconds, func() -> void: _seconds = int(seconds)))
	body.add_child(row)
	_name.placeholder_text = "A name for the table, if you like"
	_name.max_length = 60
	_name.custom_minimum_size.y = UiTheme.TOUCH
	body.add_child(_name)
	_problem.hide()
	body.add_child(_problem)
	_go = add_button("Put in the chips and open", "Primary", _open, false)


## Options of one row: a tap on one lets go of the others.
func _option(text: String, is_on: bool, action: Callable) -> Button:
	var button := UiTheme.button(text, "Chosen" if is_on else "Quiet")
	button.size_flags_horizontal = SIZE_EXPAND_FILL
	button.pressed.connect(func() -> void:
		for one: Button in button.get_parent().get_children():
			one.theme_type_variation = &"Chosen" if one == button else &"Quiet"
		action.call())
	return button


func _open() -> void:
	_go.disabled = true
	var got: Dictionary = await Casino.site.ask("tables", "", {"buy_in": _buy_in, "seat_count": _seats, "turn_seconds": _seconds, "name": _name.text})
	if got.get("ok") == true:
		close()
		opened.emit(int(got.id))
		return
	_problem.text = got.get("problem", got.get("gone", "The site can't be reached. Look on the floor whether your table is open before you try again."))
	_problem.show()
	_go.disabled = false
