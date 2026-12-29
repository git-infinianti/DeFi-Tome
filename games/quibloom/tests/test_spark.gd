extends SceneTree
## Catching lights on a stepped clock: the feel, the awards, and what players earn. The rules
## themselves are SparkRound, which the tests of the site compare with its own copy. Run:
## QUIBLOOM_SAVE=/tmp/quibloom_spark.json godot --headless --path . -s tests/test_spark.gd
## Add `-- shots` under xvfb-run (with --rendering-driver opengl3) to save pictures into shots/ instead.

const STEP := 1.0 / 30.0
const ROUNDS := 200
const MACHINE_ROUNDS := 5  # these are long and all alike
const TOO_LONG := 600.0  # no round may go on like this

var game: Node
var checks := 0
var failures := 0


func _init() -> void:
	if OS.get_environment("QUIBLOOM_SAVE") == "":
		OS.set_environment("QUIBLOOM_SAVE", OS.get_temp_dir().path_join("quibloom_test_spark_%d.json" % OS.get_process_id()))


func _initialize() -> void:
	_run()


func check(ok: bool, what: String) -> void:
	checks += 1
	if not ok:
		failures += 1
		printerr("FAIL: ", what)


func _run() -> void:
	await process_frame
	game = root.get_node("Game")
	game.site.follow = game
	game.site.prompt = true
	game.site.catches_left = 1000000
	game.fetch()
	# Midday, so that the pet is awake.
	var local: float = game.now() + game._utc_offset()
	game.site.offset += fposmod(43200.0 - fposmod(local, 86400.0), 86400.0)
	game.site.adopt()
	game.fetch()
	game.hatch(1.0)
	root.get_node("Sfx").enabled = false
	seed(20)
	if "shots" in OS.get_cmdline_user_args():
		await _shots()
	else:
		await _tests()
		print("test_spark: %d checks, %d failures" % [checks, failures])
	var path := OS.get_environment("QUIBLOOM_SAVE")
	for f: String in [path, path + ".tmp", path + ".cfg"]:
		if FileAccess.file_exists(f):
			DirAccess.remove_absolute(f)
	quit(1 if failures > 0 or (checks < 30 and not "shots" in OS.get_cmdline_user_args()) else 0)


## A round on our own clock, sized like a 360x640 phone.
func open(net := false) -> Control:
	game.net_armed = net
	var g : Control = load("res://scripts/ui/spark_game.gd").new()
	var holder := Control.new()
	holder.size = Vector2(336, 616)
	root.add_child(holder)
	holder.add_child(g)
	g.set_process(false)
	g.set_anchors_and_offsets_preset(Control.PRESET_FULL_RECT)
	await process_frame
	g.ask()
	return g


func seconds(g: Control) -> float:
	return g.play.clock / 60.0


## The lights as a player sees them: pos, vel (pixels a second), age and life (seconds).
func lights(g: Control, bad := false) -> Array[Dictionary]:
	var seen: Array[Dictionary] = []
	for s: Dictionary in g.play.statics if bad else g.play.sparks:
		seen.append({"id": s.id, "pos": g._place(s), "vel": Vector2(s.vx, s.vy) * 0.06, "age": s.age / 60.0, "life": s.life / 60.0, "gold": s.gold})
	return seen


## The same light a moment later. One that is gone stays where it was.
func _live(g: Control, light: Dictionary) -> Dictionary:
	for s in lights(g) + lights(g, true):
		if s.id == light.id:
			return s
	return light


func close(g: Control) -> void:
	g.get_parent().free()


func skip_ready(g: Control) -> void:
	while not g.started:
		g.step(STEP)


## A machine: catches every light on the frame it appears and never touches static.
func play_perfect(g: Control) -> void:
	while not g.finished and seconds(g) < TOO_LONG:
		g.step(STEP)
		for s in lights(g):
			g.catch_at(s.pos)


## Two thumbs and full attention: sees a light after about 0.3 s, goes for the one that
## will vanish first, needs about 0.28 s to get there, and rarely slips.
func play_skilled(g: Control) -> void:
	var wait := 0.0
	var target: Dictionary = {}
	while not g.finished and seconds(g) < TOO_LONG:
		g.step(STEP)
		wait -= STEP
		if wait > 0.0:
			continue
		if not target.is_empty():
			target = _live(g, target)
			g.catch_at(target.pos - target.vel * 0.04 + Vector2(randfn(0, 9), randfn(0, 9)))
			target = {}
			if randf() < 0.01:
				wait = 0.6
			continue
		var first := INF
		for s: Dictionary in lights(g):
			if s.age > 0.3 and s.life - s.age < first:
				first = s.life - s.age
				target = s
		if not target.is_empty():
			wait = randf_range(0.22, 0.34)


