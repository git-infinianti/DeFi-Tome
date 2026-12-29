class_name CreatureView extends Control
## Draws a quib (or its egg) as a glowing pixel sprite, with idle life, moods and reactions.
## Bodies, faces and halo are small cached textures; only sparks are drawn as loose rects.

signal reaction_finished(kind: String)

const GRID: int = 24
## The drawings of a quib with a look of its own have room around the body, for hats and wings.
## Where that canvas begins, seen from the grid. Also in Tome/Quibloom/art.py.
const CANVAS: int = 32
const MARGIN: Vector2 = Vector2(4, 7)
const DURATION: Dictionary = {
	"eat_sun": 1.2, "eat_moon": 1.2, "play": 1.1, "wipe": 0.9, "pet": 0.9,
	"refuse": 0.6, "hatch": 1.2, "evolve": 2.5, "leave": 3.0,
}
const SUN: Color = Color("ffc14d")
const MOON: Color = Color("9fe3ff")
const DIRT_SPOTS: Array[Vector2] = [
	Vector2(4, 20), Vector2(19, 17), Vector2(7, 7), Vector2(21, 21), Vector2(2, 14), Vector2(16, 20),
]
## Loose light blocks round Solquib: x, y (centre) and size in grid cells.
const RAYS: Array[Vector3] = [
	Vector3(12, 1.0, 2), Vector3(7, 2.0, 2), Vector3(17, 2.0, 2), Vector3(3, 5.0, 2), Vector3(21, 5.0, 2),
	Vector3(1.5, 8.5, 1), Vector3(22.5, 8.5, 1), Vector3(9.5, 0.0, 1), Vector3(14.5, 0.0, 1),
]

@export var form: String = "egg": set = _set_form
@export_range(0.0, 1.0) var glow: float = 1.0: set = _set_glow
@export var mood: String = "happy": set = _set_mood
@export_range(0.0, 1.0) var hatch: float = 0.0: set = _set_hatch
@export_range(0, 6) var dirt: int = 0: set = _set_dirt

static var _cache: Dictionary = {}

## The look of this very quib, as Tome/Quibloom/art.py makes it: {form: {"under", "over", "tint"}}.
## Forms that are not in it wear nothing.
var looks: Dictionary = {}: set = _set_looks

## The baby that "evolve" starts from.
var was: String = "minquib"
var _time: float = 0.0
var _redraw_wait: float = 0.0
var _kind: String = ""       # reaction playing now, "" when idle
var _rt: float = 0.0         # seconds into the reaction
var _gone: bool = false      # after "leave", until form is set again
var _charge: float = 0.0     # how strongly the egg is drawing light in right now
var _cell: float = 6.0
var _origin: Vector2 = Vector2.ZERO
var _tint: Array[Color] = []
var _tint_form: String = ""
var _own: Dictionary = {}    # images and textures made from looks


func _init() -> void:
	custom_minimum_size = Vector2(200, 200)
	texture_filter = CanvasItem.TEXTURE_FILTER_NEAREST


func _ready() -> void:
	_time = randf() * 10.0


## Play a short animation. A new reaction replaces the current one.
func react(kind: String) -> void:
	if not DURATION.has(kind):
		return
	var cut_short: String = _kind
	_kind = kind
	_rt = 0.0
	_gone = false
	queue_redraw()
	if cut_short != "":
		reaction_finished.emit(cut_short)


func is_reacting() -> bool:
	return _kind != ""


func _set_form(v: String) -> void:
	form = v if CreatureSprites.BODY.has(v) else "egg"
	_gone = false
	queue_redraw()


func _set_looks(v: Dictionary) -> void:
	if is_same(v, looks):
		return
	looks = v
	_own.clear()
	_tint_form = ""
	queue_redraw()


func _set_glow(v: float) -> void:
	glow = clampf(v, 0.0, 1.0)
	queue_redraw()


func _set_mood(v: String) -> void:
	mood = v
	queue_redraw()


func _set_hatch(v: float) -> void:
	v = clampf(v, 0.0, 1.0)
	if v > hatch:
		_charge = 1.0
	hatch = v
	queue_redraw()


func _set_dirt(v: int) -> void:
	dirt = clampi(v, 0, DIRT_SPOTS.size())
	queue_redraw()


func _process(delta: float) -> void:
	_time += delta
	_charge = maxf(0.0, _charge - delta * 1.5)
	if _kind != "":
		_rt += delta
		if _rt >= float(DURATION[_kind]):
			var done: String = _kind
			_kind = ""
			_gone = done == "leave"
			queue_redraw()
			reaction_finished.emit(done)
	# Idle motion steps at pixel-art speed, which also keeps old phones cool.
	_redraw_wait -= delta
	if _redraw_wait <= 0.0 and is_visible_in_tree():
		_redraw_wait = 0.03 if _kind != "" or _charge > 0.0 else 0.08
		queue_redraw()


