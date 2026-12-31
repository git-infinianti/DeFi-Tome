class_name OutsideSheet
extends UiSheet
## Who is outside while a storm is near or here, and the choice to call each one home.

signal wanted(what: String, data: Dictionary)


func _init() -> void:
	var storm := StormBand.storm()
	var damage := String.num(float(storm.get("damage", 0.0)), 1).trim_suffix(".0")
	super("The storm", "Every quib that is outside when the storm begins, or goes out during it, loses %s%% of its haul, once. No quib is ever hurt." % damage)
	body.add_child(UiTheme.label("Guards on the tower and shutters on your cabin make the loss smaller.", UiTheme.SMALL, UiTheme.MUTED))
	var out := NextStep.outside()
	if out.is_empty():
		body.add_child(UiTheme.line("cabin", "None of your quibs is outside."))
	for one: Dictionary in out:
		var row := UiTheme.row(10)
		row.add_child(UiTheme.picture(Town.picture(one), 44))
		var words := UiTheme.column(0)
		words.size_flags_horizontal = SIZE_EXPAND_FILL
		words.size_flags_vertical = SIZE_SHRINK_CENTER
		words.add_child(UiTheme.label(str(one.name), 14))
		words.add_child(Countdown.new(one.left, "Back in %s", "Back now"))
		var trip: Dictionary = Town.state.get("work", {}).get("out", {}).get(str(int(one.id)), {})
		if trip.has("so_far"):
			words.add_child(UiTheme.label("Has %s of %s %s" % [Money.text(trip.so_far), Money.text(trip.sats), Town.name_of(trip.good).to_lower()], UiTheme.SMALL, UiTheme.MUTED))
		row.add_child(words)
		var call := UiTheme.button("Call home", "Button", func() -> void:
			close()
			wanted.emit("call_home", {"resident": int(one.id)}))
		call.size_flags_vertical = SIZE_SHRINK_CENTER
		row.add_child(call)
		body.add_child(UiTheme.panel(row, UiTheme.LINE, Color("1b1735")))
	add_button("Build shutters", "Quiet", func() -> void: wanted.emit("build", {}))