## One thumb and ordinary attention. It notices a light after about half a second,
## picks one, takes a moment to get there, lands a little off, and aims where the
## light was a moment ago. Now and then it looks away, or goes for static.
func play_casual(g: Control) -> void:
	var wait := 0.6
	var target: Dictionary = {}
	while not g.finished and seconds(g) < TOO_LONG:
		g.step(STEP)
		wait -= STEP
		if wait > 0.0:
			continue
		if not target.is_empty():
			target = _live(g, target)
			g.catch_at(target.pos - target.vel * 0.12 + Vector2(randfn(0, 17), randfn(0, 17)))
			target = {}
			wait = randf_range(0.15, 0.45)
			if randf() < 0.12:
				wait += 1.2
			continue
		var pool := lights(g)
		if randf() < 0.05 and not g.play.statics.is_empty():
			pool = lights(g, true)
		var seen := pool.filter(func(s: Dictionary) -> bool: return s.age > 0.45)
		if not seen.is_empty():
			target = seen.pick_random()
			wait = randf_range(0.35, 0.75)


## What a kind of player gets out of a round: average and highest score, how often
## overtime comes, how long it then lasts, and the longest round of all.
func earnings(who: String, player: Callable, net: bool, rounds := ROUNDS) -> Dictionary:
	var scores: Array[int] = []
	var extra: Array[float] = []
	var streaks := 0.0
	var longest := 0.0
	var pace := 0.0
	for i in rounds:
		var g: Control = await open(net)
		skip_ready(g)
		player.call(g)
		scores.append(g.play.score)
		streaks += g.play.best_streak
		longest = maxf(longest, seconds(g))
		pace = maxf(pace, g.play.score / seconds(g))
		if g.overtime():
			extra.append(seconds(g) - g.FULL_ROUND)
		close(g)
	extra.sort()
	var mean: float = scores.reduce(func(a: int, b: int) -> int: return a + b) / float(rounds)
	var r := {"mean": mean, "top": scores.max(), "often": extra.size() / float(rounds), "longest": longest,
		"extra": extra[extra.size() / 2] if not extra.is_empty() else 0.0}
	print("%s, %s: %.1f sparks (best %d), streak %.1f, overtime in %d%% for %.1f s (middle half %.1f to %.1f), longest round %.0f s, at most %.1f sparks a second" % [
		who, "net" if net else "plain", mean, r.top, streaks / rounds, roundi(r.often * 100.0), r.extra,
		extra[extra.size() / 4] if extra else 0.0, extra[extra.size() * 3 / 4] if extra else 0.0, longest, pace])
	return r


func _tests() -> void:
	await _test_catching()
	await _test_overtime()
	await _test_awards()
	await _test_limits()
	await _test_refused()
	await _test_away()
	game.site.catches_left = 1000000
	game.fetch()
	var plain := {}
	for net: bool in [false, true]:
		var casual := await earnings("casual", play_casual, net)
		var skilled := await earnings("skilled", play_skilled, net)
		var perfect := await earnings("machine", play_perfect, net, MACHINE_ROUNDS)
		if net:
			check(casual.mean > plain.mean * 1.3, "a net is clearly felt: %f, %f without" % [casual.mean, plain.mean])
		else:
			plain = casual
			check(casual.mean > 11.0 and casual.mean < 17.0, "casual earns about 14: %f" % casual.mean)
		check(skilled.often > 0.4, "skilled players often reach overtime: %f" % skilled.often)
		# The seeds differ each time, and with a net the middle lies between 7.5 and 9.
		check(skilled.extra > 6.0 and skilled.extra < 32.0, "and last a while in it: %f" % skilled.extra)
		check(skilled.mean > casual.mean * 1.5, "skill pays")
		check(perfect.longest < TOO_LONG, "even a machine is beaten: %f" % perfect.longest)


## Lets the site answer as in real life, a moment later.
func _answer() -> void:
	for i in 3:
		await process_frame


## The next light, once it can be seen well.
func _next(g: Control, bad := false) -> Dictionary:
	while not g.finished:
		for s in lights(g, bad):
			if s.age > 0.3 and not s.gold:
				return s
		g.step(STEP)
	return {}


