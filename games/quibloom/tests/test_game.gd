extends SceneTree
## How the Game autoload works with the site: what shows at once, and who is right in the end.
## godot --headless --path . -s tests/test_game.gd

const H := 3600.0

var game: Node
var site: RefCounted
var checks := 0
var failures := 0
var heard: Array[String] = []
var troubles: Array[String] = []
var counts: Array[Dictionary] = []


func _initialize() -> void:
	_run()


func _run() -> void:
	await process_frame
	for test: Callable in [starting, acting, order, refused, lost, lost_rounds, rounds, limits, options, pausing, items, gifts, clock, quibs, upkeep]:
		await start()
		await test.call()
		game.free()
	print("test_game: %d checks, %d failed" % [checks, failures])
	quit(1 if failures > 0 else 0)


func ok(value: bool, what: String) -> void:
	checks += 1
	if not value:
		failures += 1
		printerr("FAIL: ", what)


func frames(n := 3) -> void:
	for i in n:
		await process_frame


## A Game of its own with a site of its own. It is noon there.
func start() -> void:
	heard = []
	troubles = []
	counts = []
	site = load("res://tests/stand_in_site.gd").new()
	site.offset = -fposmod(site.now(), 24 * H) + 12 * H
	site.fresh()
	site.adopt(1)  # a fernquib
	game = load("res://scripts/game.gd").new()
	game.site = site
	game.event.connect(func(e: String) -> void: heard.append(e))
	game.trouble.connect(func(line: String) -> void: troubles.append(line))
	game.counted.connect(func(told: Dictionary) -> void: counts.append(told))
	root.add_child(game)


## The same with a baby, `hours` old.
func baby(hours := 5.0) -> void:
	await frames()
	game.hatch(1.0)
	await frames()
	await pass_time(hours)
	heard = []
	site.sent.clear()


func pass_time(hours: float) -> void:
	site.offset += hours * H
	game.fetch()
	await frames()


func same() -> bool:
	return game.pet.stage == site.pet.stage and absf(game.pet.food - site.pet.food) < 0.1 and absf(game.pet.clean - site.pet.clean) < 0.1 \
		and absf(game.pet.joy - site.pet.joy) < 0.1 and game.pet.light_on == site.pet.light_on \
		and site.bag.keys().all(func(id: String) -> bool: return game.held(id) == site.bag[id])


func starting() -> void:
	site.down = true
	await frames()
	ok(not game.known and game.lost == game.NO_CONNECTION, "nothing is known without the site")
	ok(not game.hatch(1.0) and game.pet.stage == Pet.Stage.EGG, "and nothing hatches")
	site.down = false
	game.retry()
	ok(game.lost == "", "retrying says nothing is wrong")
	await frames()
	ok(game.known and game.held("sun_drop") == 4 and game.next_baby == "fernquib", "then the state arrives")
	ok(site.told == [{"quibloom": "earned", "earned": "0"}], "the page hears what was earned")
	for i in 3:
		game.hatch(0.3)
	game.fetch()
	await frames()
	ok(is_equal_approx(game.pet.hatch_progress, 0.9), "the state leaves the egg warm")
	ok(game.hatch(0.2) and game.pet.form == "fernquib", "the site's baby hatches")
	ok(site.sent[-1] == {"action": "hatch", "utc_offset": game._utc_offset()}, "and the site is told")
	await frames()
	ok(site.pet.form == "fernquib" and same() and heard == ["hatched"], "both agree")


func acting() -> void:
	await baby()
	site.holding = true
	ok(game.feed("sun") and game.pet.sun_fed == 1 and game.held("sun_drop") == 3, "fed before any answer")
	ok(not game.feed("cake") and not game.use("big_sun") and site.sent.size() == 1, "what cannot be done is not sent")
	site.release()
	ok(same(), "and still after it")
	site.holding = false
	ok(game.wipe() and game.held("cloth") == 2, "wiped")
	game.toggle_light()
	await frames()
	ok(site.sent.slice(1) == [{"action": "wipe"}, {"action": "light", "on": false}], "sent as agreed")
	ok(heard == ["fed_sun", "wiped", "light"] and same(), "events in order")


