class_name HatchScreen
extends UiScreen
## Hold the egg to gather light until it hatches. What comes out shows once the site has said so.

const HOLD_SECONDS := 5.0

var egg: Button
var view: CreatureView
var bar: ProgressBar
var heading: Label
var hint: Label
var hello_button: Button
var rarity: Label
var _about: Label
var _bar_edge: MarginContainer
var _show: Reveal
var _opening := false  # hatched, and waiting to hear what it is
var _revealed := false
var _done := false


func _ready() -> void:
	var v := fill(10)
	v.add_child(UiTheme.spacer(0.5))
	heading = UiTheme.title("A new egg")
	v.add_child(heading)
	_about = UiTheme.label("Something small is asleep inside.", UiTheme.BODY, UiTheme.MUTED)
	v.add_child(_about)
	rarity = UiTheme.title("", 20)
	rarity.size_flags_horizontal = SIZE_SHRINK_CENTER
	rarity.autowrap_mode = TextServer.AUTOWRAP_OFF
	rarity.hide()
	v.add_child(rarity)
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
	_show = Reveal.new()
	_show.set_anchors_preset(PRESET_FULL_RECT)
	egg.add_child(_show)
	view = own_quib("egg")
	view.set_anchors_preset(PRESET_FULL_RECT)
	egg.add_child(view)
	hint = UiTheme.label("Hold to gather light", 17, UiTheme.GLOW)
	v.add_child(hint)
	_bar_edge = MarginContainer.new()
	_bar_edge.add_theme_constant_override("margin_left", 48)
	_bar_edge.add_theme_constant_override("margin_right", 48)
	bar = ProgressBar.new()
	bar.show_percentage = false
	bar.max_value = 1.0
	bar.step = 0.001
	bar.custom_minimum_size = Vector2(0, 12)
	_bar_edge.add_child(bar)
	v.add_child(_bar_edge)
	hello_button = UiTheme.button("", "Primary", _finish)
	hello_button.custom_minimum_size.y = 56
	hello_button.hide()
	v.add_child(hello_button)
	v.add_child(UiTheme.spacer(0.6))
	refresh()


func _process(delta: float) -> void:
	if egg.is_pressed() and not _opening and not _revealed:
		Game.hatch(minf(delta, 0.1) / HOLD_SECONDS)


func _notification(what: int) -> void:
	# A call or a notification shade can swallow the finger lifting.
	if what == NOTIFICATION_APPLICATION_FOCUS_OUT and egg:
		egg.disabled = true
		egg.set_deferred("disabled", false)


func refresh() -> void:
	if _revealed:
		return
	if _opening:
		if Game.pet.stage == Pet.Stage.EGG:  # it did not hatch after all
			_opening = false
		elif Game.quib.is_empty() or Game.quib.get("rarity") != null:
			_reveal()
			return
	view.looks = Game.quib.get("looks", {})
	var p := Game.pet.hatch_progress
	bar.value = p
	view.hatch = p
	view.glow = 0.35 + 0.65 * p
	if _opening:
		hint.text = "It is hatching"
	elif Game.paused:
		hint.text = "This game is paused. Your egg waits for you."
	elif egg.is_pressed():
		hint.text = "Keep holding"
	else:
		hint.text = "Hold to gather light" if p <= 0.0 else "Hold to gather more light"


func on_event(event: String) -> void:
	if event == "hatched":
		_opening = true
		refresh()


func _reveal() -> void:
	_opening = false
	_revealed = true
	var level := int(Game.quib.get("rarity", 0))
	var who := UiWords.pet_name(Game.pet)
	view.hatch = 1.0
	view.glow = 1.0
	view.looks = Game.quib.get("looks", {})
	# Switch to the baby now, or the egg shows again once the animation ends.
	view.form = Game.pet.form
	view.react("hatch")
	_show.start(level)
	heading.text = Game.quib.get("name", who)
	_about.text = "It hatched! Nobody else has one like it." if not Game.quib.is_empty() else "It hatched!"
	rarity.text = str(Game.quib.get("rarity_name", ""))
	rarity.add_theme_color_override("font_color", UiTheme.RARITY[level])
	rarity.add_theme_stylebox_override("normal", UiTheme.box(Color(UiTheme.PANEL, 0.9), UiTheme.RARITY[level], Color(UiTheme.RARITY[level], 0.1 * level), 6))
	rarity.visible = rarity.text != ""
	hint.hide()
	_bar_edge.hide()
	hello_button.text = "Say hello to your %s" % who
	hello_button.show()
	Sfx.play("hatched")
	if level >= 3:
		create_tween().tween_callback(Sfx.play.bind("evolved")).set_delay(0.7)


func _finish() -> void:
	_done = true
	go.emit("home")


## Holds the screen from the moment of hatching until the player has seen what came out.
func is_busy() -> bool:
	return Game.pet.stage == Pet.Stage.BABY and not _done
