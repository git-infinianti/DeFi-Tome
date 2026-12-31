extends SceneTree
## Saves pictures of the screens into shots/. Run:
## xvfb-run -a -s "-screen 0 1280x1024x24" godot --path . --rendering-driver opengl3 -s tests/shot.gd -- 390x640 [places]

func _init() -> void:
	OS.set_environment("FRONTIER_SAVE", OS.get_temp_dir().path_join("frontier_shot_%d.cfg" % OS.get_process_id()))


func _initialize() -> void:
	await process_frame
	var args := OS.get_cmdline_user_args()
	var parts := (args[0] if args.size() else "390x640").split("x")
	DirAccess.make_dir_absolute("res://shots")
	root.size = Vector2i(parts[0].to_int(), parts[1].to_int())
	var main: Control = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await create_timer(0.5).timeout
	for place: String in main.PLACES:
		if args.size() > 1 and place not in args.slice(1):
			continue
		main.go(place)
		await create_timer(0.8).timeout
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png("res://shots/%s_%s.png" % [place, args[0] if args.size() else "390x640"])
	quit()