func _test_catching() -> void:
	var g: Control = await open()
	g.step(STEP)
	check(not g.started and "20 seconds left" == g.time_label.text, "the round waits for Ready")
	skip_ready(g)
	check(not g.catch_at(Vector2(5, 5)) and g.play.taps.is_empty(), "a tap on nothing does no harm")
	var s := _next(g)
	check(g.catch_at(s.pos + Vector2(12, 9)) and g.play.score == 1 and g.streak_label.text == "1", "a near tap catches")
	check(g.score_label.text == "1 light" and g.view.delight > 0.0, "and the pet is pleased")
	check(g._pops[-1].pos.distance_to(s.pos) < 1.0, "the pop is where the light was")
	s = _next(g, true)
	var at: Vector2 = s.pos
	# A light may be nearer than the static.
	while not g.finished and g._pops.filter(func(p: Dictionary) -> bool: return p.color == g.Art.STATIC_COLOR).is_empty():
		s = _next(g, true)
		at = s.pos
		g.catch_at(at)
	check(g.play.streak == 0 and g.view.delight == 0.0, "static ends the streak")
	close(g)
	# Whatever the size of the field becomes, the lights stay in it and can be caught.
	g = await open()
	skip_ready(g)
	g.get_parent().size = Vector2(600, 400)
	await process_frame
	await process_frame
	var inside := true
	for i in 300:
		g.step(STEP)
		for l in lights(g):
			inside = inside and Rect2(Vector2.ZERO, g.field.size).has_point(l.pos)
	s = _next(g)
	check(inside and g.catch_at(s.pos), "a round fits a window that changed its size")
	close(g)
	# Smooth on any screen.
	g = await open()
	skip_ready(g)
	s = _next(g)
	var seen: Array[Vector2] = []
	for i in 8:
		g.step(1.0 / 240.0)
		for l: Dictionary in g.play.sparks:
			if l.id == s.id:
				seen.append(g._drawn_at(l))
	var even := seen.size() == 8
	for i in range(1, seen.size()):
		even = even and seen[i].distance_to(seen[i - 1]) > 0.01 and seen[i].distance_to(seen[i - 1]) < 1.0
	check(even, "lights move between two ticks: %s" % [seen])
	close(g)


## A round that has just gone into overtime.
func in_overtime() -> Control:
	var g: Control
	while true:
		g = await open()
		skip_ready(g)
		while not g.finished and not g.overtime():
			_grab(g)
		if g.overtime():
			return g
		close(g)
	return g


func _test_overtime() -> void:
	game.pet.joy = 40.0
	var before: float = game.site.earned
	var g := await in_overtime()
	check(game.site.earned == before, "nothing is counted before the end")
	for i in 90:
		_grab(g)
	check(not g.finished and "+3 seconds" in g.time_label.text, "overtime is timed: " + g.time_label.text)
	var score: int = g.play.score
	g.stop_button.pressed.emit()
	check(g.finished and g.result != null and game.site.earned == before + score, "stop in overtime keeps it all")
	check(absf(game.pet.joy - 60.0) < 0.1 and not g.stop(), "once")
	close(g)
	# Hiding the tab ends it, as nobody knows whether it comes back.
	before = game.site.earned
	g = await in_overtime()
	score = g.play.score
	g.notification(Node.NOTIFICATION_APPLICATION_PAUSED)
	check(g.finished and game.site.earned == before + score, "hiding the tab keeps it all")
	close(g)
	# So does a screen that is closed, and an idle player.
	before = game.site.earned
	g = await in_overtime()
	score = g.play.score
	close(g)
	check(game.site.earned == before + score, "closing the screen keeps it all")
	g = await in_overtime()
	while not g.finished:
		g.step(STEP)
	check(seconds(g) < 25.0, "an idle player's overtime ends soon: %f" % seconds(g))
	close(g)


