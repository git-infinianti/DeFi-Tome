class_name SparkGame
extends UiScreen
## Catch the lights: tap what drifts by until the time runs out. SparkRound has the rules; this
## shows the round, plays the sounds, and lets the pet join in.
## Finishing counts as one round of play whatever the score. Stopping early gives nothing.
## A streak that is still alive when the time runs out goes into overtime, until it breaks.

const Art := preload("res://scripts/ui/spark_art.gd")
const PlayPet := preload("res://scripts/ui/spark_pet.gd")

const READY_TIME := 1.6
const RESUME_TIME := 0.8  # a breath after coming back to the app
const FULL_ROUND := float(SparkRound.FULL_ROUND) / SparkRound.TICKS  # seconds
const PRAISE_EVERY := 5
const SCALE: Array[int] = [0, 2, 4, 7, 9, 12, 14, 16]  # semitones the catch sound climbs

var play: SparkRound  # empty until the site has begun the round
var started := false
var finished := false
var field: Control
var view: PlayPet
var stop_button: Button
var done_button: Button
var score_label: Label
var time_label: Label
var streak_label: Label
var bar: ProgressBar
var result: PanelContainer
var _title: Label  # of the result
var _note: Label
var _line: Label
var _ready_box: VBoxContainer
var _run_box: VBoxContainer
var _layer: Control
var _size := Vector2.ONE  # of the field when the round began
var _asked := false  # for a round
var _ahead := 0.0  # how far time has got from one tick to the next, 0 to 1
var _was: Dictionary[int, Vector2] = {}  # where each light was a tick ago
var _pops: Array[Dictionary] = []  # pos, age, color, gold, text
var _hold := READY_TIME  # the round waits this long
var _away := false
var _look_hold := 0.0
var _pet_x := 0.0
var _pet_goal := 0.0
var _tints: Array
var _font: Font


func _ready() -> void:
	Game.counted.connect(_on_counted)
	_tints = Art.tints(Game.pet.form)
	_font = UiTheme.bold()
	var v := fill(8)
	var top := UiTheme.row(8)
	var words := UiTheme.column(0)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	score_label = UiTheme.title("Catch the lights", 18)
	time_label = UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED)
	for l: Label in [score_label, time_label]:
		l.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
		words.add_child(l)
	top.add_child(words)
	_run_box = UiTheme.column(0)
	_run_box.custom_minimum_size.x = 56
	streak_label = UiTheme.title("0", 18)
	_run_box.add_child(streak_label)
	_run_box.add_child(UiTheme.label("Streak", UiTheme.SMALL, UiTheme.MUTED))
	top.add_child(_run_box)
	stop_button = UiTheme.button("Stop", "Quiet", _on_stop)
	stop_button.custom_minimum_size.x = 72
	top.add_child(stop_button)
	v.add_child(top)
	bar = ProgressBar.new()
	bar.show_percentage = false
	bar.max_value = FULL_ROUND
	bar.step = 0.01
	bar.custom_minimum_size = Vector2(0, 8)
	v.add_child(bar)
	field = Control.new()
	field.size_flags_vertical = SIZE_EXPAND_FILL
	field.gui_input.connect(_on_field_input)
	v.add_child(field)
	view = PlayPet.new()
	view.looks = Game.quib.get("looks", {})
	view.form = Game.pet.form
	view.mood = "happy"
	view.delight = 0.0
	view.mouse_filter = MOUSE_FILTER_IGNORE
	view.set_anchors_preset(PRESET_CENTER_BOTTOM)
	view.offset_top = -200
	view.offset_bottom = 0
	_place_pet(0.0)
	field.add_child(view)
	# Lights draw on a layer over the pet.
	_layer = Control.new()
	_layer.set_anchors_preset(PRESET_FULL_RECT)
	_layer.mouse_filter = MOUSE_FILTER_IGNORE
	_layer.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
	_layer.draw.connect(_draw_layer)
	field.add_child(_layer)
	_build_ready_box()
	_update_labels()


