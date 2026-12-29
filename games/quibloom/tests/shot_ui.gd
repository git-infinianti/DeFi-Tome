extends SceneTree
## Saves a picture of every screen into shots/. Run:
## xvfb-run -a -s "-screen 0 1280x1024x24" godot --path . --rendering-driver opengl3 -s tests/shot_ui.gd

const SIZES: Array[Vector2i] = [Vector2i(360, 640), Vector2i(360, 800), Vector2i(412, 915)]

var game: Node
var site: RefCounted
var main: Control


func _init() -> void:
	OS.set_environment("QUIBLOOM_SAVE", OS.get_temp_dir().path_join("quibloom_shot_%d.json" % OS.get_process_id()))


func _initialize() -> void:
	_run()


func shot(label: String) -> void:
	for size in SIZES:
		root.size = size
		await create_timer(0.5).timeout
		await RenderingServer.frame_post_draw
		root.get_texture().get_image().save_png("res://shots/ui_%s_%dx%d.png" % [label, size.x, size.y])


func set_hour(hour: float) -> void:
	var now: float = game.now() + game.pet.utc_offset
	move_clock(fposmod(hour * 3600.0 - fposmod(now, 86400.0), 86400.0))
	game.pet.last_time = game.now()


func move_clock(seconds: float) -> void:
	site.offset += seconds
	game._clock_shift += seconds


func needs(food: float, joy: float, clean: float, rest: float) -> void:
	game.pet.food = food
	game.pet.joy = joy
	game.pet.clean = clean
	game.pet.rest = rest
	main.screen._toast_until = 0
	game.changed.emit()


## The bag and everything the items add to other screens.
func items() -> void:
	site.earned = 118
	for id: String in ["big_sun", "big_moon", "soft_brush", "night_timer", "spark_net"]:
		game.bag[id] = 1
	game.fetch()
	game.pet.night_timer = 0
	main._on_go("bag")
	await shot("bag")
	main.sheet._turn(1)
	await shot("bag_special")
	main.sheet._turn(2)
	await shot("bag_skips")
	main.close_sheet()
	site.options.prices = {"sun_drop": "0.25", "moon_drop": "0.00000001", "cloth": "1000000"}.merged(site.PRICES)
	site.earned = 1234.125
	game.fetch()
	main._on_go("bag")
	await shot("bag_odd")
	site.options.prices = site.PRICES
	game.fetch()
	main.sheet._turn(1)
	main.sheet._on_use("night_timer")
	main.sheet._on_collect()
	await shot("bag_note")
	main._on_go("feed")
	await shot("feed_big")
	main.close_sheet()
	game.net_armed = true
	needs(60, 70, 80, 70)
	await shot("home_items")
	needs(0, 40, 0, 20)
	await shot("home_items_warning")
	needs(60, 70, 80, 70)
	game.net_armed = false
	game.pet.night_timer = 0


func _run() -> void:
	await process_frame
	game = root.get_node("Game")
	site = game.site
	site.prompt = true
	site.down = true
	game.known = false
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await process_frame
	await shot("loading")
	site.down = false
	site.follow = game
	game.pet = site.pet
	game.bag.assign(site.STARTER)
	game.retry()
	set_hour(14)
	await shot("adopt")
	site.adopt(0)
	site.quib.status = "making"
	game.fetch()
	await shot("adopt_making")
	site.quib.status = "playing"
	game.fetch()
	await shot("hatch_start")
	game.hatch(0.6)
	await shot("hatch_part")
	game.hatch(1.0)
	await create_timer(1.4).timeout
	await shot("reveal_0")
	for level in range(1, 5):
		site.adopt(level)
		game.fetch()
		main._show("hatch")
		game.hatch(1.0)
		await create_timer(1.0).timeout
		await shot("reveal_%d" % level)
	main.screen._finish()
	needs(92, 84, 88, 90)
	await shot("home")
	needs(62, 24, 12, 55)
	await shot("home_low")
	needs(0, 40, 0, 20)
	game.pet.neglect_seconds = 18.8 * 3600.0
	game.changed.emit()
	await shot("home_warning")
	site.paid_until = site.now() - 3600.0
	game.fetch()
	await shot("home_both")
	needs(60, 70, 80, 70)
	await shot("home_overdue")
	site.paid_until = site.now() + 5.5 * 3600.0
	game.fetch()
	await shot("home_due")
	site.paid_until = 0.0
	game.fetch()
	main._on_go("feed")
	await shot("feed")
	await items()
	main._show("spark")
	await create_timer(3.0).timeout
	await shot("spark")
	site.prompt = false
	main.screen.set_process(false)
	while not main.screen.finished:
		main.screen.step(1.0 / 30.0)
		if main.screen.play.clock % 60 < 2 and not main.screen.play.sparks.is_empty():
			main.screen.catch_at(main.screen._place(main.screen.play.sparks[0]))
	main.screen.set_process(true)
	await create_timer(1.0).timeout
	await shot("spark_result")
	site.prompt = true
	main._show("home")
	set_hour(23)
	game._advance()
	game.toggle_light()
	needs(80, 70, 85, 60)
	await shot("home_night")
	set_hour(14)
	game._advance()
	game.pet.sun_fed = 4
	game.pet.age_seconds = 72 * 3600.0 - 0.5
	game.pet._care_sum = 90.0 * 72 * 3600.0
	await create_timer(3.5).timeout
	await shot("evolve")
	main._on_go("evolve_seen")
	await shot("home_grown")
	main._show("collection")
	await shot("collection")
	main._show("home")
	needs(60, 70, 80, 70)
	site.paid_until = site.now() - site.GRACE
	game.fetch()
	await create_timer(0.6).timeout
	await shot("gone")
	quit()
