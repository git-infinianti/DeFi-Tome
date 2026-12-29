class_name NeedBubble
extends Control
## A small thought bubble beside the pet that shows a low need.

func _init(need := "food") -> void:
	custom_minimum_size = Vector2(44, 40)
	mouse_filter = MOUSE_FILTER_IGNORE
	var i := UiTheme.icon(need, 24)
	i.position = Vector2(12, 8)
	i.size = Vector2(24, 24)
	add_child(i)


func _draw() -> void:
	var edge := UiTheme.WARN
	draw_style_box(UiTheme.box(UiTheme.PANEL_UP, edge, Color(edge, 0.18)), Rect2(4, 0, 40, 40))
	# Two stepping pixels point back at the pet.
	draw_rect(Rect2(-3, 26, 4, 4), edge)
	draw_rect(Rect2(-9, 32, 3, 3), edge)
