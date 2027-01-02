extends SceneTree
## Drives the real main scene with real taps. Run:
## QUIBLOOM_SAVE=/tmp/quibloom_ui.json godot --headless --path . -s tests/test_ui.gd

const SIZES: Array[Vector2i] = [Vector2i(360, 640), Vector2i(360, 800), Vector2i(412, 915)]

var game: Node
var site: RefCounted
var main: Control
var checks := 0
var failures := 0


func _init() -> void:
	if OS.get_environment("QUIBLOOM_SAVE") == "":
		OS.set_environment("QUIBLOOM_SAVE", OS.get_temp_dir().path_join("quibloom_test_ui_%d.json" % OS.get_process_id()))
	_wipe_files()


func _initialize() -> void:
	_run()


func _wipe_files() -> void:
	var path := OS.get_environment("QUIBLOOM_SAVE")
	for f: String in [path, path + ".ui", path + ".tmp", path + ".cfg"]:
		if FileAccess.file_exists(f):
			DirAccess.remove_absolute(f)


func check(ok: bool, what: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		printerr("FAIL: ", what)


func frames(n := 3) -> void:
	for i in n:
		await process_frame


func wait(seconds: float) -> void:
	await create_timer(seconds).timeout


## Waits for a screen, up to `limit` seconds.
func until(screen: String, limit := 6.0) -> void:
	var end := Time.get_ticks_msec() + int(limit * 1000)
	while main.screen_name != screen and Time.get_ticks_msec() < end:
		await process_frame
	check(main.screen_name == screen, "expected screen %s, got %s" % [screen, main.screen_name])
	await frames()


func press_at(at: Vector2, down: bool) -> void:
	var e := InputEventMouseButton.new()
	e.button_index = MOUSE_BUTTON_LEFT
	e.pressed = down
	e.position = at
	e.global_position = at
	root.push_input(e, true)


func tap(c: Control) -> void:
	await frames(2)
	var at := c.get_global_rect().get_center()
	press_at(at, true)
	await process_frame
	press_at(at, false)
	await frames(2)


func touch(at: Vector2) -> void:
	for down: bool in [true, false]:
		var e := InputEventScreenTouch.new()
		e.pressed = down
		e.position = at
		root.push_input(e, true)


func sheet_button(text: String) -> Button:
	if not main.sheet_open():
		check(false, "no panel open for button " + text)
		return null
	for b: Button in main.sheet.find_children("*", "Button", true, false):
		if b.text == text:
			return b
	check(false, "no button " + text)
	return null


## Moves the clock so the pet's local time is `hour`, without ageing the pet.
func set_hour(hour: float) -> void:
	var now: float = game.now() + game.pet.utc_offset
	move_clock(fposmod(hour * 3600.0 - fposmod(now, 86400.0), 86400.0))
	game.pet.last_time = game.now()


## Jumps ahead and lives through the hours.
func skip_hours(h: float) -> void:
	move_clock(h * 3600.0)
	game._advance()


func move_clock(seconds: float) -> void:
	site.offset += seconds
	game._clock_shift += seconds
	site.gift_day = site._today()  # or the jump could bring a gift


func fresh_baby(hour := 10.0) -> void:
	game.pet = Pet.new()
	game.bag.assign(site.STARTER)
	game.net_armed = false
	site.earned = 0
	site.catches_left = 200
	site.wallet = 0
	game.wallet = "0"
	site.adopt(0)  # a minquib
	game.fetch()
	set_hour(hour)
	game.hatch(1.0)
	main.screen._done = true
	main._on_go("home")
	await frames()
	check(main.screen_name == "home", "fresh baby is on home")


## Every visible control must fit, be big enough to touch and have readable text.
func audit(where: String) -> void:
	for size in SIZES:
		root.size = size
		await frames(4)
		var view := Rect2(Vector2.ZERO, main.get_viewport_rect().size).grow(0.5)
		var top: Node = main.sheet if main.sheet_open() else main.screen
		var at := "%s at %dx%d: " % [where, size.x, size.y]
		for node in top.find_children("*", "Control", true, false):
			var c := node as Control
			if not c.is_visible_in_tree():
				continue
			var r := c.get_global_rect()
			if c is Button:
				check(r.size.y >= 48.0 and r.size.x >= 48.0, at + "small touch target %s %s" % [c.text, r.size])
				check(view.encloses(r), at + "button off screen %s %s" % [c.text, r])
			if c is Label and c.text != "":
				check(view.encloses(r), at + "text off screen: %s %s" % [c.text, r])
				check(c.get_theme_font_size("font_size") >= 13, at + "text too small: " + c.text)
				check(c.size.x + 0.5 >= c.get_combined_minimum_size().x and c.size.y + 0.5 >= c.get_combined_minimum_size().y, at + "text cut: " + c.text)
				check(c.get_visible_line_count() >= c.get_line_count(), at + "lines cut: " + c.text)
	root.size = SIZES[0]
	await frames(3)


func _run() -> void:
	await process_frame
	game = root.get_node("Game")
	site = game.site
	site.prompt = true
	site.down = true
	game.known = false
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await frames()
	await test_loading()
	await test_adopt()
	await test_hatch()
	await test_trait_stats()
	await test_feed_and_care()
	await test_mini_game()
	await test_items()
	await test_sleep()
	await test_warning_and_leave()
	await test_upkeep()
	await test_evolve()
	await test_collection()
	await test_skips_and_back()
	await test_settings()
	await test_trouble()
	await test_closed_app()
	test_words()
	test_safe_area()
	_wipe_files()
	print("test_ui: %d checks, %d failed" % [checks, failures])
	quit(1 if failures else 0)


func test_loading() -> void:
	game.fetch()
	await frames()
	check(main.screen_name == "loading" and main.screen.retry_button.visible, "says when the site cannot be reached")
	check(not main.notice.visible, "once is enough")
	await audit("loading, no connection")
	site.down = false
	site.follow = game
	site.pet.collection.assign(["solquib"])
	game.pet = site.pet
	game.bag.assign(site.STARTER)
	site.prompt = false
	site.holding = true
	await tap(main.screen.retry_button)
	check(main.screen_name == "loading" and not main.screen.retry_button.visible, "waits quietly")
	await audit("loading")
	site.holding = false
	site.prompt = true
	site.release()
	await until("adopt")
	game.pet.collection.clear()


func test_adopt() -> void:
	check(main.screen.get_button.visible and "24 hours in a row" in main.screen._rule.text, "a quib is needed, and what can happen to it is said first")
	await audit("adopt")
	site.adopt(4)
	site.quib.status = "making"
	game.fetch()
	check(main.screen_name == "adopt" and not main.screen.get_button.visible and "on its way" in main.screen.heading.text, "paid, and not there yet")
	check(game._until_fetch <= 10.0, "looks for it more often")
	await audit("adopt, being made")
	site.fresh()
	game.fetch()
	seed(1)
	await tap(main.screen.get_button)
	check(site.told[-1] == {"quibloom": "adopt"}, "the page takes over")
	await until("hatch")


func test_hatch() -> void:
	check(main.screen_name == "hatch", "starts with an egg")
	await audit("hatch")
	set_hour(10)
	var egg: Control = main.screen.egg
	var at := egg.get_global_rect().get_center()
	press_at(at, true)
	await wait(1.0)
	press_at(at, false)
	await frames()
	var part: float = game.pet.hatch_progress
	check(part > 0.1 and part < 0.4, "one second of holding gathers part: %f" % part)
	await wait(0.4)
	check(is_equal_approx(part, game.pet.hatch_progress), "letting go stops gathering")
	press_at(at, true)
	var end := Time.get_ticks_msec() + 8000
	while game.pet.stage == 0 and Time.get_ticks_msec() < end:
		await process_frame
	press_at(at, false)
	check(game.pet.stage == 1, "hatched")
	await frames()
	check(main.screen_name == "hatch", "celebration stays up")
	var hatched_view: CreatureView = main.screen.view
	check(hatched_view.form == game.pet.form, "the egg never comes back after hatching")
	check(root.get_node("Sfx").last_played == "hatched", "hatching has a sound")
	while hatched_view.is_reacting():
		await process_frame
	check(main.screen_name == "hatch" and hatched_view.form == game.pet.form, "baby stays on screen after the animation")
	check(main.screen.heading.text == site.quib.name and main.screen.rarity.text == site.quib.rarity_name, "says what it is: " + main.screen.heading.text)
	check(hatched_view.looks.has(game.pet.form), "in its own look")
	await tap(main.screen.hello_button)
	await until("home")
	check(main.screen.name_label.text == game.pet.form.capitalize(), "names the baby")
	check(site.quib.name in main.screen.quib_label.text and main.screen.view.looks.has(game.pet.form), "and home knows its look")
	await test_reveals()
	game.pet.form = "minquib"
	game.pet.baby = "minquib"
	game.pet.babies.assign(["minquib"])


func test_trait_stats() -> void:
	var home: Control = main.screen
	check(not home.traits_label.visible, "legacy quib has no trait effect label")
	var saved: Dictionary = game.pet.trait_stats.duplicate()
	var site_saved: Dictionary = site.pet.trait_stats.duplicate()
	var bonuses := {"food_gain": 8, "joy_gain": 4, "clean_gain": 6, "rest_gain": 8, "play_mess_reduction": 6}
	game.pet.trait_stats = bonuses.duplicate()
	site.pet.trait_stats = bonuses.duplicate()
	home.refresh()
	check(home.traits_label.visible and "Feed +8%" in home.traits_label.text and "Mess -6%" in home.traits_label.text, "active care bonuses are visible")
	await audit("home with five care bonuses")
	game.pet.trait_stats = saved
	site.pet.trait_stats = site_saved
	home.refresh()
	check(not home.traits_label.visible, "the label does not occupy space for legacy quibs")


## From the bag's special page and back to it, with an empty wallet at first.
func test_buying() -> void:
	var rows: Dictionary = main.sheet.rows
	await tap(rows.soft_brush.buy)
	for i in 5:
		await tap(rows.soft_brush.stepper.get_node("more"))
	check(game.order() == {"soft_brush": 5} and "at most" in rows.soft_brush.about.text, "no more than fits")
	await tap(rows.soft_brush.stepper.get_node("less"))
	check("4 for 56 Spark" in rows.soft_brush.about.text, "says what they cost: " + rows.soft_brush.about.text)
	await tap(rows.big_sun.buy)
	check(main.sheet.earned_label.text == "Total: 68 Spark" and main.sheet.pay_button.visible and not main.sheet.collect_button.visible, "and the total")
	await audit("bag, picking")
	var sent: int = site.told.size()
	await tap(main.sheet.pay_button)
	var pay: Control = main.sheet
	check(pay.heading == "Buy these?" and site.told.size() == sent + 1 and site.told[-1] == {"quibloom": "wallet"}, "looks in the wallet and pays nothing yet")
	check(pay.pay_button.disabled and "68 Spark more" in pay.problem_label.text, "too little: " + pay.problem_label.text)
	site.wallet_told.emit("")
	check(pay.pay_button.disabled and "can't be reached" in pay.problem_label.text, "wallet not known")
	site.wallet_told.emit("68")
	site.fee_told.emit("0.0132", "0.013", "test EVR")
	check(pay.pay_button.disabled and pay.receive_button.visible and "0.013 test EVR" in pay.problem_label.text, "no EVR for the fee")
	await audit("pay, no EVR")
	await tap(pay.receive_button)
	check(site.told[-1] == {"quibloom": "receive"}, "leads to where to get some")
	site.fee_told.emit("0.0132", "5", "test EVR")
	check(not pay.pay_button.disabled and not pay.problem_label.visible and "0.0132 test EVR" in pay.fee_label.text, "exactly enough")
	await audit("pay")
	game.coin = "test EVR"
	game.changed.emit()
	check(pay.pay_button.disabled and "0.0132 test EVR more" in pay.problem_label.text, "where the coin is EVR, the fee counts too: " + pay.problem_label.text)
	game.coin = "Spark"
	game.changed.emit()
	await tap(pay.back_button)
	check(main.sheet.heading == "Bag" and game.order().size() == 2, "back in the bag with everything still picked")
	await tap(main.sheet.pay_button)
	pay = main.sheet
	await tap(pay.pay_button)
	await tap(pay.pay_button)
	var paid: Array = site.told.filter(func(m: Dictionary) -> bool: return m.quibloom == "buy")
	check(paid == [{"quibloom": "buy", "items": {"big_sun": 1, "soft_brush": 4}}], "paid once, in one payment")
	# Everything at once, at the longest prices.
	var usual: Dictionary = game.prices
	game.prices = {}
	for id: String in usual:
		game.prices[id] = "1234567.12345678"
		game.pick(id, 99)
	main._open_bag()
	await audit("bag, picking everything")
	await tap(main.sheet.pay_button)
	site.wallet_told.emit("0.00000001")
	site.fee_told.emit("0.0132", "0.013", "test EVR")
	await audit("pay for everything")
	game.prices = usual
	game.basket.clear()
	site.wallet_told.emit("0")
	site.fee_told.emit("0.0132", "5", "test EVR")
	main._open_bag()
	await tap(main.sheet.page_button)


## An egg of every level, with the site slow to say what is in it.
func test_reveals() -> void:
	for level in 5:
		site.adopt(level)
		game.fetch()
		await until("hatch")
		set_hour(10)
		site.prompt = false
		site.holding = true
		game.hatch(1.0)
		await frames()
		check(main.screen.view.form == "egg" and not main.screen.hello_button.visible, "still an egg until the site has said what is in it")
		if level == 0:
			site.refusal = "Your quib is still being made."
			site.follow = null
			site.pet.new_egg(site.now())
			site._held[0] = site._answer_to({"action": "hatch"})
			site.release()
			site.follow = game
			await frames()
			check(main.screen_name == "hatch" and "Hold" in main.screen.hint.text and game.pet.stage == 0, "a refused egg can be held again")
			game.hatch(1.0)
		site.release()
		site.holding = false
		site.prompt = true
		await frames()
		check(main.screen.view.form == game.pet.form and main.screen._show.level == level and main.screen.rarity.text == site.quib.rarity_name, "out comes level %d" % level)
		await audit("reveal %d" % level)
		await tap(main.screen.hello_button)
		check(main.screen_name == "home", "and home")
		await audit("home, level %d" % level)


func test_feed_and_care() -> void:
	await audit("home")
	var home: Control = main.screen
	await tap(home.feed_button)
	check(not main.sheet_open(), "a full pet is not fed")
	check("full" in home.mood_label.text, "says it is full")
	game.pet.food = 40.0
	await tap(home.feed_button)
	check(main.sheet_open(), "feed opens the drops")
	await audit("feed panel")
	check(main.sheet.find_child("sun_drop", true, false).caption.text == "Sun drop (4)", "says how many are left")
	await tap(main.sheet.find_child("sun_drop", true, false))
	check(game.pet.sun_fed == 1 and game.pet.food > 64.0, "sun drop fed")
	check(game.held("sun_drop") == 3, "and used up")
	check(not main.sheet_open(), "drops close")
	await tap(home.feed_button)
	await tap(main.sheet.find_child("moon_drop", true, false))
	check(game.pet.moon_fed == 1, "moon drop fed")
	game.pet.food = 40.0
	game.bag.sun_drop = 0
	game.bag.moon_drop = 0
	site.wallet_told.emit("0")
	await tap(home.feed_button)
	await audit("feed panel empty")
	await tap(main.sheet.find_child("sun_drop", true, false))
	check(game.pet.food <= 40.0 and main.sheet_open() and main.sheet.heading == "Bag", "none left leads to the bag")
	check("Play or give good care" in main.sheet.rows.sun_drop.about.text, "and says how to get more: " + main.sheet.rows.sun_drop.about.text)
	await audit("bag out of drops")
	site.wallet_told.emit("7")
	main.close_sheet()
	await tap(home.feed_button)
	await tap(main.sheet.find_child("moon_drop", true, false))
	check("Buy one here" in main.sheet.rows.moon_drop.about.text, "or to buy one")
	await tap(main.sheet.rows.moon_drop.buy)
	check(game.order() == {"moon_drop": 1} and not main.sheet.rows.moon_drop.use.visible, "buying picks one")
	await tap(main.sheet.rows.moon_drop.stepper.get_node("less"))
	check(game.order().is_empty() and main.sheet.rows.moon_drop.use.visible, "and it can be put back")
	game.bag.moon_drop = 1  # it came
	await tap(main.sheet.rows.moon_drop.use)
	check(not main.sheet_open() and game.pet.moon_fed == 2 and home.view.is_reacting(), "bought and fed from the bag")
	await tap(home.pet_area)
	check("hand" in home.mood_label.text, "petting gets a reaction")
	game.pet.clean = 20.0
	game.changed.emit()
	await audit("home messy")
	check(home.view.dirt == 5, "stray pixels: %d" % home.view.dirt)
	check(home.bubbles.get_child_count() == 1, "low need bubble")
	check("Low" in home.meters.clean.value_label.text, "low in words")
	check(home.clean_button.caption.text == "Clean (3)", "cloths are counted")
	await tap(home.clean_button)
	check(game.pet.clean > 49.0, "cleaned")
	check(home.clean_button.caption.text == "Clean (2)" and game.held("cloth") == 2, "a cloth is used up")
	check(home.bubbles.get_child_count() == 0, "bubble gone")
	game.bag.cloth = 0
	game.changed.emit()
	await tap(home.clean_button)
	check(game.pet.clean < 51.0 and main.sheet_open() and "None left" in main.sheet.rows.cloth.about.text, "no cloth leads to the bag")
	main.close_sheet()
	# The daily gift.
	site.gift_day -= 1
	game.fetch()
	await frames()
	check(game.held("cloth") == 1 and "free gift" in home.mood_label.text and not game.gift_news, "the gift is announced")
	await audit("home gift")
	home._toast_until = 0
	main._show("collection")
	site.gift_day -= 1
	game.fetch()
	main._show("home")
	check("free gift" in main.screen.mood_label.text, "also when Home was not showing")
	game.bag.cloth = 20
	game.changed.emit()
	await audit("home many cloths")


## Plays the round quickly, catching everything or nothing, until it is over or `enough`.
func play_on(catching: bool, enough: Callable) -> void:
	var spark: Control = main.screen
	await frames()
	spark.set_process(false)
	while not spark.finished and not enough.call():
		spark.step(1.0 / 30.0)
		if catching and spark.started:
			for s: Dictionary in spark.play.sparks.duplicate():
				spark.catch_at(spark._place(s))
	await frames()


func test_mini_game() -> void:
	var home: Control = main.screen
	game.pet.joy = 95.0
	await tap(home.play_button)
	check(main.screen_name == "home", "no play when it had enough")
	# Leaving early gives nothing.
	game.pet.joy = 50.0
	await tap(home.play_button)
	check(main.screen_name == "spark", "play opens the game")
	await audit("spark")
	await tap(main.screen.stop_button)
	check(main.screen_name == "home" and game.pet.joy <= 50.0, "stopping early gives nothing")
	# A whole round in real time, catching what appears.
	await tap(main.screen.play_button)
	var spark: Control = main.screen
	var began := Time.get_ticks_msec()
	while not spark.finished and Time.get_ticks_msec() - began < 30000:
		if spark.started and spark.play.clock < 17 * 60:  # then let the streak go, so there is no overtime
			for s: Dictionary in spark.play.sparks.duplicate():
				if s.age > 20:
					touch(spark.field.global_position + spark._place(s))
		await process_frame
	var took := (Time.get_ticks_msec() - began) / 1000.0
	check(spark.finished and took > 18.0 and took < 24.0, "round lasts about 20 s: %f" % took)
	check(spark.play.score > 10, "lights caught by touch: %d" % spark.play.score)
	check(game.pet.joy > 69.0 and game.pet.joy <= 70.0, "one round of joy: %f" % game.pet.joy)
	await audit("spark result")
	await tap(spark.done_button)
	check(main.screen_name == "home", "done goes home")
	# Overtime: Stop and Back both keep what was caught.
	for way: String in ["stop", "back"]:
		game.pet.joy = 50.0
		var had: float = game.earned.to_float()
		main._show("spark")
		spark = main.screen
		await play_on(true, func() -> bool: return spark.overtime())
		check(spark.overtime() and not spark.finished, "overtime begins")
		await audit("overtime")
		if way == "stop":
			await tap(spark.stop_button)
		else:
			main.notification(Node.NOTIFICATION_WM_GO_BACK_REQUEST)
			await frames()
		check(spark.finished and main.screen == spark and game.earned.to_float() == had + spark.play.score and game.pet.joy > 69.0, way + " in overtime keeps it all")
		await audit("overtime result")
		await tap(spark.done_button)
		check(main.screen_name == "home", "and done goes home")
	# Evolving mid-round waits for the round.
	game.pet.joy = 50.0
	await tap(main.screen.play_button)
	game.pet.age_seconds = 72 * 3600.0 - 1.0
	await wait(2.6)
	check(game.pet.stage == 2 and main.screen_name == "spark", "evolving waits for the round")
	await play_on(false, func() -> bool: return false)
	await tap(main.screen.done_button)
	check(main.screen_name == "evolve", "then the evolve moment shows")
	await tap(main.screen.done_button)
	check(main.screen_name == "home", "and then home")
	# Falling asleep mid-round, then leaving mid-round.
	await fresh_baby(21.0)
	game.pet.joy = 40.0
	main._show("spark")
	await play_on(false, func() -> bool: return main.screen.started)
	set_hour(23.0)
	await play_on(false, func() -> bool: return false)
	check(game.pet.joy <= 40.0, "no joy while asleep")
	await fresh_baby()
	game.pet.joy = 40.0
	await tap(main.screen.play_button)
	skip_hours(100)
	await until("gone")


func test_items() -> void:
	await fresh_baby()
	var home: Control = main.screen
	var sfx := root.get_node("Sfx")
	check(home.bag_button.count_label.text == "0" and not home.net_sign.visible and not home.timer_sign.visible, "nothing at first")
	await tap(home.bag_button)
	check(main.sheet_open() and main.sheet.heading == "Bag", "the bag opens")
	check(main.sheet.rows.size() == 11, "eleven items")
	await audit("bag everyday")
	check(main.sheet.rows.cloth.use.is_visible_in_tree() and not main.sheet.rows.soft_brush.use.is_visible_in_tree(), "everyday things first")
	await tap(main.sheet.page_button)
	check(main.sheet.rows.soft_brush.use.is_visible_in_tree() and not main.sheet.rows.cloth.use.is_visible_in_tree(), "then the special ones")
	await audit("bag empty")
	var rows: Dictionary = main.sheet.rows
	check(rows.soft_brush.buy.modulate.a < 1.0, "too dear")
	await test_buying()
	rows = main.sheet.rows
	await tap(rows.soft_brush.use)
	check("none" in rows.soft_brush.about.text, "says why it cannot be used")
	check(sfx.last_played == "refuse", "with a sound")
	check(main.sheet.wallet_label.text == "Wallet: 0" and main.sheet.earned_label.text == "To collect: 0 Spark", "nothing yet")
	site.earned = 9
	game.fetch()
	await tap(main.sheet.collect_button)
	check(not site.told.has({"quibloom": "collect"}) and "10" in main.sheet.wallet_label.text, "too few to collect: " + main.sheet.wallet_label.text)
	await audit("bag, too few to collect")
	site.wallet_told.emit("")
	main.sheet._collect_note_until = 0
	main.sheet.refresh()
	check("not known" in main.sheet.wallet_label.text and rows.soft_brush.buy.modulate.a == 1.0, "an unknown wallet stops nobody")
	await audit("bag, wallet not known")
	site.earned = 1000
	game.fetch()
	check(main.sheet.earned_label.text == "To collect: 1000 Spark" and home.bag_button.count_label.text == "1000", "coins shown")
	await tap(main.sheet.collect_button)
	check(site.told.has({"quibloom": "collect"}) and game.earned == "0" and main.sheet.wallet_label.text == "Wallet: 1000", "collected")
	for id: String in ["big_sun", "big_moon", "spark_net", "soft_brush"]:
		game.bag[id] = 1
	game.bag.night_timer = 5
	game.changed.emit()
	check(rows.soft_brush.count.text == "You have 1", "what was bought is in the bag")
	await tap(rows.soft_brush.use)
	check(game.held("soft_brush") == 1 and "already clean" in rows.soft_brush.about.text, "a clean pet refuses the brush")
	await tap(rows.night_timer.buy)
	check(game.held("night_timer") == 5 and "at most" in rows.night_timer.about.text, "says the bag is full of these")
	await tap(rows.big_sun.use)
	check("full" in rows.big_sun.about.text and game.held("big_sun") == 1, "a full pet refuses a big drop")
	await tap(rows.night_timer.use)
	check(game.pet.night_timer == 3 and rows.night_timer.about.text == "On for 3 more nights.", "timer on")
	check(sfx.last_played == "used", "using has a sound")
	await tap(rows.night_timer.use)
	check("already on" in rows.night_timer.about.text, "one timer at a time")
	await tap(rows.spark_net.use)
	check(game.net_armed and "Set" in rows.spark_net.about.text, "net set")
	await audit("bag full")
	await tap(sheet_button("Close"))
	check(home.net_sign.visible and home.timer_sign.get_node("Word").text == "3 nights", "home shows both")
	for need: String in ["food", "clean"]:
		game.pet.set(need, 0.0)
	game.changed.emit()
	await audit("home with items and warning")
	await tap(home.bag_button)
	await tap(main.sheet.page_button)
	await tap(main.sheet.rows.soft_brush.use)
	check(not main.sheet_open() and game.pet.clean > 59.0 and home.view.is_reacting(), "brushed, and the pet is in view")
	await tap(home.feed_button)
	await audit("feed panel with big drops")
	await tap(main.sheet.find_child("big_moon", true, false))
	check(game.pet.moon_fed == 2 and game.pet.food > 49.0 and game.held("big_moon") == 0, "big drop from the feed panel")
	game.pet.food = 40.0
	await tap(home.feed_button)
	check(main.sheet.find_child("big_moon", true, false) == null and main.sheet.find_child("big_sun", true, false) != null, "only the big drops you hold")
	main.close_sheet()
	site.wallet_told.emit("999999")
	site.earned = 999999
	game.fetch()
	game.changed.emit()
	await audit("home rich")
	for id: String in game.prices:
		game.bag[id] = game.most(id)
	await tap(home.bag_button)
	await audit("bag rich")
	await tap(main.sheet.rows.cloth.buy)
	check("20 of these" in main.sheet.rows.cloth.about.text, "says the most it can hold")
	await tap(main.sheet.page_button)
	await audit("bag rich, special")
	await tap(main.sheet.page_button)
	await audit("bag rich, skips")
	await tap(main.sheet.rows.skip_day.buy)
	check("5 of these" in main.sheet.rows.skip_day.about.text, "skips fill up too")
	await tap(main.sheet.page_button)
	check(main.sheet.rows.cloth.use.is_visible_in_tree(), "the pages go round")
	main.notification(Node.NOTIFICATION_WM_GO_BACK_REQUEST)
	await frames()
	check(not main.sheet_open(), "back closes the bag")
	await odd_coin(home)
	# The light goes out on its own.
	set_hour(21.5)
	skip_hours(1)
	check(not game.pet.light_on and home.timer_sign.get_node("Word").text == "2 nights", "light out at ten")
	game.pet.joy = 40.0
	set_hour(10)
	game._advance()
	main._show("spark")
	check(game.net_armed, "the net waits for the round to begin")
	var end := Time.get_ticks_msec() + 8000
	while not main.screen.started and Time.get_ticks_msec() < end:
		await process_frame
	check(not game.net_armed and main.screen.play.net and main.screen.bar.value > 19.0, "a full round uses up the net")
	main._show("home")


## A coin with a long name and long amounts still fits everywhere.
func odd_coin(home: Control) -> void:
	var usual: Dictionary = site.options
	site.options = usual.duplicate(true)
	site.options.coin = "A_COIN_WITH_A_VERY_LONG_NAME.32"
	site.options.min_collect = "0.00000001"
	var odd := {"cloth": "0.25", "sun_drop": "0.00000001", "moon_drop": "1000000", "big_sun": "123456.12345678", "skip_day": "0.125"}
	site.options.prices.merge(odd, true)
	site.earned = 123456.125
	site.wallet_told.emit("20999999999.12345678")
	game.fetch()
	check(home.bag_button.count_label.text == "123456", "a long amount is shortened: " + home.bag_button.count_label.text)
	await audit("home, odd coin")
	await tap(home.bag_button)
	for page in 3:
		await audit("bag, odd coin, page %d" % page)
		await tap(main.sheet.page_button)
	check(main.sheet.rows.cloth.buy.text == "Buy 0.25" and main.sheet.rows.sun_drop.buy.text == "Buy\n0.00000001", "prices with decimals: " + main.sheet.rows.sun_drop.buy.text)
	main.close_sheet()
	site.options = usual
	site.earned = 0.0
	game.fetch()


func test_sleep() -> void:
	await fresh_baby(23.0)
	game._advance()
	var home: Control = main.screen
	home._toast_until = 0
	home.refresh()
	check(home.view.mood == "asleep", "asleep at 23:00")
	check("light off" in home.mood_label.text, "asks for the light off")
	await tap(home.light_button)
	check(not game.pet.light_on and home.light_button.caption.text == "Light: off", "light off")
	game.pet.joy = 40.0
	await tap(home.play_button)
	check(main.screen_name == "home" and "asleep" in home.mood_label.text, "no play while asleep")
	skip_hours(9)
	check(game.pet.light_on and home.view.mood != "asleep", "awake at 08:00 with the light on")


func test_warning_and_leave() -> void:
	await fresh_baby()
	var home: Control = main.screen
	check(not home.banner.visible, "no warning at first")
	for need: String in ["food", "clean", "joy", "rest"]:
		game.pet.set(need, 0.0)
	game.changed.emit()
	check(home.banner.visible, "warning shows")
	check("leave for good in 24 hours" in home.banner_time.text.replace("\n", " "), "time in words: " + home.banner_time.text)
	check("asset is destroyed" in home.banner_help.text, "and what that means")
	await audit("home warning")
	for need: String in ["clean", "joy", "rest"]:
		game.pet.set(need, 100.0)
	await tap(home.feed_button)
	await tap(main.sheet.find_child("sun_drop", true, false))
	check(not home.banner.visible, "care ends the warning")
	game.pet.food = 0.0
	game.pet.clean = 0.0
	await tap(home.feed_button)
	site.down = true
	skip_hours(24.5)
	game.fetch()
	check(main.screen_name == "home" and game.pet.is_alive(), "nobody is lost while the site cannot be reached")
	site.down = false
	game.fetch()
	await until("gone")
	check(not main.sheet_open(), "open panel closed")
	check(main.screen.heading.text.replace("\n", " ") == "Your Minquib has left for good", "honest words")
	check("needs were empty" in main.screen.reason.text, "says why")
	check("is being destroyed" in main.screen.asset_line.text and site.quib.asset in main.screen.asset_line.text, "and says what happens to its asset")
	await audit("gone")
	site.quib.status = "burned"
	game.fetch()
	check("has been destroyed" in main.screen.asset_line.text, "and that it happened")
	await tap(main.screen.adopt_button)
	await until("hatch")
	check(site.told.has({"quibloom": "adopt"}), "a new one is paid for")


func test_upkeep() -> void:
	await fresh_baby()
	var home: Control = main.screen
	check(not home.upkeep_button.visible, "nothing to pay in a game without upkeep")
	site.paid_until = site.now() + 30 * 3600.0
	game.fetch()
	check(not home.upkeep_button.visible and not home.banner.visible, "nothing to say while it is paid")
	site.paid_until = site.now() + 5.5 * 3600.0
	game.fetch()
	check(home.upkeep_button.visible and "due in 5 hours" in home.upkeep_button.text and not home.banner.visible, "a hint on the last day: " + home.upkeep_button.text)
	await audit("home, upkeep due")
	for need: String in ["food", "clean", "joy", "rest"]:
		game.pet.set(need, 0.0)
	game.net_armed = true
	game.pet.night_timer = 3
	game.changed.emit()
	await audit("home, upkeep due and warning")
	site.paid_until = site.now() - 1.0
	game.fetch()
	check("hours" in home.banner_time.text and "help it stay" in home.banner_help.text and "overdue" in home.upkeep_button.text, "the sooner reason comes first")
	await audit("home, both warnings")
	for need: String in ["food", "clean", "joy", "rest"]:
		game.pet.set(need, 90.0)
	site.paid_until = site.now() - 10.0
	game.fetch()
	check("in 2 days" in home.banner_time.text.replace("\n", " ") and "upkeep is overdue" in home.banner_help.text, "overdue in words: " + home.banner_time.text)
	await audit("home, upkeep overdue")
	site.paused = true
	game.fetch()
	check(not home.upkeep_button.visible and "paused" in home.banner_time.text, "nothing is due during a pause")
	site.paused = false
	game.fetch()
	check(home.upkeep_button.visible, "and it is again after it")
	await tap(home.upkeep_button)
	check(site.told[-1] == {"quibloom": "upkeep"} and not home.banner.visible and not home.upkeep_button.visible, "the page takes the payment")
	site.paid_until = site.now() - site.GRACE - 1.0
	game.fetch()
	await until("gone")
	check("upkeep was not paid" in main.screen.reason.text, "says why it left")
	await audit("gone, unpaid")


func test_evolve() -> void:
	await fresh_baby()
	game.pet.sun_fed = 3
	game.pet._care_sum = 90.0 * 71 * 3600.0
	game.pet.age_seconds = 71 * 3600.0
	game.bag.skip_hour = 2
	await tap(main.screen.bag_button)
	await tap(main.sheet.page_button)
	await tap(main.sheet.page_button)
	await tap(main.sheet.rows.skip_hour.use)
	check(any_text("It will also grow up."), "the warning says it grows up")
	await tap(sheet_button("Skip 1 hour"))
	await until("evolve")
	check(not main.sheet_open() and game.held("skip_hour") == 1, "the bag closes for the moment")
	check(main.screen.find_children("*", "Label", true, false).any(func(l: Label) -> bool: return "earned 100 Spark " in l.text), "tells of the bonus")
	check(main.screen.heading.text == "It's a Solquib!", "names the form: " + main.screen.heading.text)
	check("sun drops" in main.screen.reason.text, "says why")
	await audit("evolve")
	await tap(main.screen.done_button)
	check(main.screen_name == "home" and main.screen.name_label.text == "Solquib", "home with the new form")
	await wait(1.2)
	check(main.screen_name == "home", "the moment shows once")
	await tap(main.screen.bag_button)
	main.sheet._turn(2)
	await tap(main.sheet.rows.skip_hour.use)
	check(any_text("does not help it"), "says that a grown pet gains nothing")
	await audit("skip warning, grown")
	await tap(sheet_button("Don't skip"))
	check(game.held("skip_hour") == 1, "and it is kept")


## Whether the open panel says this anywhere.
func any_text(part: String) -> bool:
	return main.sheet_open() and main.sheet.find_children("*", "Label", true, false).any(func(l: Label) -> bool: return part in l.text)


func test_collection() -> void:
	await tap(main.screen.collection_button)
	check(main.screen_name == "collection", "collection opens")
	await audit("collection")
	check(main.screen.cards.solquib.known and not main.screen.cards.dusquib.known, "known and unknown forms")
	check(main.screen.cards.size() == 16 and main.screen.cards.minquib.known and not main.screen.cards.rosquib.known, "all sixteen are listed")
	await tap(main.screen.cards.solquib.button)
	check("Solquib: " in main.screen.detail.text, "tells about a known one")
	await tap(main.screen.cards.murkquib.button)
	check("Not met yet" in main.screen.detail.text and not "Murkquib" in main.screen.detail.text, "keeps an unknown one's name")
	await audit("collection detail")
	await tap(main.screen.back_button)
	check(main.screen_name == "home", "back to home")


func test_skips_and_back() -> void:
	await fresh_baby()
	var home: Control = main.screen
	await tap(home.bag_button)
	await tap(main.sheet.page_button)
	await tap(main.sheet.page_button)
	check(main.sheet.rows.skip_day.use.is_visible_in_tree() and not main.sheet.rows.cloth.use.is_visible_in_tree(), "skips have their own page")
	await audit("bag skips")
	game.bag.skip_six = 1
	game.changed.emit()
	var age: float = game.pet.age_seconds
	var food: float = game.pet.food
	await tap(main.sheet.rows.skip_six.use)
	check(main.sheet_open() and main.sheet.heading == "Skip 6 hours?" and game.held("skip_six") == 1, "asks first")
	check(any_text("its needs drop") and main.sheet.find_child("After", true, false) != null, "and says why")
	await audit("skip warning")
	await tap(sheet_button("Don't skip"))
	check(game.held("skip_six") == 1 and game.pet.age_seconds < age + 60.0, "no means no")
	await tap(home.bag_button)
	main.sheet._turn(2)
	await tap(main.sheet.rows.skip_six.use)
	await tap(sheet_button("Skip 6 hours"))
	check(game.held("skip_six") == 0 and game.pet.age_seconds > age + 21599.0, "six hours older")
	check(game.pet.food < food - 80.0 and game.pet.joy <= 0.0, "and hungry: %f" % game.pet.food)
	check(not main.sheet_open() and "grows up in 65 hours" in home.mood_label.text, "says how long is left: " + home.mood_label.text)
	# From here a day would lose it.
	game.pet.food = 0.0
	game.pet.neglect_seconds = 3600.0
	game.bag.skip_day = 1
	game.changed.emit()
	await tap(home.bag_button)
	main.sheet._turn(2)
	await tap(main.sheet.rows.skip_day.use)
	check(any_text("will leave for good"), "warns of losing it")
	await audit("skip warning, last")
	await tap(sheet_button("Skip and lose Minquib"))
	await until("gone")
	await fresh_baby()
	home = main.screen
	await audit("home after a skip")
	await tap(home.bag_button)
	main.notification(Node.NOTIFICATION_WM_GO_BACK_REQUEST)
	await frames()
	check(not main.sheet_open() and main.screen_name == "home", "back closes the panel")
	check(not main.go_back() and main.screen_name == "home", "and does nothing at home")
	for from: String in ["collection", "spark"]:
		main._show(from)
		main.notification(Node.NOTIFICATION_WM_GO_BACK_REQUEST)
		check(main.screen_name == "home", "back leaves " + from)


## The app starts and finds that the pet grew up, or left, in the meantime.
func test_closed_app() -> void:
	await fresh_baby()
	game.pet.moon_fed = 2
	game.pet.age_seconds = 72 * 3600.0 - 10.0
	game.pet._care_sum = 90.0 * game.pet.age_seconds
	main.free()
	move_clock(60.0)
	game._advance()
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await until("evolve")
	check(main.screen.heading.text == "It's a Lunquib!", "evolved while closed")
	await tap(main.screen.done_button)
	main.free()
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await until("home")
	main.free()
	move_clock(200 * 3600.0)
	game._advance()
	main = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await until("gone")
	check("Lunquib" in main.screen.heading.text, "left while closed")


func test_settings() -> void:
	await fresh_baby()
	var sfx := root.get_node("Sfx")
	await tap(main.screen.settings_button)
	await tap(sheet_button("Sound: on"))
	check(not sfx.enabled, "sound off")
	sfx.last_played = ""
	await tap(sheet_button("Close"))
	await tap(main.screen.pet_area)
	check(sfx.last_played == "", "silent when off")
	await tap(main.screen.settings_button)
	await tap(sheet_button("Sound: off"))
	await tap(sheet_button("Close"))
	await tap(main.screen.pet_area)
	check(sfx.enabled and sfx.last_played == "pet", "sound back on")
	await tap(main.screen.settings_button)
	await audit("settings")
	await tap(sheet_button("Burn my quib for a new one"))
	check(site.told[-1] == {"quibloom": "reroll"} and game.pet.is_alive(), "the page asks before anything is burned")
	game.pet.stage = 0
	main._open_settings()
	check(main.sheet.find_children("*", "Button", true, false).size() == 2, "an egg cannot be burned")
	main.close_sheet()
	game.pet.stage = 1


## The site refuses, or cannot be reached.
func test_trouble() -> void:
	await fresh_baby()
	check(not main.notice.visible, "no notice while all is well")
	game.pet.clean = 40.0
	site.prompt = false  # as in real life, the answer takes a moment
	site.refusal = "Your pet is clean already."
	await tap(main.screen.clean_button)
	check(main.notice.visible and main.notice_label.text == "Your pet is clean already.", "says why it was refused")
	check(not "shiny" in main.screen.mood_label.text, "and no longer that it worked")
	site.prompt = true
	main._notice_until = 0
	site.down = true
	await tap(main.screen.clean_button)
	check(main.notice.visible and "No connection" in main.notice_label.text, "says that the connection is gone")
	check(main.get_viewport_rect().encloses(main.notice.get_global_rect()), "where it can be read")
	game.pet.joy = 40.0
	await tap(main.screen.play_button)
	check(main.screen_name == "home", "no round without a connection")
	site.down = false
	game.fetch()
	check(not main.notice.visible, "and that it is back")
	# Paused.
	site.paused = true
	game.fetch()
	check(main.screen.banner.visible and "paused" in main.screen.banner_time.text, "says that the game is paused")
	await audit("home paused")
	await tap(main.screen.play_button)
	check(main.screen_name == "home" and "paused" in main.screen.mood_label.text, "no round either")
	game.pet.food = 40.0
	main.screen._toast_until = 0
	await tap(main.screen.feed_button)
	check(not main.sheet_open() and "paused" in main.screen.mood_label.text, "nor feeding")
	await tap(main.screen.bag_button)
	var asked: int = site.told.size()
	await tap(main.sheet.rows.cloth.buy)
	check(site.told.size() == asked and "paused" in main.sheet.rows.cloth.about.text, "nor buying")
	await audit("bag paused")
	main.close_sheet()
	site.paused = false
	game.fetch()
	check(not main.screen.banner.visible, "until it opens again")
	game.pet.joy = 40.0
	site.refusal = "Your pet is asleep."
	await tap(main.screen.play_button)
	await until("home")
	check("asleep" in main.notice_label.text, "and closes when the site refuses it")
	main._notice_until = 0


func test_words() -> void:
	var w: GDScript = load("res://scripts/ui/words.gd")
	for pair: Array in [["0", "0"], ["12.5", "12.5"], ["999999", "999999"], ["1000000", "99999+"], ["12345.678", "12345"], ["123.45678", "123.45"], ["0.00012345", "0.0001"], ["0.00000001", "<0.0001"]]:
		check(w.brief(pair[0]) == pair[1], "%s in brief: %s" % [pair[0], w.brief(pair[0])])
	check(w.duration(20) == "less than a minute", "seconds")
	check(w.duration(3660) == "1 hour 1 minute", "singular")
	check(w.duration(86400) == "24 hours", "whole hours")
	check(w.join(["a", "b", "c"]) == "a, b and c", "join")


func test_safe_area() -> void:
	var m: Vector4 = main.insets_for(Rect2(0, 90, 1080, 2250), Vector2(1080, 2400), Vector2(360, 800))
	check(is_equal_approx(m.y, 34.0) and is_equal_approx(m.w, 24.0) and m.x == 12.0, "notch insets %s" % m)
