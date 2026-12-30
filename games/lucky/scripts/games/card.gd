class_name Card
extends RefCounted
## Draws a playing card on any canvas. Knights, queens and kings are quibs in costume.
## A card is a rank and a suit, such as "10H" or "KS". "" is one that lies face down.

const SHAPE := 1.4  # how much higher than wide
const FACES := {"J": "knight", "Q": "queen", "K": "king"}


static func draw(on: CanvasItem, text: String, box: Rect2, alpha := 1.0) -> void:
	var wide := box.size.x
	var style := UiTheme.box(Color("fdf8ee") if text != "" else Color("1c1742"), Color("1f1033"), Color.TRANSPARENT, 0)
	style.set_corner_radius_all(int(wide * 0.09))
	style.corner_detail = 3
	style.shadow_color = Color(0, 0, 0, 0.3)
	style.shadow_size = int(wide * 0.05)
	style.shadow_offset = Vector2(0, wide * 0.03)
	if alpha < 1.0:
		style.bg_color.a = alpha
		style.border_color.a = alpha
	var tint := Color(1, 1, 1, alpha)
	if text == "":
		on.draw_style_box(style, box)
		on.draw_texture_rect(Art.sprite("card_back"), box.grow(-wide * 0.03), false, tint)
		return
	var rank := text.left(-1)
	var suit := text.right(1)
	on.draw_style_box(style, box)
	var ink := Color(Art.INKS[suit], alpha)
	var px := int(wide * 0.34)
	on.draw_string(UiTheme.bold(), box.position + Vector2(wide * 0.07, wide * 0.36), rank, HORIZONTAL_ALIGNMENT_LEFT, wide * 0.6, px, ink)
	var small := wide * 0.24
	on.draw_texture_rect(Art.suit(suit), Rect2(box.position + Vector2(wide * 0.69, wide * 0.1), Vector2.ONE * small), false, tint)
	if FACES.has(rank):
		on.draw_rect(Rect2(box.position + Vector2(wide * 0.05, box.size.y * 0.42), Vector2(wide * 0.9, box.size.y * 0.54)), Color(Art.TINTS[suit], alpha))
		on.draw_texture_rect(Art.sprite(FACES[rank]), Rect2(box.position + Vector2(wide * 0.06, box.size.y - wide * 0.93), Vector2.ONE * wide * 0.88), false, tint)
	else:
		var big := wide * (0.68 if rank == "A" else 0.54)
		on.draw_texture_rect(Art.suit(suit), Rect2(box.position + Vector2((wide - big) / 2.0, box.size.y - big - wide * 0.12), Vector2.ONE * big), false, tint)
