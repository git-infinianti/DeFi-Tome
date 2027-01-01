extends SceneTree
## Pictures of the sheets for work, buildings and food: like shot.gd, with -- 390x640 [name of a picture]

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
	var town := root.get_node("Town")
	for name: String in ["gather", "lunch", "out", "salvage", "build", "worn", "feed", "feed_one"]:
		if args.size() > 1 and name not in args.slice(1):
			continue
		if name == "salvage":
			var work: Dictionary = town.site.state.work
			work.storm = {"is_on": true, "starts_in": 0, "left": 900, "damage": 22.2}
			work.idle["4"].salvage = {"lasts": 1500, "hauls": {"berry": "111.2375", "timber": "21.5", "crystal": "3.9051"}}
			work.out["2"].is_back = true
			work.out["2"].lost = "1.25"
			await town.fetch()
		var ui := "res://scripts/ui/%s_sheet.gd"
		match name:
			"build", "worn": main.show_sheet(load(ui % "build").new())
			"feed", "feed_one": main.show_sheet(load(ui % "feed").new(4 if name == "feed_one" else 0))
			_: main.show_sheet(load(ui % "work").new("", 2 if name == "out" else 0))
		await create_timer(0.4).timeout
		if name == "lunch":
			main.sheet.lunch = true
			main.sheet.draw_state()
			await create_timer(0.2).timeout
			main.sheet._scroll.scroll_vertical = 1000
			await create_timer(0.2).timeout
		if name == "worn":
			main.sheet._scroll.scroll_vertical = 560
			await create_timer(0.2).timeout
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png("res://shots/work_%s_%s.png" % [name, size])
	quit()
