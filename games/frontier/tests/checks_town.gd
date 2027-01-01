extends "res://tests/checks_base.gd"
## The village, the next step under it, and the first visit.


func check_intro() -> void:
	Town.remember("intro_done", false)
	site.state.voyages = {}
	await Town.fetch()
	main.go("town")
	await frames(3)
	need("Welcome to Lantern Creek" in texts(), "the first visit starts with a hello")
	main.go("market")
	await frames(3)
	need("Welcome" not in texts() and not Town.recall("intro_done", false), "another place sets it aside")
	main.go("town")
	await frames(3)
	for i in 4:
		await press("Next")
	need("half an hour" in texts() and await press("Let's go"), "five steps to the end")
	need(Town.recall("intro_done", false), "it is remembered")
	main.go("town")
	await frames(3)
	need("Welcome" not in texts(), "it comes only once")


func _fresh(change := Callable()) -> void:
	Town.remember("intro_done", true)
	if is_instance_valid(main.sheet):
		main.sheet.close()
	site.state.work = {}
	site.state.lodge = {}
	site.state.upkeep = {}
	if change.is_valid():
		change.call()
	main.go("town")
	await Town.fetch()
	await frames(3)


func _residents() -> Array:
	return site.state.me.residents


func check_every_size() -> void:
	await _fresh()
	for wanted: Vector2 in [Vector2(360, 500), Vector2(390, 640), Vector2(700, 560), Vector2(1000, 700), Vector2(1400, 520)]:
		main.size = wanted
		await frames(3)
		var map: TownMap = main.screen.map
		var full: Vector2 = map.plan.full * map.scale_of
		need(full.x >= map.size.x - 1.0, "the ground is wide enough at %s" % wanted)
		for place: String in map.plan.places:
			var foot: Vector2 = map.at(map.plan.places[place]) - Vector2(0, 14) * map.scale_of
			need(Rect2(Vector2.ZERO, map.size).has_point(foot), "%s is on the map at %s" % [place, wanted])


func check_every_building() -> void:
	await _fresh()
	var map: TownMap = main.screen.map
	map.walkers = []
	for place: String in map.plan.places:
		var cell: Vector2 = map.plan.places[place]
		need(map.what_is_at(map.at(cell - Vector2(0, 14))) == place, place + " can be tapped")
	var goes := {"tower": "watch", "lodge": "lodge", "granary": "lodge", "guildhall": "guilds", "harbour": "harbour", "stall_timber": "market"}
	for place: String in goes:
		main.go("town")
		await frames()
		main.screen.enter(place)
		await frames()
		need(main.place == goes[place], place + " leads on")


func check_a_tap() -> void:
	await _fresh()
	var map: TownMap = main.screen.map
	map.walkers = []
	for is_down: bool in [true, false]:
		var tap := InputEventMouseButton.new()
		tap.button_index = MOUSE_BUTTON_LEFT
		tap.pressed = is_down
		tap.position = map.at(map.plan.places.lodge - Vector2(0, 10))
		map._gui_input(tap)
	await frames()
	need(main.place == "lodge", "a tap on a building goes in")


func check_where_quibs_are() -> void:
	await _fresh(func() -> void:
		_residents()[2].hold = "for_sale"
		_residents()[2].job = "")
	var map: TownMap = main.screen.map
	need(map.walkers.size() == 3, "who gathers is away")
	need(map.walkers[0].strolls and map.walkers[1].sign_over == "lock", "idle ones stroll, one for sale sits at the lodge")
	_residents()[1].left = 0
	await Town.fetch()
	need(map.walkers.any(func(one: MapWalker) -> bool: return one.sign_over == "crystal"), "who is back waits with a sign")
	map.quib_pressed.emit(3)
	await frames(3)
	need("It is for sale" in texts(main.sheet) and "Go to the lodge" in texts(main.sheet), "the quib explains itself")
	await press("Go to the lodge", main.sheet)
	need(main.place == "lodge", "and leads to the lodge")


