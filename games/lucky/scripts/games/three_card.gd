class_name ThreeCardView
extends CardGameView

const TAGS := {"win": "Wins", "dealer_out": "Wins", "push": "Same, bets back", "lose": "Loses", "fold": "Folded"}
const ENDS := {
	"fold": "You folded.", "dealer_out": "The dealer has less than a queen and doesn't play.", "push": "Both hands are the same.",
	"win": "Your hand is better.", "lose": "The dealer's hand is better.",
}


func start_label() -> String:
	return "Deal"


func idle(_choice: String) -> void:
	lay_backs([hand("dealer", "Dealer", backs(3)), hand("h0", "You", backs(3))])


func show_round(round: Dictionary, is_new: bool) -> void:
	var see: Dictionary = round.view
	var result: String = see.get("result", "")
	await deal([
		hand("dealer", "Dealer", see.dealer if not see.dealer.is_empty() else backs(3), {"note": see.get("dealer_hand", "")}),
		hand("h0", "You", see.cards, {"note": see.hand, "tag": TAGS.get(result, ""), "is_win": result in ["win", "dealer_out"]}),
	], is_new, not round.is_done)


func prompt(round: Dictionary) -> String:
	return "You have: %s. Raise with a second bet, or fold." % round.view.hand.to_lower()


func moves(round: Dictionary) -> Array[Dictionary]:
	return [{"label": "Raise", "move": "raise", "needs": 1, "note": "%s more" % Money.text(round.bet)}, {"label": "Fold", "move": "fold", "note": "Lose your bet"}]


func advice(round: Dictionary) -> String:
	return "" if round.is_done else BlackjackView.advise({"raise": "Raise.", "fold": "Fold."}, round.view.advice)


func verdict(round: Dictionary) -> String:
	var see: Dictionary = round.view
	return ENDS[see.result] + (" Your %s adds a bonus of %s." % [see.hand.to_lower(), money(see.bonus)] if see.bonus else "")