## "Ready" and a key to the three kinds of light.
func _build_ready_box() -> void:
	_ready_box = UiTheme.column(6)
	_ready_box.add_child(UiTheme.title("Ready?", 32, UiTheme.GLOW))
	if Game.net_armed:
		_ready_box.add_child(UiTheme.label("Spark net: each catch takes the lights around it"))
	var key := UiTheme.row(8)
	for entry: Array in [["spark", "Catch"], ["gold", "Worth %d" % SparkRound.GOLD_WORTH], ["static", "Avoid"]]:
		var part := UiTheme.column(0)
		part.size_flags_horizontal = SIZE_EXPAND_FILL
		var picture := Control.new()
		picture.custom_minimum_size = Vector2(0, 60)
		picture.mouse_filter = MOUSE_FILTER_IGNORE
		picture.texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST
		picture.draw.connect(_draw_key.bind(picture, entry[0]))
		part.add_child(picture)
		part.add_child(UiTheme.label(entry[1]))
		key.add_child(part)
	_ready_box.add_child(key)
	var hint := "Do not let one get away. Keep a streak of %d to the end for overtime." % SparkRound.OVERTIME_STREAK
	if Game.catches_left == 0:
		hint = "No more lights count today, so this round is just for fun."
	_ready_box.add_child(UiTheme.label(hint, UiTheme.SMALL, UiTheme.MUTED))
	_ready_box.set_anchors_preset(PRESET_TOP_WIDE)
	_ready_box.offset_top = 72
	field.add_child(_ready_box)


func _notification(what: int) -> void:
	match what:
		NOTIFICATION_APPLICATION_PAUSED, NOTIFICATION_APPLICATION_FOCUS_OUT:
			_away = true
			stop()  # the tab may be closed now
		NOTIFICATION_APPLICATION_RESUMED, NOTIFICATION_APPLICATION_FOCUS_IN:
			_come_back()


func _come_back() -> void:
	if _away:
		_away = false
		if started and not finished:
			_hold = RESUME_TIME


func _process(delta: float) -> void:
	if not _asked:
		ask()
	step(delta)


## Has the site begin a round that fills the field. Called once the field has its size.
func ask() -> void:
	if field.size.x > 0.0:
		_asked = true
		Game.start_round(int(field.size.x), int(field.size.y))


## One frame. Tests call this with their own clock.
func step(delta: float) -> void:
	if _away:
		return
	# A long gap means the app was paused, so it should not eat the round.
	delta = minf(delta, 0.1)
	for p in _pops:
		p.age += delta
	_pops = _pops.filter(func(p: Dictionary) -> bool: return p.age < 0.8)
	_pet_x = lerpf(_pet_x, _pet_goal, 1.0 - exp(-7.0 * delta))
	_place_pet(_pet_x)
	if finished:
		pass
	elif _hold > 0.0:
		_hold -= delta
	elif not started:
		_begin()
	else:
		_play_step(delta)
	_layer.queue_redraw()


## Waits for the seed, which the site may still be sending.
func _begin() -> void:
	if Game.open_round.is_empty():
		return
	var given := Game.open_round
	var play_width := int(given.width)
	var play_height := int(given.height)
	play = SparkRound.new(given.seed, play_width, play_height, given.net)
	_size = Vector2(play_width, play_height)
	started = true
	view.hop()
	var fade := _ready_box.create_tween()
	fade.tween_property(_ready_box, "modulate:a", 0.0, 0.25)
	fade.tween_callback(_ready_box.hide)


func _play_step(delta: float) -> void:
	_ahead += delta * SparkRound.TICKS
	while _ahead >= 1.0 and not finished:
		_ahead -= 1.0
		if _ahead < 1.0:
			_was.clear()
			for s in play.sparks + play.statics:
				_was[s.id] = _place(s)
		play.tick()
		_show_events()
	_look_hold -= delta
	if _look_hold <= 0.0 and not play.sparks.is_empty():
		view.look_at_light(_place(play.sparks[0]) - _face())
	if not finished:
		_update_labels()