# --- Drawing ---------------------------------------------------------------

func _draw() -> void:
	if _gone:
		return
	# Hats and wings take room too, so with them the body is a little smaller and lower.
	var dressed: bool = not looks.is_empty()
	_cell = maxf(1.0, floorf(minf(size.x, size.y) / (36.0 if dressed else 32.0) * 2.0) * 0.5)
	_origin = (size * 0.5 - Vector2(12, 10 if dressed else 12) * _cell).round()
	match _kind:
		"hatch": _draw_hatch(_rt / 1.2)
		"evolve": _draw_evolve(_rt / 2.5)
		"leave": _draw_leave(_rt)
		_:
			if form == "egg":
				_draw_egg()
			else:
				_draw_pet()


func _draw_pet() -> void:
	var asleep: bool = mood == "asleep"
	var p: float = _rt / float(DURATION[_kind]) if _kind != "" else 0.0
	var off: Vector2 = _idle_offset()
	var squash: Vector2 = Vector2.ONE
	var eyes: String = _mood_eyes()
	var mouth: String = _mood_mouth()
	var halo: float = 1.0

	match _kind:
		"eat_sun", "eat_moon":
			if p < 0.4:
				mouth = "open"
				eyes = _open_eyes()
				off.y -= roundf(p * 2.5)
			else:
				var chew: float = sin((p - 0.4) * 42.0)
				squash = Vector2(1.0 + 0.05 * chew, 1.0 - 0.06 * chew)
				eyes = "happy"
				mouth = "smile" if chew > 0.0 else "tiny"
				halo = 1.0 + 0.5 * sin((p - 0.4) / 0.6 * PI)
		"play":
			var hop: float = absf(sin(p * TAU))
			off.y -= hop * 5.0
			squash = Vector2(1.08 - 0.12 * hop, 0.92 + 0.12 * hop)
			eyes = "happy"
			mouth = "grin"
			halo = 1.2
		"wipe":
			off.x += roundf(sin(p * 30.0)) if p < 0.75 else 0.0
			eyes = "tight" if p < 0.75 else "happy"
			mouth = "smile"
		"pet":
			var lean: float = sin(p * PI)
			squash = Vector2(1.0 + 0.09 * lean, 1.0 - 0.10 * lean)
			eyes = "happy"
			mouth = "smile"
			halo = 1.0 + 0.4 * lean
		"refuse":
			off.x += roundf(sin(p * TAU * 2.0) * 2.0 * (1.0 - p * 0.5))
			eyes = "tight"
			mouth = "wavy"

	if _kind != "":
		var line: Variant = CreatureSprites.line_of(form)
		var own: Array = line.move(form, _kind, p) if line else FirstMoves.move(form, _kind, p)
		if not own.is_empty():
			off = _idle_offset() + own[0]
			squash = own[1]

	_draw_halo(form, off, halo)
	if not _floats():
		_draw_floor(form, maxf(0.2, 1.0 + off.y * 0.12))
	_draw_accents(form, off, 1.0)
	_draw_creature(form, off, squash, eyes, mouth, _light())
	_draw_dirt(p)

	match _kind:
		"eat_sun": _draw_eating(p, SUN, off)
		"eat_moon": _draw_eating(p, MOON, off)
		"play": _draw_burst(p, 10, 15.0, _tints(form)[4])
		"wipe": _draw_wipe(p)
		"pet": _draw_hearts(p)
		"":
			if asleep:
				_draw_zeds()
			else:
				_draw_motes()
				if mood == "sad":
					_draw_tear(off)


## Grid-cell offset of the idle movement; every form moves in its own way.
func _idle_offset() -> Vector2:
	var line: Variant = CreatureSprites.line_of(form)
	if mood == "asleep":
		if line:
			return line.rest(form, _time)
		return Vector2(0, 1) if form != "lunquib" else Vector2(0, roundf(sin(_time * 0.8)))
	var slow: float = 0.6 if mood == "sad" else 1.0
	if line:
		return line.idle(form, _time, slow)
	match form:
		"solquib":
			return Vector2(0, -roundf(maxf(0.0, sin(_time * 5.0 * slow)) * 2.0 * slow))
		"lunquib":
			return Vector2(roundf(sin(_time * 0.7) * 1.4), roundf(sin(_time * 1.4 * slow) * 1.8) - 1.0)
		"dusquib":
			return Vector2(roundf(sin(_time * 0.9) * 0.9), 0)
		"fernquib":
			return Vector2(roundf(sin(_time * 1.1 * slow) * 0.8), 0)
		"rosquib":
			return Vector2(0, -roundf(maxf(0.0, sin(_time * 2.2 * slow)) * 0.9))
		"rillquib":
			return Vector2(roundf(sin(_time * 0.8) * 0.7), -roundf(maxf(0.0, sin(_time * 1.6 * slow)) * 0.8))
	return Vector2(0, -1 if fmod(_time * slow, 3.2) > 2.9 else 0)


