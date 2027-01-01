class_name QuibSheet
extends UiSheet
## About one quib: who it is, what it is good at, what it does, and what it can do now.

signal wanted(what: String, data: Dictionary)

const FINDS := {"berry": "berries, in the meadow", "timber": "timber, in the wood", "crystal": "crystal, in the caves"}


func _init(one: Dictionary) -> void:
	super(str(one.name))
	var top := UiTheme.row(12)
	body.add_child(top)
	var frame := UiTheme.panel(UiTheme.picture(Town.picture(one), 84), UiTheme.LINE_UP, Color("1b1735"))
	frame.size_flags_vertical = SIZE_SHRINK_CENTER
	top.add_child(frame)
	var facts := UiTheme.column(4)
	facts.size_flags_horizontal = SIZE_EXPAND_FILL
	facts.size_flags_vertical = SIZE_SHRINK_CENTER
	top.add_child(facts)
	facts.add_child(UiTheme.title("Free helper" if one.is_helper else str(one.rarity), UiTheme.SMALL, UiTheme.GOLD))
	facts.add_child(UiTheme.label("%s: %s%% of an average quib" % [strength(float(one.power)), String.num(float(one.power), 0)], UiTheme.BODY))
	facts.add_child(UiTheme.label("Best at finding %s." % FINDS.get(one.talent, one.talent), UiTheme.SMALL, UiTheme.MUTED))
	for rune: Dictionary in RuneWords.worn_by(int(one.id)):
		body.add_child(RuneWords.row(rune, "%s %s." % [" ".join(rune.does), RuneWords.hours(rune)], null, 34.0))
	var is_away: bool = one.job in ["gather", "salvage"]
	var is_back: bool = is_away and one.left != null and Town.left(one.left) <= 0.0
	body.add_child(_doing(one, is_away, is_back))
	if one.hold == "pledged":
		body.add_child(UiTheme.line("key", "It is the security for your loan. It works as always, but can't leave town until you paid the loan back."))
	if one.hold == "for_sale":
		body.add_child(UiTheme.line("lock", "It is for sale, because you owe too much on your loan. Pay some back before somebody buys it, and it is yours again at once."))
		_action("Go to the lodge", "Primary", "place", {"place": "lodge"})
	elif is_back:
		_action("Collect what it found", "Primary", "collect")
	elif is_away:
		var so_far: Dictionary = Town.state.get("work", {}).get("out", {}).get(str(int(one.id)), {})
		if so_far.has("so_far"):
			body.add_child(UiTheme.label("Called home now, it brings %s of %s %s." % [
				Money.text(so_far.so_far), Money.text(so_far.sats), Town.name_of(so_far.good).to_lower()], UiTheme.SMALL, UiTheme.MUTED))
		_action("Call it home now", "Button", "call_home", {"resident": int(one.id)})
	elif one.job == "":
		_action("Send it to work", "Primary", "work", {"resident": int(one.id)})
		if one.is_helper:
			body.add_child(UiTheme.label("A helper only gathers. Guards, scouts, sailors and artisans are quibs of your own.", UiTheme.SMALL, UiTheme.MUTED))
		else:
			var row := UiTheme.row(8)
			body.add_child(row)
			for where: Array in [["Guard or scout", "watch"], ["Set sail", "harbour"], ["Make a rune", "runes"]]:
				row.add_child(UiTheme.wide_button(where[0], "Button", func() -> void:
					close()
					wanted.emit("place", {"place": where[1]})))
	elif one.job in ["guard", "standing_down", "scout"]:
		_action("Go to the tower", "Button", "place", {"place": "watch"})
	elif one.job == "voyage":
		_action("Go to the harbour", "Button", "place", {"place": "harbour"})
	elif one.job in ["craft", "repair"]:
		_action("Go to the runes", "Button", "place", {"place": "runes"})


func _action(text: String, kind: String, what: String, data := {}) -> void:
	add_button(text, kind, func() -> void: wanted.emit(what, data))


func _doing(one: Dictionary, is_away: bool, is_back: bool) -> Control:
	var column := UiTheme.column(6)
	var icon: String = {"": "lodge", "guard": "shield", "standing_down": "shield", "scout": "spyglass", "voyage": "ship", "craft": "workshop", "repair": "hammer"}.get(one.job, "map")
	if one.job == "":
		icon = "sun"
	var name_of_job := str(one.job_name)
	if is_away:
		icon = one.get("doing", {}).get("good", "map")
		name_of_job = "Gathering " + Town.name_of(icon).to_lower() if one.job == "gather" else name_of_job
	var time: Countdown
	if is_back:
		name_of_job = "Back with a full bag"
	elif one.left != null:
		time = Countdown.new(one.left, "%s left", "Done", UiTheme.SMALL, UiTheme.GOLD)
	column.add_child(UiTheme.line(icon, name_of_job, time))
	if time and one.lasts != null:
		var bar := ProgressBar.new()
		bar.show_percentage = false
		bar.max_value = 1.0
		bar.step = 0.001
		bar.custom_minimum_size.y = 10
		bar.value = time.part(one.lasts)
		column.add_child(bar)
	return UiTheme.panel(column, UiTheme.LINE, Color("1b1735"))


static func strength(power: float) -> String:
	for step: Array in [[40.0, "Still weak"], [80.0, "Steady"], [130.0, "Strong"], [220.0, "Very strong"]]:
		if power < step[0]:
			return step[1]
	return "Mighty"
