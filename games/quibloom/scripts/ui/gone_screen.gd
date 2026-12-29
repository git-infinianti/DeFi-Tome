class_name GoneScreen
extends UiScreen
## The pet has left for good, and its asset with it. Kind and honest.

var heading: Label
var adopt_button: Button
var asset_line: Label
var reason: Label
var view: CreatureView
var _time := 0.0


func _ready() -> void:
	var who := UiWords.pet_name(Game.pet)
	var v := fill(12)
	v.add_child(UiTheme.spacer(0.4))
	view = own_quib(Game.pet.left_form if Game.pet.left_form != "" else "minquib")
	view.size_flags_vertical = SIZE_EXPAND_FILL
	view.size_flags_stretch_ratio = 2.0
	view.glow = 0.3
	view.mood = "sad"
	v.add_child(view)
	heading = UiTheme.title("Your %s\nhas left for good" % who)
	v.add_child(heading)
	reason = UiTheme.label("", 16)
	v.add_child(reason)
	asset_line = UiTheme.label("", UiTheme.BODY, Color("ffd2c2"))
	v.add_child(asset_line)
	v.add_child(UiTheme.label("You can get another one whenever you are ready. Your collection is safe.", UiTheme.BODY, UiTheme.MUTED))
	v.add_child(UiTheme.spacer(0.6))
	adopt_button = UiTheme.button("Get a new quib", "Primary", Game.adopt)
	adopt_button.custom_minimum_size.y = 56
	v.add_child(adopt_button)
	refresh()
	view.react.call_deferred("leave")
	Sfx.play("left")


func refresh() -> void:
	var why := "Two or more of its needs were empty for %s" % UiWords.duration(Game.pet.leave_seconds)
	if Game.quib.get("left_reason") == "unpaid":
		why = "Its upkeep was not paid in time"
	reason.text = "%s, so it went to look for light somewhere else. It will not come back." % why
	asset_line.visible = not Game.quib.is_empty()
	if asset_line.visible:
		var state := "has been" if Game.quib.status == "burned" else "is being"
		asset_line.text = "Its asset %s destroyed:\n%s" % [state, Game.quib.asset]


func _process(delta: float) -> void:
	_time += delta
	queue_redraw()


## A few last pixels of light drift up where it was.
func _draw() -> void:
	var c := view.position + view.size / 2.0
	for i in 9:
		var t := fposmod(_time * 0.09 + i * 0.37, 1.0)
		var x := c.x + sin(i * 2.4 + _time * 0.4) * (14.0 + i * 6.0)
		var y := c.y + 70.0 - t * 150.0
		var px := 3.0 + float(i % 3)
		draw_rect(Rect2(x, y, px, px), Color(UiTheme.GLOW, sin(t * PI) * 0.6))