func _test_awards() -> void:
	game.pet.joy = 40.0
	var before: float = game.site.earned
	var g: Control = await open(true)
	check("around it" in _words(g), "the net is announced")
	skip_ready(g)
	check(g.play.net and not game.net_armed, "and used up")
	play_casual(g)
	var score: int = g.play.score
	check(g.finished and score > 0 and game.site.earned == before + score, "the site counts the same: %d" % score)
	check(absf(game.pet.joy - 60.0) < 0.1, "one round of joy: %f" % game.pet.joy)
	check(g.done_button.visible and not g.stop_button.visible, "the result shows")
	check(g._title.text == "You earned %d Spark" % score and not "today" in g._note.text, "in coins: " + g._title.text)
	check(not g.catch_at(Vector2(100, 100)), "nothing to catch afterwards")
	close(g)
	# Stopping early.
	before = game.site.earned
	g = await open()
	skip_ready(g)
	_grab(g)
	var went: Array[String] = []
	g.go.connect(func(to: String) -> void: went.append(to))
	g.stop_button.pressed.emit()
	close(g)
	check(went == ["home"] and game.site.earned == before and game.open_round.is_empty(), "stopping early gives nothing")
	# Nothing caught.
	g = await open()
	skip_ready(g)
	while not g.finished:
		g.step(STEP)
	check(absf(seconds(g) - 20.0) < 0.05 and g._title.text == "No lights this time" and not g._note.visible, "an empty round earns nothing")
	close(g)


## The site counts less than was caught.
func _test_limits() -> void:
	for left: int in [4, 0]:
		game.site.catches_left = left
		game.fetch()
		var g: Control = await open()
		check(("just for fun" in _words(g)) == (left == 0), "says so before the round when nothing counts any more")
		skip_ready(g)
		game.site.prompt = false
		play_casual(g)
		check("Counting" in g._note.text, "waits for the site")
		await _answer()
		game.site.prompt = true
		check("You caught %d" % g.play.score in g._note.text and "tomorrow" in g._note.text, "says that the day's limit is reached: " + g._note.text)
		check(g._title.text == ("You earned 4 Spark" if left == 4 else "You caught %d lights" % g.play.score), "and what was earned: " + g._title.text)
		close(g)


func _test_refused() -> void:
	game.site.prompt = false
	var g: Control = await open()
	await _answer()
	skip_ready(g)
	game.site.refusal = "No."
	play_casual(g)
	await _answer()
	check(g._note.text == "This round does not count.", "says when a round does not count")
	close(g)
	# Slow or no answer to the start.
	game.site.holding = true
	g = await open()
	for i in 200:
		g.step(STEP)
	check(not g.started, "Ready lasts until the site has answered")
	game.site.release()
	g.step(STEP)
	check(g.started, "then it begins")
	game.site.holding = false
	close(g)
	game.site.prompt = true


func _words(g: Control) -> String:
	return " ".join(g.find_children("*", "Label", true, false).map(func(l: Label) -> String: return l.text))


func _test_away() -> void:
	var g: Control = await open()
	skip_ready(g)
	for i in 60:
		g.step(STEP)
	var clock: int = g.play.clock
	g.notification(Node.NOTIFICATION_APPLICATION_FOCUS_OUT)
	for i in 300:
		g.step(STEP)
	g.notification(Node.NOTIFICATION_APPLICATION_FOCUS_IN)
	g.step(60.0)
	check(g.play.clock == clock and not g.finished, "time away does not count")
	for i in 60:
		g.step(STEP)
	check(g.play.clock > clock and not g.finished, "and the round goes on")
	close(g)


# --- Pictures --------------------------------------------------------------

func snap(label: String) -> void:
	await RenderingServer.frame_post_draw
	root.get_texture().get_image().save_png("res://shots/spark_%s_360x640.png" % label)


func _shots() -> void:
	root.size = Vector2i(360, 640)
	var main: Control = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	for form: String in ["minquib", "solquib", "lunquib", "dusquib"]:
		game.pet.joy = 40.0
		game.pet.form = form
		main._show("spark")
		await create_timer(0.5).timeout
		var g: Control = main.screen
		g.set_process(false)
		if form == "minquib":
			await snap("start")
		skip_ready(g)
		await create_timer(0.4).timeout
		# Up to the first golden light, catching all but the newest few.
		while not lights(g).any(func(s: Dictionary) -> bool: return s.gold and s.age > 0.8):
			_tidy(g, 4)
		await create_timer(0.05).timeout
		await snap("middle_" + form)
		if form != "minquib":
			continue
		while not g.finished and not g.overtime():
			_grab(g)
		for i in 60:
			_grab(g)
		await create_timer(0.1).timeout
		await snap("overtime")
		while not g.finished:
			g.step(STEP)
		await create_timer(0.5).timeout
		await snap("result")


func _grab(g: Control) -> void:
	g.step(STEP)
	for s in lights(g):
		g.catch_at(s.pos)


func _tidy(g: Control, keep: int) -> void:
	g.step(STEP)
	var seen := lights(g)
	if seen.size() > keep and not seen[0].gold and seen[0].age > 0.4:
		g.catch_at(seen[0].pos)
