extends SceneTree
## Pictures of the Night Market: like shot.gd, with -- 390x640 [folder]

func _init() -> void:
	OS.set_environment("FRONTIER_SAVE", OS.get_temp_dir().path_join("frontier_shot_%d.cfg" % OS.get_process_id()))


func _initialize() -> void:
	await process_frame
	var args := OS.get_cmdline_user_args()
	var size := args[0] if args.size() else "390x640"
	var folder := args[1] if args.size() > 1 else "res://shots"
	DirAccess.make_dir_recursive_absolute(folder)
	root.size = Vector2i(size.get_slice("x", 0).to_int(), size.get_slice("x", 1).to_int())
	var town := root.get_node("Town")
	town.remember("intro_done", true)
	var state: Dictionary = town.site.state
	var main: Control = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await create_timer(0.5).timeout
	for name: String in ["tab", "shift", "working", "map"]:
		if name == "working":
			state.me.residents[3].merge({"job": "shift", "job_name": "On a night shift", "left": 21600, "lasts": 28800}, true)
			state.night.mine = [{"resident": 4, "tips": "0.9997"}]
			state.night.to_collect = "0.9997"
			await town.fetch()
		if name == "map":
			main.go("town")
		else:
			main.go("market")
			main.screen.show_tab("night")
		await create_timer(0.2).timeout
		if name == "shift":
			main.screen.night.ask_shift(town.quib(4))
		await create_timer(0.4).timeout
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png("%s/night_%s_%s.png" % [folder, name, size])
		if is_instance_valid(main.sheet):
			main.sheet.close()
	quit()
