class_name HarbourOpen
extends UiSheet
## Where a new ship should go, and what it is called.

signal opened(ship: int)

var _name := LineEdit.new()


func _init() -> void:
	super("Send out a ship", "Anybody can open a ship. It waits up to a day for coins and a crew. If too few join, everybody gets everything back.")
	_name.placeholder_text = "A name for it, if you like"
	_name.max_length = 24
	_name.custom_minimum_size.y = UiTheme.TOUCH
	body.add_child(_name)
	for route: Dictionary in Town.state.voyages.routes:
		body.add_child(HarbourCards.route(route, _open.bind(route.key)))
	body.add_child(UiTheme.label("The numbers are for a full ship with just enough crew, with what lies in the wrecks now. They are fixed when it sails.", 12, UiTheme.MUTED))


func _open(route: String) -> void:
	var got: Dictionary = await Town.do("voyage_open", {"route": route, "name": _name.text.strip_edges()})
	if not got.has("voyage"):
		return
	Sfx.play("horn")
	if is_inside_tree():
		close()
	opened.emit(int(got.voyage))
