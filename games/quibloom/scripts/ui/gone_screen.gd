class_name GoneScreen
extends UiScreen
## The pet has left for good. Kind and honest.

var heading: Label
var egg_button: Button
var view: CreatureView
var _time := 0.0


func _ready() -> void:
	var who := UiWords.pet_name(Game.pet)
	var v := fill(12)
	v.add_child(UiTheme.spacer(0.4))
	view = creature(Game.pet.left_form if Game.pet.left_form != "" else "minquib")
	view.size_flags_vertical = SIZE_EXPAND_FILL
	view.size_flags_stretch_ratio = 2.0
	view.glow = 0.3
	view.mood = "sad"
	v.add_child(view)
	heading = UiTheme.title("Your %s\nhas left for good" % who)
	v.add_child(heading)
	v.add_child(UiTheme.label("Two or more of its needs were empty for %s, so it went to look for light somewhere else. It will not come back." % UiWords.duration(Game.pet.leave_seconds), 16))
	v.add_child(UiTheme.label("You can raise another one whenever you are ready. Your collection is safe.", UiTheme.BODY, UiTheme.MUTED))
	v.add_child(UiTheme.spacer(0.6))
	egg_button = UiTheme.button("Start a new egg", "Primary", func() -> void: Game.new_egg())
	egg_button.custom_minimum_size.y = 56
	v.add_child(egg_button)
	view.react.call_deferred("leave")
	Sfx.play("left")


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
