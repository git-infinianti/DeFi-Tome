class_name RuneReveal
extends UiSheet
## The moment an artisan shows what it made, once. A tap skips to the end.

var is_done := false
var _craft: Dictionary
var _stage := Stage.new()
var _after := UiTheme.column(8)


class Stage extends Control:
	var form := "solquib"
	var picture := ""
	var color := Color.WHITE
	var work := 0.0: set = _set_work  # hammering, 0 to 1
	var find := 0.0: set = _set_find  # how large the rune is shown
	var _step := 0
	var _time := 0.0

	func _init() -> void:
		custom_minimum_size.y = 190
		clip_contents = true
		texture_filter = TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		mouse_filter = MOUSE_FILTER_IGNORE

	func _set_work(value: float) -> void:
		work = value
		queue_redraw()

	func _set_find(value: float) -> void:
		find = value
		queue_redraw()

	func _process(delta: float) -> void:
		_time += delta
		if _time > 0.12 and not Motion.calm:
			_time = 0.0
			_step += 1
			queue_redraw()

	func _draw() -> void:
		draw_rect(Rect2(Vector2.ZERO, size), Color("1b1735"))
		draw_rect(Rect2(0, size.y - 26, size.x, 26), Color("2f2452"))
		var middle := Vector2(size.x / 2.0, size.y * 0.46)
		if find < 1.0:
			var hop := absf(sin(work * TAU * 3.0)) * 12.0
			draw_texture_rect(Art.sprite("workshop"), Rect2(middle.x - 10, size.y - 104, 84, 84), false, Color(1, 1, 1, 1.0 - find))
			draw_texture_rect(Art.sprite(form), Rect2(middle.x - 92, size.y - 100 - hop, 80, 80), false, Color(1, 1, 1, 1.0 - find))
			if hop < 3.0 and work > 0.0 and work < 1.0:
				for i in 6:
					var way := Vector2.from_angle(-PI * (i + 0.5) / 6.0)
					draw_rect(Rect2((Vector2(middle.x + 32, size.y - 92) + way * 26.0).snappedf(3), Vector2(5, 5)), UiTheme.GOLD)
		if find > 0.0:
			for i in 12:
				var way := Vector2.from_angle(TAU * i / 12.0 + _step * 0.03)
				draw_rect(Rect2((middle + way * 72.0 * find * (1.0 + 0.12 * (i % 2))).snappedf(3), Vector2(6, 6)), Color(color, 0.85))
			var large := 112.0 * find
			draw_texture_rect(Art.sprite(picture), Rect2(middle - Vector2.ONE * large / 2.0, Vector2.ONE * large), false)


func _init(craft: Dictionary) -> void:
	_craft = craft
	super("%s is done" % craft.name)
	_stage.form = craft.form
	_stage.picture = RuneWords.sprite(craft.rune)
	_stage.color = RuneWords.COLORS[int(craft.rune.level)]
	body.add_child(_stage)
	body.add_child(_after)


func _ready() -> void:
	super()
	_play.call_deferred()


## The first tap ends the movement, a later one outside of the panel closes the sheet.
func _input(event: InputEvent) -> void:
	if event is InputEventMouseButton and event.pressed and not is_done:
		Motion.skip()
		accept_event()


func _play() -> void:
	Motion.begin()
	Sfx.play("light")
	var hammers := create_tween()
	hammers.tween_property(_stage, "work", 1.0, 1.8)
	await Motion.run(hammers)
	if not is_inside_tree():
		return
	Sfx.play("big" if int(_craft.rune.level) >= 3 else "win")
	var shows := create_tween()
	shows.tween_property(_stage, "find", 1.0, 0.5).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	await Motion.run(shows)
	if not is_inside_tree():
		return
	is_done = true
	_after.add_child(UiTheme.title(_craft.rune.name, 20, _stage.color, true))
	for line: String in _craft.rune.does:
		_after.add_child(UiTheme.label(line, UiTheme.BODY, UiTheme.TEXT, true))
	_after.add_child(UiTheme.label("It lasts for %d hours of work. Use it, or sell it." % int(_craft.rune.new), UiTheme.SMALL, UiTheme.MUTED, true))
	_after.add_child(UiTheme.wide_button("Good", "Primary", close))
