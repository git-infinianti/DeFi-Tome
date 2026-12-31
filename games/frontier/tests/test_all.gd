extends SceneTree
## The checks of the whole app: every file tests/checks_*.gd. godot --headless --path . -s tests/test_all.gd [-- names]


func _init() -> void:
	OS.set_environment("FRONTIER_SAVE", OS.get_temp_dir().path_join("frontier_test_%d.cfg" % OS.get_process_id()))
	OS.set_environment("FRONTIER_CALM", "1")


func _initialize() -> void:
	# The checks use the autoloads, which are only there after the first frame.
	await process_frame
	var wanted := OS.get_cmdline_user_args()
	var failed := 0
	for file in DirAccess.get_files_at("res://tests"):
		if not file.begins_with("checks_") or not file.ends_with(".gd") or file == "checks_base.gd":
			continue
		if wanted.size() and file.trim_prefix("checks_").trim_suffix(".gd") not in wanted:
			continue
		var checks: Node = load("res://tests/" + file).new()
		root.add_child(checks)
		await checks.run()
		print("%s: %d checks, %d failed" % [file, checks.count, checks.failed])
		failed += checks.failed
		checks.queue_free()
	quit(1 if failed else 0)
