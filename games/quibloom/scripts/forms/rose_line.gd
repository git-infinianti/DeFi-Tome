class_name RoseLine extends RefCounted
## The three grown forms of Rosquib: sun food, moon food, thin care.
## Same grids and letters as CreatureSprites.

const BODY: Dictionary = {
	"peonquib": [
		"..........PPPP..........",
		"......PPPPAAAAPPPP......",
		".....PAAQPAAAAPAQQP.....",
		".....PQQQPAAQQPQQQR.....",
		".....PQQQooQQooQQqR.....",
		"....PPQowwAQQAbooqRP....",
		"...PQPollllbbbbbboRQP...",
		"...PQwllllbbbbbbbbnQR...",
		"...PQolllbbbbbbbbdnqR...",
		"...PQobbbbbbbbbbddnqR...",
		"...PRobbbbbbbdbdddnRR...",
		".PP..obbbbbbddddddn..PP.",
		".PQP.obbbbbdddddddn.PQP.",
		"..PQPAoodbddddddnnAPQP..",
		"...PPAAAnnnnnnnnAQQPP...",
		"..PAAAAAQAQAQQQQQQQQpP..",
		".PQAAAAQpQQQQQQpQQQQpqR.",
		"PQQRppppRppppppRppppRqqR",
		"PQQQRRRRqRRRRRRqRRRRqqqR",
		"PQqqqqRqqqqRRqqqqRqqqqqR",
		".RRRRR.RRRRRRRRRR.RRRRR.",
		"........FFF..FFF........",
		"........................",
		"........................",
	],
	"violquib": [
		"............GG..........",
		"...........GG...........",
		".........GHHHHG.........",
		"........GHGHHGHG........",
		".......PGPQGGQRGP.......",
		"......PQPQwQQQQRqP......",
		".....PQQPQwQQqQRqqP.....",
		"....PQQQPPqQqqPRPqPP....",
		"....PQQPPlPqqRbPPPPR....",
		"...PqQPlllbRRbbbbRPPR...",
		"..PqqPollbbbbbbbbnRPPR..",
		"..PqPPolbbbbbbdbdnRPPR..",
		".PqPP.obbbbbbddddn.RPPR.",
		"PqPP..obbbbbdddddn..RRPR",
		"PRGG..obbddddddddn..GGRR",
		".GHHGG.nnnnnnnnnn.GGHHG.",
		".GHHHHGolbbbbbbdnGHHHHG.",
		"...GGGGGobbbbbdnGGGGG...",
		"........obbddddn........",
		".........nnnnnn.........",
		".........s.ss.s.........",
		".........s.ss.s.........",
		".........T.ss.T.........",
		"...........TT...........",
	],
	"thornquib": [
		"........................",
		"........................",
		"........................",
		"........................",
		"........................",
		"........TT....TT........",
		"........TT....TT........",
		"....TT..SKPPPSSK..TT....",
		".....SKPPAQQPSKKSSK.....",
		".....PPAQQQQPSKKKSK.....",
		"..T.PAQQQQPPSSSKKKK..T..",
		"..TSPQQPPPSSSSSTSKKSST..",
		"...PQQPooooSSooooSKKK...",
		"...PQPolllloolbbboKKK...",
		"..SPPwlllllbbbbbbboKSS..",
		".TKKSollblbbbbbbbbnKKKT.",
		"..KKSolbbbbbbbbdddnKKK..",
		"....SobbbbbbbbddddnK....",
		"....SobbbbbdddddddnK....",
		".....KobbbdddddddnK.....",
		"......ggnnnnnnnngg......",
		"......ggg......ggg......",
		"........................",
		"........................",
	],
}

const PALETTE: Dictionary = {
	"peonquib": {"o": "ffe0cc", "n": "e07a6e", "w": "ffffff", "l": "fffaf0", "b": "ffeadb", "d": "ffc7b0", "P": "f2604f",
		"Q": "ff8a70", "R": "b83a50", "q": "fb765c", "A": "ffb8a0", "p": "e8705c", "F": "d9546a"},
	"violquib": {"o": "f0e4ff", "n": "8c7fd6", "w": "ffffff", "l": "fbf6ff", "b": "e6dcff", "d": "c3b6f4", "P": "5a4bd0",
		"Q": "9d92ff", "q": "7a6cf0", "R": "3a2c96", "G": "3d8f7c", "H": "7fd6ac", "s": "b9a8ff", "T": "ffe3f4"},
	"thornquib": {"o": "e8a6ae", "n": "8a3f58", "w": "ffffff", "l": "f3c4c4", "b": "dc98a4", "d": "b86f86", "g": "6e2d49",
		"S": "a8405c", "K": "7a2b4a", "T": "f0a49a", "P": "9a4a78", "Q": "eeb0c0", "A": "ffe0e0"},
}

