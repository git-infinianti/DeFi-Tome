class_name GameView
extends Control
## The picture of one game. The table around it (scripts/ui/table.gd) has the chips, the bets and the way to the site.
## A round comes from the site as it is described in Tome/Lucky/api.py; `view` in it is what the game shows.

## The player tapped a move in the picture itself, such as a leaf.
signal moved(move: Variant)
## A button to hurry with, for while something is shown. "" takes it away.
signal offered(label: String, action: Callable)

var rules := {}
## The bet on the table in hundred-millionths, and what a win of one chip pays.
var bet := 0
var rate := 1.0
## No taps on the picture while the site is asked or something moves.
var locked := true


func _init() -> void:
	mouse_filter = MOUSE_FILTER_PASS
	size_flags_horizontal = SIZE_EXPAND_FILL
	size_flags_vertical = SIZE_EXPAND_FILL
	custom_minimum_size.y = 200
	resized.connect(queue_redraw)


func start_label() -> String:
	return "Play"


## The table before a round.
func idle(_choice: String) -> void:
	pass


## The bet is on its way.
func pending() -> void:
	pass


## A round as far as it went. is_new: with movement. Returns when all of it can be seen.
func show_round(_round: Dictionary, _is_new: bool) -> void:
	pass


## What to say while the player has to choose.
func prompt(_round: Dictionary) -> String:
	return ""


## [{label, move, is_main, needs, note}]. needs: bets that have to be added.
func moves(_round: Dictionary) -> Array[Dictionary]:
	return []


## A short sentence before the one about the money.
func verdict(_round: Dictionary) -> String:
	return ""


## More about the result, or null.
func details(_round: Dictionary) -> Control:
	return null


## What a good player would do, or "".
func advice(_round: Dictionary) -> String:
	return ""


## A multiple of the bet, as an amount to read.
func money(multiple: float) -> String:
	return Money.show(Money.times(multiple, bet, rate))


# Drawing that several games need.

func write(text: String, middle: Vector2, px: int, color: Color, is_bold := false, wide := -1.0) -> void:
	var font := UiTheme.bold() if is_bold else get_theme_default_font()
	var length := font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, px).x
	if wide > 0.0 and length > wide:
		px = maxi(7, floori(px * wide / length))
		length = font.get_string_size(text, HORIZONTAL_ALIGNMENT_LEFT, -1, px).x
	draw_string(font, middle + Vector2(-length / 2.0, px * 0.36), text, HORIZONTAL_ALIGNMENT_LEFT, -1, px, color)


func stamp(sprite: String, middle: Vector2, px: float, tint := Color.WHITE) -> void:
	draw_texture_rect(Art.sprite(sprite), Rect2(middle - Vector2.ONE * px / 2.0, Vector2.ONE * px), false, tint)


## How bright a prize is drawn. One that pays less than the bet stays dim.
static func prize_color(pays: float) -> Color:
	if pays >= 10.0:
		return Color("c8902a")
	if pays >= 3.0:
		return Color("a4447a")
	if pays > 1.0:
		return Color("1f6f73")
	return Color("3a2d63") if pays > 0.0 else Color("1d1535")


static func count(number: int, one: String, many: String) -> String:
	return one if number == 1 else many % number
