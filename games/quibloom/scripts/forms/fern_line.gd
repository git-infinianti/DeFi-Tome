class_name FernLine extends RefCounted
## The three grown forms of Fernquib: sun food, moon food, thin care.
## Same grids and letters as CreatureSprites.

const BODY: Dictionary = {
	"bloomquib": [
		"........RRPQQPRR........",
		".......RrrPQQPrrR.......",
		".....PPPrrPPPPrrPPP.....",
		".....PQQPRPooPRPQQP.....",
		"....RPQPooolloooPQPr....",
		"...RrrPowwllbbbboPrrr...",
		"...RrrRwlllbbbbboRrrr...",
		"...PPPolblbbbbbbbnRRR...",
		"..PQQPobbbbbbbbdbnPPPR..",
		"..PQQPobbbbbbbdddnPPPR..",
		"...PPPobbbbbbddddnRRR...",
		"...RrrRobbbbddddnRRRr...",
		"...RrrPobbbdddddnRRRr...",
		"....RPQPonnddnnnPPRr....",
		".....PQQPRRnnRRRPPR.....",
		"..GG.PPPRRRPPRRRRRR.GG..",
		"..GHHG.rRRRPPRRRr.GHfg..",
		"...GHfeGrrRPPRrrGHfeg...",
		"....GGGgGffRReeggggg....",
		".......Gffffeeeeg.......",
		"......g.GGgggggg.g......",
		"......gggg....gggg......",
		"........................",
		"........................",
	],
	"mossquib": [
		"........................",
		".............CCC........",
		"...........CCWWCC.......",
		"..........CWWCCCCc......",
		".........CCWCCWWCcc.....",
		".........CCCCCWCccc.....",
		".....CCC..cccccccc......",
		"....CWCCc.....Ss........",
		"...CCCCWcc....SS........",
		"....cccccoooooooo.......",
		"......Soollllblbbo......",
		".....oolllblbobbbbooo...",
		"....olwllldbbbbbdbbb....",
		"..oollblbbbbbbbbbbobo...",
		"..oblbbbbbbbbbbbbbbddnn.",
		"o.obbbbbbbbbbbbbdbdddn..",
		".obbbbbbbbbbbdbdddddddn.",
		".obbbbbbbbdbddddddddddn.",
		".obbbbbbbdddddddddddodn.",
		".obblddbddddddodddddddn.",
		"..oonnnllllnbbbbnnnnnn..",
		"..nn..nnn..nn..nnn..nn..",
		"........................",
		"........................",
	],
	"bramquib": [
		"........................",
		"......T.................",
		"....vvvvv...............",
		"...vVVVVVv..............",
		".TvVu...uVv......VVv....",
		"..vV.vvv.Vv.....VVvVu...",
		"..vV.V.v.Vv..T.Vv...Hh..",
		"..uVv..uvVv.H..Vv..HBBh.",
		"...uVvvvVVvHh.Vv...BYAa.",
		"....uuuuVVVVVVVv...BAAa.",
		".......ooVlllbVboo..Aa..",
		"......olwlblbbbbbbo.....",
		".....olllbbbbbbbbbo.....",
		".....ollbbbbbbbbbbdV.T..",
		"....oblbbbbbbbbbbdduV...",
		"...TobbbbbbbbbbbddduV...",
		".Hh.obbbbbbbbdbdddduV...",
		"..HvVbbbbbbbdddddduV.Hh.",
		"....vVVbTbbdddddduVTH...",
		"...V.vvVVbddddddunnV....",
		"...vV..vvVVVnnnuu...Vu..",
		".uuu..ggg......ggg...uu.",
		"........................",
		"........................",
	],
}

const PALETTE: Dictionary = {
	"bloomquib": {"o": "ffe0a8", "n": "d98a52", "w": "ffffff", "l": "fff6dc", "b": "ffe6b0", "d": "ffc987", "P": "ff8a5c", "R": "e8553f", "r": "b83a48", "Q": "ffb27a", "G": "4fae68", "g": "2f7a5c", "H": "b4ec8e", "f": "7fd07c", "e": "55b070"},
	"mossquib": {"o": "a4efc0", "n": "2f747c", "w": "eafff2", "l": "a6eebc", "b": "6cc7a4", "d": "479a98", "C": "cfeaff", "W": "ffffff", "c": "8fb2f0", "S": "d8e6f2", "s": "8da6c8", "M": "b6f2c4", "N": "3b8a8c"},
	"bramquib": {"o": "d3d596", "n": "6e6a5c", "w": "f8f5da", "l": "d9d9a0", "b": "b3b67e", "d": "8f8d6c", "V": "a07a9c", "v": "c9a2c0", "u": "74547e", "T": "e0c8b4", "H": "8fae6a", "h": "5f7f52", "B": "ff9fb4", "A": "e8688f", "a": "b84876", "Y": "ffe3ea", "g": "5a4a5c"},
}

