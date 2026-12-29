extends SceneTree
## Contact sheets of the art: shots/art_sheet.png (forms and moods) and shots/art_reactions.png.
## xvfb-run -a godot --path . --rendering-driver opengl3 -s tests/shot_art.gd

const W: int = 1200
const FORMS: Array[String] = ["minquib", "fernquib", "rosquib", "rillquib", "solquib", "lunquib", "dusquib"]
var _views: Array[CreatureView] = []


func _initialize() -> void:
	_run()


func _run() -> void:
	await process_frame
	var vp: SubViewport = SubViewport.new()
	vp.render_target_update_mode = SubViewport.UPDATE_ALWAYS
	root.add_child(vp)
	# Sheet 1: rows of moods, glow levels, egg stages, icons.
	vp.size = Vector2i(W, 2140)
	var bg: Backdrop = Backdrop.new()
	bg.size = Vector2(W, 2140)
	vp.add_child(bg)
	for r: int in FORMS.size():
		for c: int in 5:
			var v: CreatureView = _add(vp, FORMS[r], Vector2(c * 240 + 20, r * 240 + 20))
			v.mood = ["happy", "ok", "sad", "asleep", "happy"][c]
			v.glow = [1.0, 0.7, 0.25, 0.6, 1.0][c]
			v.dirt = 6 if c == 1 else 0
			v._time = 1.0 + c * 0.37
	for c: int in 5:
		var e: CreatureView = _add(vp, "egg", Vector2(c * 240 + 20, 1700))
		e.hatch = c / 4.0
	var i: int = 0
	for n: String in NeedIcon.ICONS:
		var icon: NeedIcon = NeedIcon.new()
		icon.need = n
		icon.color = Color("ffd98a") if i % 2 == 0 else Color("a8dcff")
		icon.position = Vector2(40 + (i % 8) * 140, 1950 + (i / 8) * 90)
		icon.size = Vector2(72, 72) if i % 2 == 0 else Vector2(36, 36)
		vp.add_child(icon)
		i += 1
	await _save(vp, "art_sheet")
	# Sheet 2: each reaction at several moments.
	for ch: Node in vp.get_children():
		if ch != bg:
			ch.queue_free()
	var kinds: Array = CreatureView.DURATION.keys()
	vp.size = Vector2i(W, kinds.size() * 200)
	bg.size = Vector2(vp.size)
	for r: int in kinds.size():
		for c: int in 6:
			var kind: String = kinds[r]
			var v: CreatureView = _add(vp, FORMS[(r + 1) % FORMS.size()], Vector2(c * 200, r * 200))
			if kind == "evolve":
				v.form = FORMS[4 + c % 3] if c > 3 else "lunquib"
			if kind == "hatch":
				v.form = "egg"
			v.dirt = 5 if kind == "wipe" else 0
			v.react(kind)
			v._rt = float(CreatureView.DURATION[kind]) * [0.08, 0.25, 0.42, 0.6, 0.75, 0.92][c]
	await _save(vp, "art_reactions")
	quit()


func _add(to: Node, form: String, at: Vector2) -> CreatureView:
	var v: CreatureView = CreatureView.new()
	v.form = form
	v.size = Vector2(200, 200)
	v.position = at
	to.add_child(v)
	v.set_process(false)
	return v


func _save(vp: SubViewport, file: String) -> void:
	for i: int in 4:
		await process_frame
	await RenderingServer.frame_post_draw
	vp.get_texture().get_image().save_png("res://shots/%s.png" % file)
	print("saved shots/%s.png" % file)