## Halo tint, eye colour, glow at the bottom of the eye, cheeks, spark colour.
const TINT: Dictionary = {
	"peonquib": ["ff8f78", "4a1a24", "e05a50", "ff8f80", "ffd6c4"],
	"violquib": ["8f7dff", "1f1650", "7a6cf0", "e79ad8", "dcd2ff"],
	"thornquib": ["c25a78", "35101f", "b04a68", "d9607c", "f5b8b0"],
}

## Left eye, right eye, mouth (4 wide), cheeks (left, right).
const FACE: Dictionary = {
	"peonquib": [Vector2i(6, 6), Vector2i(14, 6), Vector2i(10, 11), Vector2i(6, 12), Vector2i(16, 12)],
	"violquib": [Vector2i(7, 9), Vector2i(13, 9), Vector2i(10, 14), Vector2i(7, 15), Vector2i(15, 15)],
	"thornquib": [Vector2i(6, 12), Vector2i(14, 12), Vector2i(10, 17), Vector2i(6, 17), Vector2i(16, 17)],
}

## Colours of the ordinary sparks in the mini-game. Never yellow: only the golden spark is.
const SPARKS: Dictionary = {
	"peonquib": [Color("ffd9cc"), Color("ff8a70"), Color("ff7f9c"), Color("ffb8d2")],
	"violquib": [Color("dcd2ff"), Color("9d92ff"), Color("7fd6ac"), Color("ffc4ea")],
	"thornquib": [Color("f5b8b0"), Color("d9607c"), Color("c98ad0"), Color("e8c8d4")],
}

## For the collection: once raised, and before.
const ABOUT: Dictionary = {
	"peonquib": ["Never misses a chance to dance.", "Rosquib, good care and sun drops."],
	"violquib": ["Drifts by, ringing without a sound.", "Rosquib, good care and moon drops."],
	"thornquib": ["Prickly outside, soft on the inside.", "Rosquib, when care has been thin."],
}

## Eyes when open, mouth when happy, and whether it floats (no pool of light on the ground).
const EYES: Dictionary = {"peonquib": "open", "violquib": "open", "thornquib": "open"}
const HAPPY_MOUTH: Dictionary = {"peonquib": "grin", "violquib": "smile", "thornquib": "smile"}
const FLOATS: Array[String] = ["violquib"]
## The tips of Thornquib's thorns, from left to right.
const TIPS: Array[Vector2] = [
	Vector2(0, 15), Vector2(1, 10), Vector2(4, 7), Vector2(8, 5),
	Vector2(15, 5), Vector2(19, 7), Vector2(22, 10), Vector2(23, 15),
]


## Grid-cell offset of the idle movement. `slow` is below 1 when the pet is sad.
static func idle(form: String, time: float, slow: float) -> Vector2:
	match form:
		"peonquib":  # step, step, with a little rise on each
			var step: float = sin(time * 3.2 * slow)
			return Vector2(roundf(step * 1.6 * slow), -roundf(absf(step) * 1.2 * slow))
		"violquib":  # swings like a bell on a thread
			var swing: float = sin(time * 1.1 * slow)
			return Vector2(roundf(swing * 2.0), -1.0 - roundf(swing * swing))
		"thornquib":  # mostly still, then a quick shiver
			if fmod(time * slow, 4.4) > 3.9:
				return Vector2(roundf(sin(time * 26.0) * 0.8), 0)
	return Vector2.ZERO


## Where the body is while asleep.
static func rest(form: String, time: float) -> Vector2:
	if form == "violquib":
		return Vector2(0, roundf(sin(time * 0.7) * 0.8))
	return Vector2(0, 1)