## Shows and sounds what the round has to tell.
func _show_events() -> void:
	for e in play.take_events():
		var at := Vector2(e.x, e.y) / 1000.0 * _stretch()
		match e.kind:
			"caught": _on_caught(e, at)
			"net": _pops.append({"pos": at, "age": 0.0, "color": UiTheme.TEXT, "gold": false, "text": "", "ring": true})
			"static":
				_pops.append({"pos": at, "age": 0.0, "color": Art.STATIC_COLOR, "gold": false, "text": ""})
				_turn_to(at)
				view.react("refuse")
				Sfx.play("refuse")
				_on_broken("Static!", e.streak)
			"escaped": _on_broken("It got away!", e.streak)
			"overtime":
				bar.add_theme_stylebox_override("fill", UiTheme.bar_fill(UiTheme.WARN))
				view.react("play")
				Sfx.play("fed_sun", 1.5)
				_say("Overtime!", UiTheme.WARN)
			"finished": _finish()


func _on_caught(e: Dictionary, at: Vector2) -> void:
	Sfx.play("spark", pow(2.0, SCALE[mini(e.streak - 1, SCALE.size() - 1)] / 12.0))
	if e.gold:
		Sfx.play("fed_sun", 1.3)
	_pops.append({"pos": at, "age": 0.0, "color": _color_of(e), "gold": e.gold, "text": "+%d" % e.worth if e.gold else ""})
	view.delight = e.streak / 10.0
	_turn_to(at)
	if e.streak % PRAISE_EVERY == 0:
		view.react("play")
		_say("%d in a row!%s" % [e.streak, " Faster!" if e.streak % 10 == 0 else ""], UiTheme.GLOW)
	else:
		view.hop()


func _on_broken(why: String, streak: int) -> void:
	if streak >= PRAISE_EVERY or why == "Static!":
		_say(why + (" New streak" if streak > 1 and not overtime() else ""), UiTheme.MUTED)
	view.delight = 0.0


func overtime() -> bool:
	return play != null and play.overtime


## Ends a round that is in overtime, which keeps what was caught. False when there is none.
func stop() -> bool:
	if not overtime() or finished:
		return false
	play.stop()
	_show_events()
	return true


func _on_stop() -> void:
	if not stop():
		go.emit("home")


## The pet can leave in the middle of a round, which closes this screen.
func _exit_tree() -> void:
	if finished:
		return
	if overtime():
		play.stop()
		Game.end_round(play.taps, play.clock)
	else:
		Game.leave_round()


## The field may change its size during a round, which does not. The lights follow it.
func _stretch() -> Vector2:
	return field.size / _size


## Where a light is in the field.
func _place(s: Dictionary) -> Vector2:
	return Vector2(s.x, s.y) / 1000.0 * _stretch()


func _on_field_input(event: InputEvent) -> void:
	# Screen touches, so that two thumbs work. Desktop clicks arrive as touches too.
	if event is InputEventScreenTouch and event.pressed:
		_come_back()  # in case the phone never said so
		catch_at(event.position)


## True when a light was caught. A tap on nothing does no harm.
func catch_at(at: Vector2) -> bool:
	if not started or finished or _away or _hold > 0.0:
		return false
	var spot := (at / _stretch()).round().clamp(Vector2.ZERO, _size)
	var caught := play.tap(int(spot.x), int(spot.y))
	_show_events()
	if not finished:
		_update_labels()
	return caught


func _face() -> Vector2:
	return Vector2(field.size.x / 2.0 + _pet_x, field.size.y - 95.0)


## Words just above the pet. A new line replaces the old one.
func _say(text: String, c: Color) -> void:
	_pops = _pops.filter(func(p: Dictionary) -> bool: return not p.has("said"))
	_pops.append({"pos": Vector2(field.size.x / 2.0, field.size.y - 186.0), "age": 0.0, "color": c, "gold": false, "text": text, "said": true})


func _turn_to(at: Vector2) -> void:
	view.look_at_light(at - _face())
	_look_hold = 0.35
	_pet_goal = clampf((at.x - field.size.x / 2.0) * 0.4, -52.0, 52.0)


func _place_pet(x: float) -> void:
	view.offset_left = roundf(x) - 100.0
	view.offset_right = roundf(x) + 100.0


