extends Node
## What every checks_*.gd extends. Functions that begin with "check_" run one after the other, each with a new app.

var count := 0
var failed := 0
var main: Control
var site: Site


func run() -> void:
	for method in get_method_list():
		if not method.name.begins_with("check_"):
			continue
		var town := get_node("/root/Town")
		town.site = (load("res://tests/stand_in_site.gd") as GDScript).new()
		town.state = {}
		site = town.site
		main = (load("res://scenes/main.tscn") as PackedScene).instantiate()
		main.set_deferred("size", Vector2(390, 640))
		add_child(main)
		await frames(4)
		await call(method.name)
		main.queue_free()
		await frames(2)


func frames(number := 2) -> void:
	for i in number:
		await get_tree().process_frame


func need(is_true: bool, what: String) -> void:
	count += 1
	if not is_true:
		failed += 1
		printerr("FAILED: " + what)


## All texts on the screen, for looking for one.
func texts(node: Node = main) -> String:
	var found := ""
	for one: Node in node.find_children("*", "Control", true, false):
		if (one is Label or one is Button) and one.is_visible_in_tree():
			found += one.text + "\n"
	return found


## Presses the first button whose text begins with this. False when there is none.
func press(text: String, node: Node = main) -> bool:
	for one: Node in node.find_children("*", "Button", true, false):
		if one.is_visible_in_tree() and not one.disabled and one.text.begins_with(text):
			one.pressed.emit()
			await frames(4)
			return true
	return false
