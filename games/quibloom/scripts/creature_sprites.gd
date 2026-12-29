class_name CreatureSprites extends RefCounted
## Pixel maps and palettes for every form. Each body is a 24x24 grid, one letter per pixel.
## o/n rim (lit/shaded), w highlight, l light, b base, d shade, f/g limbs, other letters are accents.

## The babies that can come out of an egg.
const BABIES: Array[String] = ["minquib", "fernquib", "rosquib", "rillquib"]

## Each baby's own grown forms live in their own file.
static var LINES: Dictionary = {"fernquib": FernLine, "rosquib": RoseLine, "rillquib": RillLine}
static var BODY: Dictionary = _gather(OWN_BODY, FernLine.BODY, RoseLine.BODY, RillLine.BODY)
static var PALETTE: Dictionary = _gather(OWN_PALETTE, FernLine.PALETTE, RoseLine.PALETTE, RillLine.PALETTE)
static var TINT: Dictionary = _gather(OWN_TINT, FernLine.TINT, RoseLine.TINT, RillLine.TINT)
static var FACE: Dictionary = _gather(OWN_FACE, FernLine.FACE, RoseLine.FACE, RillLine.FACE)


static func _gather(own: Dictionary, a: Dictionary, b: Dictionary, c: Dictionary) -> Dictionary:
	var all := own.duplicate()
	for more: Dictionary in [a, b, c]:
		all.merge(more)
	return all


## The file that a grown form is described in, or null for the forms described here.
static func line_of(form: String) -> Variant:
	for line: Variant in LINES.values():
		if form in line.BODY:
			return line
	return null


