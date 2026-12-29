extends CreatureView
## The pet while it plays: its face turns toward the lights and it hops at catches.

const HOP_TIME := 0.38

var delight := 0.0: set = _set_delight  # 0..1, grows with the streak
var look := Vector2.ZERO  # in whole pixels of the sprite
var _hop := 1.0  # 0..1 through a hop, 1 when standing


func _process(delta: float) -> void:
	if _hop < 1.0:
		_hop = minf(1.0, _hop + delta / HOP_TIME)
		_redraw_wait = minf(_redraw_wait, 0.03)
	super(delta)


func hop() -> void:
	if not is_reacting():
		_hop = 0.0


## `from_face` is where the light is, measured from the pet's face.
func look_at_light(from_face: Vector2) -> void:
	look = Vector2(
		0.0 if absf(from_face.x) < 36.0 else signf(from_face.x),
		0.0 if absf(from_face.y) < 70.0 else signf(from_face.y))


func _set_delight(v: float) -> void:
	delight = clampf(v, 0.0, 1.0)
	glow = 0.8 + 0.2 * delight


func _idle_offset() -> Vector2:
	var up := sin(_hop * PI) * (2.0 + 3.0 * delight) if _hop < 1.0 else 0.0
	return super() + Vector2(0, -roundf(up))


func _mood_eyes() -> String:
	return "happy" if _hop < 1.0 and delight > 0.3 else super()


func _mood_mouth() -> String:
	return "grin" if delight > 0.3 else super()


func _draw_face(which: String, off: Vector2, squash: Vector2, eyes: String, mouth: String, tone: Color) -> void:
	super(which, off + look, squash, eyes, mouth, tone)
