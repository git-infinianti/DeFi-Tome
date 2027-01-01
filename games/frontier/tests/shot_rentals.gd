extends SceneTree
## Pictures of everything about rented quibs: like shot.gd, with -- 390x640 [folder]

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
	var pearl: Dictionary = state.rentals.offers[0].resident.duplicate(true)
	pearl.merge({"id": 72, "hold": "rented"}, true)
	state.me.residents.append(pearl)
	state.rentals.rented = [{"id": 17, "resident": 72, "player": 31, "price": "2.5", "share": 30, "days": 7, "left": 200000, "lasts": 604800}]
	state.rentals.lent[0].can_call_back = true
	var main: Control = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await create_timer(0.5).timeout
	for name: String in ["top", "middle", "bottom", "rent", "which", "terms", "rented", "own", "map"]:
		if name in ["rented", "own", "map"]:
			main.go("town")
		else:
			main.go("market")
			main.screen.show_tab("rent")
		await create_timer(0.2).timeout
		match name:
			"middle": main.screen._list.scroll_vertical = 420
			"bottom": main.screen._list.scroll_vertical = 5000
			"rent": main.screen.rentals.ask_rent(state.rentals.offers[1])
			"which": main.screen.rentals.ask_which()
			"terms":
				main.screen.rentals.price = 250000000
				main.screen.rentals.ask_terms(4)
			"rented": main.screen.show_quib(72)
			"own": main.screen.show_quib(4)
		await create_timer(0.4).timeout
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png("%s/rentals_%s_%s.png" % [folder, name, size])
		if is_instance_valid(main.sheet):
			main.sheet.close()
	quit()