func _floats() -> bool:
	var line: Variant = CreatureSprites.line_of(form)
	return form in line.FLOATS if line else form == "lunquib"


func _open_eyes() -> String:
	var line: Variant = CreatureSprites.line_of(form)
	if line:
		return line.EYES[form]
	match form:
		"lunquib": return "calm"
		"dusquib": return "wide"
	return "open"


func _mood_eyes() -> String:
	if mood == "asleep":
		return "asleep"
	var beat: float = fmod(_time, 4.1)
	if beat < 0.14 or (beat > 0.3 and beat < 0.42):
		return "blink"
	return "sad" if mood == "sad" else _open_eyes()


func _mood_mouth() -> String:
	match mood:
		"asleep": return "tiny"
		"sad": return "frown"
		"ok": return "small"
	var line: Variant = CreatureSprites.line_of(form)
	if line:
		return line.HAPPY_MOUTH[form]
	return "grin" if form == "solquib" else "smile"


## Body brightness: dim and slightly blue when the glow is low.
func _light() -> Color:
	return Color(0.50, 0.50, 0.64).lerp(Color.WHITE, glow)


## The body, the face on it, and what is worn in front of the face.
func _draw_creature(which: String, off: Vector2, squash: Vector2, eyes: String, mouth: String, tone: Color) -> void:
	_draw_grid(_body_texture(which), off, squash, tone, _breath())
	_draw_face(which, off, squash, eyes, mouth, tone)
	if looks.has(which):
		_draw_grid(_own_texture(which, "over"), off, squash, tone, _breath())


func _breath() -> int:
	return 1 if sin(_time * (1.5 if mood == "asleep" else 2.4)) > 0.35 and _kind == "" else 0


## Draws a body, or a canvas with a body on it. While breathing out, the top half sinks one pixel into the lower half.
func _draw_grid(tex: Texture2D, off: Vector2, squash: Vector2, tone: Color, breath: int) -> void:
	var side: Vector2 = tex.get_size()
	var room: Vector2 = MARGIN if tex.get_width() == CANVAS else Vector2.ZERO
	_push(off, squash)
	if breath == 0:
		draw_texture_rect(tex, Rect2(-room, side), false, tone)
	else:
		var waist: float = 19.0 + room.y
		draw_texture_rect_region(tex, Rect2(-room.x, 19, side.x, side.y - waist), Rect2(0, waist, side.x, side.y - waist), tone)
		draw_texture_rect_region(tex, Rect2(-room.x, 1.0 - room.y, side.x, waist - 1.0), Rect2(0, 0, side.x, waist - 1.0), tone)
	_pop()


## Work in grid cells, squashing around the feet.
func _push(off: Vector2, squash: Vector2 = Vector2.ONE) -> void:
	var foot: Vector2 = Vector2(12, 21)
	draw_set_transform(_origin + (off + foot - foot * squash) * _cell, 0.0, squash * _cell)


func _pop() -> void:
	draw_set_transform(Vector2.ZERO)


func _draw_face(which: String, off: Vector2, squash: Vector2, eyes: String, mouth: String, tone: Color) -> void:
	var spots: Array = CreatureSprites.FACE[which]
	var look: Vector2 = Vector2.ZERO
	if which == "dusquib" and _kind == "" and mood != "asleep":
		look.x = roundf(sin(_time * 0.8) * 0.8)  # shy sideways glances
	var tint: Array[Color] = _tints(which)
	_push(off + Vector2(0, _breath()), squash)
	var cheek: Color = tint[3] * tone
	cheek.a = 0.35 if mood == "sad" else 0.85
	draw_rect(Rect2(Vector2(spots[3]), Vector2(2, 1)), cheek)
	draw_rect(Rect2(Vector2(spots[4]), Vector2(2, 1)), cheek)
	_blit(_face_texture(which, "e_" + eyes, false), Vector2(spots[0]) + look)
	_blit(_face_texture(which, "e_" + eyes, eyes in CreatureSprites.MIRROR), Vector2(spots[1]) + look)
	_blit(_face_texture(which, "m_" + mouth, false), Vector2(spots[2]) + look, tone)
	_pop()


func _blit(tex: Texture2D, at: Vector2, tone: Color = Color.WHITE) -> void:
	draw_texture_rect(tex, Rect2(at, tex.get_size()), false, tone)


