class_name SlotsView
extends GameView
## The slot machines. The reels turn past their real symbols, in their real order, and stop where the site said.

const ROWS := 3
const PASSING := 14
const COLORS: Array[Color] = [Color("ffd36b"), Color("ff8fb8"), Color("6fe0d0"), Color("b79bff"), Color("ff9d5c"), Color("a6e36f")]
const SIGN := 34.0
const FRAME := 10.0

var _reels: Array[Reel] = []
var _lines := Control.new()
var _sign := ""
var _lit: Array = []  # the wins whose lines are drawn: [win, colour]


## One reel behind its window. `letters` go down from the top; `at` is how many of them are above the window.
class Reel extends Control:
	var art := {}
	var letters: Array = []
	var at := 0.0: set = _set_at
	var spinning := false
	var lit: Array[int] = []
	var has_wins := false
	var glow := 0.0

	func _init() -> void:
		clip_contents = true
		mouse_filter = MOUSE_FILTER_IGNORE

	func _set_at(value: float) -> void:
		at = value
		queue_redraw()

	func _process(delta: float) -> void:
		if spinning:
			at = fposmod(at - delta * 26.0, letters.size() - ROWS)
		elif not lit.is_empty() and not Motion.calm:
			glow += delta * 4.0
			queue_redraw()

	func _draw() -> void:
		draw_rect(Rect2(Vector2.ZERO, size), Color("f4ecff"))
		draw_rect(Rect2(0, 0, size.x, size.y * 0.16), Color(0.25, 0.15, 0.4, 0.22))
		draw_rect(Rect2(0, size.y * 0.84, size.x, size.y * 0.16), Color(0.25, 0.15, 0.4, 0.22))
		var high := size.y / ROWS
		for i in letters.size():
			var y := (i - at) * high
			if y <= -high or y >= size.y:
				continue
			var middle := Vector2(size.x / 2.0, y + high / 2.0)
			var px := minf(size.x, high) * 0.8
			var is_lit := not spinning and i in lit
			if letters[i] == "W":
				draw_rect(Rect2(2, y + 2, size.x - 4, high - 4), Color("ffe6a6"))
			if is_lit:
				draw_rect(Rect2(2, y + 2, size.x - 4, high - 4), Color("ffd36b", 0.75))
				px *= 1.08 + 0.05 * sin(glow)
			var tint := Color.WHITE if is_lit or not has_wins or spinning else Color(1, 1, 1, 0.35)
			draw_texture_rect(Art.sprite(art[letters[i]]), Rect2(middle - Vector2.ONE * px / 2.0, Vector2.ONE * px), false, tint)
			draw_line(Vector2(0, y), Vector2(size.x, y), Color(0.3, 0.2, 0.5, 0.18))


func _ready() -> void:
	for number in rules.reels.size():
		var reel := Reel.new()
		reel.art = rules.art
		_reels.append(reel)
		add_child(reel)
	_lines.mouse_filter = MOUSE_FILTER_IGNORE
	_lines.draw.connect(_draw_lines)
	add_child(_lines)
	resized.connect(_place)
	_place()
	# Somewhere on the reels, until the first round.
	var grid := []
	for number in _reels.size():
		var column := []
		for row in ROWS:
			column.append(_symbol_at(number, number * 7 + 3 + row))
		grid.append(column)
	_put(grid)


func start_label() -> String:
	return "Spin"


func idle(_choice: String) -> void:
	_sign = _usual()
	if not _reels.is_empty() and _reels[0].spinning:
		return
	_light([])
	queue_redraw()


func pending() -> void:
	if Motion.is_off():
		return
	for number in _reels.size():
		var letters := []
		for place in PASSING:
			letters.append(_symbol_at(number, place))
		letters.append_array(letters.slice(0, ROWS))
		var reel := _reels[number]
		reel.lit.clear()
		reel.has_wins = false
		reel.letters = letters
		reel.spinning = true


func show_round(round: Dictionary, is_new: bool) -> void:
	var spins := _spins(round)
	if not is_new or Motion.is_off():
		_put(spins[0].grid)
		_light(spins[0].wins, spins[0])
		_say(spins[0].label)
		return
	await _turn(spins[0], 0.65, 0.2)
	if spins.size() == 1:
		return
	Sfx.play("turn")
	offered.emit("Show all free spins", Motion.skip)
	await Motion.wait(self, 0.9)
	for spin: Dictionary in spins.slice(1):
		await _turn(spin, 0.34, 0.05)
		await Motion.wait(self, 0.45 if _total(spin) > 0.0 else 0.1)


