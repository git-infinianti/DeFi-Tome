class_name UiScreen
extends Control
## Base for every screen. main.gd answers `go` and forwards events.

signal go(target: String)

func _init() -> void:
	set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_IGNORE


## Called when the pet changed, and once a second.
func refresh() -> void:
	pass


func on_event(_event: String) -> void:
	pass


## True while a moment is playing that a normal screen change should wait for.
func is_busy() -> bool:
	return false


## Fills the screen with a column and returns it.
func fill(gap := 8) -> VBoxContainer:
	var v := UiTheme.column(gap)
	v.set_anchors_preset(PRESET_FULL_RECT)
	add_child(v)
	return v


static func creature(form: String, px := 200.0) -> CreatureView:
	var c := CreatureView.new()
	c.custom_minimum_size = Vector2(px, px)
	c.form = form
	c.glow = 1.0
	c.mood = "happy"
	c.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return c


## The player's own quib, in its own look.
static func own_quib(form: String, px := 200.0) -> CreatureView:
	var c := creature(form, px)
	c.looks = Game.quib.get("looks", {})
	return c
