extends SceneTree
## The checks of the whole app. godot --headless --path . -s tests/test_app.gd


func _init() -> void:
	OS.set_environment("LUCKY_SAVE", OS.get_temp_dir().path_join("lucky_test_%d.cfg" % OS.get_process_id()))
	OS.set_environment("LUCKY_CALM", "1")


func _initialize() -> void:
	# The checks use the autoloads, which are only there after the first frame.
	await process_frame
	var checks: Node = load("res://tests/app_checks.gd").new()
	root.add_child(checks)
	checks.run()
