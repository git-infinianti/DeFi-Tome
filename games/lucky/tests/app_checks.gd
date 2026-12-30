extends Node
## Plays every game with what the site once answered, and lets the connection fail. Started by test_app.gd.

var main: Control
var casino: Node
var site: RefCounted
var checks := 0
var failures := 0


func ok(value: bool, what: String) -> void:
	checks += 1
	if not value:
		failures += 1
		printerr("FAIL: ", what)


func same(got: Variant, wanted: Variant, what: String) -> void:
	ok(got == wanted, "%s: %s instead of %s" % [what, got, wanted])


func frames(n := 4) -> void:
	for i in n:
		await get_tree().process_frame


func settle() -> void:
	for i in 3000:
		await get_tree().process_frame
		if main.screen.busy == "":
			return
	ok(false, "%s never came to rest" % main.place)


func machine(slug: String) -> String:
	for game: Dictionary in casino.floor.games:
		if game.slug == slug:
			return game.id
	return slug


func money() -> void:
	for pair: Array in [["12.5", 1250000000], ["0.00000001", 1], [".5", 50000000], ["7,25", 725000000], ["", -1], [".", -1], ["1e4", -1], ["-1", -1], ["0.123456789", -1]]:
		same(Money.to_sats(pair[0]), pair[1], "to_sats " + pair[0])
	same(Money.show(Money.to_sats("1234567.891234")), "1,234,567.8912", "show")
	same(Money.show(1), "0.00000001", "a small amount")
	same(Money.show(0), "0", "nothing")
	same(Money.plain(Money.to_sats("0.10")), "0.1", "plain")
	same(Money.times(1.05, Money.to_sats("1"), 0.5), 52500000, "times")
	same(Money.factor(2.5), "2.5x", "factor")


func every_game() -> void:
	for game: Dictionary in casino.floor.games:
		main.go(game.id)
		await settle()
		var table: TableScreen = main.screen
		same(main.place, game.id, "went to the game")
		ok(table._bet_box.visible, game.slug + " takes bets")
		var kept: Array = site.told.rounds[game.slug]
		for number in kept.size():
			table._begin()
			await settle()
			for i in 20:
				if not table.is_open():
					break
				ok(not table.view.moves(table.round).is_empty() or game.slug == "thorns", game.slug + " has moves")
				ok(table._result.text != "", game.slug + " says what to do")
				table._move("any")
				await settle()
			var last: Dictionary = kept[number][-1]
			ok(table.round.is_done, game.slug + " ended")
			ok(table._result.text.ends_with("."), game.slug + " tells the result: " + table._result.text)
			same(casino.balance, Money.to_sats(last.balance), game.slug + " shows the balance")
			same("won" in table._result.text and "won " in table.money_text() or not last.round.is_win, true, game.slug + " tells a win")
	var started: Array = site.asked.filter(func(one: Dictionary) -> bool: return one.what == "start")
	ok(started.all(func(one: Dictionary) -> bool: return one.body.word != "" and one.body.bet == "1"), "every bet has a word and an amount")


func bets() -> void:
	main.go("wheel")
	await settle()
	var table: TableScreen = main.screen
	table.set_bet(Money.to_sats("0.2"))
	same(table.bet, table.need(), "never under the smallest bet")
	table.set_bet(Money.to_sats("99999999"))
	same(table.bet, table.cap(), "never over what can be bet")
	table._step(1)
	same(table.bet, table.cap(), "no step past the end")
	table._step(-1)
	ok(table.bet < table.cap(), "a step down")
	table._choose("wild")
	table.set_bet(Money.to_sats("5"))
	table._begin()
	await settle()
	var sent: Dictionary = site.asked[-1].body
	same([sent.bet, sent.choice, sent.game], ["5", "wild", "wheel"], "what is sent")
	main.go("floor")
	await frames()
	main.go("wheel")
	await settle()
	same(main.screen.bet, Money.to_sats("5"), "the bet is remembered")
	main.screen.set_bet(Money.to_sats("1"))
	var pad := AmountSheet.new("Bet", "", Money.to_sats("1"), Money.to_sats("10"))
	main.show_sheet(pad)
	for key: String in ["1", "1"]:
		pad.press(key)
	ok(pad._done.disabled, "too much")
	pad.press("Back")
	pad.press(".")
	pad.press("5")
	ok(not pad._done.disabled, "enough")
	var got := [0]
	pad.chosen.connect(func(sats: int) -> void: got[0] = sats)
	pad._done.pressed.emit()
	same(got[0], Money.to_sats("1.5"), "typed amount")
	await frames()