## Loose bits of light that belong to a form's silhouette.
func _draw_accents(which: String, off: Vector2, alpha: float) -> void:
	var tint: Array[Color] = _tints(which)
	_push(off)
	var line: Variant = CreatureSprites.line_of(which)
	if line:
		line.accents(self, which, _time, tint, alpha)
	match which:
		"minquib":
			# A tiny spark hovers above the head.
			var y: float = 5.0 + roundf(sin(_time * 2.0)) + (2.0 if mood == "asleep" else 0.0)
			var c: Color = _fade(tint[4], alpha * (0.5 + 0.5 * glow))
			draw_rect(Rect2(11, y, 2, 2), c)
			c.a *= 0.5
			draw_rect(Rect2(10, y, 1, 2), c)
			draw_rect(Rect2(13, y, 1, 2), c)
			draw_rect(Rect2(11, y - 1, 2, 1), c)
			draw_rect(Rect2(11, y + 2, 2, 1), c)
		"fernquib":
			# Two dewdrops of light wink on its leaves.
			for i: int in 2:
				var a: float = maxf(0.0, sin(_time * 1.6 + float(i) * 2.4)) * alpha * (0.4 + 0.6 * glow)
				draw_rect(Rect2(5 if i == 0 else 16, 2 if i == 0 else 1, 1, 1), _fade(Color.WHITE, a))
		"rosquib":
			# A petal lets go now and then.
			for i: int in 2:
				var t: float = fposmod(_time * 0.22 + float(i) * 0.5, 1.0)
				var at: Vector2 = Vector2(3.0 + float(i) * 17.0 + roundf(sin(t * 7.0) * 1.5), 15.0 + roundf(t * 7.0))
				draw_rect(Rect2(at, Vector2(2, 1)), _fade(Color("ff8fb0"), alpha * sin(t * PI) * (0.3 + 0.6 * glow)))
		"rillquib":
			# Small bubbles rise from its crest.
			for i: int in 3:
				var t: float = fposmod(_time * 0.3 + float(i) / 3.0, 1.0)
				var at: Vector2 = Vector2(17.0 + roundf(sin(t * 6.0 + float(i) * 2.0)), 9.0 - roundf(t * 9.0))
				draw_rect(Rect2(at, Vector2.ONE), _fade(tint[4], alpha * sin(t * PI) * (0.3 + 0.7 * glow)))
		"solquib":
			for i: int in RAYS.size():
				var r: Vector3 = RAYS[i]
				var dir: Vector2 = (Vector2(r.x, r.y) - Vector2(12, 12)).normalized()
				var out: float = 0.0 if mood in ["asleep", "sad"] else maxf(0.0, sin(_time * 5.0 + float(i % 3) * 2.1))
				var at: Vector2 = Vector2(r.x, r.y) + (dir * (out - (0.0 if mood != "asleep" else 1.0))).round()
				var c: Color = tint[0].lerp(tint[4], 0.8 if r.z > 1.0 else 0.2)
				draw_rect(Rect2(at - Vector2.ONE * r.z * 0.5, Vector2.ONE * r.z), _fade(c, alpha * (0.35 + 0.65 * glow)))
		"lunquib":
			# Slow droplets of light trail from the tail.
			for i: int in 3:
				var t: float = fposmod(_time * 0.35 + float(i) / 3.0, 1.0)
				var at: Vector2 = Vector2(6.0 + roundf(sin(t * 6.0 + float(i)) * 1.5), 23.0 + roundf(t * 4.0))
				draw_rect(Rect2(at, Vector2.ONE), _fade(tint[4], alpha * (1.0 - t) * (0.3 + 0.7 * glow)))
		"dusquib":
			# The feeler tips keep a small light even when it is dim.
			var a: float = alpha * (0.25 + 0.12 * sin(_time * 2.2))
			draw_rect(Rect2(0, 3, 4, 4), _fade(tint[4], a))
			draw_rect(Rect2(20, 3, 4, 4), _fade(tint[4], a))
	_pop()


func _draw_halo(which: String, off: Vector2, boost: float) -> void:
	var pulse: float = 1.0 + 0.06 * sin(_time * 1.7)
	var strength: float = (0.12 + 0.88 * glow) * boost * pulse
	if which == "egg":
		strength = (0.25 + 0.55 * glow + hatch * 0.6) * boost * pulse
	if mood == "asleep" and which != "egg":
		strength *= 0.55
	if which == "dusquib":
		strength *= 0.8
	_draw_halo_raw(_tints(which)[0], off, strength)


func _draw_halo_raw(tint: Color, off: Vector2, strength: float) -> void:
	var tex: Texture2D = _halo_texture()
	var px: float = _cell * 2.0
	var side: Vector2 = tex.get_size() * px
	var mid: Vector2 = _origin + (Vector2(12, 12.5) + off) * _cell
	draw_texture_rect(tex, Rect2((mid - side * 0.5).round(), side), false, _fade(tint, strength))


## A faint pool of light on the ground.
func _draw_floor(which: String, amount: float) -> void:
	var c: Color = _fade(_tints(which)[0], 0.20 * (0.25 + 0.75 * glow) * amount)
	_push(Vector2.ZERO)
	draw_rect(Rect2(5, 22, 14, 1), c)
	c.a *= 0.55
	draw_rect(Rect2(2, 22, 3, 1), c)
	draw_rect(Rect2(19, 22, 3, 1), c)
	draw_rect(Rect2(7, 23, 10, 1), c)
	_pop()


