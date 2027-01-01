class_name HallSheet
extends UiSheet
## The vote of a player on the town budget: two tax rates, and how the treasury is shared out. The parts always add up to 100.

signal voted(body: Dictionary)

const STEP := 5

var sales := 0.0
var income := 0
var split: Dictionary = {}
var _taxes: Dictionary
var _rows := UiTheme.column(8)


func _init(taxes: Dictionary) -> void:
	super("Your vote on the budget", "Taxes pay for the town. The more taxes you paid, the more your vote weighs.")
	_taxes = taxes
	var mine: Variant = taxes.mine.get("vote") if taxes.get("mine") is Dictionary else null
	sales = str(mine.sales_tax if mine is Dictionary else taxes.sales_tax).to_float()
	income = roundi(str(mine.income_tax if mine is Dictionary else taxes.income_tax).to_float())
	for pair: Array in taxes.lines:
		split[pair[0]] = int(mine.split[pair[0]]) if mine is Dictionary else roundi(str(taxes.split[pair[0]]).to_float())
	_fix()
	body.add_child(_rows)
	_draw()
	add_button("Vote", "Primary", func() -> void: voted.emit(value()))


## What is sent.
func value() -> Dictionary:
	return {"sales_tax": _rate(sales), "income_tax": str(income), "split": split.duplicate()}


func total() -> int:
	var sum := 0
	for key: String in split:
		sum += int(split[key])
	return sum


## A rate as the site reads it: 2, 0.5 or 1.25.
static func _rate(value: float) -> String:
	var text := String.num(value, 2)
	return text.trim_suffix(".0") if text.ends_with(".0") else text


## What rounding left over goes back to the chest.
func _fix() -> void:
	split["reserve"] = maxi(0, int(split.get("reserve", 0)) + 100 - total())


func change(key: String, by: int) -> void:
	match key:
		"sales": sales = clampf(snappedf(sales + by * 0.25, 0.01), 0.0, str(_taxes.sales_most).to_float())
		"income": income = clampi(income + by, 0, str(_taxes.income_most).to_int())
		_:
			var now := int(split[key])
			var room := int(split.reserve) if key != "reserve" else 100 - now
			var step := clampi(by * STEP, -now, room)
			split[key] = now + step
			if key != "reserve":
				split["reserve"] = int(split.reserve) - step
	_draw()


func _draw() -> void:
	UiTheme.clear(_rows)
	_rows.add_child(_stepper("sales", "Sales tax", "%s%%" % _rate(sales)))
	_rows.add_child(_stepper("income", "Income tax", "%d%%" % income))
	_rows.add_child(GuildLook.heading("How the treasury is spent"))
	for pair: Array in _taxes.lines:
		_rows.add_child(_stepper(pair[0], pair[1], "%d%%" % int(split[pair[0]])))
	_rows.add_child(UiTheme.label("What you take from one part goes back to the chest, and the other way round.", UiTheme.SMALL, UiTheme.MUTED))


func _stepper(key: String, text: String, shown: String) -> Control:
	var row := UiTheme.row(6)
	var label := UiTheme.label(text, UiTheme.BODY, UiTheme.TEXT)
	label.size_flags_horizontal = SIZE_EXPAND_FILL
	row.add_child(label)
	row.add_child(UiTheme.button("-", "Quiet", change.bind(key, -1)))
	var value_label := UiTheme.word(shown, UiTheme.BODY, UiTheme.GOLD, true)
	value_label.custom_minimum_size.x = 56
	value_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	row.add_child(value_label)
	row.add_child(UiTheme.button("+", "Quiet", change.bind(key, 1)))
	return row