func order() -> void:
	await baby()
	site.holding = true
	game.feed("sun")
	game.wipe()
	game.toggle_light()
	ok(site.sent.size() == 1, "one at a time")
	site.release()
	ok(site.sent.size() == 2 and game.held("cloth") == 2 and not game.pet.light_on, "an old answer does not undo newer actions")
	site.release()
	site.release()
	ok(site.sent.map(func(a: Dictionary) -> String: return a.action) == ["feed", "wipe", "light"], "in order")
	site.holding = false
	await frames()
	ok(same(), "both agree at the end")


func refused() -> void:
	await baby()
	site.refusal = "No thanks."
	ok(game.feed("sun") and game.held("sun_drop") == 3, "shown at first")
	await frames()
	ok(game.held("sun_drop") == 4 and game.pet.sun_fed == 0 and same(), "taken back")
	ok(troubles == ["No thanks."] and heard == ["fed_sun", "undone"], "with the site's reason")


func lost() -> void:
	await baby()
	site.down = true
	game.feed("sun")
	game.wipe()
	await frames()
	ok(game.lost != "" and game.held("sun_drop") == 4 and game.held("cloth") == 3 and game.pet.sun_fed == 0, "nothing happened")
	ok(not game.feed("sun") and not game.wipe() and not game.use("sun_drop") and site.sent.size() == 1 and game.blocked() == game.NO_CONNECTION, "nothing can be done")
	var age: float = game.pet.age_seconds
	game._clock_shift += H
	game._on_tick()
	ok(game.pet.age_seconds == age, "and time does not go on")
	game._clock_shift -= H
	site.down = false
	site.sent.clear()
	for i in 6:
		game._on_tick()
	await frames()
	ok(game.lost == "" and site.sent == [{}] and same(), "it looks again by itself")
	# The action arrived, but not the answer.
	site.swallow = true
	game.feed("moon")
	await frames()
	ok(game.held("moon_drop") == 4, "looks as if nothing happened")
	site.swallow = false
	game.fetch()
	await frames()
	ok(game.held("moon_drop") == 3 and same(), "until the site says that it did")
	ok(troubles.is_empty(), "no one is told off")


## Plays the round that the site began, catching the first `most` lights.
func played(most: int) -> SparkRound:
	var play := SparkRound.new(game.open_round.seed, int(game.open_round.width), int(game.open_round.height), game.open_round.net)
	while not play.finished:
		play.tick()
		if play.taps.size() < most and not play.sparks.is_empty():
			play.tap(play.sparks[0].x / 1000, play.sparks[0].y / 1000)
	return play


func lost_rounds() -> void:
	await baby()
	game.start_round(336, 500)
	await frames()
	var play := played(9)
	site.down = true
	ok(game.end_round(play.taps, play.clock), "a round ends without a connection")
	await frames()
	ok(game.lost != "" and site.earned == 0.0 and counts.is_empty(), "and waits")
	site.down = false
	game.fetch()
	await frames()
	ok(play.score >= 9 and site.earned == play.score and game.earned == str(play.score) and counts[-1].score == play.score and same(), "sent again later")
	site.pet.joy = 20.0
	await pass_time(0)
	game.start_round(336, 500)
	await frames()
	play = played(5)
	var before: float = site.earned
	site.swallow = true
	game.end_round(play.taps, play.clock)
	await frames()
	site.swallow = false
	game.fetch()
	await frames()
	ok(site.earned == before + play.score and game.earned.to_float() == site.earned and troubles.is_empty(), "never counted twice")
	ok(counts.size() == 2 and counts[-1].earned == "", "and the screen hears that it arrived")
	# No connection at the start.
	site.down = true
	game.start_round(336, 500)
	await frames()
	ok(heard[-1] == "round_refused" and game.open_round.is_empty(), "no round without a connection")
	site.down = false
	site.sent.clear()
	game.fetch()
	await frames()
	ok(site.sent == [{}], "and it is not asked for again")