func _draw_dirt(p: float) -> void:
	if dirt <= 0:
		return
	_push(Vector2.ZERO)
	for i: int in dirt:
		var at: Vector2 = DIRT_SPOTS[i]
		var a: float = 1.0
		if _kind == "wipe":
			var gone: float = clampf((p * 1.3 - at.y / 24.0) * 4.0, 0.0, 1.0)
			at += (at - Vector2(12, 12)) * gone * 0.6
			a = 1.0 - gone
		elif sin(_time * 1.3 + float(i) * 1.7) > 0.6:
			at.y -= 1.0
		draw_rect(Rect2(at.round(), Vector2(2, 1)), Color(0.45, 0.44, 0.36, a))
		draw_rect(Rect2(at.round() + Vector2(float(i % 2), -1), Vector2.ONE), Color(0.62, 0.60, 0.44, a))
		draw_rect(Rect2(at.round() + Vector2(1 - i % 2, 1), Vector2.ONE), Color(0.30, 0.29, 0.30, a))
	_pop()


# --- Little effects --------------------------------------------------------

func _draw_eating(p: float, c: Color, off: Vector2) -> void:
	var spots: Array = CreatureSprites.FACE[form]
	var mouth: Vector2 = Vector2(spots[2]) + Vector2(2, 2)
	if p < 0.4:
		var t: float = p / 0.4
		var at: Vector2 = Vector2(12, lerpf(-3.0, mouth.y + off.y, t * t)).round()
		_push(Vector2.ZERO)
		draw_rect(Rect2(at + Vector2(-2, -1), Vector2(4, 2)), c)
		draw_rect(Rect2(at + Vector2(-1, -2), Vector2(2, 4)), c)
		draw_rect(Rect2(at + Vector2(-1, -4), Vector2(1, 1)), _fade(c, 0.5))
		draw_rect(Rect2(at + Vector2(-1, -1), Vector2(1, 1)), Color.WHITE)
		_pop()
	else:
		_draw_burst((p - 0.4) / 0.6, 8, 13.0, c, mouth)


## Pixels flying out of a point and fading.
func _draw_burst(p: float, count: int, reach: float, c: Color, from: Vector2 = Vector2(12, 13)) -> void:
	_push(Vector2.ZERO)
	for i: int in count:
		var ang: float = TAU * (float(i) + 0.3 * _hash(i)) / float(count)
		var far: float = reach * (0.55 + 0.45 * _hash(i + 40)) * (0.45 + 0.55 * (1.0 - pow(1.0 - p, 2.0)))
		var at: Vector2 = (from + Vector2(cos(ang), sin(ang)) * far).round()
		var s: float = 2.0 if i % 3 == 0 and p < 0.6 else 1.0
		draw_rect(Rect2(at, Vector2.ONE * s), _fade(c.lerp(Color.WHITE, _hash(i + 9) * 0.6), 1.0 - p * p))
	_pop()


func _draw_wipe(p: float) -> void:
	_push(Vector2.ZERO)
	var y: float = roundf(lerpf(1.0, 23.0, minf(1.0, p * 1.3)))
	var a: float = clampf((1.0 - p) * 3.0, 0.0, 1.0)
	for i: int in 11:
		var x: float = 1.0 + float(i) * 2.0
		var lift: float = roundf(sin(float(i) * 0.9 + p * 9.0) * 1.2)
		draw_rect(Rect2(x, y + lift, 2, 1), Color(0.85, 1.0, 1.0, 0.75 * a))
		if (i + int(p * 14.0)) % 3 == 0:
			draw_rect(Rect2(x, y + lift - 3.0, 1, 1), Color(1, 1, 1, 0.9 * a))
	_pop()


func _draw_hearts(p: float) -> void:
	var tex: Texture2D = _glyph_texture("heart", CreatureSprites.HEART)
	_push(Vector2.ZERO)
	for i: int in 3:
		var t: float = clampf(p * 1.5 - float(i) * 0.22, 0.0, 1.0)
		if t > 0.0 and t < 1.0:
			var at: Vector2 = Vector2([1.0, 18.0, 10.0][i], [4.0, 3.0, 0.0][i] - t * 5.0).round()
			_blit(tex, at, Color(1.0, 0.62, 0.72, minf(1.0, (1.0 - t) * 2.5)))
	_pop()


func _draw_zeds() -> void:
	var tex: Texture2D = _glyph_texture("zed", CreatureSprites.ZED)
	_push(Vector2.ZERO)
	for i: int in 2:
		var t: float = fposmod(_time * 0.3 + float(i) * 0.5, 1.0)
		var at: Vector2 = Vector2(18.0 + t * 4.0, 7.0 - t * 8.0).round()
		_blit(tex, at, Color(0.75, 0.80, 1.0, sin(t * PI) * 0.7))
	_pop()


