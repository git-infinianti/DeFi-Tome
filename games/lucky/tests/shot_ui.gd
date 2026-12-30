extends SceneTree
## Saves a picture of every screen into shots/. Run:
## xvfb-run -a -s "-screen 0 1280x1024x24" godot --path . --rendering-driver opengl3 -s tests/shot_ui.gd -- 390x640 [names]

var main: Control
var casino: Node
var site: RefCounted
var window := Vector2i(390, 640)
var names: PackedStringArray = []


func _init() -> void:
	OS.set_environment("LUCKY_SAVE", OS.get_temp_dir().path_join("lucky_shot_%d.cfg" % OS.get_process_id()))


func _initialize() -> void:
	var args := OS.get_cmdline_user_args()
	if args.size() > 0:
		var parts := args[0].split("x")
		window = Vector2i(parts[0].to_int(), parts[1].to_int())
		names = args.slice(1)
	_run()


func wait(seconds: float) -> void:
	await create_timer(seconds).timeout


func shot(label: String) -> void:
	await RenderingServer.frame_post_draw
	root.get_texture().get_image().save_png("res://shots/%s_%dx%d.png" % [label, window.x, window.y])


func wants(label: String) -> bool:
	return names.is_empty() or label in names


func settle() -> void:
	for i in 400:
		await process_frame
		if main.screen.busy == "":
			return
		if main.screen.busy == "showing" and i > 5:
			load("res://scripts/motion.gd").skip()
			if main.screen.view.has_method("_finish"):
				main.screen.view._finish()


func _run() -> void:
	await process_frame
	DirAccess.make_dir_absolute("res://shots")
	root.size = window
	casino = root.get_node("Casino")
	site = casino.site
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await wait(0.4)
	if wants("floor"):
		await shot("floor")
		main.screen._scroll.scroll_vertical = 460
		await wait(0.2)
		await shot("floor2")
		main.screen._scroll.scroll_vertical = 5000
		await wait(0.2)
		await shot("floor3")
	for game: Dictionary in casino.floor.games:
		if not wants(game.slug):
			continue
		main.go(game.id)
		await wait(0.4)
		await shot(game.slug + "_0")
		var rounds: int = site.told.rounds[game.slug].size()
		for number in rounds:
			main.screen._begin()
			await settle()
			if main.screen.is_open():
				await wait(0.1)
				if number == 0:
					await shot(game.slug + "_open")
				for i in 12:
					if not main.screen.is_open():
						break
					main.screen._move("any")
					await settle()
			await wait(0.35)
			await shot("%s_%d" % [game.slug, number + 1])
	if wants("sheets"):
		main.go("machine-%d" % int(casino.floor.games.filter(func(one: Dictionary) -> bool: return one.machine != null)[0].machine))
		await wait(0.3)
		main._show_rules()
		await wait(0.3)
		await shot("rules")
		main._show_fair()
		await wait(0.3)
		await shot("fair")
		main.screen._type_bet()
		await wait(0.3)
		await shot("bet")
		main.sheet.close()
	if wants("daily"):
		main.go("daily")
		await wait(0.4)
		await shot("daily")
		main.screen._spin()
		await wait(0.2)
		load("res://scripts/motion.gd").skip()
		await wait(0.5)
		await shot("daily2")
	if wants("holdem"):
		main.go("table-1")
		for i in site.told.tables.size():
			site.table_at = i
			main.screen._wait = 0.0
			await wait(0.5)
			await shot("holdem%d" % i)
		main.go("floor")
		await wait(0.2)
		main.show_sheet(load("res://scripts/ui/new_table_sheet.gd").new(casino.floor.holdem))
		await wait(0.2)
		await shot("newtable")
	quit()
