class_name HoldemFelt
extends Control
## The picture of a Hold'em table: seats around it, the shared cards and the pot. The site says who sees which card.

## Seat positions, clockwise from the viewer at the bottom, as parts of the felt.
const SPOTS := {1: [0], 2: [0, 3], 3: [0, 2, 4], 4: [0, 2, 3, 4], 5: [0, 1, 2, 4, 5], 6: [0, 1, 2, 3, 4, 5]}
const PLACES: Array[Vector2] = [Vector2(0.5, 0.86), Vector2(0.17, 0.68), Vector2(0.17, 0.24), Vector2(0.5, 0.12), Vector2(0.83, 0.24), Vector2(0.83, 0.68)]

var see := {}: set = _set_see
var pictures: Dictionary = {}  # of the quibs, by player
var _ends_at := 0
var _news := {}  # when each card came to the table, so that it can be dealt


func _init() -> void:
	custom_minimum_size.y = 300
	size_flags_vertical = SIZE_EXPAND_FILL
	size_flags_horizontal = SIZE_EXPAND_FILL
	mouse_filter = MOUSE_FILTER_PASS
	resized.connect(queue_redraw)


func set_clock(seconds: Variant) -> void:
	_ends_at = Time.get_ticks_msec() + int(float(seconds) * 1000.0) if seconds != null else 0


func _set_see(value: Dictionary) -> void:
	see = value
	var now := {}
	for i in see.board.size():
		_mark(now, "b-%d-%d" % [int(see.hand_number), i])
	for seat: Dictionary in see.seats:
		if seat.in_hand:
			_mark(now, "s-%d-%d-%s" % [int(see.hand_number), int(seat.position), seat.cards != null])
	_news = now
	queue_redraw()


func _mark(now: Dictionary, key: String) -> void:
	now[key] = _news.get(key, Time.get_ticks_msec())


func _come(key: String) -> float:
	return 1.0 if Motion.calm else clampf((Time.get_ticks_msec() - _news.get(key, 0)) / 280.0, 0.0, 1.0)


func _process(_delta: float) -> void:
	if not see.is_empty():
		queue_redraw()


func _draw() -> void:
	if see.is_empty():
		return
	var table := Rect2(size.x * 0.06, size.y * 0.1, size.x * 0.88, size.y * 0.78)
	var felt := UiTheme.box(UiTheme.FELT, Color("7a5a2c"))
	felt.set_corner_radius_all(int(minf(table.size.x, table.size.y) * 0.36))
	felt.corner_detail = 10
	felt.set_border_width_all(5)
	draw_style_box(felt, table)
	_board(table.get_center())
	var start := 0
	for i in see.seats.size():
		if see.seats[i].is_you:
			start = i
	for i in see.seats.size():
		var spot: int = SPOTS[see.seats.size()][posmod(i - start, see.seats.size())]
		_seat(see.seats[i], PLACES[spot] * size)


func _board(middle: Vector2) -> void:
	var wide := minf(46.0, size.x * 0.105)
	for i in 5:
		var box := Rect2(middle.x + (i - 2.5) * (wide + 4.0) + 2.0, middle.y - wide * 0.8, wide, wide * Card.SHAPE)
		if i < see.board.size():
			var part := _come("b-%d-%d" % [int(see.hand_number), i])
			box.position.y -= (1.0 - part) * 24.0
			Card.draw(self, short_name(see.board[i]), box, maxf(part, 0.02))
		else:
			draw_rect(box, Color(0, 0, 0, 0.18))
	if see.pot > 0:
		_text("Pot: " + Money.thousands(int(see.pot)), Vector2(middle.x, middle.y - wide * 0.8 - 12), 14, UiTheme.GOLD, size.x * 0.4)
	var room := size.x * 0.6
	draw_multiline_string(UiTheme.bold(), Vector2(middle.x - room / 2.0, middle.y + wide * 0.62 + 18), _status(), HORIZONTAL_ALIGNMENT_CENTER, room, 13, 3, UiTheme.TEXT)


func _status() -> String:
	if not see.results.is_empty():
		return " ".join(see.results)
	for seat: Dictionary in see.seats:
		if seat.is_turn:
			return "Your turn" if seat.is_you else "Waiting for " + seat.name
	return ""