## A few pixels of light drifting up around a glowing pet.
func _draw_motes() -> void:
	var c: Color = _tints(form)[4]
	_push(Vector2.ZERO)
	for i: int in int(glow * 5.0):
		var t: float = fposmod(_time * (0.16 + 0.08 * _hash(i)) + _hash(i + 20), 1.0)
		var x: float = _hash(i + 60) * 26.0 - 1.0 + sin(t * 5.0 + float(i))
		draw_rect(Rect2(Vector2(x, 23.0 - t * 24.0).round(), Vector2.ONE), _fade(c, sin(t * PI) * 0.55 * glow))
	_pop()


func _draw_tear(off: Vector2) -> void:
	var t: float = fposmod(_time * 0.4, 1.0)
	if t > 0.5:
		return
	var eye: Vector2i = CreatureSprites.FACE[form][1]
	_push(off)
	draw_rect(Rect2(float(eye.x) + 3.0, float(eye.y) + 5.0 + floorf(t * 8.0), 1, 1), Color(0.72, 0.90, 1.0, 1.0 - t))
	_pop()


# --- Egg, hatching, evolving, leaving --------------------------------------

func _draw_egg() -> void:
	var off: Vector2 = Vector2.ZERO
	if _charge > 0.0 and hatch > 0.15:
		off.x = roundf(sin(_time * (14.0 + hatch * 22.0)) * (0.5 + hatch * 0.9))
	elif fmod(_time, 3.4) < 0.35:
		off.x = roundf(sin(fmod(_time, 3.4) * 36.0))  # someone is moving in there
	var nudge: Vector2 = Vector2.ZERO
	if _kind != "" and _kind != "wipe":
		nudge.x = roundf(sin(_rt * 26.0))
	off += nudge
	_draw_halo("egg", off, 1.0 + _charge * 0.35)
	_draw_floor("egg", 1.0 + hatch)
	_draw_gathering()
	var tone: Color = Color(0.80, 0.80, 0.88).lerp(Color(1.25, 1.18, 1.05), hatch)
	_draw_grid(_body_texture("egg"), off, Vector2.ONE, tone, 0)
	_push(off)
	# Warm light showing through the shell, then the cracks themselves.
	var core: Color = Color(1.0, 0.93, 0.68, hatch * 0.16 + 0.06 * sin(_time * 3.0) * hatch)
	draw_rect(Rect2(7, 7, 10, 11), core)
	draw_rect(Rect2(9, 5, 6, 15), core)
	draw_rect(Rect2(5, 10, 14, 6), core)
	var crack: Color = Color(1.0, 0.97, 0.80, 0.85 + 0.15 * sin(_time * 9.0))
	var open: int = int(hatch * float(CreatureSprites.CRACKS.size()))
	for i: int in open:
		draw_rect(Rect2(Vector2(CreatureSprites.CRACKS[i]) + Vector2.DOWN, Vector2.ONE), Color(0.17, 0.16, 0.42, 0.7))
	for i: int in open:
		draw_rect(Rect2(Vector2(CreatureSprites.CRACKS[i]), Vector2.ONE), crack)
	_pop()


## Light pixels drawn in toward the egg; more and faster while it is being held.
func _draw_gathering() -> void:
	var count: int = 6 + int(hatch * 8.0 + _charge * 12.0)
	var tint: Array[Color] = [SUN, MOON, Color("c79bff"), Color("fff3c4")]
	_push(Vector2.ZERO)
	for i: int in count:
		var t: float = fposmod(_time * (0.22 + 0.2 * _hash(i)) * (1.0 + hatch) + _hash(i + 11), 1.0)
		var ang: float = _hash(i + 70) * TAU + t * 1.6
		var far: float = lerpf(17.0, 6.0, t * t)
		var at: Vector2 = Vector2(12, 12) + Vector2(cos(ang), sin(ang)) * far
		draw_rect(Rect2(at.round(), Vector2.ONE), _fade(tint[i % 4], sin(t * PI) * (0.55 + 0.45 * _charge)))
	_pop()