func _update_labels() -> void:
	var clock := play.clock / float(SparkRound.TICKS) if play else 0.0
	var left := maxf(0.0, FULL_ROUND - clock)
	bar.value = FULL_ROUND if overtime() else left
	time_label.text = "Overtime! +%s" % UiWords.count(int(clock - FULL_ROUND), "second") if overtime() \
		else "%s left" % UiWords.count(ceili(left), "second")
	if play == null:
		return
	if play.score > 0:
		score_label.text = UiWords.count(play.score, "light")
	streak_label.text = str(play.streak)
	streak_label.modulate = UiTheme.GLOW if play.streak >= PRAISE_EVERY else Color.WHITE


func _finish() -> void:
	finished = true
	_ready_box.hide()
	_update_labels()
	time_label.text = "Round over"
	stop_button.hide()
	_run_box.hide()
	var who := UiWords.pet_name(Game.pet)
	var asleep := Game.pet.is_asleep()
	var line := "%s loved it." % who
	view.look = Vector2.ZERO
	_pet_goal = 0.0
	_build_result()
	if Game.end_round(play.taps, play.clock):
		view.delight = 1.0
		view.react("play")
	elif asleep:
		line = "%s fell asleep before the end, so it missed the fun." % who
		view.mood = "asleep"
	else:
		line = "%s is as happy as can be already." % who
	_line.text = line


func _build_result() -> void:
	result = PanelContainer.new()
	result.add_theme_stylebox_override("panel", UiTheme.box(UiTheme.PANEL, UiTheme.LINE, Color(UiTheme.GLOW, 0.15), 16))
	var v := UiTheme.column(10)
	_title = UiTheme.title("You caught %s" % UiWords.count(play.score, "light") if play.score > 0 else "No lights this time", 22,
		UiTheme.GLOW if play.score > 0 else UiTheme.TEXT)
	v.add_child(_title)
	_note = UiTheme.label("Counting what you earned")
	_note.visible = play.score > 0
	v.add_child(_note)
	if play.best_streak > 0:
		v.add_child(UiTheme.label("Best streak: %d in a row" % play.best_streak))
	if play.overtime:
		v.add_child(UiTheme.label("Overtime: %s" % UiWords.count((play.clock - SparkRound.FULL_ROUND) / SparkRound.TICKS, "second"), UiTheme.BODY, UiTheme.WARN))
	_line = UiTheme.label("", UiTheme.BODY, UiTheme.MUTED)
	v.add_child(_line)
	done_button = UiTheme.button("Done", "Primary", go.emit.bind("home"))
	v.add_child(done_button)
	result.add_child(v)
	result.set_anchors_preset(PRESET_TOP_WIDE)
	result.offset_top = 24
	field.add_child(result)


## The site has played the round again and has the last word on what it earned.
func _on_counted(told: Dictionary) -> void:
	if not finished or play.score == 0:
		return
	if told.is_empty():
		_note.text = "This round does not count."
	elif told.earned == "":
		_note.text = "What you earned is in your bag."
	elif told.get("why", "") != "":
		_note.text = told.why
	else:
		if told.earned != "0":
			_title.text = "You earned %s" % UiWords.coins(told.earned)
		_note.visible = told.earned != "0" or told.counted < told.score
		_note.text = "You caught %s." % UiWords.count(int(told.score), "light")
		if told.counted < told.score:
			_note.text += " %s. There are more tomorrow." % (
				"Only %d more could count today" % told.counted if told.counted > 0 else "No more could count today")


## An evolution that lands mid-round waits until the result is closed.
func is_busy() -> bool:
	return true


# --- Drawing ---------------------------------------------------------------

func _draw_key(on: Control, kind: String) -> void:
	var at := on.size / 2.0
	match kind:
		"spark": _draw_spark(on, at, _tints[1], 1.0, 0.0)
		"gold": _draw_gold(on, at, 1.0, 0.0)
		"static": _draw_static(on, at, 1.0, 0.0)


