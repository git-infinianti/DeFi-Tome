extends SceneTree
## Pictures of every tab of the lodge, as lodge_<name>_<size>.png in shots/. Run like shot.gd: -s tests/shot_lodge.gd -- 390x640

func _init() -> void:
	OS.set_environment("FRONTIER_SAVE", OS.get_temp_dir().path_join("frontier_shot_%d.cfg" % OS.get_process_id()))


func _initialize() -> void:
	await process_frame
	var args := OS.get_cmdline_user_args()
	var size_text := args[0] if args.size() else "390x640"
	root.size = Vector2i(size_text.get_slice("x", 0).to_int(), size_text.get_slice("x", 1).to_int())
	var main: Control = load("res://scenes/main.tscn").instantiate()
	root.add_child(main)
	await create_timer(0.5).timeout
	main.go("lodge")
	var town := root.get_node("Town")
	var screen: Control = main.screen
	var quote := {"problem": "", "security": "694", "most": "347", "amount": "347", "is_too_much": false, "savings_are_short": false, "rate": "10.02",
		"used_percent": 50.0, "per_day": "0.09526", "falls_below": {}, "days": 1822, "trouble_at": "520.5"}
	town.site.answers["loan_quote"] = func(_body: Dictionary) -> Dictionary: return quote
	await _save("loans", size_text)
	await _save("loans2", size_text, 420)
	screen.open_form()
	screen.form.pick_quib(2)
	screen.form.pick_goods("berry", 1000000000000)
	await create_timer(0.3).timeout
	screen.form.pick_amount(34700000000, "Most")
	await create_timer(0.3).timeout
	await _save("form", size_text, 560)
	await _save("form2", size_text, 980)
	await _save("form3", size_text, 1300)
	screen.show_tab("savings")
	await _save("savings", size_text)
	await _save("savings2", size_text, 400)
	screen.show_tab("offers")
	await _save("offers", size_text)
	await _save("offers2", size_text, 420)
	screen.show_tab("borrow")
	screen._parts[0].ask_add()
	await _save("add", size_text)
	town.site.state.lodge.loans[0].merge({"used_percent": 70.2, "is_close": true}, true)
	town.site.state.lodge.loans[1].merge({"status": "sale", "left": 21000, "price": "171.2", "low": "152.88", "most": "172", "used_percent": 90.1}, true)
	main.sheet.close()
	await town.fetch()
	screen.open_form(false)
	await _save("danger", size_text)
	await _save("danger2", size_text, 330)
	town.site.state.lodge.merge({"loans": [], "others": []}, true)
	await town.fetch()
	await _save("empty", size_text)
	quit()


func _save(name: String, size_text: String, scroll := 0) -> void:
	await create_timer(0.3).timeout
	var list: ScrollContainer = root.get_child(-1).screen._list
	list.scroll_vertical = scroll
	await create_timer(0.3).timeout
	await RenderingServer.frame_post_draw
	root.get_texture().get_image().save_png("res://shots/lodge_%s_%s.png" % [name, size_text])