const OWN_BODY: Dictionary = {
	"egg": [
		"........................",
		"........................",
		"..........oooo..........",
		"........oolllloo........",
		".......ollllllbbo.......",
		"......ollllDlbbbbo......",
		".....olwwwllbbbLbbo.....",
		".....olwlllbbbLwLbn.....",
		"....olwlllbbbbbLbbbn....",
		"....ollblSbbbbbbbbbn....",
		"...ollblSwSbbbbbbbbbn...",
		"...olblbbSbbbbbbbbSdn...",
		"...obbLbbbbbbDbbbbddn...",
		"...obbbbbbbbbbbbbdddn...",
		"...obbbbbbLbbbdDddddn...",
		"...obbbbbbbbbdDwDdddn...",
		"...obbbLbbbbdbdDddddn...",
		"...obbbbbbbdddddddddn...",
		"....obbbbbddSddddddn....",
		".....nbbbdddddddddn.....",
		"......nnddddddddnn......",
		"........nnnnnnnn........",
		"........................",
		"........................",
	],
	"minquib": [
		"........................",
		"........................",
		"........................",
		"........................",
		"........................",
		"........................",
		"........................",
		"........................",
		"........................",
		".........oooooo.........",
		".......oolllllboo.......",
		"......owwllllbbbbo......",
		".....olwllbbbbbbbbn.....",
		"....ollllbbbbbbbbbbn....",
		"....olblbbbbbbbbbbdn....",
		"....obbbbbbbbbbbbddn....",
		"....obbbbbbbbbdbdddn....",
		"....obbbbbbbbddddddn....",
		"....obbbbbdbdddddddn....",
		".....nbbbdllllddddn.....",
		"......nbdnnnnnnddn......",
		"......ggg......ggg......",
		"........................",
		"........................",
	],
	"fernquib": [
		"................GGG.....",
		"....GGG.......GGHHG.....",
		"...GHHHG.....GHHHG......",
		"....GHHHG....GHHG.......",
		".....GGHHG..GGG.........",
		"........GGGG............",
		"...........GG...........",
		"...........GG...........",
		"..........oooo..........",
		".........ollllo.........",
		"........ollblbbo........",
		".......owwbbbbbbo.......",
		"......olwbbbbbbbbo......",
		".....oblbbbbbbbbbbn.....",
		".....obbbbbbbbbdbdn.....",
		"....obbbbbbbbbdddddn....",
		"....obbbbbbbbddddddn....",
		"....obbbbbdbdddddddn....",
		"....obbbbddddddddddn....",
		".....obbdlllllldddn.....",
		"......nnnnnnnnnnnn......",
		"......ggg......ggg......",
		"........................",
		"........................",
	],
	"rosquib": [
		"........................",
		"........................",
		"........................",
		"..........PPPP..........",
		".........PQQQQP.........",
		"........PQPPPPQP........",
		"........PQPQQPQP........",
		"....PPPPPQQPPQQPPPPP....",
		"...PQQQPoPPPPPPoPQQQP...",
		"..PQQQPlwwllbbbbbPQQQP..",
		".PQQQPlwlllbbbbbbbPQQQP.",
		".PQQQPllblbbbbbbbbPQQQP.",
		".PQQPllblbbbbbbbbdbPQQP.",
		".PQQPlbbbbbbbbbbdbdPQQP.",
		".PQPobbbbbbbbbbddddnPQP.",
		"..P.obbbbbbbbbdddddn.P..",
		"....obbbbbbbbddddddn....",
		"....obbbbbdbdddddddn....",
		".....obbbdddddddddn.....",
		".....oobdllllllddnn.....",
		".......nnnnnnnnnn.......",
		"......ggg......ggg......",
		"........................",
		"........................",
	],
	"rillquib": [
		"........................",
		"........................",
		"........................",
		"............FFFF........",
		"..........FFEEEFF.......",
		".........FEEFFFEF.......",
		".........FEF..FEF.......",
		".........FEEF.FF........",
		".........FEEEF..........",
		".........FEEEEF.........",
		".........FEEEEEF........",
		".......oolllllboo.......",
		".....oowwllbbbbbboo.....",
		"F...olwlblbbbbbbbbbo...F",
		"FF.olblbbbbbbbbbbbbdn.FF",
		"FEolbbbbbbbbbbbbdbdddnEF",
		"FFobbbbbbbbbbbbddddddnFF",
		"..obbbbbbbbbdddddddddn..",
		"..obbbbbbdbddddddddddn..",
		"...oobdblllllllldddnn...",
		".....nnnnnnnnnnnnnn.....",
		".....gggg......gggg.....",
		"........................",
		"........................",
	],
	"solquib": [
		"........................",
		"........................",
		"........................",
		"........................",
		".........oooooo.........",
		"......ooollllllooo......",
		".....owwwlllllbbbbo.....",
		"....olwllllblbbbbbbo....",
		"...ollllllbbbbbbbbbbn...",
		"...olllllbbbbbbbbbbbn...",
		"...ollllbbbbbbbbbbbbn...",
		"fg.olblbbbbbbbbbbbbdn.fg",
		"gfflbbbbbbbbbbbbbbdddffg",
		".ggbbbbbbbbbbbbdbddddgg.",
		"...obbbbbbbbbbddddddn...",
		"...obbbbbbbbbdddddddn...",
		"...obbbbbbllllddddddn...",
		"....nbbbbllllllddddn....",
		"....nbbbddlllldddddn....",
		".....nbddnnnnnndddn.....",
		".....fffg......fffg.....",
		".....gggg......gggg.....",
		"........................",
		"........................",
	],
	"lunquib": [
		".............ooo........",
		"...........oololo.......",
		"..........ollo.ooo......",
		"..........olo....o......",
		".........ollo...........",
		"........olllloo.........",
		".......ollllmmboo.......",
		"......ollllmlblbbo......",
		".....olwwllmblbbbbo.....",
		"....ollwlllbmmbbbbbn....",
		"....olllllbbbbbbbbbn....",
		"....ollllbbbbbbbbbbn....",
		".fg.olllbbbbbbbbbbbn.fg.",
		"gffflllbbbbbbbbbbbbdfffg",
		".ggfolbbbbbbbbbbbbdnfgg.",
		"...g.obbbbbbbbbbbdn.g...",
		".....obbbbbbbbbbddn.....",
		"......obbbbbbdbddn......",
		".......obbbbdbddn.......",
		"........nbbdbddn........",
		".........ndddnn.........",
		".........ndnn...........",
		"........nnn.............",
		".......nn...............",
	],
	"dusquib": [
		"........................",
		"........................",
		"...aa..............aa...",
		"..a..a............a..a..",
		".tt...a..........a...tt.",
		".tt....a.oooooo.a....tt.",
		".......oolllllboo.......",
		"......olwwlllbbbbo......",
		".....ollwlblbbbbbbn.....",
		".....olllbbbbbbbbbn.....",
		".....ollbbbbbbbbbbn.....",
		".....olbbbbbbbbbbdn.....",
		".....obbbbbbbbbbddn.....",
		".....obbbbbbbdbdddn.....",
		".....obbbbbbddddddn.....",
		"....Kbbbbbbddddddddj....",
		"...KkKKbbbdddddddKKkj...",
		"..KkKkkKKddqqddKKkkkkj..",
		"..kkkkkkkKqttqKkkkkkkj..",
		".KkkkkkkkKqtTqkkkkkkKkj.",
		".kkkjkKkkjkqqkjkkKkjkkj.",
		".jkj.jkkj.jjjj.jkkj.jkj.",
		"..j...jj........jj...j..",
		"........................",
	],
}