func _draw_layer() -> void:
	if play:
		for s in play.statics:
			_draw_static(_layer, _drawn_at(s), _fade_of(s), _seconds(s.age))
		for s in play.sparks:
			var at := _drawn_at(s)
			if s.gold:
				var back := Vector2(-signf(s.vx), 0.0)
				for i in 3:  # a short tail
					var u := 7.0 - 2.0 * i
					_layer.draw_rect(Rect2(at + back * (26.0 + 11.0 * i) - Vector2(u, u) / 2.0, Vector2(u, u)), Color(_color_of(s), (0.6 - 0.17 * i) * _fade_of(s)))
				_draw_gold(_layer, at, _fade_of(s), _seconds(s.age))
			else:
				_draw_spark(_layer, at, _color_of(s), _fade_of(s), _seconds(s.age))
	for p in _pops:
		_draw_pop(p)


## Between where it was a tick ago and where it is now, so that it moves smoothly on any screen.
func _drawn_at(s: Dictionary) -> Vector2:
	var at := _place(s)
	return _was.get(s.id, at).lerp(at, _ahead)


func _color_of(s: Dictionary) -> Color:
	return Art.GOLD_COLOR if s.gold else _tints[s.id % _tints.size()]


func _seconds(ticks: int) -> float:
	return ticks / float(SparkRound.TICKS)


func _fade_of(s: Dictionary) -> float:
	return clampf(minf(_seconds(s.age) * 5.0, _seconds(s.life - s.age) * 2.5), 0.0, 1.0)


func _draw_spark(on: Control, at: Vector2, c: Color, a: float, age: float) -> void:
	Art.stamp(on, Art.halo(), at, 4.4, Color(c, a))
	Art.stamp(on, Art.star(), at, 4.0 + 0.4 * sin(age * 9.0), Color(c, a))


func _draw_gold(on: Control, at: Vector2, a: float, age: float) -> void:
	Art.stamp(on, Art.halo(), at, 6.0, Color(Art.GOLD_COLOR, a))
	Art.stamp(on, Art.gold(), at, 3.4 + 0.3 * sin(age * 14.0), Color(Art.GOLD_COLOR, a))


func _draw_static(on: Control, at: Vector2, a: float, age: float) -> void:
	var frame := int(age * 8.0)
	var jitter := Vector2(2.0 if frame % 5 == 3 else 0.0, 0.0)
	Art.stamp(on, Art.crackle(frame), at + jitter, 3.8, Color(Art.STATIC_COLOR, a))


func _draw_pop(p: Dictionary) -> void:
	var t: float = p.age / 0.4
	if p.has("ring"):  # where the net landed
		if t < 1.0:
			_layer.draw_arc(p.pos, SparkRound.NET_RADIUS * (0.6 + 0.4 * minf(1.0, t * 2.0)), 0.0, TAU, 24, Color(p.color, 0.45 * (1.0 - t)), 3.0)
		return
	if t < 1.0 and not p.has("said"):
		var count := 12 if p.gold else 8
		for i in count:
			var at: Vector2 = p.pos + Vector2.from_angle(TAU * i / count) * (10.0 + (44.0 if p.gold else 28.0) * (1.0 - (1.0 - t) * (1.0 - t)))
			_layer.draw_rect(Rect2(at - Vector2(2, 2), Vector2(4, 4)), Color(p.color, 1.0 - t))
		if p.color != Art.STATIC_COLOR:  # the light itself flies to the pet
			var home: Vector2 = p.pos.lerp(_face(), t * t)
			var u := 10.0 - 5.0 * t
			_layer.draw_rect(Rect2(home - Vector2(u, u) / 2.0, Vector2(u, u)), Color(p.color.lerp(Color.WHITE, 0.4), 0.9))
	if p.text != "":
		var a := clampf((0.8 - p.age) * 4.0, 0.0, 1.0)
		var where: Vector2 = p.pos + Vector2(-100, -14.0 - 26.0 * p.age)
		var px := 20 if p.has("said") else 24
		_layer.draw_string_outline(_font, where, p.text, HORIZONTAL_ALIGNMENT_CENTER, 200, px, 6, Color(UiTheme.BG, a))
		_layer.draw_string(_font, where, p.text, HORIZONTAL_ALIGNMENT_CENTER, 200, px, Color(p.color, a))
