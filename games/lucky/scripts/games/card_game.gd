class_name CardGameView
extends GameView
## What all card games share: a felt with hands on it, and dealing only what is new.
## A hand is {zone, title, cards, note, is_active, tag, is_win, row}. Hands with the same row lie beside each other.

const HEAD := 26.0
const DEAL := 0.23

var hands: Array[Dictionary] = []
## Kept free above the hands, for a table of what pays.
var top := 0.0
var biggest := 96.0
var _before := {}
## How far each card that is being dealt has come. Cards that are not in here lie on the table.
var _coming := {}


## in_turn: one card for each hand, then the next one, as a dealer does.
func deal(next: Array[Dictionary], is_new: bool, in_turn := true) -> void:
	hands = next
	var fresh: Array = []
	var now := {}
	for at in hands.size():
		for i in hands[at].cards.size():
			var key := _key(hands[at], i)
			now[key] = true
			if not _before.has(key):
				fresh.append([i if in_turn else at, at if in_turn else i, key])
	_before = now
	_coming.clear()
	queue_redraw()
	if not is_new or Motion.is_off() or fresh.is_empty():
		return
	fresh.sort()
	var length := minf(DEAL, 1.7 / fresh.size())
	for one: Array in fresh:
		_coming[one[2]] = 0.0
	var tween := create_tween()
	for one: Array in fresh:
		tween.tween_callback(func() -> void:
			if not Motion.is_off():
				Sfx.play("card", randf_range(0.93, 1.07)))
		tween.tween_method(_come.bind(one[2]), 0.0, 1.0, length).set_ease(Tween.EASE_OUT).set_trans(Tween.TRANS_QUAD)
	await Motion.run(tween)
	_coming.clear()
	queue_redraw()


## Cards face down, before a round. The next deal shows every card as new.
func lay_backs(next: Array[Dictionary]) -> void:
	deal(next, false)
	_before = {}


static func hand(zone: String, title: String, cards: Array, more := {}) -> Dictionary:
	var made := {"zone": zone, "title": title, "cards": cards, "note": "", "is_active": false, "tag": "", "is_win": false, "row": -1}
	made.merge(more, true)
	return made


static func backs(number: int) -> Array:
	var cards := []
	cards.resize(number)
	cards.fill("")
	return cards


func _come(part: float, key: String) -> void:
	_coming[key] = part
	queue_redraw()


func _key(one: Dictionary, place: int) -> String:
	return "%s-%d-%s" % [one.zone, place, one.cards[place]]


## Where every hand lies: [hand, its box].
func _boxes() -> Array:
	var rows: Array[Array] = []
	for one in hands:
		if one.row >= 0 and not rows.is_empty() and rows[-1][0].row == one.row:
			rows[-1].append(one)
		else:
			rows.append([one])
	var found := []
	var high := (size.y - top - 6.0) / maxi(1, rows.size())
	for y in rows.size():
		var wide := size.x / rows[y].size()
		for x in rows[y].size():
			found.append([rows[y][x], Rect2(x * wide, top + 3.0 + y * high, wide, high)])
	return found


## Where each card of a hand lies in its box. They overlap where there are many.
func card_boxes(one: Dictionary, box: Rect2) -> Array[Rect2]:
	var number: int = one.cards.size()
	var wide := minf(minf((box.size.y - HEAD - 10.0) / Card.SHAPE, biggest), (box.size.x - 24.0) / 1.6)
	var step := wide + 7.0
	if number > 1:
		step = minf(step, (box.size.x - 24.0 - wide) / (number - 1))
	var left := box.get_center().x - (step * (number - 1) + wide) / 2.0
	var found: Array[Rect2] = []
	for i in number:
		found.append(Rect2(left + i * step, box.position.y + HEAD + 2.0, wide, wide * Card.SHAPE))
	return found


func _draw() -> void:
	draw_style_box(UiTheme.box(UiTheme.FELT, Color("7a5a2c"), Color(UiTheme.TIDE, 0.06)), Rect2(Vector2.ZERO, size))
	for one: Array in _boxes():
		_draw_hand(one[0], one[1])


func _draw_hand(one: Dictionary, box: Rect2) -> void:
	if one.is_active:
		draw_style_box(UiTheme.box(Color(1, 1, 1, 0.06), UiTheme.GOLD), box.grow(-3))
	var font := UiTheme.bold()
	var plain := get_theme_default_font()
	var parts := [[one.title, UiTheme.TEXT, font], [one.note, UiTheme.GOLD, font], [one.tag, UiTheme.GOLD if one.is_win else UiTheme.MUTED, plain]]
	var px := 14
	var wide := 0.0
	for part: Array in parts:
		if part[0] != "":
			wide += part[2].get_string_size(part[0], HORIZONTAL_ALIGNMENT_LEFT, -1, px).x + 8.0
	var is_dealer: bool = one.zone == "dealer"
	var x := box.get_center().x - (wide + (22.0 if is_dealer else 0.0)) / 2.0 + 4.0
	if is_dealer:
		stamp("joker", Vector2(x + 9, box.position.y + 14), 24)
		x += 24.0
	for part: Array in parts:
		if part[0] != "":
			draw_string(part[2], Vector2(x, box.position.y + 19), part[0], HORIZONTAL_ALIGNMENT_LEFT, -1, px, part[1])
			x += part[2].get_string_size(part[0], HORIZONTAL_ALIGNMENT_LEFT, -1, px).x + 8.0
	var places := card_boxes(one, box)
	for i in places.size():
		var part: float = _coming.get(_key(one, i), 1.0)
		if part <= 0.0:
			continue
		if part < 1.0:
			var from := Vector2(size.x * 0.85, 10.0)
			places[i].position = from.lerp(places[i].position, part)
		Card.draw(self, one.cards[i], places[i], minf(1.0, part * 2.0))
