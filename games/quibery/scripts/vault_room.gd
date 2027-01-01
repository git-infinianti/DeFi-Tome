class_name VaultRoom
extends Control
## The room behind every screen. It grows with the player's rank: a counter, then shelves of coins, a strongroom door, a great vault.
## Drawn in big square pixels, quiet enough for text on top.

const CELL := 4.0

var rank := 0:
	set(value):
		rank = value
		queue_redraw()
## Only the wall, for behind the screens. The room itself, with its counter, is a picture at the top of the ledger.
var wall_only := false
## The forms of the clerks, who stand behind the counter.
var clerks: Array[String] = []


func _init(is_wall := false) -> void:
	wall_only = is_wall
	if is_wall:
		set_anchors_preset(PRESET_FULL_RECT)
	mouse_filter = MOUSE_FILTER_IGNORE


func _px(x: float, y: float, w: float, h: float, color: Color) -> void:
	draw_rect(Rect2(Vector2(x, y).snapped(Vector2.ONE * CELL), Vector2(w, h).snapped(Vector2.ONE * CELL)), color)


func _draw() -> void:
	var w := size.x
	var h := size.y
	_px(0, 0, w, h, Color("14112b"))
	# Stone blocks in the wall.
	for row in int(h / 24.0) + 1:
		for col in int(w / 48.0) + 2:
			var x := col * 48.0 - (24.0 if row % 2 else 0.0)
			_px(x + 2, row * 24.0 + 2, 44, 20, Color("1b1738") if (row + col) % 3 else Color("1e1a3f"))
	if wall_only:
		return
	var floor_y := h - 36.0
	_px(0, floor_y, w, 36, Color("231c3d"))
	for i in int(w / 32.0) + 1:
		_px(i * 32.0, floor_y, 2, 36, Color("1a1531"))
	if rank >= 1:
		_shelves(w, floor_y, 2 + rank * 2)
	if rank >= 2:
		_door(w, floor_y, rank >= 3)
	# The clerks behind the counter, then the counter in front of them.
	for i in clerks.size():
		var x := w * (0.5 + (i - (clerks.size() - 1) / 2.0) * 0.17)
		draw_texture_rect(Art.sprite(clerks[i]), Rect2(x - 26, floor_y - 74, 52, 52), false)
	_px(w * 0.08, floor_y - 28, w * 0.84, 36, Color("5a3a24"))
	_px(w * 0.08, floor_y - 32, w * 0.84, 6, Color("8a5a34"))
	for i in 5:
		_coin_stack(w * (0.16 + i * 0.17), floor_y - 32, 2 + (i * 7 + rank * 3) % 4 + rank)


func _shelves(w: float, floor_y: float, stacks: int) -> void:
	for level in 2:
		var y := floor_y - 70.0 - level * 48.0
		_px(8, y, w * 0.36, 6, Color("6b4a2e"))
		_px(w - 8 - w * 0.36, y, w * 0.36, 6, Color("6b4a2e"))
		for i in mini(stacks, 6):
			_coin_stack(16 + i * 18.0, y, 1 + (i + level) % 3)
			_coin_stack(w - 8 - w * 0.36 + 8 + i * 18.0, y, 1 + (i * 2 + level) % 3)


func _door(w: float, floor_y: float, is_great: bool) -> void:
	var r := 56.0 if is_great else 44.0
	var centre := Vector2(w / 2.0, floor_y - 30.0 - r)
	draw_circle(centre, r + 8, Color("3a3350"))
	draw_circle(centre, r, Color("595070") if is_great else Color("4a4262"))
	draw_circle(centre, r * 0.28, Color("ffd36b") if is_great else Color("b9acd6"))
	for i in 6:
		var angle := TAU * i / 6.0
		draw_line(centre, centre + Vector2.from_angle(angle) * r * 0.9, Color("2f2845"), CELL)


func _coin_stack(x: float, top: float, count: int) -> void:
	for i in count:
		_px(x, top - 4 - i * 4.0, 12, 4, Color("ffd36b") if i % 2 == 0 else Color("e0a94a"))