## The site names a card as {rank, suit, ...}.
static func short_name(card: Variant) -> String:
	return str(card.rank) + str(card.suit).to_upper() if card is Dictionary else ""


func _seat(seat: Dictionary, at: Vector2) -> void:
	var wide := minf(size.x * 0.31, 150.0)
	var box := Rect2(at.x - wide / 2.0, at.y - 21.0, wide, 42.0)
	var is_out: bool = seat.place != null and not seat.in_hand
	var dim := 0.5 if seat.folded or is_out else 1.0
	# Cards look out from behind the name.
	if seat.in_hand:
		var cards: Array = seat.cards if seat.cards else [null, null]
		var card := 38.0 if seat.is_you else 32.0
		var part := _come("s-%d-%d-%s" % [int(see.hand_number), int(seat.position), seat.cards != null])
		for i in 2:
			var spot := Rect2(at.x + (i - 1) * (card + 2.0) + 1.0, box.position.y - card * 1.02 + (1.0 - part) * 20.0, card, card * Card.SHAPE)
			Card.draw(self, short_name(cards[i]), spot, part * dim)
	draw_style_box(UiTheme.box(UiTheme.PANEL if dim == 1.0 else Color("1a1330"), UiTheme.GOLD if seat.is_turn else UiTheme.LINE_UP), box)
	var quib: Texture2D = pictures.get(str(int(seat.player)))
	var left := box.position.x + 5.0
	if quib:
		draw_texture_rect(quib, Rect2(left, box.position.y + 5, 32, 32), false, Color(1, 1, 1, dim))
	else:
		draw_circle(Vector2(left + 15, box.get_center().y), 14, UiTheme.RAISED, true, -1, true)
		_text(seat.name.left(1).to_upper(), Vector2(left + 15, box.get_center().y), 15, UiTheme.BLOOM, 30)
	var font := get_theme_default_font()
	var room := wide - 44.0
	draw_string(UiTheme.bold(), Vector2(left + 36, box.position.y + 17), "You" if seat.is_you else seat.name, HORIZONTAL_ALIGNMENT_LEFT, room, 13, Color(UiTheme.TEXT, dim))
	draw_string(font, Vector2(left + 36, box.position.y + 34), Money.thousands(int(seat.chips)), HORIZONTAL_ALIGNMENT_LEFT, room, 12, Color(UiTheme.MUTED, dim))
	if seat.is_button:
		draw_circle(box.position + Vector2(wide - 11, 11), 8, UiTheme.TEXT, true, -1, true)
		_text("D", box.position + Vector2(wide - 11, 11), 11, UiTheme.INK, 14)
	var note := _note(seat)
	if note != "":
		var line := Rect2(box.position.x, box.end.y + 2, wide, 17)
		draw_style_box(UiTheme.box(UiTheme.GOLD if seat.won else UiTheme.NIGHT, Color.TRANSPARENT, Color.TRANSPARENT, 0), line)
		_text(note, line.get_center(), 11, UiTheme.INK if seat.won else UiTheme.TEXT, wide - 6)
	if seat.is_turn and _ends_at > 0:
		var left_over := clampf((_ends_at - Time.get_ticks_msec()) / 1000.0 / maxf(1.0, float(see.turn_seconds)), 0, 1)
		draw_rect(Rect2(box.position.x + 2, box.end.y - 4, (wide - 4) * left_over, 3), UiTheme.GOLD if left_over > 0.25 else UiTheme.WARN)


func _note(seat: Dictionary) -> String:
	if seat.won:
		return "Wins " + Money.thousands(int(seat.won))
	if seat.place != null and not seat.in_hand:
		return "Out"
	if seat.folded:
		return "Folded"
	if seat.all_in:
		return "All in"
	if seat.hand:
		return seat.hand.left(1).to_upper() + seat.hand.substr(1)
	if seat.bet:
		return "Bet " + Money.thousands(int(seat.bet))
	return "Away" if seat.away else ""


func _text(text: String, middle: Vector2, px: int, color: Color, wide: float) -> void:
	var font := UiTheme.bold()
	var length := font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, px).x
	if length > wide:
		px = maxi(9, floori(px * wide / length))
		length = font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, px).x
	draw_string(font, middle + Vector2(-length / 2.0, px * 0.36), text, HORIZONTAL_ALIGNMENT_LEFT, -1, px, color)