func verdict(round: Dictionary) -> String:
	var free: int = round.view.free.size()
	return "%d × %s gave you %d free spins." % [int(round.view.scatters), _name("S"), free] if free else ""


func details(round: Dictionary) -> Control:
	var spins := _spins(round)
	var box := UiTheme.column(6)
	if round.view.is_capped:
		box.add_child(UiTheme.label("This round reached the most it can pay, %s times the bet." % Money.thousands(int(rules.most_paid)), UiTheme.SMALL, UiTheme.MUTED, true))
	var list := UiTheme.column(6)
	if spins.size() > 1:
		var tabs := HFlowContainer.new()
		tabs.add_theme_constant_override("h_separation", 6)
		tabs.add_theme_constant_override("v_separation", 6)
		for place in spins.size():
			var total := _total(spins[place])
			var button := UiTheme.button("%s: %s" % [spins[place].name, money(total)], "Quiet")
			button.pressed.connect(func() -> void:
				if not locked:
					_look_at(spins[place], list, tabs, button))
			tabs.add_child(button)
		box.add_child(tabs)
		_look_at(spins[-1], list, tabs, tabs.get_child(-1))
	else:
		_list_wins(spins[0], list)
	box.add_child(list)
	return box


func _look_at(spin: Dictionary, list: Control, tabs: Control, chosen: Button) -> void:
	_put(spin.grid)
	_say(spin.label)
	_light(spin.wins, spin)
	_list_wins(spin, list)
	for one: Button in tabs.get_children():
		one.theme_type_variation = &"Chosen" if one == chosen else &"Quiet"


func _list_wins(spin: Dictionary, list: Control) -> void:
	UiTheme.clear(list)
	for win: Dictionary in spin.wins:
		var where := "line %d" % int(win.line) if win.get("line") else count(int(win.ways), "1 way", "%d ways")
		list.add_child(_win_row(win.symbol, "%d × %s, %s" % [int(win.count), _name(win.symbol), where], win.pays, _light.bind([win], spin)))
	var pays := _scatter_pays(spin)
	if pays > 0.0:
		list.add_child(_win_row("S", "%d × %s, anywhere" % [int(spin.scatters), _name("S")], pays * spin.times, _light.bind(spin.wins, spin)))


func _win_row(symbol: String, text: String, pays: float, action: Callable) -> Control:
	var frame := PanelContainer.new()
	frame.add_theme_stylebox_override("panel", StyleBoxEmpty.new())
	frame.add_child(UiTheme.button("", "Quiet", func() -> void:
		if not locked:
			action.call()))
	var row := UiTheme.row()
	row.add_child(UiTheme.sprite(rules.art[symbol], 28))
	var what := UiTheme.label(text, UiTheme.SMALL)
	what.size_flags_vertical = SIZE_SHRINK_CENTER
	row.add_child(what)
	var won := UiTheme.word(money(pays), UiTheme.BODY, UiTheme.GOLD, true)
	won.size_flags_vertical = SIZE_SHRINK_CENTER
	row.add_child(won)
	frame.add_child(UiTheme.margin(row, 10))
	return frame


# ---------- Spins ----------

## The paid spin and every free one after it.
func _spins(round: Dictionary) -> Array[Dictionary]:
	var first: Dictionary = round.view.duplicate()
	first.merge({"times": 1.0, "name": "First spin", "label": _usual()}, true)
	var spins: Array[Dictionary] = [first]
	var free: Array = round.view.free
	for place in free.size():
		var spin: Dictionary = free[place].duplicate()
		spin.merge({"times": float(rules.free_times), "name": "Free %d" % (place + 1),
			"label": "Free spin %d of %d, wins count %d times" % [place + 1, free.size(), int(rules.free_times)]}, true)
		spins.append(spin)
	return spins


func _scatter_pays(spin: Dictionary) -> float:
	var pays: Variant = rules.get("scatter_pays")
	return float(pays.get(str(int(spin.scatters)), 0)) if pays is Dictionary else 0.0


func _total(spin: Dictionary) -> float:
	var sum: float = _scatter_pays(spin) * spin.times
	for win: Dictionary in spin.wins:
		sum += win.pays
	return sum


