class_name ScratchView
extends GameView
## A card with nine fields under silver, which a finger takes off. Three of the same win.

const ART := {"sun": "sun_drop", "moon": "moon_drop"}
const GRAIN := 30  # squares of silver along one side
const ENOUGH := 0.6

signal _uncovered

var _fields: Array = []
var _won := ""
var _cover := PackedByteArray()  # 1 where there is still silver
var _is_covered := false
var _last := Vector2.INF
var _strokes := 0


func _init() -> void:
	super()
	idle("")


func start_label() -> String:
	return "Buy a card"


func idle(_choice: String) -> void:
	_fields = []
	_fields.resize(9)
	_fields.fill("")
	_won = ""
	_is_covered = false
	queue_redraw()


func show_round(round: Dictionary, is_new: bool) -> void:
	_fields = round.view.fields
	_won = ""
	if is_new and not Motion.is_off():
		_cover.resize(GRAIN * GRAIN)
		_cover.fill(1)
		_is_covered = true
		_strokes = 0
		_last = Vector2.INF
		offered.emit("Show all", _finish)
		queue_redraw()
		await _uncovered
	_is_covered = false
	_won = str(round.view.won) if round.view.won else ""
	queue_redraw()
	await Motion.wait(self, 0.15 if is_new else 0.0)


func verdict(round: Dictionary) -> String:
	return "Three times %s." % _prize(round.view.won).name.to_lower() if round.view.won else "No three of the same."


func _prize(symbol: String) -> Dictionary:
	for prize: Dictionary in rules.prizes:
		if prize.symbol == symbol:
			return prize
	return {}


func _finish() -> void:
	if _is_covered:
		_is_covered = false
		_uncovered.emit()


func _card() -> Rect2:
	var side := minf(size.x, size.y - 30.0)
	return Rect2((size.x - side) / 2.0, 28.0, side, side)


func _gui_input(event: InputEvent) -> void:
	if not _is_covered:
		return
	if event is InputEventMouseButton:
		_last = Vector2.INF
		if event.pressed:
			_rub(event.position)
		elif _left() < 1.0 - ENOUGH:
			_finish()
		accept_event()
	elif event is InputEventMouseMotion and event.button_mask & MOUSE_BUTTON_MASK_LEFT:
		_rub(event.position)
		accept_event()


func _left() -> float:
	return float(_cover.count(1)) / _cover.size()


func _rub(at: Vector2) -> void:
	var card := _card()
	var from := at if _last == Vector2.INF else _last
	_last = at
	var steps := maxi(1, ceili(from.distance_to(at) / 6.0))
	for i in steps + 1:
		var spot := (from.lerp(at, float(i) / steps) - card.position) / card.size * GRAIN
		for x in range(int(spot.x) - 3, int(spot.x) + 4):
			for y in range(int(spot.y) - 3, int(spot.y) + 4):
				if x >= 0 and y >= 0 and x < GRAIN and y < GRAIN and Vector2(x + 0.5, y + 0.5).distance_to(spot) < 2.8:
					_cover[y * GRAIN + x] = 0
	_strokes += 1
	if _strokes % 5 == 0:
		Sfx.play("tick", 1.5 + _strokes % 4 * 0.1)
		if _left() < 1.0 - ENOUGH - 0.1:
			_finish()
	queue_redraw()


func _draw() -> void:
	var card := _card()
	draw_style_box(UiTheme.box(Color("7a2f5e"), UiTheme.GOLD), Rect2(card.position - Vector2(8, 28), card.size + Vector2(16, 36)))
	write("Three of the same win", Vector2(size.x / 2.0, 14), 14, UiTheme.GOLD, true, card.size.x)
	var cell := card.size / 3.0
	for i in 9:
		var symbol := str(_fields[i]) if _fields[i] else ""
		@warning_ignore("integer_division")
		var box := Rect2(card.position + Vector2(i % 3, i / 3) * cell, cell).grow(-2)
		var is_lit := _won != "" and symbol == _won
		draw_rect(box, Color("ffe6a6") if is_lit else Color("f4ecff"))
		var tint := Color(1, 1, 1, 0.35) if symbol == "" or _won != "" and not is_lit else Color.WHITE
		stamp(ART.get(symbol, symbol) if symbol != "" else "egg", box.get_center() - Vector2(0, cell.y * 0.09), cell.y * 0.62, tint)
		if symbol != "":
			write(Money.factor(_prize(symbol).pays), Vector2(box.get_center().x, box.end.y - cell.y * 0.13), int(cell.y * 0.17), Color(UiTheme.INK, tint.a + 0.2), true)
	if _is_covered:
		var grain := card.size / GRAIN
		for y in GRAIN:
			for x in GRAIN:
				if _cover[y * GRAIN + x]:
					draw_rect(Rect2(card.position + Vector2(x, y) * grain, grain + Vector2(0.5, 0.5)), [Color("8d7fc0"), Color("9789c9"), Color("857ab6")][(x * 7 + y * 13 + (x * y) % 5) % 3])
		if _left() > 0.95:
			write("Scratch here", card.get_center(), 22, Color("1d1535"), true)
