extends SceneTree
## A contact sheet of one line of grown forms: shots/line_<name>.png
## LINE=fern xvfb-run -a godot --path . --rendering-driver opengl3 -s tests/shot_line.gd   (fern, rose, rill or first)

const LINES: Dictionary = {
	"first": ["solquib", "lunquib", "dusquib"], "fern": ["bloomquib", "mossquib", "bramquib"],
	"rose": ["peonquib", "violquib", "thornquib"], "rill": ["coralquib", "tidequib", "murkquib"],
}
const SIDE: int = 170


func _initialize() -> void:
	_run()


## Columns: happy at two moments, ok and dirty, sad, asleep, then eating, playing (three moments), leaving (two).
func _run() -> void:
	await process_frame
	var which: String = OS.get_environment("LINE")
	var vp: SubViewport = SubViewport.new()
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	vp.size = Vector2i(SIDE * 6, SIDE * 6)
	root.add_child(vp)
	var bg: Backdrop = Backdrop.new()
	bg.size = Vector2(vp.size)
	vp.add_child(bg)
	for r: int in 3:
		for c: int in 12:
			var v: CreatureView = CreatureView.new()
			v.form = LINES[which][r]
			v.was = Pet.baby_of(v.form)
			v.size = Vector2(SIDE, SIDE)
			v.position = Vector2(c % 6, r * 2 + c / 6) * SIDE
			vp.add_child(v)
			v.set_process(false)
			v._time = 1.0 + c * 0.37
			if c < 5:
				v.mood = ["happy", "happy", "ok", "sad", "asleep"][c]
				v.glow = [1.0, 1.0, 0.7, 0.25, 0.6][c]
				v.dirt = 6 if c == 2 else 0
			else:
				var kind: String = ["eat_sun", "play", "play", "play", "leave", "leave", "evolve"][c - 5]
				v.react(kind)
				v._rt = float(CreatureView.DURATION[kind]) * [0.55, 0.15, 0.4, 0.75, 0.4, 0.65, 0.92][c - 5]
	for i: int in 6:
		await process_frame
	DirAccess.make_dir_recursive_absolute("res://shots")
	vp.get_texture().get_image().save_png("res://shots/line_%s.png" % which)
	quit()
