class_name LightDropView
extends GameView
## A light falls through rows of lanterns and lands on what it pays.

var _slots: Array = []
var _path: Array = []
## How many rows the light has passed, with parts of a row while it falls.
var _fallen := 0.0: set = _set_fallen
var _hit := -1
var _heard := 0


func start_label() -> String:
	return "Let a light go"


func idle(choice: String) -> void:
	_slots = rules.slots[choice]
	_path = []
	_hit = -1
	_fallen = 0.0


func show_round(round: Dictionary, is_new: bool) -> void:
	_slots = round.view.slots
	_path = round.view.path
	_hit = -1
	if is_new and not Motion.is_off():
		_fallen = 0.0
		_heard = 0
		var tween := create_tween()
		tween.tween_property(self, "_fallen", float(_path.size()), _path.size() * 0.15)
		await Motion.run(tween)
	_fallen = _path.size()
	_hit = int(round.view.slot)
	queue_redraw()


func verdict(round: Dictionary) -> String:
	return "The light landed on %s." % Money.factor(round.view.slots[int(round.view.slot)])


func _set_fallen(value: float) -> void:
	_fallen = value
	if int(value) > _heard and not Motion.is_off():
		_heard = int(value)
		Sfx.play("tick", 0.8 + _heard * 0.05)
	queue_redraw()


## In places from the left, after so many rows, of which some went right.
func _across(row: int, rights: int) -> float:
	return (_slots.size() - row) / 2.0 + rights


func _rights(rows: int) -> int:
	var sum := 0
	for i in mini(rows, _path.size()):
		sum += int(_path[i])
	return sum


func _draw() -> void:
	if _slots.is_empty():
		return
	var rows := int(rules.rows)
	var wide := minf(size.x, size.y * 1.35)
	var left := (size.x - wide) / 2.0
	var place := wide / _slots.size()
	var low := size.y - 30.0
	var high := low / (rows + 1.2)
	draw_style_box(UiTheme.box(Color("1a1433"), UiTheme.LINE), Rect2(left - 4, 0, wide + 8, size.y))
	for row in rows:
		for i in row + 1:
			var at := Vector2(left + _across(row, i) * place, (row + 1) * high)
			var is_lit := not _path.is_empty() and row < _fallen and _rights(row) == i
			draw_circle(at, place * 0.17, Color("ffd36b") if is_lit else Color("6d5aa3"), true, -1, true)
			if is_lit:
				draw_circle(at, place * 0.36, Color(UiTheme.GOLD, 0.2))
	for i in _slots.size():
		var pays: float = _slots[i]
		var box := Rect2(left + i * place + 1, low, place - 2, 26)
		draw_rect(box, prize_color(pays))
		if i == _hit:
			draw_rect(box.grow(1.5), UiTheme.GOLD, false, 3.0)
		write(str(pays).trim_suffix(".0").trim_prefix("0") if pays < 1.0 and pays > 0.0 else str(pays).trim_suffix(".0"), box.get_center(), 12, UiTheme.TEXT, true, place - 4)
	var row := mini(int(_fallen), rows)
	var part := _fallen - row
	var x := _across(row, _rights(row))
	var next := _across(mini(row + 1, rows), _rights(row + 1))
	var hop := absf(sin(part * PI)) * 0.28 * high
	var y := (row + 0.62 if row > 0 else 0.35) + part * (1.0 if row > 0 else 1.27)
	stamp("light", Vector2(left + lerpf(x, next, part) * place, minf(y * high - hop, low - 8.0)), maxf(20.0, place * 0.95))
