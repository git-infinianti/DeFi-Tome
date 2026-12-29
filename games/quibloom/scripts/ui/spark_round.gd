class_name SparkRound
extends RefCounted
## The rules of one round of catching lights, without anything that is seen or heard.
## The site plays every round again from its seed and the taps, with Tome/Quibloom/round.py.
## So both must do exactly the same: whole numbers only, and chance only from _pick().
## Change the two together, and then make the fixture again (see tests/record_rounds.gd).
##
## One tick is a 60th of a second. x and y are thousandths of a pixel, speeds are those per tick.

const TICKS := 60
const FULL_ROUND := 20 * TICKS
## Nobody plays longer than this. The round then ends by itself, and so it does after MAX_TAPS hits.
const MAX_TICKS := 20 * 60 * TICKS
const MAX_TAPS := 6000
## The site takes no field smaller or larger than this, in pixels.
const MIN_SIDE := 240
const MAX_SIDE := 4000
const REACH := 36  # how close a tap must land, in pixels
const STATIC_REACH := 22  # static must be hit squarely
const NET_RADIUS := 120  # a spark net also takes every light this close to the caught one
const RUSH := 13  # how much faster each catch in a row makes it all, in thousandths
const OVERTIME_STREAK := 10
const MOST_SPARKS := 10  # on screen at once
const MOST_STATICS := 4
const GOLD_WORTH := 3
const LAST_SPAWN := 78  # nothing new appears this many ticks before the end
const STATIC_GAP := 198
const SPARK_WOBBLE := 300
const GOLD_WOBBLE := 1000
## A quarter of a sine wave, in thousandths.
const SINE: Array[int] = [
	0, 25, 49, 74, 98, 122, 147, 171, 195, 219, 243, 267, 290, 314, 337, 360, 383, 405, 428, 450, 471, 493,
	514, 535, 556, 576, 596, 615, 634, 653, 672, 690, 707, 724, 741, 757, 773, 788, 803, 818, 831, 845, 858,
	870, 882, 893, 904, 914, 924, 933, 942, 950, 957, 964, 970, 976, 981, 985, 989, 992, 995, 997, 999, 1000, 1000,
]
const MASK := 0xFFFFFFFF

## The lights and the statics in the field: id, x, y, vx, vy, age and life (ticks), and gold.
var sparks: Array[Dictionary] = []
var statics: Array[Dictionary] = []
var net: bool
var score := 0
var streak := 0
var best_streak := 0
var overtime := false
var finished := false
var clock := 0  # ticks played, overtime included
## What the site needs to play it again: [clock, x, y] of each tap that hit something, in pixels.
var taps: Array[Array] = []

var _width: int  # of the field, in thousandths of a pixel
var _height: int
var _next_spark := 0  # all three are times on the clock, in thousandths of a tick
var _next_static := 0
var _golds: Array[int] = []
var _next_id := 1
var _events: Array[Dictionary] = []
# The random numbers: the generator "sfc32".
var _a: int
var _b: int
var _c: int
var _d: int


## seed_hex: 64 hexadecimal digits from the site. width, height: the field in whole pixels.
func _init(seed_hex: String, width: int, height: int, with_net: bool) -> void:
	_width = width * 1000
	_height = height * 1000
	net = with_net
	var words: Array[int] = []
	for i in 8:
		words.append(seed_hex.substr(i * 8, 8).hex_to_int())
	_a = words[0] ^ words[4]
	_b = words[1] ^ words[5]
	_c = words[2] ^ words[6]
	_d = words[3] ^ words[7]
	for i in 12:
		_random()
	_next_static = FULL_ROUND * _pick(200, 300)
	_golds.append(FULL_ROUND * _pick(300, 550))
	if _pick(1, 10) <= 6:
		_golds.append(FULL_ROUND * _pick(700, 900))


## Lets one 60th of a second pass.
func tick() -> void:
	if finished:
		return
	clock += 1
	_spawn_due()
	for s in sparks:
		_move(s)
	for s in statics:
		_move(s)
	var escaped := false
	for s in sparks:
		if s.age >= s.life and not s.gold:
			escaped = true
			_note("escaped", s)
	sparks = sparks.filter(_is_alive)
	statics = statics.filter(_is_alive)
	if escaped:
		_break_streak()
	if finished:
		return
	if clock >= MAX_TICKS:
		_finish()
	elif not overtime and clock >= FULL_ROUND:
		if streak >= OVERTIME_STREAK:
			_begin_overtime()
		else:
			_finish()


