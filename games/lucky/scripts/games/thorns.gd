class_name ThornsView
extends GameView
## Twenty-five leaves with a few thorns among them. Turn over leaves, and stop before a thorn.

const SIDE := 5
const FACTS := 46.0

var _what: Array[String] = []
var _facts: Array = []  # [[label, text], ...]
var _last := -1
var _asked := -1
var _is_open := false
var _flip := 1.0: set = _set_flip


func _init() -> void:
	super()
	_what.resize(SIDE * SIDE)
	_what.fill("leaf")


func start_label() -> String:
	return "Plant the field"


func idle(choice: String) -> void:
	_what.fill("leaf")
	_last = -1
	_asked = -1
	_is_open = false
	_facts = [["Thorns", choice], ["Leaves", str(int(rules.fields))]]
	queue_redraw()


func show_round(round: Dictionary, is_new: bool) -> void:
	var see: Dictionary = round.view
	_asked = -1
	_what.fill("leaf")
	for place: float in see.turned:
		_what[int(place)] = "light"
	for place: float in see.thorns:
		_what[int(place)] = "thorn"
	_last = int(see.hit) if see.hit != null else int(see.turned[-1]) if not see.turned.is_empty() else -1
	if see.hit != null:
		_what[_last] = "thorn"
	_is_open = not round.is_done
	if _is_open and see.next != null:
		_facts = [["Stopping pays", money(see.now) if not see.turned.is_empty() else "Not yet"],
			["One more light", money(see.next)], ["Chance of a light", "%d%%" % roundi(see.chance * 100.0)]]
	else:
		_facts = [["Lights found", str(see.turned.size())], ["Thorns", str(int(see.count))]]
	queue_redraw()
	if not is_new or Motion.is_off() or _last < 0:
		return
	Sfx.play("light" if see.hit == null else "thorn", 1.0 + see.turned.size() * 0.04 if see.hit == null else 1.0)
	_flip = 0.0
	var tween := create_tween()
	tween.tween_property(self, "_flip", 1.0, 0.18)
	await Motion.run(tween)


func prompt(round: Dictionary) -> String:
	var found: int = round.view.turned.size()
	return count(found, "One light", "%d lights") + " found. Turn over another leaf, or stop." if found else "Turn over a leaf."


func moves(round: Dictionary) -> Array[Dictionary]:
	if "stop" in round.can:
		return [{"label": "Stop and take " + money(round.view.now), "move": "stop", "is_main": true}]
	return []


func verdict(round: Dictionary) -> String:
	return "That was a thorn." if round.view.hit != null else "You stopped with %s." % count(round.view.turned.size(), "one light", "%d lights")


func _set_flip(value: float) -> void:
	_flip = value
	queue_redraw()


func _field() -> Rect2:
	var side := minf(size.x, size.y - FACTS)
	return Rect2((size.x - side) / 2.0, FACTS, side, side)


func _gui_input(event: InputEvent) -> void:
	# On release, so that a finger that scrolls turns nothing over.
	if locked or not _is_open or not event is InputEventMouseButton or event.pressed or event.button_index != MOUSE_BUTTON_LEFT:
		return
	var field := _field()
	if not field.has_point(event.position):
		return
	var spot: Vector2 = ((event.position - field.position) / field.size * SIDE).floor()
	var place := int(spot.y) * SIDE + int(spot.x)
	if _what[place] == "leaf":
		_asked = place
		queue_redraw()
		moved.emit(place)


func _draw() -> void:
	var part := minf(size.x, 420.0) / maxi(1, _facts.size())
	var left := (size.x - part * _facts.size()) / 2.0
	for i in _facts.size():
		var x := left + (i + 0.5) * part
		write(_facts[i][0], Vector2(x, 9), 12, UiTheme.MUTED, false, part - 6)
		write(_facts[i][1], Vector2(x, 28), 17, UiTheme.TEXT, true, part - 6)
	var field := _field()
	var cell := field.size / SIDE
	for place in _what.size():
		@warning_ignore("integer_division")
		var box := Rect2(field.position + Vector2(place % SIDE, place / SIDE) * cell, cell).grow(-2.5)
		var what := _what[place]
		var fill: Color = {"leaf": Color("2f5a49"), "light": Color("6b5320"), "thorn": Color("5c1f38")}[what]
		if what == "leaf" and not _is_open:
			fill = Color(fill, 0.5)
		if place == _asked:
			fill = fill.lightened(0.25)
		draw_style_box(UiTheme.box(fill, UiTheme.GOLD if place == _last else fill.lightened(0.25)), box)
		var px := cell.y * 0.68
		var wide := px * (_flip if place == _last else 1.0)
		var tint := Color(1, 1, 1, 0.6) if what == "leaf" and not _is_open else Color.WHITE
		draw_texture_rect(Art.sprite(what), Rect2(box.get_center() - Vector2(wide, px) / 2.0, Vector2(wide, px)), false, tint)