const OWN_PALETTE: Dictionary = {
	"egg": {"o": "8f97d8", "n": "3d3f7c", "w": "ffffff", "l": "8088cf", "b": "6167b3", "d": "4b4f96",
		"S": "ffc46b", "L": "86dcff", "D": "c79bff"},
	"minquib": {"o": "ffe3a0", "n": "e09a6c", "w": "ffffff", "l": "fffbe6", "b": "fff0bd", "d": "ffd593",
		"f": "ffd593", "g": "e09a6c"},
	"fernquib": {"o": "c9f2a0", "n": "4f9a72", "w": "ffffff", "l": "f3ffdc", "b": "c4eea2", "d": "86cf8c", "f": "86cf8c", "g": "4f9a72", "G": "3f9e6a", "H": "7fdc7f"},
	"rosquib": {"o": "ffc4d0", "n": "c2598c", "w": "ffffff", "l": "fff0f2", "b": "ffcbd6", "d": "f99bb8", "f": "f99bb8", "g": "c2598c", "P": "d8588a", "Q": "ff8fb0"},
	"rillquib": {"o": "a6f5e4", "n": "2b8f9e", "w": "ffffff", "l": "e6fff8", "b": "9aeedd", "d": "56cdc9", "f": "56cdc9", "g": "2b8f9e", "F": "2f9fb0", "E": "7fe6e6"},
	"solquib": {"o": "ffc64d", "n": "d9552e", "w": "ffffff", "l": "ffe88a", "b": "ffc94a", "d": "ff9d3c",
		"f": "ff9d3c", "g": "d9552e"},
	"lunquib": {"o": "a9ecff", "n": "3f78cf", "w": "ffffff", "l": "dcfaff", "b": "a5e2fb", "d": "74b7ef",
		"f": "bdf1ff", "g": "5b97e0", "m": "4f8fe0"},
	"dusquib": {"o": "b99aea", "n": "5a3d96", "w": "f3e8ff", "l": "c3a6f0", "b": "9f7fda", "d": "7f5fbd",
		"k": "4d3787", "K": "6a50a8", "j": "35265f", "a": "7f5fbd", "t": "ffd9f0", "T": "ffffff", "q": "b07ad0"},
}

## Halo tint, eye colour, glow at the bottom of the eye, cheeks, spark colour.
const OWN_TINT: Dictionary = {
	"egg": ["8fa0ff", "1c1838", "6f7cff", "ffffff", "cfd6ff"],
	"minquib": ["ffdf9a", "3a2438", "c9785a", "ffab8f", "fff3c4"],
	"fernquib": ["a9ec8a", "1d3a2c", "4fa86a", "f7b98a", "e4ffc2"],
	"rosquib": ["ff9fc0", "431a33", "d8588a", "ff7fa6", "ffdbe6"],
	"rillquib": ["6fe6d8", "0f3340", "2f9fb0", "8fc4ff", "d2fff6"],
	"solquib": ["ffa63d", "44181c", "d9602e", "ff7f4f", "ffe07a"],
	"lunquib": ["6cc3ff", "14264f", "4a8fe8", "9fb4ff", "cdf5ff"],
	"dusquib": ["9a6cf0", "1d1238", "a56cf0", "d182d8", "e3c4ff"],
}