## Halo tint, eye colour, glow at the bottom of the eye, cheeks, spark colour.
const TINT: Dictionary = {
	"bloomquib": ["ffb070", "4a2030", "c9563f", "ff8f78", "ffd9b0"],
	"mossquib": ["7fc8d8", "0f2c3a", "8fd0ff", "8fb2f0", "d6f0ff"],
	"bramquib": ["b08ab0", "2e2033", "a56a8c", "d98aa0", "ffc4d4"],
}

## Left eye, right eye, mouth (4 wide), cheeks (left, right).
const FACE: Dictionary = {
	"bloomquib": [Vector2i(7, 6), Vector2i(13, 6), Vector2i(10, 11), Vector2i(6, 10), Vector2i(16, 10)],
	"mossquib": [Vector2i(6, 13), Vector2i(14, 13), Vector2i(10, 17), Vector2i(4, 17), Vector2i(18, 17)],
	"bramquib": [Vector2i(6, 11), Vector2i(13, 11), Vector2i(10, 16), Vector2i(6, 16), Vector2i(16, 16)],
}

## Colours of the ordinary sparks in the mini-game. Never yellow: only the golden spark is.
const SPARKS: Dictionary = {
	"bloomquib": [Color("ffd3bd"), Color("ff9a70"), Color("9fe08a"), Color("ff8a94")],
	"mossquib": [Color("d6f0ff"), Color("8fb2f0"), Color("7fd9b4"), Color("a9e4e0")],
	"bramquib": [Color("ffc4d4"), Color("d39ac4"), Color("b4cf94"), Color("e8879f")],
}

## For the collection: once raised, and before.
const ABOUT: Dictionary = {
	"bloomquib": ["Stands tall and turns to the light.", "Fernquib, good care and sun drops."],
	"mossquib": ["Soft, sleepy and lit by mushrooms.", "Fernquib, good care and moon drops."],
	"bramquib": ["A shy tangle guarding one small bud.", "Fernquib, when care has been thin."],
}

## Eyes when open, mouth when happy, and whether it floats (no pool of light on the ground).
const EYES: Dictionary = {"bloomquib": "open", "mossquib": "calm", "bramquib": "wide"}
const HAPPY_MOUTH: Dictionary = {"bloomquib": "grin", "mossquib": "smile", "bramquib": "small"}
const FLOATS: Array[String] = []


## Grid-cell offset of the idle movement. `slow` is below 1 when the pet is sad.
static func idle(form: String, time: float, slow: float) -> Vector2:
	match form:
		"bloomquib":
			# Sways like a flower in a breeze, stretching up at each end.
			var sway: float = sin(time * 1.5 * slow)
			return Vector2(roundf(sway * 1.3), -roundf(absf(sway) * slow))
		"mossquib":
			# Barely moves: a slow settle, and now and then a small shuffle.
			var shuffle: float = roundf(sin(time * 9.0)) if fmod(time * slow, 7.0) > 6.3 else 0.0
			return Vector2(shuffle, 0)
		"bramquib":
			# Peeks to one side, holds still, then ducks back.
			var beat: float = fmod(time * slow, 5.0)
			if beat < 1.6:
				return Vector2(-1, 0)
			return Vector2(1, 0) if beat > 2.6 and beat < 4.0 else Vector2.ZERO
	return Vector2.ZERO


## Where the body is while asleep.
static func rest(form: String, time: float) -> Vector2:
	match form:
		"bloomquib": return Vector2(roundf(sin(time * 0.6) * 0.8), 1)
		"bramquib": return Vector2(-1, 1)
	return Vector2(0, 1)


