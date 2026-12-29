class_name Reveal
extends Control
## The light show when a quib comes out of its egg: the rarer, the grander. Lies behind the quib.

const CONFETTI: Array[int] = [10, 24, 44, 80, 140]
const RAYS: Array[int] = [0, 0, 8, 12, 16]
const SECONDS := 4.0  # that confetti flies

var level := -1  # nothing shows before a level is set
var _time := 0.0


func _init() -> void:
	mouse_filter = MOUSE_FILTER_IGNORE
	texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST


func start(rarity: int) -> void:
	level = clampi(rarity, 0, CONFETTI.size() - 1)
	_time = 0.0


func _process(delta: float) -> void:
	if level >= 0:
		_time += delta
		queue_redraw()


func _draw() -> void:
	if level < 0:
		return
	var middle := (size / 2.0).round()
	for i in RAYS[level]:
		_draw_ray(middle, TAU * i / RAYS[level] + _time * 0.25, _colour(i))
	if _time < SECONDS:
		for i in CONFETTI[level]:
			_draw_piece(middle, i, _time / SECONDS)


## Rays are rows of blocks, so that they suit the pixels.
func _draw_ray(middle: Vector2, angle: float, colour: Color) -> void:
	var way := Vector2.from_angle(angle)
	var shown := clampf(_time * 2.0 - 0.6, 0.0, 1.0)
	for step in 11:
		var side := 4.0 + step * 1.4
		var at := (middle + way * (56.0 + step * 13.0 * shown)).snappedf(4.0)
		var alpha := shown * (1.0 - step / 11.0) * (0.24 + 0.08 * sin(_time * 3.0 + step))
		draw_rect(Rect2(at - Vector2.ONE * side / 2.0, Vector2.ONE * side), Color(colour, alpha))


## A piece of confetti shoots out and then sinks.
func _draw_piece(middle: Vector2, i: int, part: float) -> void:
	var way := Vector2.from_angle(TAU * _noise(i))
	var far := (70.0 + 130.0 * _noise(i + 500)) * (1.0 - pow(1.0 - part, 4.0))
	var at := (middle + way * far + Vector2(sin(_time * 3.0 + i) * 6.0, 190.0 * part * part)).snappedf(2.0)
	var side := 4.0 if i % 3 else 6.0
	draw_rect(Rect2(at, Vector2(side, side)), Color(_colour(i), 1.0 - part * part))


## The colour of the level, mixed with light. Ultra rare shines in all colours.
func _colour(i: int) -> Color:
	if level == 4:
		return Color.from_hsv(fposmod(i * 0.13 + _time * 0.1, 1.0), 0.45, 1.0)
	return UiTheme.RARITY[level].lerp(Color.WHITE, 0.4 if i % 2 else 0.0)


static func _noise(i: int) -> float:
	return fposmod(sin(i * 12.9898) * 43758.5453, 1.0)
