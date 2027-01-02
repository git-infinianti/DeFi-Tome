extends SceneTree
## Pictures of the land of a region: like shot.gd, with -- 390x640 [name of a picture]

func _init() -> void:
	OS.set_environment("FRONTIER_SAVE", OS.get_temp_dir().path_join("frontier_shot_%d.cfg" % OS.get_process_id()))


func _initialize() -> void:
	await process_frame
	var args := OS.get_cmdline_user_args()
	var size := args[0] if args.size() else "390x640"
	root.size = Vector2i(size.get_slice("x", 0).to_int(), size.get_slice("x", 1).to_int())
	DirAccess.make_dir_absolute("res://shots")
	var main: Control = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await create_timer(0.5).timeout
	for name: String in ["wood", "meadow", "wood_below", "work"]:
		if args.size() > 1 and name not in args.slice(1):
			continue
		if name == "work":
			main.show_sheet(load("res://scripts/ui/work_sheet.gd").new("timber"))
		else:
			main.show_sheet(load("res://scripts/ui/land_sheet.gd").new("berry" if name == "meadow" else "timber"))
		await create_timer(0.4).timeout
		if name in ["wood_below", "work"]:
			main.sheet._scroll.scroll_vertical = 1000
			await create_timer(0.2).timeout
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png("res://shots/land_%s_%s.png" % [name, size])
	quit()