## Loose bits of light that belong to the silhouette, drawn on `v` in grid cells, behind the body.
static func accents(v: CreatureView, form: String, time: float, tint: Array[Color], alpha: float) -> void:
	var light: float = alpha * (0.3 + 0.7 * v.glow)
	match form:
		"bloomquib":
			# Pollen drifts off the petals on the breeze.
			for i: int in 5:
				var t: float = fposmod(time * 0.2 + float(i) * 0.2, 1.0)
				var side: float = -1.0 if i % 2 == 0 else 1.0
				var at: Vector2 = Vector2(11.5 + side * (8.0 + t * 5.0) + sin(t * 9.0 + float(i)), 9.0 - t * 9.0 + float(i % 3) * 3.0)
				v.draw_rect(Rect2(at.round(), Vector2.ONE), Color(tint[4], light * sin(t * PI) * 0.9))
		"mossquib":
			# The caps glow, and fireflies wander round them.
			var pulse: float = light * (0.20 + 0.10 * sin(time * 1.3))
			v.draw_rect(Rect2(9, 0, 10, 8), Color(tint[4], pulse * 0.5))
			v.draw_rect(Rect2(8, 2, 12, 5), Color(tint[4], pulse * 0.5))
			v.draw_rect(Rect2(3, 5, 7, 6), Color(tint[4], pulse * 0.4))
			v.draw_rect(Rect2(2, 6, 9, 4), Color(tint[4], pulse * 0.4))
			for i: int in 4:
				var ang: float = time * (0.45 + 0.1 * float(i)) + float(i) * 1.7
				var at: Vector2 = Vector2(11.5 + cos(ang) * (9.0 + float(i % 2) * 3.0), 6.0 + sin(ang * 1.6) * 5.0).round()
				var blink: float = maxf(0.0, sin(time * 1.9 + float(i) * 2.3))
				v.draw_rect(Rect2(at - Vector2.ONE, Vector2(3, 3)), Color(tint[4], light * blink * 0.22))
				v.draw_rect(Rect2(at, Vector2.ONE), Color(Color("e8ffd0"), light * blink))
		"bramquib":
			# Its one bud keeps a small light, even on bad days.
			var warm: float = alpha * (0.30 + 0.14 * sin(time * 1.6))
			v.draw_rect(Rect2(17, 7, 7, 3), Color(tint[4], warm * 0.5))
			v.draw_rect(Rect2(19, 5, 3, 7), Color(tint[4], warm * 0.5))
			v.draw_rect(Rect2(18, 6, 5, 5), Color(tint[4], warm * 0.6))
			var t: float = fposmod(time * 0.25, 1.0)
			v.draw_rect(Rect2(21, 11 + roundf(t * 9.0), 1, 1), Color(tint[4], light * (1.0 - t)))


## This form's own way to move in a reaction ("play", "eat_sun", "eat_moon", "wipe", "pet", "refuse"):
## [offset in grid cells, squash]. `p` runs from 0 to 1. Empty keeps the shared movement.
static func move(form: String, kind: String, p: float) -> Array:
	var eating: bool = kind == "eat_sun" or kind == "eat_moon"
	match form:
		"bloomquib":
			if kind == "play":
				# Crouches, then shoots up tall like a stem and sways down.
				var up: float = sin(clampf((p - 0.15) / 0.7, 0.0, 1.0) * PI)
				var dip: float = 0.14 if p < 0.15 or p > 0.88 else 0.0
				return [Vector2(roundf(sin(p * TAU * 2.0) * 2.0 * up), -roundf(up * 3.0)), Vector2(1.0 - 0.10 * up + dip, 1.0 + 0.14 * up - dip)]
			if eating and p >= 0.4:
				# The light travels up the stem: stretch, sink, stretch.
				var gulp: float = sin((p - 0.4) / 0.6 * TAU * 2.0)
				return [Vector2.ZERO, Vector2(1.0 - 0.05 * gulp, 1.0 + 0.07 * gulp)]
		"mossquib":
			if kind == "play":
				# Rolls side to side like a soft cushion, never really leaving the ground.
				var roll: float = sin(p * TAU * 1.5)
				return [Vector2(roundf(roll * 3.0), 0), Vector2(1.0 + 0.10 * absf(roll), 1.0 - 0.12 * absf(roll))]
			if eating and p >= 0.4:
				# Slow, contented munching.
				var chew: float = sin((p - 0.4) * 24.0)
				return [Vector2.ZERO, Vector2(1.0 + 0.07 * chew, 1.0 - 0.08 * chew)]
		"bramquib":
			if kind == "play":
				# Three quick little hops, each bolder than the last.
				var hop: float = absf(sin(p * PI * 3.0)) * (1.0 + floorf(p * 3.0) * 1.4)
				return [Vector2(roundf((p - 0.5) * 4.0 * sin(p * PI)), -roundf(hop)), Vector2(1.0 - 0.02 * hop, 1.0 + 0.02 * hop)]
			if eating:
				# Leans in, takes it fast, then hides to nibble.
				if p < 0.4:
					return [Vector2(0, -roundf(p * 5.0)), Vector2.ONE]
				return [Vector2(roundf(sin(p * 60.0) * 0.6), 0), Vector2(1.04, 0.93)]
	return []


## How one pixel floats off when the pet leaves: `k` runs from 0 to 1, `h` is that pixel's own chance.
static func drift(form: String, k: float, h: float) -> Vector2:
	match form:
		"bloomquib":
			# Petals carried away to the right on the wind.
			return Vector2(k * k * (7.0 + h * 7.0), sin(k * 5.0 + h * 6.0) * 1.5 - k * (2.0 + h * 5.0))
		"mossquib":
			# Spores, circling gently upwards.
			return Vector2(sin(k * 7.0 + h * TAU) * 2.5 * k, -k * (4.0 + h * 11.0))
		"bramquib":
			# Dry leaves: they fall first, then the light lifts them.
			return Vector2(sin(k * 8.0 + h * 6.0) * 2.0 * k, sin(k * PI) * 2.5 * h - k * k * (5.0 + h * 8.0))
	return Vector2(0, -k * 8.0)
