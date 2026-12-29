class_name NeedIcon extends Control
## Small pixel icon on a 9x9 grid, lit from the top left, in shades of one colour:
## "o" full colour, "*" lit, "w" white, "-" shaded, "+" see-through.

const ICONS: Dictionary = {
	"food": ["....*....", "...o*....", "...ooo...", "..o*ooo..", ".o**oooo.", ".o*oooo-.", ".ooooo--.", "..ooo--..", "...---..."],
	"joy": [".........", "..oo.oo..", ".o**ooo-.", ".o*oooo-.", ".ooooo--.", "..ooo--..", "...o--...", "....-....", "........."],
	"clean": ["......*..", ".....***.", "..*...*..", "..o......", ".o*o.....", "o*ooo..+.", ".ooo..+++", "..o....+.", "..-......"],
	"rest": ["...o*....", "..o*.....", ".oo*.....", ".oo......", ".oo......", ".ooo....-", "..ooooo-.", "...---...", "........."],
	"sun": ["....o....", ".o.....o.", "...*oo...", "..**ooo..", "o.*ooo-.o", "..ooo--..", "...o--...", ".o.....o.", "....o...."],
	"moon": ["..*o.....", ".*oo..+..", "*oo..+*+.", "*oo...+..", "ooo......", "oooo....-", ".oooo.oo-", "..oooo--.", "....--..."],
	"light": ["...ooo...", "..o**oo..", ".o**ooo-.", ".o*oooo-.", ".ooooo--.", "..ooo--..", "...ooo...", "...+++...", "....+...."],
	"play": ["....*....", "....*....", "...o*o...", "..oo*oo..", "*******oo", "..oo*o-..", "...o*-...", "....o....", "....-...."],
	"spark": [".........", "....*....", "....*....", "...o*o...", ".***w**o.", "...o*-...", "....o....", "....-....", "........."],
	"sun_drop": [".........", "....o....", "...oo....", "...*oo...", "..**oo...", "..*ooo-..", "..ooo--..", "...---...", "........."],
	"moon_drop": [".........", "....o....", "...oo....", "...*oo...", "..*+oo...", "..*++o-..", "..oo+--..", "...---...", "........."],
	"cloth": [".........", ".*****oo.", ".*ooooo-.", ".o+o+oo-.", ".ooooooo-", ".o+o+oo-.", ".oooooo-.", ".-.-.-.-.", "........."],
	"big_sun": ["....o....", "...*oo...", "..**ooo..", ".**ooooo.", ".*oo+ooo-", "o*o+++oo-", "oooo+oo--", ".oooo---.", "..-----.."],
	"big_moon": ["....o....", "...*oo...", "..**ooo..", ".**o++oo.", ".*o+oooo-", "o*o+oo+o-", "oooo++o--", ".oooo---.", "..-----.."],
	"soft_brush": ["......*o.", ".....*oo.", ".....oo-.", "....oo-..", "..+-o-...", ".+*+-....", "+*+++....", "+++++....", ".+.+....."],
	"spark_net": ["...***...", ".*+.+.oo.", "*.+.+.+.o", "*+++++++o", "o.+.+.+.-", ".o+.+.--.", "...o--...", "....o....", "....-...."],
	"skip_hour": [".........", "...*.....", "...**....", "...*oo...", "...oooo..", "...oo-...", "...o-....", "...-.....", "........."],
	"skip_six": [".........", ".*...*...", ".**..**..", ".*oo.*oo.", ".oooooooo", ".oo-.oo-.", ".o-..o-..", ".-...-...", "........."],
	"skip_day": [".........", "*..*...*o", "**.**..*o", "*oo*oo.oo", "oooooo.oo", "oo-oo-.o-", "o-.o-..o-", "-..-...--", "........."],
	"night_timer": ["..***oo..", ".*+++++o.", "*+++*+++o", "*+++*+++o", "o+++*oo+o", "o+++++++-", "o+++++++-", ".o+++++-.", "..oo---.."],
}

@export var need: String = "food": set = _set_need
@export var color: Color = Color.WHITE: set = _set_color


func _init() -> void:
	custom_minimum_size = Vector2(27, 27)
	mouse_filter = Control.MOUSE_FILTER_IGNORE


func _set_need(v: String) -> void:
	need = v
	queue_redraw()


func _set_color(v: Color) -> void:
	color = v
	queue_redraw()


func _draw() -> void:
	if not ICONS.has(need):
		return
	var rows: Array = ICONS[need]
	var px: float = maxf(1.0, floorf(minf(size.x, size.y) / 9.0 * 2.0) * 0.5)
	var at: Vector2 = ((size - Vector2.ONE * px * 9.0) * 0.5).round()
	var shades: Dictionary = {
		"o": color, "*": color.lerp(Color(1, 1, 1, color.a), 0.55), "w": Color(1, 1, 1, color.a),
		"-": Color(color.darkened(0.32), color.a), "+": Color(color, color.a * 0.45),
	}
	for y: int in 9:
		var row: String = rows[y]
		for x: int in 9:
			if row[x] != ".":
				draw_rect(Rect2(at + Vector2(x, y) * px, Vector2(px, px)), shades[row[x]])
