class_name HighLowView
extends CardGameView
## Guess whether the next card is higher or lower, and stop before a wrong guess.

const PAST := 58.0

var _past: Array = []


func _init() -> void:
	super()
	biggest = 128.0


func start_label() -> String:
	return "Deal a card"


func idle(_choice: String) -> void:
	_past = []
	lay_backs([hand("now", "The card", [""])])


func show_round(round: Dictionary, is_new: bool) -> void:
	var cards: Array = round.view.cards
	_past = cards.slice(maxi(0, cards.size() - 9), -1)
	await deal([hand("now%d" % cards.size(), "The card" if cards.size() == 1 else "The new card", [cards[-1]], {
		"tag": "Wrong" if round.view.is_wrong else "Right" if cards.size() > 1 else "",
	})], is_new)


func prompt(round: Dictionary) -> String:
	return ("" if round.view.cards.size() == 1 else "Right. ") + "Is the next card higher or lower? The same rank counts for both."


func moves(round: Dictionary) -> Array[Dictionary]:
	var all: Array[Dictionary] = []
	for move: String in ["higher", "lower"]:
		if move in round.can:
			var guess: Dictionary = round.view.guesses[move]
			all.append({"label": "Higher" if move == "higher" else "Lower", "move": move,
				"note": "%d%% chance, for %s" % [roundi(guess.chance * 100.0), money(guess.pays)]})
	if "stop" in round.can:
		all.append({"label": "Stop and take " + money(round.view.now), "move": "stop", "is_main": true})
	return all


func verdict(round: Dictionary) -> String:
	if round.view.is_wrong:
		return "That was a wrong guess."
	return count(round.view.cards.size() - 1, "One right guess", "%d right guesses") + "."


func _boxes() -> Array:
	return [[hands[0], Rect2(0, 3, size.x, size.y - PAST - 6)]] if not hands.is_empty() else []


func _draw() -> void:
	super()
	var wide := 36.0
	for i in _past.size():
		Card.draw(self, _past[i], Rect2(size.x / 2.0 + (i - _past.size() / 2.0) * (wide + 4.0), size.y - PAST, wide, wide * Card.SHAPE))
