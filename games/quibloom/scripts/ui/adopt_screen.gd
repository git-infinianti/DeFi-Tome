class_name AdoptScreen
extends UiScreen
## No quib to look after yet: what one is, what can happen to it, and the way to get one.

var get_button: Button
var heading: Label
var view: CreatureView
var _line: Label
var _rule: Label


func _ready() -> void:
	var v := fill(12)
	v.add_child(UiTheme.spacer(0.4))
	heading = UiTheme.title("")
	v.add_child(heading)
	_line = UiTheme.label("", 16)
	v.add_child(_line)
	view = creature("egg")
	view.size_flags_vertical = SIZE_EXPAND_FILL
	view.size_flags_stretch_ratio = 2.0
	v.add_child(view)
	_rule = UiTheme.label("", UiTheme.BODY, Color("ffd2c2"))
	v.add_child(_rule)
	get_button = UiTheme.button("Get your quib", "Primary", Game.adopt)
	get_button.custom_minimum_size.y = 56
	v.add_child(get_button)
	v.add_child(UiTheme.spacer(0.2))
	refresh()


func refresh() -> void:
	var making := Game.is_making()
	heading.text = "Your egg is on its way" if making else "Every quib is one of a kind"
	if making:
		_line.text = "Your quib is being made right now. This can take a few minutes, and the egg shows up here by itself."
	else:
		_line.text = "Each one hatches with a look that nobody else has, from common to ultra rare. You see the full price before you pay."
	_rule.text = Game.burn_rule
	get_button.visible = not making
	view.hatch = 0.5 if making else 0.0