func lost() -> void:
	main.go("wheel")
	await settle()
	var table: TableScreen = main.screen
	# The bet never arrives.
	site.down = true
	table._begin()
	await frames(10)
	same(table.busy, "lost", "knows that the answer is missing")
	site.down = false
	await settle()
	ok("nothing was bet" in _notice(table), "says that nothing was bet: " + _notice(table))
	same(casino.balance, Money.to_sats(site.told.states.wheel.balance), "the balance is as before")
	# The bet arrives, but the answer doesn't.
	site.swallow = 1
	table._begin()
	await settle()
	ok("played to the end" in _notice(table), "says that the round was played: " + _notice(table))
	# An open round is found again.
	main.go("high-low")
	await settle()
	table = main.screen
	site.swallow = 1
	table._begin()
	await settle()
	ok(table.is_open(), "the open round is back")
	ok("You're back" in _notice(table), "and says so")
	while table.is_open():
		table._move("any")
		await settle()
	site.problem = "The bank is too low."
	table._begin()
	await settle()
	same(_notice(table), "The bank is too low.", "a refusal in the words of the site")


func _notice(table: TableScreen) -> String:
	return table._notice.get_child(0).text if table._notice_box.visible else ""


func questions() -> void:
	main.go("floor")
	await frames()
	site.told.floor.is_adult = false
	await casino.fetch()
	main.go("wheel")
	await frames()
	ok(main.screen is FloorScreen and is_instance_valid(main.sheet), "the age is asked first")
	for button: Button in main.sheet.body.find_children("*", "Button", true, false):
		if button.text.begins_with("Yes"):
			button.pressed.emit()
			break
	await frames(8)
	ok(main.screen is TableScreen, "then the game opens")
	await settle()
	site.told.floor.is_adult = true
	site.told.floor.is_signed_in = false
	main.go("floor")
	await frames()
	main.go("wheel")
	await frames()
	ok(main.screen is FloorScreen, "nobody plays without an account")
	site.told.floor.is_signed_in = true
	await casino.fetch()
	main.sheet.close()
	main.go("no-such-game")
	await frames()
	ok(main.screen is FloorScreen, "an unknown place is the floor")
	main.sheet.close()


func rest() -> void:
	main.go("daily")
	await frames(8)
	same(main.screen.told.can_spin, true, "the wheel can be spun")
	main.screen._spin()
	await frames(12)
	ok(main.screen.told.today is Dictionary, "the spin of today is told")
	same(main.screen._disc.pieces[main.screen._disc.hit].place, int(site.told.spin.place), "the wheel stops where the site said")
	main.go("table-1")
	for i in site.told.tables.size():
		site.table_at = i
		main.screen._wait = 0.0
		await frames(6)
		same(main.screen.told.version, float(i), "the table moves on")
	main.go("floor")
	await frames()
	main.go(machine("night-garden"))
	await settle()
	main._show_rules()
	await frames()
	ok(main.sheet is RulesSheet, "the rules open")
	main._show_fair()
	await frames()
	ok(main.sheet is FairSheet, "and how to tell that it is fair")
	main.screen.reveal()
	await settle()
	ok("secret" in main.sheet._title.text, "the secret is shown")
	main.sheet.close()
	for size: Vector2i in [Vector2i(320, 480), Vector2i(1280, 700), Vector2i(844, 390)]:
		get_tree().root.size = size
		await frames()


func run() -> void:
	await get_tree().process_frame
	casino = get_tree().root.get_node("Casino")
	site = casino.site
	get_tree().root.size = Vector2i(390, 640)
	main = load("res://scenes/main.tscn").instantiate()
	get_tree().root.add_child(main)
	await frames(8)
	for test: Callable in [money, every_game, bets, lost, questions, rest]:
		var before := failures
		await test.call()
		print("%s %s" % ["ok  " if failures == before else "FAIL", test.get_method()])
	print("%d checks, %d failed" % [checks, failures])
	get_tree().quit(1 if failures > 0 else 0)
