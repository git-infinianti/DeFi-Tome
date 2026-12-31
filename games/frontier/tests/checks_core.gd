extends "res://tests/checks_base.gd"


func check_places() -> void:
	for place: String in main.PLACES:
		main.go(place)
		await frames()
		need(main.place == place and main.screen.title != "", place + " opens")


func check_purse() -> void:
	need(main.short(1430000000000) == "14.3k" and main.short(9625000000) == "96.25", "short amounts")
	need("1,250" in texts(), "the coins are in the bar")


func check_a_refusal() -> void:
	site.problem = "Not today."
	need((await Town.do("anything")).is_empty() and main._toast.text == "Not today.", "a refusal is told")
	need((await Town.do("anything")).has("done"), "the next thing works")