func _turn(spin: Dictionary, length: float, between: float) -> void:
	_say(spin.label)
	_light([])
	var tweens := create_tween().set_parallel()
	for number in _reels.size():
		var reel := _reels[number]
		var letters: Array = spin.grid[number].duplicate()
		for place in PASSING:
			letters.append(_symbol_at(number, int(spin.stops[number]) + ROWS + place))
		reel.spinning = false
		reel.letters = letters
		reel.at = PASSING
		tweens.tween_property(reel, "at", 0.0, length + number * between).set_ease(Tween.EASE_OUT).set_trans(Tween.TRANS_QUAD)
		tweens.tween_callback(func() -> void:
			if not Motion.is_off():
				Sfx.play("stop", 1.0 + number * 0.06)).set_delay(length + number * between)
	await Motion.run(tweens)
	_put(spin.grid)
	_light(spin.wins, spin)
	if not spin.wins.is_empty() and spin.get("boost", 1) > 1:
		_say("Wins of this spin count %d times" % int(spin.boost))


# ---------- Drawing ----------

func _usual() -> String:
	var lines: Variant = rules.get("lines")
	return "%d lines" % lines.size() if lines is Array and not lines.is_empty() else "No lines, neighbours count"


func _name(letter: String) -> String:
	return rules.symbols[letter].name


func _symbol_at(number: int, place: int) -> String:
	var reel: Variant = rules.reels[number]
	return reel[posmod(place, reel.length() if reel is String else reel.size())]


func _say(text: String) -> void:
	_sign = text
	queue_redraw()


func _put(grid: Array) -> void:
	for number in _reels.size():
		_reels[number].spinning = false
		_reels[number].letters = grid[number]
		_reels[number].at = 0.0


## Lights up what won. spin: also its scatters, when all its wins are shown.
func _light(wins: Array, spin := {}) -> void:
	var cells := []
	for win: Dictionary in wins:
		for cell: Array in win.cells:
			cells.append([int(cell[0]), int(cell[1])])
	if not spin.is_empty() and wins.size() == spin.wins.size() and _scatter_pays(spin) > 0.0:
		for x in spin.grid.size():
			for y in ROWS:
				if spin.grid[x][y] == "S":
					cells.append([x, y])
	for number in _reels.size():
		var lit: Array[int] = []
		for cell: Array in cells:
			if cell[0] == number:
				lit.append(cell[1])
		_reels[number].lit = lit
		_reels[number].has_wins = not cells.is_empty()
		_reels[number].queue_redraw()
	_lit = []
	if rules.get("lines"):
		for win: Dictionary in wins:
			_lit.append([win, COLORS[spin.wins.find(win) % COLORS.size()]])
	_lines.queue_redraw()


## The window with the reels, as large as fits.
func _window() -> Rect2:
	var reels := float(maxi(1, _reels.size()))
	var cell := minf((size.x - FRAME * 2.0) / reels, (size.y - SIGN - FRAME * 2.0) / ROWS)
	var wide := minf(size.x - FRAME * 2.0, cell * 1.12 * reels)
	return Rect2((size.x - wide) / 2.0, SIGN + (size.y - SIGN - cell * ROWS) / 2.0, wide, cell * ROWS)


func _place() -> void:
	var window := _window()
	var wide := window.size.x / maxi(1, _reels.size())
	for number in _reels.size():
		_reels[number].position = window.position + Vector2(number * wide + 1.0, 0)
		_reels[number].size = Vector2(wide - 2.0, window.size.y)
	_lines.position = window.position
	_lines.size = window.size
	_lines.queue_redraw()


func _draw() -> void:
	var window := _window()
	draw_style_box(UiTheme.box(Color("7a2f5e"), UiTheme.GOLD, Color(UiTheme.GOLD, 0.15)), Rect2(window.position - Vector2(FRAME, SIGN + 4), window.size + Vector2(FRAME * 2, SIGN + FRAME + 4)))
	draw_rect(window, Color("2a1140"))
	write(_sign, Vector2(size.x / 2.0, window.position.y - SIGN / 2.0 - 2.0), 14, UiTheme.GOLD, true, window.size.x)


func _draw_lines() -> void:
	if _reels.is_empty():
		return
	var cell := _lines.size / Vector2(_reels.size(), ROWS)
	for one: Array in _lit:
		var line: Array = rules.lines[int(one[0].line) - 1]
		var points := PackedVector2Array()
		for reel in int(one[0].count):
			points.append(Vector2(reel + 0.5, line[reel] + 0.5) * cell)
		if points.size() > 1:
			_lines.draw_polyline(points, Color(UiTheme.INK, 0.7), 7.0, true)
			_lines.draw_polyline(points, one[1], 4.0, true)
