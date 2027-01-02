extends SceneTree
## Validate the actual game's decoder against the look payload, without a GPU.
## Generate a payload with art.looks() or use tests/looks.json:
## LOOKS=/tmp/new_looks.json FIT_SHEET=/tmp/fitted.png godot --headless --path . -s tests/test_fit_looks.gd

var checks := 0
var failures := 0


func _initialize() -> void:
	_run()


func check(ok: bool, what: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		printerr("FAIL: ", what)


func _run() -> void:
	await process_frame
	var path: String = OS.get_environment("LOOKS")
	var rows: Variant = JSON.parse_string(FileAccess.get_file_as_string(
		path if path != "" else "res://tests/looks.json"))
	if not rows is Array or rows.is_empty():
		printerr("No fitted-look payload")
		quit(1)
		return
	var sheet := Image.create_empty(32 * 5, 32 * rows.size(), false, Image.FORMAT_RGBA8)
	for index: int in rows.size():
		var quib: Dictionary = rows[index]
		var view: CreatureView = CreatureView.new()
		view.looks = quib.looks
		root.add_child(view)
		view.set_process(false)
		view._time = 2.0
		var forms: Array = ["egg", quib.traits.kind]
		forms.append_array(Pet.GROWS_INTO[quib.traits.kind])
		for pos: int in forms.size():
			var form: String = forms[pos]
			check(view.looks.has(form), "look includes %s" % form)
			if not view.looks.has(form):
				continue
			view.form = form
			var under: Image = view._own_image(form, "under")
			var over: Image = view._own_image(form, "over")
			check(under.get_size() == Vector2i(32, 32), "body canvas %s" % form)
			check(over.get_size() == under.get_size(), "wearable canvas %s" % form)
			check(view._tints(form).size() == 5, "tints %s" % form)
			var fitted: Image = under.duplicate()
			if form != "egg":
				var tints: Array[Color] = view._tints(form)
				var spots: Array = CreatureSprites.FACE[form]
				var palette := {"k": tints[1], "i": tints[2], "w": Color.WHITE, "p": Color("ff7d86")}
				var eyes: String = view._open_eyes()
				var mouth: String = view._mood_mouth()
				for eye: int in 2:
					var eye_sprite: Image = CreatureView._image_from(
						CreatureSprites.EYES[eyes], palette, eye == 1 and eyes in CreatureSprites.MIRROR)
					fitted.blend_rect(eye_sprite, Rect2i(Vector2i.ZERO, eye_sprite.get_size()),
						Vector2i(spots[eye]) + Vector2i(CreatureView.MARGIN))
				var smile: Image = CreatureView._image_from(CreatureSprites.MOUTHS[mouth], palette)
				fitted.blend_rect(smile, Rect2i(Vector2i.ZERO, smile.get_size()),
					Vector2i(spots[2]) + Vector2i(CreatureView.MARGIN))
				# Ensure every animated face can be decoded using the same tints.
				for mood: String in ["happy", "ok", "sad", "asleep"]:
					view.mood = mood
					check(view._face_texture(form, "e_" + view._mood_eyes(), false) != null, "eye texture")
					check(view._face_texture(form, "m_" + view._mood_mouth(), false) != null, "mouth texture")
				view.mood = "happy"
			fitted.blend_rect(over, Rect2i(Vector2i.ZERO, over.get_size()), Vector2i.ZERO)
			sheet.blit_rect(fitted, Rect2i(0, 0, 32, 32), Vector2i(pos, index) * 32)
			view.queue_redraw()
			await process_frame
		view.queue_free()
	var output: String = OS.get_environment("FIT_SHEET")
	if output != "":
		sheet.resize(sheet.get_width() * 4, sheet.get_height() * 4, Image.INTERPOLATE_NEAREST)
		check(sheet.save_png(output) == OK, "saved Godot-layer proof sheet")
	print("Fitted look checks: %d, failures: %d" % [checks, failures])
	quit(1 if failures else 0)