func rounds() -> void:
	await baby()
	site.bag.spark_net = 1
	await pass_time(0)
	ok(game.use("spark_net") and game.net_armed, "net set")
	game.start_round(336, 500)
	ok(game.open_round.is_empty(), "a round needs the site")
	await frames()
	ok(game.open_round.net and game.open_round.seed.length() == 64 and game.open_round.width == 336 and not game.net_armed, "it draws the seed, and the net is used")
	var play := played(12)
	ok(game.end_round(play.taps, play.clock) and heard == ["used_spark_net", "played"], "the pet liked it")
	await frames()
	ok(counts == [{"score": play.score, "counted": play.score, "earned": str(play.score)}] and same(), "the site finds the same score")
	ok(site.told[-1] == {"quibloom": "earned", "earned": str(play.score)}, "the page hears of it")
	# A round nobody waits for any more.
	site.holding = true
	game.start_round(336, 500)
	game.leave_round()
	game.start_round(300, 400)
	site.release()
	ok(game.open_round.is_empty(), "an old answer does not begin the new round")
	site.release()
	ok(game.open_round.width == 300, "its own does")
	site.holding = false
	game.end_round([[3, 5, 5]], 7)
	await frames()
	ok(counts[-1] == {} and troubles.size() == 1, "a made-up round does not count")
	site.refusal = "Your pet is asleep."
	game.start_round(336, 500)
	await frames()
	ok(heard[-1] == "round_refused" and troubles[-1] == "Your pet is asleep.", "a round can be refused")


func limits() -> void:
	await baby()
	site.catches_left = 5
	site.options.per_catch = "0.25"
	await pass_time(0)
	game.start_round(336, 500)
	await frames()
	var play := played(12)
	game.end_round(play.taps, play.clock)
	await frames()
	ok(counts == [{"score": play.score, "counted": 5, "earned": "1.25"}] and game.catches_left == 0 and game.earned == "1.25", "no more than the day allows")


func options() -> void:
	site.options = {
		"coin": "TREAT", "prices": {"cloth": "0.25"}, "per_catch": "0", "grown_bonus": "0.5", "min_collect": "1.5",
		"daily_gift": false, "speed_percent": 200, "grow_hours": 10, "leave_hours": 5,
	}
	site.fresh()
	site.adopt(1)
	await baby(2.0)
	ok(game.coin == "TREAT" and game.prices == {"cloth": "0.25"} and game.min_collect == "1.5" and not game.daily_gift, "all come from the site")
	ok(absf(game.pet.food - 44.0) < 0.1 and is_equal_approx(game.pet.seconds_to_evolve(), 8 * H), "the pet lives by them")
	game._clock_shift += 0.5 * H
	game._on_tick()
	ok(absf(game.pet.food - 30.0) < 0.1, "between two answers too")
	await pass_time(20.0)
	ok(game.pet.stage == Pet.Stage.GONE and same(), "and leaves by them")


func pausing() -> void:
	await baby()
	site.paused = true
	await pass_time(0)
	var food: float = game.pet.food
	game._clock_shift += 3 * H
	game._on_tick()
	ok(game.pet.food == food, "time stands still")
	ok(not game.feed("sun") and not game.use("cloth") and game.blocked() == game.PAUSED, "nothing can be done")
	game.toggle_light()
	ok(game.pet.light_on and troubles == [game.PAUSED], "and it says why")
	site.sent.clear()
	site.paused = false
	await pass_time(1)
	ok(game.feed("sun"), "then all goes on")


