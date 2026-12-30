class_name Cabinet
extends PanelContainer
## One game on the floor: what stands in its window, its name and what it is about.

signal pressed


class Showcase extends Control:
	var sprites: Array = []
	var cards: Array = []
	var edge := UiTheme.GOLD

	func _init() -> void:
		custom_minimum_size.y = 74
		mouse_filter = MOUSE_FILTER_IGNORE

	func _draw() -> void:
		draw_style_box(UiTheme.box(UiTheme.INPUT, Color(edge, 0.5)), Rect2(Vector2.ZERO, size))
		var things := sprites if cards.is_empty() else cards
		var wide := minf(54.0, (size.x - 12.0) / maxi(1, things.size()))
		for i in things.size():
			var middle := Vector2(size.x / 2.0 + (i - (things.size() - 1) / 2.0) * wide, size.y / 2.0)
			if cards.is_empty():
				draw_texture_rect(Art.sprite(things[i]), Rect2(middle - Vector2.ONE * wide / 2.0, Vector2.ONE * wide), false)
			else:
				Card.draw(self, things[i], Rect2(middle - Vector2(21, 29.4), Vector2(42, 58.8)))


func _init(game: Dictionary) -> void:
	add_theme_stylebox_override("panel", StyleBoxEmpty.new())
	size_flags_horizontal = SIZE_EXPAND_FILL
	size_flags_vertical = SIZE_FILL
	mouse_filter = MOUSE_FILTER_PASS
	var button := UiTheme.button("", "Cabinet", pressed.emit)
	button.set_meta("place", game.id)
	add_child(button)
	var body := UiTheme.column(4)
	var window := Showcase.new()
	window.sprites = game.sprites
	window.cards = game.cards
	window.edge = UiTheme.KINDS[game.kind]
	body.add_child(window)
	body.add_child(UiTheme.title(game.name, 15))
	var about := UiTheme.label(game.tagline, 12, UiTheme.MUTED)
	body.add_child(about)
	var foot := UiTheme.label(_state(game), 12, UiTheme.KINDS[game.kind])
	foot.size_flags_vertical = SIZE_EXPAND | SIZE_SHRINK_END
	body.add_child(foot)
	add_child(UiTheme.margin(body, 8, 8))


static func _state(game: Dictionary) -> String:
	if game.machine != null:
		var pool := "Pool: %s %s" % [Money.text(game.pool), game.pays]
		return pool + ("\nPaused" if Money.to_sats(game.highest) <= 0 else "")
	return "The bank is too low now" if Money.to_sats(game.highest) <= 0 else "Bets up to " + Money.text(game.highest)
