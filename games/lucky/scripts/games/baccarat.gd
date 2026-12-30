class_name BaccaratView
extends CardGameView


func start_label() -> String:
	return "Deal"


func idle(_choice: String) -> void:
	lay_backs([hand("player", "Player", backs(2)), hand("bank", "Bank", backs(2))])


func show_round(round: Dictionary, is_new: bool) -> void:
	var see: Dictionary = round.view
	await deal([_side(see, "player", "Player", 0), _side(see, "bank", "Bank", 1)], is_new)


func _side(see: Dictionary, side: String, title: String, place: int) -> Dictionary:
	return hand(side, title, see[side], {
		"note": str(int(see.totals[place])), "is_active": see.bet == side, "is_win": see.winner == side and see.bet == side,
		"tag": "Closer to 9" if see.winner == side else "Tie" if see.winner == "tie" else "",
	})


func verdict(round: Dictionary) -> String:
	var see: Dictionary = round.view
	var totals := [int(see.totals[0]), int(see.totals[1])]
	if see.winner == "tie":
		return "Both have %d: a tie." % totals[0]
	return "%s is closer to 9, with %d against %d." % ["Player" if see.winner == "player" else "Bank", totals.max(), totals.min()]