## A tap at a place in the field, in whole pixels. True when a light was caught. A tap on nothing does no harm.
func tap(x: int, y: int) -> bool:
	if finished:
		return false
	var at_x := x * 1000
	var at_y := y * 1000
	var best := _nearest(sparks, at_x, at_y, REACH)
	var bad := _nearest(statics, at_x, at_y, STATIC_REACH)
	if best < 0 and bad < 0:
		return false
	taps.append([clock, x, y])
	var caught := bad < 0 or (best >= 0 and _distance(statics[bad], at_x, at_y) >= _distance(sparks[best], at_x, at_y))
	if caught:
		_catch(best)
	else:
		_note("static", statics[bad])
		statics.remove_at(bad)
		_break_streak()
	if not finished and taps.size() >= MAX_TAPS:
		_finish()
	return caught


## The player stops. True when the round counts, which it only does once the full time has been played.
func stop() -> bool:
	if overtime:
		_finish()
	return finished


## What happened since the last call, in order, for sounds and pops. Each has "kind", "x", "y" and "streak":
## caught (also "gold", "worth", "id"; the streak with this one), net (where it landed),
## static and escaped (the streak that broke), overtime, finished.
func take_events() -> Array[Dictionary]:
	var taken := _events
	_events = []
	return taken


## How much faster the streak makes things, in thousandths. It has no upper limit.
func rush() -> int:
	return 1000 + RUSH * streak


# --- Lights -------------------------------------------------------------------

## How far the round has got, in thousandths. Overtime stays at the end.
func _progress() -> int:
	return mini(1000, clock * 1000 / FULL_ROUND)


func _spawn_due() -> void:
	# The last moments bring nothing new, unless the streak will carry on.
	if streak < OVERTIME_STREAK and FULL_ROUND - clock < LAST_SPAWN:
		return
	var now := clock * 1000
	if now >= _next_spark:
		if sparks.size() < MOST_SPARKS:
			_spawn_spark()
		# From 1.15 seconds to 0.6 at the end, and faster with the streak.
		_next_spark = now + (69000 - 33 * _progress()) * _pick(800, 1200) / rush()
	if now >= _next_static:
		if statics.size() < MOST_STATICS:
			_spawn_static()
		_next_static = now + STATIC_GAP * 1000 * _pick(800, 1200) / rush()
	if not _golds.is_empty() and now >= _golds[0]:
		_golds.pop_front()
		_spawn_gold()
		if overtime:
			_golds.append(now + _pick(360000, 540000))


func _spawn_spark() -> void:
	var at := _free_spot()
	var pace := (800 + 3 * _progress() / 5) * rush()
	var vx := _toward_zero(_pick(-26000, 26000) * pace, 60000000)
	var vy := _toward_zero(_pick(-46000, -18000) * pace, 60000000)
	# From 2.6 seconds to 1.7 at the end, and shorter with the streak.
	var life := maxi(1, (156000 - 54 * _progress()) * _pick(920, 1080) / rush() / 1000)
	_add(sparks, at[0], at[1], vx, vy, life)
	if net and _pick(1, 10) <= 5:
		# It drifts along at a thumb's width, so one catch can take both.
		var aside := _pick(44000, 60000)
		if at[0] >= _width / 2:
			aside = -aside
		_add(sparks, at[0] + aside, at[1] + _pick(-20000, 20000), vx, vy, life)


func _spawn_static() -> void:
	var at := _free_spot()
	var vx := _toward_zero(_pick(-12000, 12000) * rush(), 60000)
	var vy := _toward_zero(_pick(-14000, -4000) * rush(), 60000)
	_add(statics, at[0], at[1], vx, vy, _pick(156, 204))


## Darts across from one side to the other.
func _spawn_gold() -> void:
	var speed := _pick(125000, 155000) * rush() / 60000
	var from_left := _pick(0, 1) == 1
	var y := _pick(_height / 5, _height * 31 / 50)
	var life := maxi(1, (_width - 56000) / speed)
	_add(sparks, 28000 if from_left else _width - 28000, y, speed if from_left else -speed, 0, life)
	sparks[-1].gold = true