## Loose bits of light that belong to the silhouette, drawn on `v` in grid cells, behind the body.
static func accents(v: CreatureView, form: String, time: float, tint: Array[Color], alpha: float) -> void:
	var lit: float = alpha * (0.3 + 0.7 * v.glow)
	match form:
		"peonquib":
			# Petals circle it in a slow dance; they settle while it sleeps.
			for i: int in 5:
				var ang: float = time * (0.3 if v.mood == "asleep" else 0.9) + TAU * float(i) / 5.0
				var at: Vector2 = Vector2(11.5 + cos(ang) * 13.0, 11.0 + sin(ang) * 6.0)
				var c: Color = Color("ff8a70") if i % 2 == 0 else tint[4]
				c.a = lit * (0.65 + 0.35 * sin(ang))
				v.draw_rect(Rect2(at.round(), Vector2(2, 1)), c)
				v.draw_rect(Rect2(at.round() + Vector2(float(i % 2), 1), Vector2.ONE), c)
		"violquib":
			# Rings of light fall from the bell, one at a time.
			for i: int in 2:
				var t: float = fposmod(time * 0.4 + float(i) * 0.5, 1.0)
				var half: float = roundf(2.0 + t * 5.0)
				var c: Color = tint[4]
				c.a = lit * (1.0 - t) * 0.8
				var y: float = 23.0 + roundf(t * 3.0)
				v.draw_rect(Rect2(12.0 - half, y, 2, 1), c)
				v.draw_rect(Rect2(10.0 + half, y, 2, 1), c)
		"thornquib":
			# The thorn tips glimmer in turn, so it is never quite dark.
			for i: int in TIPS.size():
				var c: Color = tint[4].lerp(Color.WHITE, 0.4)
				c.a = alpha * maxf(0.0, sin(time * 1.5 - float(i) * 0.8)) * (0.35 + 0.5 * v.glow)
				v.draw_rect(Rect2(TIPS[i], Vector2.ONE), c)
				v.draw_rect(Rect2(TIPS[i] + Vector2(-1, 0), Vector2(3, 1)), Color(c, c.a * 0.5))
				v.draw_rect(Rect2(TIPS[i] + Vector2(0, -1), Vector2(1, 3)), Color(c, c.a * 0.5))


## This form's own way to move in a reaction ("play", "eat_sun", "eat_moon", "wipe", "pet", "refuse"):
## [offset in grid cells, squash]. `p` runs from 0 to 1. Empty keeps the shared movement.
static func move(form: String, kind: String, p: float) -> Array:
	var eating: bool = kind.begins_with("eat")
	var chew: float = sin((p - 0.4) * 42.0) if p >= 0.4 else 0.0
	match form:
		"peonquib":
			if kind == "play":  # two leaps with a twirl in each
				var hop: float = absf(sin(p * TAU))
				var turn: float = absf(cos(p * TAU * 2.0))
				return [Vector2(roundf(sin(p * TAU) * 3.0), -hop * 5.0), Vector2(0.72 + 0.34 * turn, 1.0 + 0.06 * hop)]
			if eating:  # sways from side to side as it chews
				return [Vector2(roundf(sin(p * TAU * 2.0) * 1.4), 0.0), Vector2(1.0 + 0.05 * chew, 1.0 - 0.05 * chew)]
		"violquib":
			if kind == "play":  # one long glide, up and around
				return [Vector2(roundf(sin(p * TAU) * 4.0), -sin(p * PI) * 5.0), Vector2(1.0 - 0.06 * sin(p * PI), 1.0 + 0.08 * sin(p * PI))]
			if eating:  # drinks: stretches up to the drop, then a slow swallow
				var gulp: float = sin(p * PI) if p < 0.4 else 0.5 * absf(sin((p - 0.4) * 10.0))
				return [Vector2(0.0, -roundf(gulp * 1.6)), Vector2(1.0 - 0.05 * gulp, 1.0 + 0.07 * gulp)]
		"thornquib":
			if kind == "play":  # curls down, rolls across and pops up again
				var tuck: float = sin(p * PI)
				var pop: float = maxf(0.0, sin((p - 0.7) / 0.3 * PI)) if p > 0.7 else 0.0
				return [Vector2(roundf(sin(p * TAU) * 5.0), -pop * 4.0 - absf(sin(p * TAU * 2.0))), Vector2(1.0 + 0.10 * tuck, 1.0 - 0.18 * tuck + 0.20 * pop)]
			if eating:  # quick shy nibbles
				var nibble: float = sin(p * 70.0) if p >= 0.4 else 0.0
				return [Vector2(0.0, 0.0 if nibble < 0.3 else 1.0), Vector2(1.03, 0.97) if nibble > 0.0 else Vector2.ONE]
	return []


## How one pixel floats off when the pet leaves: `k` runs from 0 to 1, `h` is that pixel's own chance.
static func drift(form: String, k: float, h: float) -> Vector2:
	match form:
		"peonquib":  # petals spun upwards
			var ang: float = k * 5.0 + h * TAU
			return Vector2(cos(ang) - cos(h * TAU), (sin(ang) - sin(h * TAU)) * 0.4) * 5.0 * k + Vector2(0, -k * (5.0 + h * 7.0))
		"violquib":  # straight up, light as breath
			return Vector2(sin(k * 3.0 + h * 2.0) * 0.8 * k, -k * k * (10.0 + h * 10.0))
	# Dry petals on a low wind, all one way.
	return Vector2(k * (7.0 + h * 9.0), -sin(k * 3.0 + h) * 3.0 * k - k * 2.0)