func check_next_step() -> void:
	await _fresh()
	need("2 quibs are resting" in texts(main.screen), "resting quibs first")
	_residents()[0].job = "gather"
	_residents()[0].left = 0
	site.answers["collect_all"] = func(_body: Dictionary) -> Dictionary:
		_residents()[0].job = ""
		_residents()[0].left = null
		return {"got": {"berry": "12.5"}}
	await Town.fetch()
	need("Your helper is back" in texts(main.screen), "a full bag comes before that")
	await press("Collect")
	need(main._toast.text == "Your quibs brought 12.5 berries." and Sfx.last_played == "collect", "what came is told")
	site.state.lodge = {"loans": [{"id": 1, "status": "good", "left": null}, {"id": 2, "status": "trouble", "left": null}]}
	await Town.fetch()
	need("Your loan needs you" in texts(main.screen) and main._marks.lodge.visible, "a loan comes before everything")
	site.state.lodge = {"loans": [{"id": 2, "status": "good", "left": null, "is_close": true}]}
	await Town.fetch()
	need("close to trouble" in texts(main.screen), "a loan that is close to it is told of early")
	site.state.lodge = {}
	for one: Dictionary in _residents():
		one.job = "guard"
	await Town.fetch()
	need("Everybody has a job" in texts(main.screen), "nothing to do")
	site.state.me.residents = [_residents()[0]]
	await Town.fetch()
	need("Bring a grown quib" in texts(main.screen), "a player with only a helper")
	site.state.me = null
	await Town.fetch()
	need("Sign in" in texts(main.screen), "a guest")
	await press("Sign in", main.screen)
	need(site.went == ["login"], "goes to sign in")


func check_storm() -> void:
	await _fresh(func() -> void:
		site.state.work = {"storm": {"is_on": false, "starts_in": 900, "left": 2100, "damage": 21}})
	need("Storm in" in texts(main.screen) and Sfx.last_played == "warn", "the warning")
	need("outside" in texts(main.screen), "somebody is outside")
	await press("Look")
	var called := []
	site.answers["call_home"] = func(body: Dictionary) -> Dictionary:
		called.append(body.resident)
		return {"got": {"crystal": "4"}}
	await press("Call home", main.sheet)
	need(called == [2], "it is called home")
	site.state.work = {"storm": {"is_on": true, "starts_in": 0, "left": 600, "damage": 21}}
	await Town.fetch()
	await frames(2)
	need("Storm! Over in 10 min" in texts(main.screen) and main.screen.map.storm_is_on, "the storm")
	site.state.work = {"storm": null}
	await Town.fetch()
	await frames(2)
	need("Storm" not in texts(main.screen) and not main.screen.map.storm_is_on, "it is over")


func check_colours() -> void:
	for hour in 24:
		var tones := MapPaint.tones(hour)
		need(tones[3].get_luminance() > 0.35, "the ground can be seen at %d" % hour)
	need(MapPaint.lamplight(12.0) == 0.0 and MapPaint.lamplight(23.0) == 1.0, "lamps burn at night")


func check_specialty() -> void:
	await _fresh(func() -> void:
		site.state.work = {"specialty": {"rich": "timber", "rich_percent": 30, "poor": "crystal", "poor_percent": 30}})
	need("Rich in Timber, short of Crystal" in texts(main.screen), "what the town is rich in and short of shows under the map")
	site.state.work = {"specialty": {"rich": null, "rich_percent": 0, "poor": "berry", "poor_percent": 20}}
	await Town.fetch()
	need("Short of Berry" in texts(main.screen) and "Rich in" not in texts(main.screen), "only one of the two")
	site.state.work = {"specialty": null}
	await Town.fetch()
	need("Rich in" not in texts(main.screen) and "Short of" not in texts(main.screen), "a town from before says nothing")


func check_economy() -> void:
	await _fresh()
	need("Town economy" in texts(main.screen), "the town has a way to its economy page")
	need(await press("Town economy", main.screen) and site.went == ["economy"], "it opens the economy page of the site")
	for wanted: Vector2 in [Vector2(360, 500), Vector2(1400, 520)]:
		main.size = wanted
		await frames(3)
		var button: Button = main.screen.economy_button
		need(button.is_visible_in_tree() and Rect2(Vector2.ZERO, main.size).encloses(button.get_global_rect()), "it can be seen at %s" % wanted)