## Of a few places, the one with the most room, so that lights rarely overlap.
func _free_spot() -> Array[int]:
	var best: Array[int] = [0, 0]
	var room := -1
	for i in 5:
		var x := _pick(32000, _width - 32000)
		var y := _pick(_height / 5, _height - 48000)
		var free := 1 << 60
		for other in sparks:
			free = mini(free, _distance(other, x, y))
		for other in statics:
			free = mini(free, _distance(other, x, y))
		if free > room:
			room = free
			best = [x, y]
	return best


func _add(list: Array[Dictionary], x: int, y: int, vx: int, vy: int, life: int) -> void:
	list.append({"id": _next_id, "x": x, "y": y, "vx": vx, "vy": vy, "age": 0, "life": life, "gold": false})
	_next_id += 1


func _move(s: Dictionary) -> void:
	s.age += 1
	s.x += s.vx
	s.y += s.vy
	if s.gold:
		s.y += _toward_zero(GOLD_WOBBLE * _sine(s.age * 869 + 16384), 1000)
		return
	s.x += _toward_zero(SPARK_WOBBLE * _sine(s.age * 522 + s.life * 174), 1000)
	# Keeps it inside the field.
	if (s.x < 20000 and s.vx < 0) or (s.x > _width - 20000 and s.vx > 0):
		s.vx = -s.vx
	if (s.y < 24000 and s.vy < 0) or (s.y > _height - 24000 and s.vy > 0):
		s.vy = -s.vy
	s.x = clampi(s.x, 20000, _width - 20000)
	s.y = clampi(s.y, 24000, _height - 24000)


func _is_alive(s: Dictionary) -> bool:
	return s.age < s.life


# --- Catching -----------------------------------------------------------------

func _catch(i: int) -> void:
	var x: int = sparks[i].x
	var y: int = sparks[i].y
	_take(i)
	if not net:
		return
	_events.append({"kind": "net", "x": x, "y": y, "streak": streak})
	i = _nearest(sparks, x, y, NET_RADIUS)
	while i >= 0:
		_take(i)
		i = _nearest(sparks, x, y, NET_RADIUS)


func _take(i: int) -> void:
	var s := sparks[i]
	sparks.remove_at(i)
	var worth := GOLD_WORTH if s.gold else 1
	score += worth
	streak += 1
	best_streak = maxi(best_streak, streak)
	_events.append({"kind": "caught", "x": s.x, "y": s.y, "streak": streak, "gold": s.gold, "worth": worth, "id": s.id})


## Everything slows down again. In overtime this ends the round.
func _break_streak() -> void:
	streak = 0
	if overtime:
		_finish()


func _begin_overtime() -> void:
	overtime = true
	_golds.assign([clock * 1000 + _pick(240000, 360000)])
	_note_middle("overtime")


func _finish() -> void:
	if finished:
		return
	finished = true
	sparks.clear()
	statics.clear()
	_note_middle("finished")


func _note(kind: String, s: Dictionary) -> void:
	_events.append({"kind": kind, "x": s.x, "y": s.y, "streak": streak})


func _note_middle(kind: String) -> void:
	_events.append({"kind": kind, "x": _width / 2, "y": _height / 2, "streak": streak})


## The closest one within reach (in pixels), or -1.
func _nearest(list: Array[Dictionary], x: int, y: int, reach: int) -> int:
	var best := -1
	var closest := reach * reach * 1000000
	for i in list.size():
		var d := _distance(list[i], x, y)
		if d <= closest:
			closest = d
			best = i
	return best


# --- Whole-number maths -------------------------------------------------------

## The square of the distance.
static func _distance(s: Dictionary, x: int, y: int) -> int:
	var dx: int = s.x - x
	var dy: int = s.y - y
	return dx * dx + dy * dy


## Division that drops the fraction. Python would round down below zero, so round.py does this by hand.
static func _toward_zero(value: int, by: int) -> int:
	return value / by


## The sine in thousandths. A full turn is 65536.
static func _sine(turn: int) -> int:
	var i := (turn >> 8) & 255
	var half := i & 127
	var value := SINE[half] if half <= 64 else SINE[128 - half]
	return value if i < 128 else -value


## A whole number from low to high, both included.
func _pick(low: int, high: int) -> int:
	return low + _random() % (high - low + 1)


func _random() -> int:
	var t := (_a + _b + _d) & MASK
	_d = (_d + 1) & MASK
	_a = _b ^ (_b >> 9)
	_b = (_c + (_c << 3)) & MASK
	_c = ((_c << 21) | (_c >> 11)) & MASK
	_c = (_c + t) & MASK
	return t
