class_name HarbourScreen
extends UiScreen
## Expeditions: a sea with everybody's ships, those that wait for a crew, those on their way, and the captain's log.

const SEEN := "harbour_seen"

var _list := UiScroll.new()
var _sea := HarbourSea.new()
var _cards := UiTheme.column(12)
var _sheet: UiSheet


func _init() -> void:
	super()
	title = "Harbour"
	_list.body.add_child(_sea)
	_list.body.add_child(_cards)
	add_child(_list)
	_sea.picked.connect(_pick)


func draw_state() -> void:
	var harbour: Dictionary = Town.state.get("voyages", {})
	if not harbour.has("routes"):
		return
	_sea.show_ships(harbour.gathering, harbour.sailing)
	UiTheme.clear(_cards)
	_cards.add_child(UiTheme.label("Fill a ship together and see what it finds. If it comes home, everybody gets their coins back and a share of the treasure. If it fails, the coins are lost. Quibs always come home."))
	if Town.me().is_empty():
		_cards.add_child(UiTheme.wide_button("Sign in to join", "Primary", func() -> void: Town.site.go("login")))
	else:
		var row := UiTheme.row()
		row.add_child(UiTheme.wide_button("How it works", "Quiet", _explain))
		row.add_child(UiTheme.wide_button("Send out a ship", "Button" if harbour.gathering.size() else "Primary", _open))
		_cards.add_child(row)
		_cards.add_child(UiTheme.wide_button("Send a caravan to other towns", "Quiet", func() -> void: Town.site.go("caravan")))
	_heading("Waiting for a crew", harbour.gathering.size())
	for ship: Dictionary in harbour.gathering:
		_cards.add_child(HarbourCards.waiting(ship, _join.bind(int(ship.id)), _leave.bind(ship)))
	if harbour.gathering.is_empty():
		_cards.add_child(UiTheme.label("The pier is empty. Send out a ship, and others can join you.", UiTheme.SMALL, UiTheme.MUTED))
	if harbour.sailing.size():
		_heading("At sea", harbour.sailing.size())
	for ship: Dictionary in harbour.sailing:
		_cards.add_child(HarbourCards.at_sea(ship, _look.bind(ship)))
	_heading("Captain's log", 0)
	for ship: Dictionary in harbour.log:
		_cards.add_child(HarbourCards.over(ship, _look.bind(ship)))
	if harbour.log.is_empty():
		_cards.add_child(UiTheme.label("No ship has come home yet.", UiTheme.SMALL, UiTheme.MUTED))
	_reveal.call_deferred()


func _heading(text: String, number: int) -> void:
	var row := UiTheme.row(8)
	row.add_child(UiTheme.title(text, 18))
	if number > 0:
		row.add_child(UiTheme.word(str(number), UiTheme.SMALL, UiTheme.MUTED))
	_cards.add_child(row)


func _show(sheet: UiSheet) -> void:
	_sheet = sheet
	sheet_wanted.emit(sheet)


func _pick(ship: Dictionary) -> void:
	if ship.status == "sailing":
		_look(ship)
	elif not Town.me().is_empty():
		_join(int(ship.id))


func _look(ship: Dictionary) -> void:
	_show(HarbourShip.new(ship))


func _join(ship: int) -> void:
	_show(HarbourJoin.new(ship))


func _open() -> void:
	var sheet := HarbourOpen.new()
	sheet.opened.connect(_join)
	_show(sheet)


func _leave(ship: Dictionary) -> void:
	if ship.me == null:
		Town.do("voyage_leave", {"voyage": int(ship.id)})
		return
	var sheet := UiSheet.new("Leave " + ship.name + "?", "You get back everything you brought: %s. You can join again while the ship waits." % HarbourCards.brought(ship.me.coins, ship.me.quibs.size()))
	sheet.add_button("Leave the ship", "Primary", func() -> void:
		if (await Town.do("voyage_leave", {"voyage": int(ship.id)})).has("done"):
			Town.told.emit("You are back on the pier with everything you brought.", true))
	sheet.add_button("Stay aboard", "Quiet")
	_show(sheet)


func _explain() -> void:
	var harbour: Dictionary = Town.state.voyages
	var sheet := UiSheet.new("How expeditions work")
	for one: Array in [
		["ship", "A ship needs coins and a crew. It sails as soon as it has both. After a day it sails half full, or everybody gets everything back. Until then you can leave at any time."],
		["solquib", "Quibs that you send are the crew. They are never lost. A crew stronger than needed makes the trip safer, up to half the danger."],
		["storm", "Some ships fail. Then the coins aboard are lost. %d%% go to the wrecks, %d%% to the town chest and %d%% to the harbour." % [int(harbour.lost_to.wrecks), int(harbour.lost_to.chest), int(harbour.lost_to.harbour)]],
		["chest", "Coins in a treasure come only from the wrecks, so only from what earlier ships lost. There are %s in the wrecks now. Berries, timber and crystal come from the wild." % HarbourCards.some(harbour.wrecks)],
		["scroll", "A treasure is split: %d%% by coins, %d%% by the strength of the quibs." % [int(harbour.by_coins), 100 - int(harbour.by_coins)]],
		["coin", "All ships together bring home fewer coins than were sent, so on average you lose some. Gathering is the safer way to earn. Sail for the thrill, with coins that you can do without."],
	]:
		sheet.body.add_child(UiTheme.line(one[0], one[1]))
	sheet.add_button("Got it", "Primary")
	_show(sheet)


## Shows how a trip of the player ended, once for each ship and only the newest on a device that is new here.
func _reveal() -> void:
	if not is_inside_tree() or is_instance_valid(_sheet) and not _sheet.is_queued_for_deletion():
		return
	var ends: Array = Town.state.voyages.log.filter(func(one: Dictionary) -> bool: return one.me != null and one.status != "off")
	var seen: Array = Town.recall(SEEN, [])
	var fresh := ends.filter(func(one: Dictionary) -> bool: return int(one.id) not in seen)
	if fresh.is_empty():
		return
	var ship: Dictionary = fresh[0] if seen.is_empty() else fresh[-1]
	for one: Dictionary in fresh if seen.is_empty() else [ship]:
		seen.append(int(one.id))
	Town.remember(SEEN, seen.slice(-60))
	var sheet := HarbourReveal.new(ship)
	sheet.closed.connect(func() -> void: _reveal.call_deferred())
	_show(sheet)