func _draw_hatch(p: float) -> void:
	var baby: String = form if form in CreatureSprites.BABIES else "minquib"
	if p < 0.3:
		var t: float = p / 0.3
		var shake: Vector2 = Vector2(roundf(sin(_rt * 60.0) * 1.4), 0)
		_draw_halo_raw(Color("fff0c0"), Vector2.ZERO, 1.0 + t)
		_draw_grid(_body_texture("egg"), shake, Vector2.ONE, Color.WHITE, 0)
		_draw_grid(_white_texture("egg"), shake, Vector2.ONE, Color(1, 0.98, 0.88, t), 0)
		return
	var t2: float = (p - 0.3) / 0.7
	var pop: float = sin(minf(1.0, t2 * 1.6) * PI) * (1.0 - t2)
	var off: Vector2 = Vector2(0, -roundf(pop * 6.0))
	_draw_halo_raw(Color("ffe6a8"), off, 2.0 - t2)
	_draw_floor(baby, 1.0)
	_draw_accents(baby, off, t2)
	_draw_creature(baby, off, Vector2.ONE, "blink" if t2 < 0.45 else "open", "tiny" if t2 < 0.45 else "grin", Color.WHITE)
	_draw_grid(_white_texture(baby), off, Vector2.ONE, Color(1, 1, 0.92, maxf(0.0, 1.0 - t2 * 2.5)), 0)
	# Shell pieces tumble away.
	var shell: Color = _tints("egg")[0] if looks.has("egg") else Color("8088cf")
	_push(Vector2.ZERO)
	for i: int in 14:
		var ang: float = TAU * float(i) / 14.0 + _hash(i) * 0.4
		var at: Vector2 = Vector2(12, 12) + Vector2(cos(ang) * 9.0, sin(ang) * 10.0) * (1.0 + t2 * 0.8)
		at.y += t2 * t2 * 12.0
		var c: Color = shell if i % 3 else Color("ffc46b")
		draw_rect(Rect2(at.round(), Vector2(2.0 if i % 2 else 1.0, 2)), _fade(c, 1.0 - t2))
	_pop()
	_draw_burst(t2, 14, 18.0, Color("fff3c4"))


## The baby turns to pure light, flickers between shapes, then the new form steps out.
func _draw_evolve(p: float) -> void:
	var next: String = form if form in Pet.EVOLVED_FORMS else "solquib"
	var glare: Color = Color("fff8e0")
	if p < 0.62:
		var t: float = p / 0.62
		var flip: bool = t > 0.4 and sin(pow(t, 2.0) * 60.0) > 0.4 - t * 0.6
		var shape: String = next if flip else was
		var lift: Vector2 = Vector2(0, -roundf(sin(t * PI * 0.5) * 3.0))
		_draw_halo_raw(_tints(was)[0].lerp(_tints(next)[0], t), lift, 0.8 + t * 1.4)
		if t < 0.4:
			_draw_creature(was, lift, Vector2.ONE, "blink", "smile", Color.WHITE)
		_draw_grid(_white_texture(shape), lift, Vector2.ONE, _fade(glare, clampf(t * 2.6, 0.0, 1.0)), 0)
		_push(Vector2.ZERO)
		for i: int in 16:  # a ring of light winding inwards
			var ang: float = TAU * float(i) / 16.0 + t * 5.0
			var at: Vector2 = Vector2(12, 11) + Vector2(cos(ang), sin(ang)) * lerpf(17.0, 9.0, t)
			draw_rect(Rect2(at.round(), Vector2.ONE), _fade(_tints(next)[4], t))
		_pop()
		return
	var u: float = (p - 0.62) / 0.38
	var off: Vector2 = Vector2(0, -roundf(3.0 * (1.0 - u)))
	_draw_halo_raw(_tints(next)[0], off, 2.2 - u * 1.2)
	_draw_accents(next, off, u)
	_draw_creature(next, off, Vector2.ONE, "happy", "grin", Color.WHITE)
	_draw_grid(_white_texture(next), off, Vector2.ONE, _fade(glare, maxf(0.0, 1.0 - u * 2.2)), 0)
	_draw_burst(u, 20, 19.0, _tints(next)[4])


## Goodbye: from the top down, each pixel lets go and drifts up as light.
func _draw_leave(t: float) -> void:
	var who: String = form if form != "egg" else "minquib"
	var tone: Color = _light()
	var fading: float = clampf(1.0 - (t - 0.4) / 2.2, 0.0, 1.0)
	_draw_halo_raw(_tints(who)[0], Vector2(0, -t * 1.5), (0.4 + 0.6 * glow) * fading)
	_draw_dissolving(who, _own_image(who, "under") if looks.has(who) else _body_image(who), t)
	if t < 1.1:
		_draw_face(who, Vector2.ZERO, Vector2.ONE, "sad" if t < 0.35 else "asleep", "small", tone)
	if looks.has(who):
		_draw_dissolving(who, _own_image(who, "over"), t)


func _draw_dissolving(who: String, img: Image, t: float) -> void:
	var tone: Color = _light()
	var spark: Color = _tints(who)[4]
	var line: Variant = CreatureSprites.line_of(who)
	var room: Vector2i = Vector2i(MARGIN) if img.get_width() == CANVAS else Vector2i.ZERO
	_push(Vector2.ZERO)
	for y: int in range(-room.y, img.get_height() - room.y):
		for x: int in range(-room.x, img.get_width() - room.x):
			var c: Color = img.get_pixel(x + room.x, y + room.y)
			if c.a < 0.1:
				continue
			var h: float = _hash(x * 31 + y * 57)
			var start: float = 0.5 + float(y) / 24.0 * 1.1 + h * 0.35
			var k: float = clampf((t - start) / 1.0, 0.0, 1.0)
			if k <= 0.0:
				draw_rect(Rect2(x, y, 1, 1), c * tone)
			elif k < 1.0:
				var away: Vector2 = line.drift(who, k, h) if line else FirstMoves.drift(who, k, h)
				var at: Vector2 = Vector2(x, y) + away
				var s: float = 1.0 if k < 0.6 else 0.6
				draw_rect(Rect2(at, Vector2.ONE * s), _fade((c * tone).lerp(spark, minf(1.0, k * 2.5)), (1.0 - k) * (0.5 + 0.5 * h)))
	_pop()