func items() -> void:
	await baby()
	for id: String in game.prices:
		site.bag[id] = 2
	await pass_time(0)
	ok(game.use("big_sun") and game.pet.sun_fed == 2, "big drop")
	ok(game.use("soft_brush") and game.use("night_timer") and not game.use("night_timer"), "one timer at a time")
	ok(game.use("big_moon") and not game.use("sun_drop") and game.held("sun_drop") == 2, "a full pet keeps the drop in the bag")
	await frames()
	ok(same() and game.held("night_timer") == 1, "both agree")
	var age: float = game.pet.age_seconds
	ok(game.use("skip_hour") and game.pet.age_seconds > age + H - 1, "an hour older")
	await frames()
	ok(same(), "on the site too")
	site.bag.skip_day = 5
	await pass_time(0)
	for i in 3:
		game.use("skip_day")
	ok("left" in heard and game.pet.stage == Pet.Stage.GONE, "it left")
	await frames()
	ok(site.pet.stage == Pet.Stage.GONE, "for real")
	game.pick("cloth", 2)
	game.pick("big_sun", 1)
	game.pick("moon_drop", 0)
	ok(game.held("cloth") == 2 and game.order() == {"cloth": 2, "big_sun": 1}, "picking pays nothing yet")
	var had: int = game.held("big_sun")
	game.buy()
	await frames()
	ok(site.told.has({"quibloom": "buy", "items": {"cloth": 2, "big_sun": 1}}) and game.wallet == "476", "bought through the page in one payment")
	ok(game.held("cloth") == 4 and game.held("big_sun") == had + 1, "and in the bag")
	game.pick("cloth", 99)
	ok(game.picked("cloth") == game.BASIC_MAX - 4, "never more than fits")
	game.pick("cloth", 0)
	game.collect()
	ok(site.told.has({"quibloom": "collect"}), "collecting too")


func gifts() -> void:
	await baby()
	site.holding = true
	game.feed("sun")
	await pass_time(20)
	site.release()
	site.release()
	ok(game.gift_news and heard.count("gift") == 1 and game.held("cloth") == 4, "a gift from the site")
	site.release()
	ok(heard.count("gift") == 1, "is told once")


func clock() -> void:
	await baby()
	ok(absf(game.now() - site.now()) < 1.0, "the site's clock counts")
	var food: float = game.pet.food
	game._clock_shift += H
	game._on_tick()
	ok(is_equal_approx(snappedf(food - game.pet.food, 0.1), 14.0), "time goes on between answers")
	ok(site.sent.is_empty(), "without asking each time")
	game._clock_shift += 12 * H
	game._on_tick()
	for i in 3:
		game._on_tick()
	await frames()
	ok("slept" in heard and site.sent == [{}], "but soon after something happened")
	ok(absf(game.now() - site.now()) < 1.0 and same(), "and then the site is right")
	site.sent.clear()
	for i in 125:
		game._on_tick()
	await frames()
	ok(site.sent == [{}], "and every couple of minutes")
	site.shown.emit(false)
	site.shown.emit(true)
	await frames()
	ok(site.sent.size() == 2, "and when the tab is shown")


func quibs() -> void:
	site.fresh()
	await frames()
	ok(game.needs_quib and game.quib.is_empty() and game.burn_rule != "" and not game.hatch(1.0), "no quib, no hatching")
	game.adopt()
	await frames()
	ok(site.told.has({"quibloom": "adopt"}) and not game.needs_quib and game.quib.name == null and game.quib.looks.keys() == ["egg"], "an egg keeps its secret")
	ok(game.hatch(1.0), "it hatches")
	await frames()
	var looks: Dictionary = game.quib.looks
	ok(game.quib.name != null and looks.has(game.pet.form), "and is known")
	game.fetch()
	await frames()
	ok(is_same(game.quib.looks, looks), "a look that stays the same is not made again")
	game._clock_shift += 100 * H
	game._on_tick()
	ok(game.pet.is_alive() and game._until_fetch <= game.FETCH_SOON, "only the site can say that it left")
	await pass_time(100)
	ok(game.pet.stage == Pet.Stage.GONE and game.needs_quib and game.quib.status == "left", "then it did")


func upkeep() -> void:
	await baby()
	ok(game.upkeep_left() == INF and game.unpaid_left() == -1.0, "nothing to pay")
	site.paid_until = site.now() + 2 * H
	await pass_time(0)
	ok(absf(game.upkeep_left() - 2 * H) < 1.0 and game.unpaid_left() == -1.0, "paid for now")
	game._clock_shift += 3 * H
	ok(absf(game.upkeep_left() + H) < 1.0 and absf(game.unpaid_left() - 71 * H) < 1.0, "the clock runs between answers")
	site.paused = true
	await pass_time(0)
	var left: float = game.upkeep_left()
	game._clock_shift += 5 * H
	ok(game.upkeep_left() == left, "but not during a pause")
