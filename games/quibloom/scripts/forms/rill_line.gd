class_name RillLine extends RefCounted
## The three grown forms of Rillquib: sun food, moon food, thin care.
## Same grids and letters as CreatureSprites.

const BODY: Dictionary = {
	"coralquib": [
		"..P...P..........P......",
		".PQ..PQ..........QP..P..",
		"..Rr.Rr..........Rr.QP..",
		"PQ.RrRr..........RrRr...",
		".RrrRr...........RrR.QP.",
		"...RRrr.........RrrRrr..",
		".....RRrr......RrrR.....",
		"......RRrooooooRrR......",
		".......oollllbboo.......",
		"......olwwllbbbbbo......",
		".....olwlllbbbbbbbo.....",
		"..T..ollllbbbbbbbbn..T..",
		".TUT.olblbbbbbbbbdn.TUT.",
		"TUTUTobbbbbbbbbbddnTUTUT",
		".TUTUTbbbbbbbdbdddTUTUT.",
		"..TTTobbbbbbddddddnTTT..",
		".....obbbbbdddddddn.....",
		"......obUllUUllUdn......",
		"......oblUUllUUldn......",
		"......TUTTUUTTUUTT......",
		".....TUUTTUTTUTTUUT.....",
		".....TTT........TTT.....",
		"........................",
		"........................",
	],
	"tidequib": [
		"........................",
		"........................",
		"........................",
		".........oooooo.........",
		".......oollmmmloo.......",
		".....oowwwbmbbbbboo.....",
		"....olwwlbbmbbmbbsbo....",
		"...olwblbbbmmmbbbbbbo...",
		"...olbbbbbbbbbbbbbsdn...",
		"..obbbbbbbbbbbbbdbdsdn..",
		"..obsbbbbbbbbdbddddddn..",
		"..obbbbbbbdbdddddddddn..",
		"..obbbbbbddddddddddddn..",
		".obbbbdbddddddddddddddn.",
		".SssSSssSSssSSssSSssSSs.",
		".SsS.Stt.tuutS.ttsS.SsS.",
		"..S...t..tuutS...t...S..",
		".....t...tut......t.....",
		".....t....tut.....t.....",
		"......t...tut....t......",
		"..........t.u...........",
		"...........t............",
		"........................",
		"........................",
	],
	"murkquib": [
		"........................",
		".....KK.................",
		"....K..K................",
		"..LLL...K...............",
		"..LWL....K...AA.........",
		"..LLL.....K.AVVA........",
		".........AAVvVVAA.......",
		".......AVVVVAVVVVA......",
		"......AVvAVVVVAVvVA.....",
		".....AVVAlAVVAbAVVVA....",
		"....AvVAlbAVAbbbAVVA....",
		"....AVAlbbbAbbbbAAVVA...",
		"...AVVAbbbbbbbbbbdAVvA..",
		"...AVAbbbbbbbbbbdbdAVA..",
		"..AVvAbbbbbbbbbdddAVVA..",
		"..AVAbbbbbbbbbdddddAvA..",
		"..AVAbbbbbbdbddddddAVA..",
		"...AvAbbbbdddddddddAVVA.",
		"...AVAbbbdzddddzddddAVA.",
		"..AVAbdbdddddzddddddAVA.",
		"..AAonnnnnnnnnnnnnnnAVA.",
		"......ggg.....ggg...AA..",
		"........................",
		"........................",
	],
}

const PALETTE: Dictionary = {
	"coralquib": {"o": "ffb39a", "n": "c23f5a", "w": "ffffff", "l": "ffd9c2", "b": "ff8f78", "d": "f2646a", "R": "d8485f",
		"r": "ff8a86", "P": "ffd0c4", "Q": "ffe9df", "T": "1f9c9c", "U": "5fe0cf"},
	"tidequib": {"o": "b9c8f4", "n": "3a4596", "w": "ffffff", "l": "e3eaff", "b": "93a5e4", "d": "7484d6", "m": "f2f5ff",
		"s": "c9f0ff", "S": "8b9ad6", "t": "7484d2", "u": "d3dcff"},
	"murkquib": {"o": "8fb0ac", "n": "3f6070", "w": "ffffff", "l": "a3c0b8", "b": "7a9c9c", "d": "587c84", "g": "46697a",
		"K": "6f9a94", "L": "8fe8c0", "W": "ffffff", "A": "2c4a40", "V": "4a7a58", "v": "7bac70", "z": "6a8c90"},
}

