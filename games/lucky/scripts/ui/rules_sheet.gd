class_name RulesSheet
extends UiSheet
## How a game is played, what pays and how often. All of it comes from the site, as on the page with the odds.


static func of(game: Dictionary) -> RulesSheet:
	var sheet := RulesSheet.new(game.name)
	sheet._fill(game)
	return sheet


func _fill(game: Dictionary) -> void:
	for text: String in game.how:
		body.add_child(UiTheme.label(text))
	body.add_child(UiTheme.title(game.returned + ".", UiTheme.BODY, UiTheme.GOLD))
	body.add_child(UiTheme.label("In any single evening you can lose all you bet.", UiTheme.SMALL, UiTheme.MUTED))
	if game.machine != null:
		var pool := "Every prize comes out of the machine's own pool, which holds %s %s now. When the pool can't pay the biggest win any more, the machine closes by itself." % [Money.text(game.pool), game.pays]
		body.add_child(UiTheme.label(pool, UiTheme.SMALL, UiTheme.MUTED))
		if Money.to_sats(Casino.floor.jackpot) > 0:
			body.add_child(UiTheme.label("The jackpot belongs to all slot machines together. Each chip you bet is 1 chance in %s to win all of it, on top of what the round pays." % Money.thousands(int(Casino.floor.jackpot_odds)), UiTheme.SMALL, UiTheme.MUTED))
	for table: Dictionary in game.tables:
		body.add_child(UiTheme.title(table.title, UiTheme.BODY))
		body.add_child(_table(table, _pictures(game)))
	if game.rules.get("lines"):
		body.add_child(UiTheme.title("The lines", UiTheme.BODY))
		body.add_child(LineList.new(game.rules.lines))


## The sprites of a slot machine by the names of its symbols.
func _pictures(game: Dictionary) -> Dictionary:
	var found := {}
	for letter: String in game.rules.get("symbols", {}):
		found[game.rules.symbols[letter].name] = game.rules.art[letter]
	return found


func _table(table: Dictionary, pictures: Dictionary) -> Control:
	var grid := GridContainer.new()
	grid.columns = maxi(1, table.headings.size())
	grid.add_theme_constant_override("h_separation", 10)
	grid.add_theme_constant_override("v_separation", 5)
	grid.size_flags_horizontal = SIZE_EXPAND_FILL
	for heading: String in table.headings:
		grid.add_child(UiTheme.label(heading, 12, UiTheme.MUTED))
	for row: Array in table.rows:
		for i in row.size():
			var cell := UiTheme.label(row[i], UiTheme.SMALL)
			cell.size_flags_vertical = SIZE_SHRINK_CENTER
			if i == 0 and pictures.has(row[i]):
				var both := UiTheme.row(5)
				both.size_flags_horizontal = SIZE_EXPAND_FILL
				both.add_child(UiTheme.sprite(pictures[row[i]], 24))
				both.add_child(cell)
				grid.add_child(both)
			else:
				grid.add_child(cell)
	return grid


## A small drawing of every line.
class LineList extends Control:
	const WIDE := 60.0
	const HIGH := 34.0
	var lines: Array

	func _init(all: Array) -> void:
		lines = all
		mouse_filter = MOUSE_FILTER_IGNORE
		resized.connect(func() -> void: custom_minimum_size.y = ceilf(lines.size() / float(_across())) * HIGH)
		custom_minimum_size.y = ceilf(lines.size() / 5.0) * HIGH

	func _across() -> int:
		return maxi(1, int(size.x / WIDE))

	func _draw() -> void:
		for i in lines.size():
			@warning_ignore("integer_division")
			var at := Vector2(i % _across() * WIDE + 14.0, i / _across() * HIGH)
			draw_string(get_theme_default_font(), at + Vector2(-14, 17), str(i + 1), HORIZONTAL_ALIGNMENT_LEFT, -1, 10, UiTheme.MUTED)
			for reel in lines[i].size():
				for row in 3:
					draw_rect(Rect2(at + Vector2(reel, row) * 8.0, Vector2(7, 7)), UiTheme.GOLD if row == int(lines[i][reel]) else UiTheme.INPUT)
