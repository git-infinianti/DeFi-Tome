class_name Site
extends RefCounted
## The way to the site, which keeps the pet, the bag and the coins. The page around the game
## (frame.html) does the talking. Without a browser, tests/stand_in_site.gd takes its place.

## The site's answer: {ok, problem, events, state, round_result}. Without a "state" it could not be reached,
## and "problem" says why, if anyone knows.
signal answered(reply: Dictionary)
## Something changed on the site, so its state is worth fetching.
signal refresh_asked
## How much of the coin the wallet holds, or "" when nobody knows.
signal wallet_told(amount: String)
## What the network asks for buying, the EVR in the wallet, and what this site calls EVR. "" when nobody knows.
signal fee_told(fee: String, evr: String, evr_name: String)
## The browser tab was shown or hidden.
signal shown(visible: bool)

var _page: JavaScriptObject
var _on_answer := JavaScriptBridge.create_callback(_answer)  # kept here, or they would be freed
var _on_message := JavaScriptBridge.create_callback(_message)


func open() -> void:
	_page = JavaScriptBridge.get_interface("quibloomSite")
	_page.open(_on_answer, _on_message)


## Sends one action, or asks for the state with an empty one. One answer follows each call.
func send(action: Dictionary) -> void:
	_page.send("" if action.is_empty() else JSON.stringify(action))


## Tells the page around the game something, such as {"quibloom": "collect"}.
func tell(message: Dictionary) -> void:
	_page.tell(JSON.stringify(message))


func _answer(args: Array) -> void:
	var reply: Variant = JSON.parse_string(str(args[0]))
	answered.emit(reply if reply is Dictionary else {})


func _message(args: Array) -> void:
	var message: Variant = JSON.parse_string(str(args[0]))
	if not message is Dictionary:
		return
	match message.get("quibloom"):
		"refresh": refresh_asked.emit()
		"wallet":
			var amount: Variant = message.get("sparks")
			wallet_told.emit(amount if amount is String else "")
			var parts: Array = ["fee", "evr", "evr_name"].map(func(key: String) -> String:
				return message[key] if message.get(key) is String else "")
			fee_told.emit(parts[0], parts[1], parts[2])
		"shown": shown.emit(message.get("visible") == true)
