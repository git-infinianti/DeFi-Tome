class_name VideoPokerView
extends CardGameView
## Five cards. Keep the good ones, swap the rest once, and the hand pays by the table above it.

const LINE := 17.0
const MARK := 20.0

var _kept: Array[int] = []
var _is_choosing := false
var _now := ""  # the hand that the cards make, and whether it has paid
var _is_paid := false


func _init() -> void:
	super()
	custom_minimum_size.y = 250


func start_label() -> String:
	return "Deal"


func idle(_choice: String) -> void:
	_lay("", false, [] as Array[int], false)
	lay_backs([hand("h", "", backs(5))])


func _lay(now: String, is_paid: bool, kept: Array[int], is_choosing: bool) -> void:
	_now = now
	_is_paid = is_paid
	_kept = kept
	_is_choosing = is_choosing
	@warning_ignore("integer_division")
	top = (rules.pays.size() + 1) / 2 * LINE + 8.0 if rules.has("pays") else 0.0


func show_round(round: Dictionary, is_new: bool) -> void:
	var held: Array[int] = []
	for place: float in round.view.held:
		held.append(int(place))
	_lay("", false, held, false)
	if not round.is_done:
		held = []
	await deal([hand("h", "", round.view.cards)], is_new)
	_lay(str(round.view.hand) if round.view.hand else "", round.is_done and float(round.paid) > 0.0, held, not round.is_done)
	queue_redraw()


func prompt(round: Dictionary) -> String:
	return ("You have %s." % _hand_name(round.view.hand).to_lower() if round.view.hand else "Nothing that pays yet.") + " Tap the cards you want to keep."


func moves(_round: Dictionary) -> Array[Dictionary]:
	return [{"label": "Swap the cards you don't keep", "move": "hold", "is_main": true, "choose": func() -> Array:
		_kept.sort()
		return _kept.duplicate()}]


func verdict(round: Dictionary) -> String:
	return _hand_name(round.view.hand) + "." if round.view.hand else "Nothing that pays."


func _hand_name(hand_id: String) -> String:
	for one: Dictionary in rules.pays:
		if one.hand == hand_id:
			return one.name
	return hand_id


func _gui_input(event: InputEvent) -> void:
	if locked or not _is_choosing or not event is InputEventMouseButton or event.pressed or event.button_index != MOUSE_BUTTON_LEFT:
		return
	var places := card_boxes(hands[0], _boxes()[0][1])
	for i in places.size():
		if places[i].grow_individual(3, 8, 3, MARK).has_point(event.position):
			if i in _kept:
				_kept.erase(i)
			else:
				_kept.append(i)
			Sfx.play("tap")
			queue_redraw()


func card_boxes(_one: Dictionary, box: Rect2) -> Array[Rect2]:
	var wide := minf(minf((box.size.x - 16.0) / 5.0 - 5.0, (box.size.y - MARK - 12.0) / Card.SHAPE), biggest)
	var left := box.get_center().x - (wide * 5 + 20.0) / 2.0
	var found: Array[Rect2] = []
	for i in 5:
		found.append(Rect2(left + i * (wide + 5.0), box.position.y + (box.size.y - MARK - wide * Card.SHAPE) / 2.0, wide, wide * Card.SHAPE))
	return found


func _draw() -> void:
	super()
	var font := get_theme_default_font()
	var half := minf(size.x, 440.0) / 2.0
	var pays: Array = rules.pays
	for i in pays.size():
		@warning_ignore("integer_division")
		var rows := (pays.size() + 1) / 2
		@warning_ignore("integer_division")
		var box := Rect2(size.x / 2.0 + (i / rows - 1) * half + 6.0, 6.0 + i % rows * LINE, half - 12.0, LINE)
		var is_now: bool = pays[i].hand == _now
		if is_now:
			draw_rect(box, UiTheme.GOLD if _is_paid else Color(1, 1, 1, 0.18))
		var ink := UiTheme.INK if is_now and _is_paid else UiTheme.TEXT
		draw_string(font, box.position + Vector2(4, 13), pays[i].name, HORIZONTAL_ALIGNMENT_LEFT, half - 70.0, 12, ink)
		draw_string(UiTheme.bold(), box.position + Vector2(0, 13), money(pays[i].pays), HORIZONTAL_ALIGNMENT_RIGHT, box.size.x - 4.0, 12, ink)
	var places := card_boxes(hands[0], _boxes()[0][1]) if not hands.is_empty() else [] as Array[Rect2]
	for i in places.size():
		if i in _kept:
			draw_style_box(_ring(), places[i].grow(3))
			write("Kept", Vector2(places[i].get_center().x, places[i].end.y + 11), 12, UiTheme.GOLD, true)
		elif _is_choosing:
			write("Tap to keep", Vector2(places[i].get_center().x, places[i].end.y + 11), 11, UiTheme.TEXT, false, places[i].size.x)


static func _ring() -> StyleBoxFlat:
	var ring := UiTheme.box(Color.TRANSPARENT, UiTheme.GOLD, Color.TRANSPARENT, 0)
	ring.draw_center = false
	ring.set_border_width_all(3)
	return ring
