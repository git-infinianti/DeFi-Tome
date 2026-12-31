class_name HarbourReveal
extends UiSheet
## The moment a ship of the player comes home, once. It sails in, and then it shows what it brings. A tap skips to the end.

var is_done := false
var _ship: Dictionary
var _stage := Stage.new()
var _after := UiTheme.column(8)


class Stage extends Control:
	var sail := 0.0: set = _set_sail  # 0 far away, 1 at the pier
	var find := 0.0: set = _set_find  # how large the result is shown
	var picture := ""
	var dark := 0.0: set = _set_dark
	var _time := 0.0
	var _step := 0

	func _init() -> void:
		custom_minimum_size.y = 180
		clip_contents = true
		texture_filter = TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
		mouse_filter = MOUSE_FILTER_IGNORE

	func _set_sail(value: float) -> void:
		sail = value
		queue_redraw()

	func _set_find(value: float) -> void:
		find = value
		queue_redraw()

	func _set_dark(value: float) -> void:
		dark = value
		queue_redraw()

	func _process(delta: float) -> void:
		_time += delta
		if _time > 0.12 and not Motion.calm:
			_time = 0.0
			_step += 1
			queue_redraw()

	func _draw() -> void:
		HarbourSea.draw_sky(self, _step)
		HarbourSea.draw_water(self, _step)
		draw_texture_rect(Art.sprite("harbour"), Rect2(-6, size.y - 116, 108, 108), false)
		var px := lerpf(28.0, 72.0, sail)
		var at := Vector2(lerpf(size.x - 10.0, 150.0, sail), lerpf(size.y * 0.5, size.y - 14.0, sail) + roundf(sin(_step * 0.5) * 2.0))
		draw_texture_rect(Art.sprite("ship"), Rect2(at.x - px / 2.0, at.y - px * 0.85, -px, px), false)
		if dark > 0.0:
			draw_rect(Rect2(Vector2.ZERO, size), Color(0.04, 0.03, 0.12, dark * 0.55))
		if find > 0.0:
			var large := 84.0 * find
			var middle := Vector2(size.x * 0.68, size.y * 0.42)
			if picture != "storm":
				for i in 10:
					var way := Vector2.from_angle(TAU * i / 10.0 + _step * 0.03)
					draw_rect(Rect2((middle + way * large * (0.62 + 0.08 * (i % 2))).snappedf(3), Vector2(6, 6)), Color(UiTheme.GOLD, 0.85))
			draw_texture_rect(Art.sprite(picture), Rect2(middle - Vector2.ONE * large / 2.0, Vector2.ONE * large), false)


func _init(ship: Dictionary) -> void:
	_ship = ship
	super(ship.name + " is home")
	body.add_child(_stage)
	body.add_child(_after)
	_stage.picture = "storm" if ship.status == "lost" else HarbourCards.FIND_SPRITES[int(ship.size)]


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
	Sfx.play("horn")
	var moves := create_tween()
	moves.tween_property(_stage, "sail", 1.0, 2.2).set_trans(Tween.TRANS_SINE).set_ease(Tween.EASE_OUT)
	await Motion.run(moves)
	if not is_inside_tree():
		return
	var is_lost: bool = _ship.status == "lost"
	Sfx.play("warn" if is_lost else "big" if int(_ship.size) == 2 else "win")
	var shows := create_tween()
	if is_lost:
		shows.tween_property(_stage, "dark", 1.0, 0.4)
	shows.tween_property(_stage, "find", 1.0, 0.5).set_trans(Tween.TRANS_BACK).set_ease(Tween.EASE_OUT)
	await Motion.run(shows)
	if not is_inside_tree():
		return
	is_done = true
	_tell()


func _tell() -> void:
	var mine: Dictionary = _ship.me
	var has_coins := Money.to_sats(mine.coins) > 0
	if _ship.status == "lost":
		_after.add_child(UiTheme.title("The trip failed", 20, UiTheme.WARN, true))
		_after.add_child(UiTheme.label("Your %s are gone." % HarbourCards.coins(mine.coins) if has_coins else "The ship found nothing this time.", UiTheme.BODY, UiTheme.TEXT, true))
		if int(mine.quibs) > 0:
			var hours := int(Town.state.voyages.rest_hours)
			_after.add_child(UiTheme.label("Your quibs are home and well." + (" They rest for %d hours." % hours if hours > 0 else ""), UiTheme.SMALL, UiTheme.MUTED, true))
	else:
		_after.add_child(UiTheme.title(_ship.find + "!", 20, UiTheme.GOLD, true))
		if has_coins:
			_after.add_child(UiTheme.label("Your %s are back. Your share of the treasure:" % HarbourCards.coins(mine.coins), UiTheme.BODY, UiTheme.TEXT, true))
		else:
			_after.add_child(UiTheme.label("Your share of the treasure:", UiTheme.BODY, UiTheme.TEXT, true))
		_after.add_child(UiTheme.title("+" + HarbourCards.coins(mine.got.coin), 22, UiTheme.GOLD, true))
		var goods := HarbourCards.goods_row(mine.got, UiTheme.BODY)
		goods.alignment = FlowContainer.ALIGNMENT_CENTER
		_after.add_child(goods)
	_after.add_child(UiTheme.wide_button("Good" if _ship.status == "back" else "All right", "Primary", close))