## Where the face sits: left eye, right eye, mouth (4 wide), cheeks (left, right).
const OWN_FACE: Dictionary = {
	"minquib": [Vector2i(6, 12), Vector2i(14, 12), Vector2i(10, 17), Vector2i(5, 18), Vector2i(17, 18)],
	"fernquib": [Vector2i(6, 13), Vector2i(14, 13), Vector2i(10, 17), Vector2i(5, 18), Vector2i(17, 18)],
	"rosquib": [Vector2i(6, 11), Vector2i(14, 11), Vector2i(10, 16), Vector2i(5, 17), Vector2i(17, 17)],
	"rillquib": [Vector2i(5, 13), Vector2i(15, 13), Vector2i(10, 17), Vector2i(4, 18), Vector2i(18, 18)],
	"solquib": [Vector2i(6, 9), Vector2i(14, 9), Vector2i(10, 14), Vector2i(4, 14), Vector2i(18, 14)],
	"lunquib": [Vector2i(6, 11), Vector2i(14, 11), Vector2i(10, 16), Vector2i(5, 15), Vector2i(17, 15)],
	"dusquib": [Vector2i(6, 9), Vector2i(13, 9), Vector2i(10, 14), Vector2i(6, 14), Vector2i(16, 14)],
}

## k eye colour, w shine, i glow. Left eye; the right eye mirrors shapes marked in MIRROR.
const EYES: Dictionary = {
	"open": [".kk.", "kwwk", "kwkk", "kiik", ".kk."],
	"calm": ["....", "kkkk", "kwkk", "kiik", ".kk."],
	"wide": [".kkk.", "kwwkk", "kwwkk", "kkiik", ".kkk."],
	"sad": ["....", "..kk", "kkwk", "kiik", ".kk."],
	"blink": ["....", "....", "....", "kkkk", "...."],
	"happy": [".kk.", "k..k", "k..k", "....", "...."],
	"asleep": ["....", "....", "k..k", ".kk.", "...."],
	"tight": ["....", "k...", ".kk.", "k...", "...."],
}
const MIRROR: Array[String] = ["sad", "tight"]

const MOUTHS: Dictionary = {
	"smile": ["k..k", ".kk."],
	"grin": ["kkkk", "kppk", ".kk."],
	"small": ["....", ".kk."],
	"frown": ["....", ".kk.", "k..k"],
	"open": [".kk.", "kppk", "kppk", ".kk."],
	"tiny": ["....", ".pp."],
	"wavy": ["....", "k.k.", ".k.k"],
}

## Crack pixels on the egg, in the order they appear.
const CRACKS: Array[Vector2i] = [
	Vector2i(12, 13), Vector2i(13, 12), Vector2i(11, 12), Vector2i(14, 11), Vector2i(10, 11), Vector2i(15, 10),
	Vector2i(9, 10), Vector2i(12, 14), Vector2i(16, 11), Vector2i(8, 11), Vector2i(17, 12), Vector2i(7, 12),
	Vector2i(11, 15), Vector2i(15, 9), Vector2i(6, 13), Vector2i(18, 11), Vector2i(5, 12), Vector2i(16, 8),
	Vector2i(11, 16), Vector2i(19, 10), Vector2i(4, 11), Vector2i(16, 7), Vector2i(12, 17), Vector2i(20, 11),
	Vector2i(3, 10), Vector2i(15, 6), Vector2i(12, 18),
]

const HEART: Array[String] = ["rr.rr", "rrrrr", ".rrr.", "..r.."]
const ZED: Array[String] = ["rrrr", "..r.", ".r..", "rrrr"]
