class_name MoonWheelView
extends GameView
## A wheel with 24 places. Three wheels to choose from, from calm to wild.

var _disc := WheelDisc.new()
var _shown: Array = []


func _ready() -> void:
	add_child(_disc)


func start_label() -> String:
	return "Spin the wheel"


func idle(choice: String) -> void:
	_put(rules.wheels[choice])
	_disc.hit = -1


func show_round(round: Dictionary, is_new: bool) -> void:
	_put(round.view.wheel)
	if is_new and not Motion.is_off():
		await _disc.spin_to(int(round.view.place), 0.5, 4, 2.4)
	else:
		_disc.rest_at(int(round.view.place))


func verdict(round: Dictionary) -> String:
	var pays: float = round.view.wheel[int(round.view.place)]
	return "The wheel stopped at %s." % (Money.factor(pays) if pays > 0.0 else "an empty place")


func _put(wheel: Array) -> void:
	if wheel == _shown:
		return
	_shown = wheel
	var part := 360.0 / wheel.size()
	var pieces: Array[Dictionary] = []
	for place in wheel.size():
		var pays: float = wheel[place]
		pieces.append({"start": (place - 0.5) * part, "end": (place + 0.5) * part, "sprite": "",
			"color": prize_color(pays), "text": Money.factor(pays) if pays > 0.0 else "0"})
	_disc.pieces = pieces
