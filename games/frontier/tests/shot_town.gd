extends SceneTree
## Pictures of the town at any hour. ... -s tests/shot_town.gd -- 390x640 name [hour] [storm|near|clear] [intro|quib|outside]

func _init() -> void:
	OS.set_environment("FRONTIER_SAVE", OS.get_temp_dir().path_join("frontier_shot_%d.cfg" % OS.get_process_id()))


func _initialize() -> void:
	await process_frame
	var args := OS.get_cmdline_user_args()
	var town := root.get_node("Town")
	var state: Dictionary = town.site.state
	var show := args[4] if args.size() > 4 else ""
	town.remember("intro_done", show != "intro")
	load("res://scripts/map/town_map.gd").fixed_hour = args[2].to_float() if args.size() > 2 else 19.5
	var kind := args[3] if args.size() > 3 else "clear"
	state.work = state.work.duplicate(true)
	state.work.storm = null if kind == "clear" else {"is_on": kind == "storm", "starts_in": 0 if kind == "storm" else 1100, "left": 700 if kind == "storm" else 2300, "damage": 17.5}
	if kind == "home":
		state.work.storm = null
		for one: Dictionary in state.me.residents:
			if one.job == "gather":
				one.left = 0
	if show == "many":
		for i in 6:
			var more: Dictionary = state.me.residents[i % 4].duplicate(true)
			more.merge({"id": 20 + i, "job": ["", "", "", "guard", "scout", ""][i], "left": null, "hold": "for_sale" if i == 5 else "", "form": ["coralquib", "lunquib", "bloomquib", "bramquib", "dusquib", "mossquib"][i]}, true)
			state.me.residents.append(more)
	var parts := args[0].split("x")
	root.size = Vector2i(parts[0].to_int(), parts[1].to_int())
	var main: Control = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await create_timer(2.5).timeout
	match show:
		"quib": main.screen.show_quib(4)
		"away": main.screen.show_quib(2)
		"work": main.screen.enter("wood")
		"build": main.screen.enter("cabin")
		"many": print("draw calls: ", Performance.get_monitor(Performance.RENDER_TOTAL_DRAW_CALLS_IN_FRAME))
		"outside": main.screen.do_it("outside")
	await create_timer(0.6).timeout
	await RenderingServer.frame_post_draw
	DirAccess.make_dir_absolute("res://shots")
	root.get_texture().get_image().save_png("res://shots/%s.png" % args[1])
	quit()