# --- Texture cache ---------------------------------------------------------

func _tints(which: String) -> Array[Color]:
	if _tint_form != which:
		_tint_form = which
		_tint.clear()
		for hex: String in looks[which].tint if looks.has(which) else CreatureSprites.TINT[which]:
			_tint.append(Color(hex))
	return _tint


static func _fade(c: Color, a: float) -> Color:
	return Color(c.r, c.g, c.b, clampf(c.a * a, 0.0, 1.0))


static func _hash(i: int) -> float:
	return fposmod(sin(float(i) * 12.9898 + 4.1) * 43758.5453, 1.0)


static func _image_from(rows: Array, colors: Dictionary, mirror: bool = false) -> Image:
	var w: int = (rows[0] as String).length()
	var img: Image = Image.create_empty(w, rows.size(), false, Image.FORMAT_RGBA8)
	for y: int in rows.size():
		var row: String = rows[y]
		for x: int in w:
			var ch: String = row[w - 1 - x if mirror else x]
			if ch != ".":
				img.set_pixel(x, y, Color(colors[ch]))
	return img


static func _body_image(which: String) -> Image:
	var key: String = "img_" + which
	if not _cache.has(key):
		_cache[key] = _image_from(CreatureSprites.BODY[which], CreatureSprites.PALETTE[which])
	return _cache[key]


func _body_texture(which: String) -> Texture2D:
	if looks.has(which):
		return _own_texture(which, "under")
	var key: String = "body_" + which
	if not _cache.has(key):
		_cache[key] = ImageTexture.create_from_image(_body_image(which))
	return _cache[key]


## The same outline as solid white, for flashes.
func _white_texture(which: String) -> Texture2D:
	var made: Dictionary = _own if looks.has(which) else _cache
	var key: String = "white_" + which
	if not made.has(key):
		var img: Image = _body_image(which).duplicate()
		if looks.has(which):
			img = _own_image(which, "under").duplicate()
			img.blend_rect(_own_image(which, "over"), Rect2i(0, 0, CANVAS, CANVAS), Vector2i.ZERO)
		for y: int in img.get_height():
			for x: int in img.get_width():
				if img.get_pixel(x, y).a > 0.0:
					img.set_pixel(x, y, Color.WHITE)
		made[key] = ImageTexture.create_from_image(img)
	return made[key]


## One layer of the look: "under" the face or "over" it.
func _own_image(which: String, layer: String) -> Image:
	var key: String = "img_" + which + layer
	if not _own.has(key):
		_own[key] = _image_from(looks[which][layer].rows, looks[which][layer].colours)
	return _own[key]


func _own_texture(which: String, layer: String) -> Texture2D:
	var key: String = which + layer
	if not _own.has(key):
		_own[key] = ImageTexture.create_from_image(_own_image(which, layer))
	return _own[key]


func _face_texture(which: String, part: String, mirror: bool) -> Texture2D:
	var made: Dictionary = _own if looks.has(which) else _cache
	var key: String = which + part + ("_r" if mirror else "")
	if not made.has(key):
		var tint: Array[Color] = _tints(which)
		var rows: Array = CreatureSprites.EYES[part.substr(2)] if part.begins_with("e_") else CreatureSprites.MOUTHS[part.substr(2)]
		made[key] = ImageTexture.create_from_image(
			_image_from(rows, {"k": tint[1], "i": tint[2], "w": "ffffff", "p": "ff7d86"}, mirror))
	return made[key]


static func _glyph_texture(key: String, rows: Array) -> Texture2D:
	if not _cache.has(key):
		_cache[key] = ImageTexture.create_from_image(_image_from(rows, {"r": "ffffff"}))
	return _cache[key]


## Round, stepped halo in chunky pixels.
static func _halo_texture() -> Texture2D:
	if not _cache.has("halo"):
		var n: int = 19
		var img: Image = Image.create_empty(n, n, false, Image.FORMAT_RGBA8)
		for y: int in n:
			for x: int in n:
				var d: float = Vector2(float(x) - 9.0, float(y) - 9.0).length() / 9.6
				if d > 0.82:
					continue
				var v: float = pow(clampf(1.0 - d, 0.0, 1.0), 1.25) * 7.0
				v = floorf(v + (0.35 if (x + y) % 2 == 0 else 0.0)) / 7.0
				img.set_pixel(x, y, Color(1, 1, 1, v * 0.62))
		_cache["halo"] = ImageTexture.create_from_image(img)
	return _cache["halo"]