## Halo tint, eye colour, glow at the bottom of the eye, cheeks, spark colour.
const TINT: Dictionary = {
	"coralquib": ["ff9a8a", "4a1430", "1f9c9c", "ff5f7d", "ffd9cc"],
	"tidequib": ["8ea2f5", "171c50", "5f7be8", "c3a2f0", "dfe8ff"],
	"murkquib": ["6fc4a8", "14262e", "4fb892", "a8858f", "a8f5d2"],
}

## Left eye, right eye, mouth (4 wide), cheeks (left, right).
const FACE: Dictionary = {
	"coralquib": [Vector2i(6, 10), Vector2i(14, 10), Vector2i(10, 14), Vector2i(5, 15), Vector2i(17, 15)],
	"tidequib": [Vector2i(6, 7), Vector2i(14, 7), Vector2i(10, 11), Vector2i(4, 11), Vector2i(18, 11)],
	"murkquib": [Vector2i(7, 11), Vector2i(13, 11), Vector2i(10, 16), Vector2i(6, 16), Vector2i(16, 16)],
}

## Colours of the ordinary sparks in the mini-game. Never yellow: only the golden spark is.
const SPARKS: Dictionary = {
	"coralquib": [Color("ffd0c4"), Color("ff8a78"), Color("5fe0cf"), Color("ff8fb0")],
	"tidequib": [Color("dfe8ff"), Color("93a5f0"), Color("a5e6ff"), Color("c3a2f0")],
	"murkquib": [Color("a8f5d2"), Color("6fc4a8"), Color("8fb8c8"), Color("9aa8e8")],
}

## For the collection: once raised, and before.
const ABOUT: Dictionary = {
	"coralquib": ["Lively as a reef in the morning sun.", "Rillquib, good care and sun drops."],
	"tidequib": ["Drifts like the sea under a full moon.", "Rillquib, good care and moon drops."],
	"murkquib": ["Shy, but it leaves a small light on.", "Rillquib, when care has been thin."],
}

## Eyes when open, mouth when happy, and whether it floats (no pool of light on the ground).
const EYES: Dictionary = {"coralquib": "open", "tidequib": "calm", "murkquib": "wide"}
const HAPPY_MOUTH: Dictionary = {"coralquib": "grin", "tidequib": "smile", "murkquib": "smile"}
const FLOATS: Array[String] = ["tidequib"]

## Tips of Coralquib's antlers, and where Tidequib's long strands hang from its hem.
const TIPS: Array[Vector2] = [
	Vector2(2, -1), Vector2(6, -1), Vector2(0, 2), Vector2(17, -1), Vector2(21, 0), Vector2(22, 3),
]
const STRANDS: Array[Vector3] = [  # x, y, length
	Vector3(3, 16, 5), Vector3(8, 15, 7), Vector3(15, 15, 8), Vector3(20, 16, 6),
]


## Grid-cell offset of the idle movement. `slow` is below 1 when the pet is sad.
static func idle(form: String, time: float, slow: float) -> Vector2:
	match form:
		"coralquib":
			# Two quick bobs, then a sway to the other side.
			var beat: float = maxf(0.0, sin(time * 4.0 * slow)) * slow
			return Vector2(roundf(sin(time * 1.0 * slow)), -roundf(beat * 1.2))
		"tidequib":
			return Vector2(roundf(sin(time * 0.45) * 1.8), roundf(sin(time * 0.9 * slow) * 1.6) - 1.0)
	# Murkquib shuffles a step, waits, and shuffles back.
	return Vector2(roundf(clampf(sin(time * 0.6 * slow) * 2.5, -1.0, 1.0)), 0)


## Where the body is while asleep.
static func rest(form: String, time: float) -> Vector2:
	return Vector2(0, roundf(sin(time * 0.6)) + 1.0) if form == "tidequib" else Vector2(0, 1)


