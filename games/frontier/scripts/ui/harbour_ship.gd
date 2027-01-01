class_name HarbourShip
extends UiSheet
## A ship that sailed: who sent what, what it found, how that was split and how the draw can be checked.

var _ship: Dictionary


func _init(ship: Dictionary) -> void:
	_ship = ship
	super(ship.name, "%s, %d hours. %s aboard." % [ship.route_name, int(ship.hours), HarbourCards.coins(ship.coins)])
	if ship.status == "sailing":
		body.add_child(HarbourCards.odds(ship.odds))
		body.add_child(UiTheme.label("These numbers were fixed when the ship sailed. The largest treasure is already set aside for it, so no other ship can take it.", UiTheme.SMALL, UiTheme.MUTED))
	elif ship.status == "back":
		_draw_treasure()
	else:
		_draw_loss()
	if ship.get("crew", []).size():
		_draw_crew()
	_draw_proof()


func _draw_treasure() -> void:
	body.add_child(UiTheme.line(HarbourCards.FIND_SPRITES[int(_ship.size)], "%s. All coins came home, with %s more." % [_ship.find, HarbourCards.some(_ship.treasure.coin)]))
	body.add_child(HarbourCards.goods_row(_ship.treasure))
	body.add_child(UiTheme.label("%d%% of a treasure is split by coins, %d%% by the strength of the quibs." % [
		int(Town.state.voyages.by_coins), 100 - int(Town.state.voyages.by_coins)], 12, UiTheme.MUTED))


func _draw_loss() -> void:
	var where: Dictionary = Town.state.voyages.lost_to
	body.add_child(UiTheme.line("storm", "The ship failed and its coins are gone. All quibs came home."))
	body.add_child(UiTheme.label("%d%% of the coins went to the wrecks, where later ships find them, %d%% to the town chest and %d%% to the harbour." % [
		int(where.wrecks), int(where.chest), int(where.harbour)], UiTheme.SMALL, UiTheme.MUTED))


func _draw_crew() -> void:
	var all := UiTheme.column(8)
	for one: Dictionary in _ship.crew:
		var words := UiTheme.column(1)
		var color := UiTheme.GOLD if one.is_me else UiTheme.TEXT
		words.add_child(UiTheme.title("You" if one.is_me else "Player %d" % int(one.number), UiTheme.SMALL, color))
		words.add_child(UiTheme.label("Sent %s. Share %s%%" % [HarbourCards.brought(one.coins, int(one.quibs)), HarbourCards.number(one.share)], 12, UiTheme.MUTED))
		if _ship.status == "back":
			words.add_child(HarbourCards.goods_row(one.got, UiTheme.SMALL, true))
		all.add_child(words)
	body.add_child(UiTheme.panel(all, UiTheme.LINE, UiTheme.INPUT))


func _draw_proof() -> void:
	var all := UiTheme.column(8)
	all.add_child(UiTheme.title("Is the draw fair?", UiTheme.BODY))
	if _ship.status == "sailing":
		if _ship.block != null:
			all.add_child(UiTheme.label("The result follows from an Evrmore block and a word. Block %d did not exist yet when the ship sailed, so nobody could know the result, not even this site. The word is made from the crew list." % int(_ship.block), UiTheme.SMALL, UiTheme.MUTED))
			all.add_child(_code("Word", _ship.word))
			body.add_child(UiTheme.panel(all, UiTheme.LINE))
			return
		all.add_child(UiTheme.label("The result follows from a secret and a word. The secret was drawn before anybody paid, and its fingerprint was shown. The word is made from the crew list when the ship sails. So nobody can change the result now. The secret is shown when the ship is home.", UiTheme.SMALL, UiTheme.MUTED))
		all.add_child(_code("Fingerprint of the secret", _ship.commitment))
		all.add_child(_code("Word", _ship.word))
	else:
		var is_block: bool = _ship.block != null
		var secret_fits: bool = is_block or str(_ship.secret).sha256_text() == _ship.commitment
		var word_fits: bool = str(_ship.list).sha256_text() == _ship.word
		if is_block:
			all.add_child(UiTheme.label("The secret is the hash of Evrmore block %d, which was found after the ship sailed. You can look it up in any block explorer." % int(_ship.block), UiTheme.SMALL, UiTheme.MUTED))
		else:
			all.add_child(_check(secret_fits, "The secret is the one that was fixed before anybody paid."))
		all.add_child(_check(word_fits, "The word is made from the crew list."))
		all.add_child(_check(outcome() == (-1 if _ship.size == null else int(_ship.size)), "Both together give this result."))
		all.add_child(UiTheme.label("Your device checked this just now. To do it yourself: take the SHA-256 of secret:word. Its first 12 digits as a number, modulo 10000, are below %d when the ship fails. The next 12, modulo 100, are below 55 for a small find and below 85 for a good one." % roundi(float(_ship.danger) * 100.0), 12, UiTheme.MUTED))
		if not is_block:
			all.add_child(_code("Fingerprint shown before", _ship.commitment))
		all.add_child(_code("Hash of block %d" % int(_ship.block) if is_block else "Secret", _ship.secret))
		all.add_child(_code("Word", _ship.word))
		all.add_child(_code("Crew list", _ship.list))
		all.add_child(UiTheme.wide_button("Copy all of this", "Quiet", func() -> void:
			Town.site.copy("%s\nSecret: %s\nWord: %s\nCrew list:\n%s" % ["Block: %d" % int(_ship.block) if is_block else "Fingerprint: %s" % _ship.commitment, _ship.secret, _ship.word, _ship.list])
			Town.told.emit("Copied.", true)))
	body.add_child(UiTheme.panel(all, UiTheme.LINE))


## The same as outcome() in voyages.py: -1 when it failed, else which find.
func outcome() -> int:
	var digits := ("%s:%s" % [_ship.secret, _ship.word]).sha256_text()
	if digits.left(12).hex_to_int() % 10000 < roundi(float(_ship.danger) * 100.0):
		return -1
	var rolled := digits.substr(12, 12).hex_to_int() % 100
	return 0 if rolled < 55 else 1 if rolled < 85 else 2


func _check(fits: bool, text: String) -> HBoxContainer:
	return UiTheme.line("", text, UiTheme.word("Fits" if fits else "Does not fit", UiTheme.SMALL, UiTheme.TIDE if fits else UiTheme.WARN, true))


func _code(name_of: String, text: String) -> VBoxContainer:
	var column := UiTheme.column(1)
	column.add_child(UiTheme.label(name_of, 12, UiTheme.MUTED))
	var code := UiTheme.label(text, 11)
	code.autowrap_mode = TextServer.AUTOWRAP_ARBITRARY
	column.add_child(code)
	return column
