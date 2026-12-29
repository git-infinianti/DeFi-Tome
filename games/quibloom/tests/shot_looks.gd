extends SceneTree
## Contact sheets of dressed quibs: shots/looks_moods.png, _reactions.png and _grown.png.
## LOOKS=samples.json FROM=0 xvfb-run -a godot --path . --rendering-driver opengl3 -s tests/shot_looks.gd
## LOOKS is a file like tests/looks.json, and FROM the first quib in it to show.

const SIDE: int = 200
const ROWS: int = 5

var _quibs: Array = []
var _sheet: SubViewport


func _initialize() -> void:
	_run()


func _run() -> void:
	await process_frame
	var path: String = OS.get_environment("LOOKS")
	_quibs = JSON.parse_string(FileAccess.get_file_as_string(path if path != "" else "res://tests/looks.json"))
	_quibs = _quibs.slice(int(OS.get_environment("FROM")))
	DirAccess.make_dir_recursive_absolute("res://shots")
	_sheet = SubViewport.new()
	_sheet.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(_sheet)
	await _moods()
	await _reactions()
	await _grown()
	quit()


## Each quib happy, breathing out, ok and dirty, sad, asleep, blinking, and its egg.
func _moods() -> void:
	_clear(7, ROWS)
	for r: int in ROWS:
		for c: int in 7:
			var v: CreatureView = _add(_quibs[r], 0, c, r)
			v.mood = ["happy", "happy", "ok", "sad", "asleep", "happy", "happy"][c]
			v.glow = [1.0, 1.0, 0.7, 0.25, 0.6, 1.0, 0.6][c]
			v.dirt = 6 if c == 2 else 0
			v._time = [2.0, 0.6, 2.1, 2.3, 2.5, 0.05, 1.0][c]
			if c == 6:
				v.form = "egg"
				v.hatch = 0.2 * r
	await _save("looks_moods")


## A row for each reaction, at seven moments. A growing quib is one that has a second form.
func _reactions() -> void:
	var kinds: Array = CreatureView.DURATION.keys()
	_clear(7, kinds.size())
	for r: int in kinds.size():
		for c: int in 7:
			var v: CreatureView = _add(_quibs[r % ROWS], 1 if kinds[r] == "evolve" else 0, c, r)
			v.react(kinds[r])
			v._rt = float(CreatureView.DURATION[kinds[r]]) * [0.05, 0.2, 0.32, 0.45, 0.6, 0.75, 0.92][c]
	await _save("looks_reactions")


## Every form of each quib, happy and then sad.
func _grown() -> void:
	_clear(8, ROWS)
	for r: int in ROWS:
		for c: int in 8:
			var v: CreatureView = _add(_quibs[r], c % 4, c, r)
			v.mood = "happy" if c < 4 else "sad"
			v.glow = 1.0 if c < 4 else 0.4
			v._time = 2.0
	await _save("looks_grown")


func _clear(columns: int, rows: int) -> void:
	for child: Node in _sheet.get_children():
		child.free()
	_sheet.size = Vector2i(columns, rows) * SIDE
	var sky: Backdrop = Backdrop.new()
	sky.size = Vector2(_sheet.size)
	_sheet.add_child(sky)


func _add(quib: Dictionary, form: int, column: int, row: int) -> CreatureView:
	var v: CreatureView = CreatureView.new()
	var baby: String = quib.traits.kind
	v.looks = quib.looks
	v.form = ([baby] + Pet.GROWS_INTO[baby])[form]
	v.was = baby
	v.size = Vector2(SIDE, SIDE)
	v.position = Vector2(column, row) * SIDE
	_sheet.add_child(v)
	v.set_process(false)
	return v


func _save(file: String) -> void:
	for i: int in 4:
		await process_frame
	await RenderingServer.frame_post_draw
	_sheet.get_texture().get_image().save_png("res://shots/%s.png" % file)
	print("saved shots/%s.png" % file)