## Loose bits of light that belong to the silhouette, drawn on `v` in grid cells, behind the body.
static func accents(v: CreatureView, form: String, time: float, tint: Array[Color], alpha: float) -> void:
	var calm: bool = v.mood in ["asleep", "sad"]
	var lit: float = alpha * (0.3 + 0.7 * v.glow)
	match form:
		"coralquib":
			# The antler tips light up in turn, and each lets go of a bubble.
			for i: int in TIPS.size():
				var t: float = fposmod(time * (0.2 if calm else 0.45) + float(i) * 0.41, 1.0)
				var at: Vector2 = TIPS[i] + Vector2(roundf(sin(t * 5.0 + float(i))), -roundf(t * 3.0))
				v.draw_rect(Rect2(at, Vector2.ONE), CreatureView._fade(tint[4], lit * sin(t * PI) * 0.9))
		"tidequib":
			for i: int in STRANDS.size():
				var s: Vector3 = STRANDS[i]
				for j: int in int(s.z):
					var sway: float = sin(time * (0.8 if calm else 1.5) - float(j) * 0.55 + float(i) * 1.3)
					var at: Vector2 = Vector2(s.x + roundf(sway * float(j) * 0.28), s.y + float(j))
					var last: bool = j == int(s.z) - 1
					v.draw_rect(Rect2(at, Vector2.ONE), CreatureView._fade(tint[4] if last else tint[0], lit * (0.95 if last else 0.75 - float(j) * 0.06)))
		"murkquib":
			# The lure is the one light it never lets go out.
			var a: float = alpha * (0.22 + 0.10 * sin(time * 1.8)) * (0.6 if v.mood == "asleep" else 1.0)
			v.draw_rect(Rect2(0, 2, 7, 5), CreatureView._fade(tint[4], a))
			v.draw_rect(Rect2(1, 1, 5, 7), CreatureView._fade(tint[4], a))
			for i: int in 2:
				var t: float = fposmod(time * 0.16 + float(i) * 0.5, 1.0)
				var at: Vector2 = Vector2(22.0 - float(i) * 21.0 + roundf(sin(t * 5.0)), 20.0 - roundf(t * 9.0))
				v.draw_rect(Rect2(at, Vector2.ONE), CreatureView._fade(tint[0], lit * sin(t * PI) * 0.6))


## This form's own way to move in a reaction ("play", "eat_sun", "eat_moon", "wipe", "pet", "refuse"):
## [offset in grid cells, squash]. `p` runs from 0 to 1. Empty keeps the shared movement.
static func move(form: String, kind: String, p: float) -> Array:
	var eating: bool = kind in ["eat_sun", "eat_moon"]
	match form:
		"coralquib":
			if kind == "play":
				# A reef dance: three hops, left, right and high in the middle.
				var hop: float = absf(sin(p * PI * 3.0))
				var side: float = -3.0 if p < 1.0 / 3.0 else (3.0 if p < 2.0 / 3.0 else 0.0)
				return [Vector2(roundf(side * hop), -roundf(hop * (5.0 if side == 0.0 else 3.0))), Vector2(1.08 - 0.12 * hop, 0.92 + 0.12 * hop)]
			if eating and p >= 0.4:
				var chew: float = sin((p - 0.4) * 52.0)
				return [Vector2(0, -roundf(maxf(0.0, chew))), Vector2(1.0 + 0.04 * chew, 1.0 - 0.05 * chew)]
		"tidequib":
			if kind == "play":
				# Its bell draws in, pushes, and it sails round in a slow loop.
				var pulse: float = sin(p * TAU * 2.0) * sin(p * PI)
				return [Vector2(roundf(sin(p * TAU) * 4.0), -roundf((1.0 - cos(p * TAU)) * 2.5)), Vector2(1.0 - 0.13 * pulse, 1.0 + 0.11 * pulse)]
			if eating and p >= 0.4:
				var gulp: float = sin((p - 0.4) / 0.6 * TAU * 1.5)
				return [Vector2(0, -roundf(gulp)), Vector2(1.0 + 0.08 * gulp, 1.0 - 0.07 * gulp)]
		"murkquib":
			if kind == "play":
				# It ducks first, peeks, then forgets to be shy.
				if p < 0.35:
					var duck: float = sin(p / 0.35 * PI)
					return [Vector2(0, roundf(duck)), Vector2(1.0 + 0.07 * duck, 1.0 - 0.06 * duck)]
				var up: float = absf(sin((p - 0.35) / 0.65 * TAU))
				return [Vector2(0, -roundf(up * (3.0 if p < 0.675 else 4.0))), Vector2(1.04 - 0.08 * up, 0.96 + 0.09 * up)]
			if eating and p >= 0.4:
				# Small, quick, secret bites.
				var nibble: float = maxf(0.0, sin((p - 0.4) * 70.0))
				return [Vector2(0, 0), Vector2(1.06, 0.93 - 0.04 * nibble)]
	return []


## How one pixel floats off when the pet leaves: `k` runs from 0 to 1, `h` is that pixel's own chance.
static func drift(form: String, k: float, h: float) -> Vector2:
	match form:
		"coralquib":  # up like a crowd of bubbles
			return Vector2(sin(k * 11.0 + h * 6.0) * 1.6 * k, -k * k * (8.0 + h * 9.0))
		"tidequib":  # drawn out sideways, like water at low tide
			return Vector2(k * k * (7.0 + h * 9.0), sin(k * 5.0 + h * 3.0) * 1.8 * k - k * 2.5)
	# Murkquib sinks a little first, then thins out along the ground.
	return Vector2((h - 0.5) * 16.0 * k, sin(k * PI) * 2.0 - k * k * (2.0 + h * 5.0))
