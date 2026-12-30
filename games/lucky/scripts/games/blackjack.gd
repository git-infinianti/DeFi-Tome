class_name BlackjackView
extends CardGameView

const TAGS := {"blackjack": "Blackjack", "win": "Wins", "push": "Same, bet back", "lose": "Loses"}
const ENDS := {"win": "wins", "blackjack": "wins", "push": "ties", "lose": "loses"}
const ADVICE := {"hit": "Take a card.", "stand": "Stand.", "double": "Double.", "split": "Split."}


func start_label() -> String:
	return "Deal"


func idle(_choice: String) -> void:
	lay_backs([hand("dealer", "Dealer", backs(2)), hand("h0", "You", backs(2))])


func show_round(round: Dictionary, is_new: bool) -> void:
	var see: Dictionary = round.view
	var is_split: bool = see.hands.size() > 1
	var results: Array = see.get("results", [])
	var next: Array[Dictionary] = [hand("dealer", "Dealer", see.dealer.cards + ([""] if see.dealer.hidden else []), {"note": _total(see.dealer)})]
	for place in see.hands.size():
		var one: Dictionary = see.hands[place]
		var tag := ""
		if not results.is_empty():
			tag = TAGS[results[place]]
		elif one.total > 21:
			tag = "Over 21"
		next.append(hand("h%d" % place, ["First hand", "Second hand"][place] if is_split else "You", one.cards, {
			"note": _total(one), "is_active": see.active != null and int(see.active) == place and is_split, "tag": tag,
			"is_win": not results.is_empty() and results[place] in ["win", "blackjack"], "row": 1,
		}))
	# At the end the dealer draws last.
	if not results.is_empty():
		next.append(next.pop_front())
		await deal(next, is_new, false)
		hands.push_front(hands.pop_back())
		queue_redraw()
	else:
		await deal(next, is_new)


func _boxes() -> Array:
	# The dealer always lies on top, also while drawing last.
	if hands.size() > 1 and hands[-1].zone == "dealer":
		hands.push_front(hands.pop_back())
	return super()


func prompt(round: Dictionary) -> String:
	var see: Dictionary = round.view
	var who: String = "%s hand: you" % ["First", "Second"][int(see.active)] if see.hands.size() > 1 else "You"
	return "%s have %s, the dealer shows %s." % [who, _total(see.hands[int(see.active)]), _total(see.dealer)]


func moves(round: Dictionary) -> Array[Dictionary]:
	var more := Money.text(round.bet)
	var all: Array[Dictionary] = [
		{"label": "Take a card", "move": "hit"}, {"label": "Stand", "move": "stand"},
		{"label": "Double", "move": "double", "needs": 1, "note": "%s more, one card" % more},
		{"label": "Split", "move": "split", "needs": 1, "note": "%s more, two hands" % more},
	]
	return all.filter(func(one: Dictionary) -> bool: return one.move in round.can)


func advice(round: Dictionary) -> String:
	return advise(ADVICE, round.view.advice) if round.view.active != null else ""


static func advise(words: Dictionary, what: Variant) -> String:
	return words[what] + " That is best in the long run. It can still lose this time." if what else ""


func verdict(round: Dictionary) -> String:
	var see: Dictionary = round.view
	var mine: Array = see.hands
	var dealer: Dictionary = see.dealer
	if mine.size() > 1:
		return "First hand %s, second hand %s." % [ENDS[see.results[0]], ENDS[see.results[1]]]
	if see.results[0] == "blackjack":
		return "You have a blackjack."
	if see.results[0] == "push":
		return "You both have %d." % int(dealer.total)
	if mine[0].total > 21:
		return "You went over 21 with %d." % int(mine[0].total)
	if dealer.total == 21 and dealer.cards.size() == 2:
		return "The dealer has a blackjack."
	if dealer.total > 21:
		return "The dealer went over 21 with %d." % int(dealer.total)
	return "You have %d, the dealer has %d." % [int(mine[0].total), int(dealer.total)]


static func _total(one: Dictionary) -> String:
	var points := int(one.total)
	return "%d or %d" % [points - 10, points] if one.soft and points < 21 else str(points)
