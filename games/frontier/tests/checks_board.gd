extends "res://tests/checks_base.gd"


func _open() -> void:
	main.go("market")
	await frames()
	main.screen.show_tab("board")
	await frames()


func _last() -> Dictionary:
	return site.asked[-1].body


func _type(text: String) -> void:
	for key in text:
		main.sheet.press(key)


func check_what_is_offered() -> void:
	await _open()
	var all := texts()
	need("Your address" in all and "\n…" + "EMyOwnAddressQ4tYp1Rkz8NvW5mH2cX".right(12) + "\n" in all, "the end of the address of the player")
	need("250 %s" % Town.name_of("berry") in all and "From …" + "EQkqMYTWa2vxzmV7HN6nAPR5s1Lb4u3c9Z".right(12) in all and "for one. The stall says" in all, "goods, and what the stall says")
	need("From player 40" in all, "a player without an address goes by their number")
	need("Savings worth 100.25" in all and "Take it down" in all, "an offer of their own")
	need("It pays 1,074 " in all and "ends in 10 d" in all, "what a certificate pays")
	site.answers["board_buy"] = func(_body: Dictionary) -> Dictionary: return {"paid": "5"}
	await press("Buy", main.screen)
	need("can't be undone" in texts(main.sheet), "asked once more")
	await press("Buy for 5", main.sheet)
	need(_last().do == "board_buy" and _last().offer == 9, "bought")


func check_giving() -> void:
	await _open()
	site.answers["look_up_player"] = func(_body: Dictionary) -> Dictionary: return {"player": 31, "address": "EQkqMYTWa2vxzmV7HN6nAPR5s1Lb4u3c9Z", "guild": "Moss", "quibs": 2}
	site.answers["give"] = func(body: Dictionary) -> Dictionary: return {"player": 31, "address": body.player}
	await press("Give something")
	await press(Town.name_of("berry"), main.sheet)
	_type("2.5")
	await press("Done", main.sheet)
	var field: LineEdit = main.sheet.get_meta("field")
	field.text = "R5s1Lb4u3c9"
	field.text_changed.emit(field.text)
	need(not await press("Find them", main.sheet), "12 characters at least")
	field.text = "…PR5s1Lb4u3c9Z"
	field.text_changed.emit(field.text)
	await press("Find them", main.sheet)
	need(_last().do == "look_up_player" and _last().player == "PR5s1Lb4u3c9Z", "looked up by the end of the address")
	var sheet := texts(main.sheet)
	need("Give it to …" in sheet and "guild Moss" in sheet and "2.5 " in sheet and "EQkqMYTWa2vxzmV7HN6nAPR5s1Lb4u3c9Z" in sheet, "who gets what")
	await press("Give it away", main.sheet)
	need(_last().do == "give" and _last().player == "EQkqMYTWa2vxzmV7HN6nAPR5s1Lb4u3c9Z" and _last().what == "berry" and _last().amount == "2.5", "given")


func check_the_whole_address() -> void:
	await _open()
	var button: Button
	for one: Node in main.screen.find_children("*", "Button", true, false):
		if one.text.begins_with("From …"):
			button = one
	need(button != null and button.tooltip_text == "EQkqMYTWa2vxzmV7HN6nAPR5s1Lb4u3c9Z", "pointing at it shows all of it")
	button.pressed.emit()
	await frames(4)
	var field: LineEdit = main.sheet.find_children("*", "LineEdit", true, false)[0]
	need(field.text == "EQkqMYTWa2vxzmV7HN6nAPR5s1Lb4u3c9Z" and not field.editable, "a tap shows all of it")


func check_selling() -> void:
	await _open()
	site.answers["board_offer"] = func(_body: Dictionary) -> Dictionary: return {"offer": 5}
	await press("Sell something")
	await press("Certificate for 1,000", main.sheet)
	_type("990")
	await press("Done", main.sheet)
	need(_last().do == "board_offer" and _last().certificate == 3 and _last().price == "990", "a certificate for sale")
	await press("Sell something")
	await press("Savings", main.sheet)
	await press("All:", main.sheet)
	await press("Done", main.sheet)
	_type("500")
	await press("Done", main.sheet)
	need(_last().get("all") == true and _last().what == "savings" and _last().price == "500", "all savings for sale")


func check_fixed_savings() -> void:
	main.go("lodge")
	await frames()
	main.screen.show_tab("savings")
	await frames()
	need("4.5% a year" in texts() and "It pays 50.1849 " in texts(), "terms and certificates")
	site.answers["fix_savings"] = func(body: Dictionary) -> Dictionary: return {"certificate": 1, "saved": body.amount, "interest": "1"}
	site.answers["cash_certificate"] = func(_body: Dictionary) -> Dictionary: return {"paid": "50"}
	await press("Choose")
	_type("20")
	await press("Done", main.sheet)
	need(_last().do == "fix_savings" and _last().days == 30 and _last().amount == "20", "saved")
	await press("Get paid")
	need(_last().do == "cash_certificate" and _last().certificate == 4 and not _last().has("early"), "paid")
	await press("Get the coins back early")
	await press("Take 1,000", main.sheet)
	need(_last().get("early") == true and _last().certificate == 3, "early")
