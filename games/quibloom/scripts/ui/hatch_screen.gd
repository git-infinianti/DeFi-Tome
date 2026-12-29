class_name HatchScreen
extends UiScreen
## Hold the egg to gather light until it hatches.

const HOLD_SECONDS := 5.0
const CELEBRATE := 2.6

var egg: Button
var view: CreatureView
var bar: ProgressBar
var heading: Label
var hint: Label
var _celebrating := false
var _done := false


func _ready() -> void:
	var v := fill(10)
	v.add_child(UiTheme.spacer(0.5))
	heading = UiTheme.title("A new egg")
	v.add_child(heading)
	v.add_child(UiTheme.label("Something small is asleep inside.", UiTheme.BODY, UiTheme.MUTED))
	egg = Button.new()
	egg.flat = true
	egg.focus_mode = FOCUS_NONE
	egg.keep_pressed_outside = true
	egg.custom_minimum_size = Vector2(0, 260)
	egg.size_flags_vertical = SIZE_EXPAND_FILL
	egg.size_flags_stretch_ratio = 3.0
	for s: String in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
		egg.add_theme_stylebox_override(s, StyleBoxEmpty.new())
	egg.accessibility_name = "Egg. Hold to gather light"
	v.add_child(egg)
	view = creature("egg")
	view.set_anchors_preset(PRESET_FULL_RECT)
	egg.add_child(view)
	hint = UiTheme.label("Hold to gather light", 17, UiTheme.GLOW)
	v.add_child(hint)
	var wrap := MarginContainer.new()
	wrap.add_theme_constant_override("margin_left", 48)
	wrap.add_theme_constant_override("margin_right", 48)
	bar = ProgressBar.new()
	bar.show_percentage = false
	bar.max_value = 1.0
	bar.step = 0.001
	bar.custom_minimum_size = Vector2(0, 12)
	wrap.add_child(bar)
	v.add_child(wrap)
	v.add_child(UiTheme.spacer(0.6))
	refresh()


func _process(delta: float) -> void:
	if egg.is_pressed() and not _celebrating:
		Game.hatch(minf(delta, 0.1) / HOLD_SECONDS)


func _notification(what: int) -> void:
	# A call or a notification shade can swallow the finger lifting.
	if what == NOTIFICATION_APPLICATION_FOCUS_OUT and egg:
		egg.disabled = true
		egg.set_deferred("disabled", false)


func refresh() -> void:
	if _celebrating:
		return
	var p := Game.pet.hatch_progress
	bar.value = p
	view.hatch = p
	view.glow = 0.35 + 0.65 * p
	if Game.paused:
		hint.text = "This game is paused. Your egg waits for you."
	elif egg.is_pressed():
		hint.text = "Keep holding"
	else:
		hint.text = "Hold to gather light" if p <= 0.0 else "Hold to gather more light"


func on_event(event: String) -> void:
	if event != "hatched":
		return
	_celebrating = true
	bar.value = 1.0
	view.hatch = 1.0
	# Switch to the baby now, or the egg shows again once the animation ends.
	view.form = Game.pet.form
	view.glow = 1.0
	view.react("hatch")
	heading.text = "It hatched!"
	hint.text = "Say hello to your %s." % UiWords.pet_name(Game.pet)
	var wait := create_tween()
	wait.tween_interval(CELEBRATE)
	wait.tween_callback(func() -> void:
		_done = true
		go.emit("home"))


## Holds the screen from the moment of hatching until the celebration is over.
func is_busy() -> bool:
	return Game.pet.stage == Pet.Stage.BABY and not _done
