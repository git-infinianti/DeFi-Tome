class_name HomeScreen
extends UiScreen
## The pet, its needs and the care buttons.

const TOAST := 2.6
const UPKEEP_SOON := 24.0 * 3600.0
const REACTIONS := {
	"fed_sun": "eat_sun", "fed_moon": "eat_moon", "played": "play", "wiped": "wipe",
	"used_big_sun": "eat_sun", "used_big_moon": "eat_moon", "used_soft_brush": "wipe",
}

var view: CreatureView
var pet_area: Button
var meters: Dictionary[String, NeedMeter] = {}
var mood_label: Label
var banner: PanelContainer
var banner_time: Label
var banner_help: Label
var upkeep_button: Button
var name_label: Label
var quib_label: Label
var traits_label: Label
var age_label: Label
var bubbles: VBoxContainer
var feed_button: CareButton
var play_button: CareButton
var clean_button: CareButton
var light_button: CareButton
var collection_button: Button
var settings_button: SettingsButton
var bag_button: BagButton
var net_sign: Control
var timer_sign: Control
var _toast_until := 0
var _shown_low: Array[String] = []


func _ready() -> void:
	var v := fill(8)
	v.add_child(_top_bar())
	v.add_child(_meters())
	traits_label = UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED)
	traits_label.visible = false
	v.add_child(traits_label)
	v.add_child(_banner())
	upkeep_button = UiTheme.button("", "Quiet", Game.pay_upkeep)
	v.add_child(upkeep_button)
	v.add_child(_pet_area())
	mood_label = UiTheme.label("", 16)
	mood_label.custom_minimum_size = Vector2(0, 48)
	mood_label.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	v.add_child(mood_label)
	v.add_child(_care_row())
	refresh()
	_tell_gift()


func _top_bar() -> Control:
	var h := UiTheme.row(8)
	var who := UiTheme.column(0)
	who.size_flags_horizontal = SIZE_EXPAND_FILL
	who.alignment = BoxContainer.ALIGNMENT_CENTER
	name_label = UiTheme.title("", 18)
	age_label = UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED)
	for l: Label in [name_label, age_label]:
		l.horizontal_alignment = HORIZONTAL_ALIGNMENT_LEFT
		l.autowrap_mode = TextServer.AUTOWRAP_OFF
		who.add_child(l)
	h.add_child(who)
	collection_button = UiTheme.button("Collection", "Quiet", go.emit.bind("collection"))
	settings_button = SettingsButton.new()
	settings_button.pressed.connect(go.emit.bind("settings"))
	h.add_child(settings_button)
	h.add_child(collection_button)
	return h


func _meters() -> Control:
	var p := PanelContainer.new()
	p.add_theme_stylebox_override("panel", UiTheme.box(Color(UiTheme.PANEL, 0.85), Color(UiTheme.LINE, 0.7), Color.TRANSPARENT, 10))
	var h := UiTheme.row(12)
	for need in UiTheme.NEEDS:
		meters[need] = NeedMeter.new(need)
		h.add_child(meters[need])
	p.add_child(h)
	return p


func _banner() -> Control:
	banner = PanelContainer.new()
	banner.add_theme_stylebox_override("panel", UiTheme.box(Color("35161c"), UiTheme.WARN, Color(UiTheme.WARN, 0.2), 8))
	var v := UiTheme.column(1)
	banner_time = UiTheme.title("", 15, Color("ffd2c2"))
	banner_help = UiTheme.label("", 14, UiTheme.TEXT)
	v.add_child(banner_time)
	v.add_child(banner_help)
	banner.add_child(v)
	banner.visible = false
	return banner


func _pet_area() -> Control:
	pet_area = Button.new()
	pet_area.flat = true
	pet_area.focus_mode = FOCUS_NONE
	pet_area.accessibility_name = "Pet your creature"
	pet_area.size_flags_vertical = SIZE_EXPAND_FILL
	pet_area.custom_minimum_size = Vector2(0, 150)
	for s: String in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
		pet_area.add_theme_stylebox_override(s, StyleBoxEmpty.new())
	pet_area.pressed.connect(_on_pet)
	view = own_quib(Game.pet.form)
	view.set_anchors_preset(PRESET_FULL_RECT)
	pet_area.add_child(view)
	bubbles = UiTheme.column(6)
	bubbles.alignment = BoxContainer.ALIGNMENT_CENTER
	bubbles.anchor_left = 0.5
	bubbles.anchor_right = 0.5
	bubbles.anchor_bottom = 1.0
	bubbles.offset_left = 108
	bubbles.offset_right = 152
	pet_area.add_child(bubbles)
	pet_area.add_child(_bag_corner())
	pet_area.add_child(_quib_line())
	return pet_area


## What kind of quib it is, small and at its feet.
func _quib_line() -> Control:
	quib_label = UiTheme.label("", UiTheme.SMALL)
	quib_label.set_anchors_preset(PRESET_BOTTOM_WIDE)
	quib_label.grow_vertical = GROW_DIRECTION_BEGIN
	quib_label.vertical_alignment = VERTICAL_ALIGNMENT_BOTTOM
	return quib_label


## The bag, and under it the items that are at work.
func _bag_corner() -> Control:
	var v := UiTheme.column(6)
	bag_button = BagButton.new()
	bag_button.size_flags_horizontal = SIZE_SHRINK_BEGIN
	bag_button.pressed.connect(go.emit.bind("bag"))
	v.add_child(bag_button)
	net_sign = _sign("spark_net")
	timer_sign = _sign("night_timer")
	v.add_child(net_sign)
	v.add_child(timer_sign)
	return v


func _sign(id: String) -> Control:
	var h := UiTheme.row(5)
	h.add_child(UiTheme.icon(id, 18))
	var l := UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED, false)
	l.name = "Word"
	l.autowrap_mode = TextServer.AUTOWRAP_OFF
	h.add_child(l)
	return h


func _care_row() -> Control:
	var h := UiTheme.row(8)
	feed_button = CareButton.new("food", "Feed")
	play_button = CareButton.new("play", "Play")
	clean_button = CareButton.new("clean", "Clean")
	light_button = CareButton.new("light", "Light")
	feed_button.pressed.connect(_care.bind(_on_feed))
	play_button.pressed.connect(_care.bind(_on_play))
	clean_button.pressed.connect(_care.bind(_on_clean))
	light_button.pressed.connect(_care.bind(Game.toggle_light))
	for b: CareButton in [feed_button, play_button, clean_button, light_button]:
		h.add_child(b)
	return h


func refresh() -> void:
	var pet := Game.pet
	if pet.stage != Pet.Stage.BABY and pet.stage != Pet.Stage.EVOLVED:
		return
	name_label.text = UiWords.pet_name(pet)
	age_label.text = UiWords.age(pet)
	for need in UiTheme.NEEDS:
		meters[need].show_value(pet.get(need))
	_show_traits(pet)
	view.looks = Game.quib.get("looks", {})
	view.form = pet.form
	view.glow = clampf(pet.average() / 100.0, 0.0, 1.0)
	view.mood = UiWords.mood(pet)
	view.dirt = clampi(int((100.0 - pet.clean) / 15.0), 0, 6)
	_show_bubbles(pet.low_needs())
	_show_banner(pet)
	_show_upkeep()
	_show_quib()
	if Time.get_ticks_msec() >= _toast_until:
		mood_label.text = UiWords.mood_line(pet)
	feed_button.set_ready_look(pet.can_feed() and not Game.paused)
	play_button.set_ready_look(pet.can_play() and not Game.paused)
	clean_button.set_ready_look(pet.can_wipe() and not Game.paused and Game.held("cloth") > 0)
	clean_button.caption.text = "Clean (%d)" % Game.held("cloth")
	bag_button.show_amount(Game.earned)
	net_sign.visible = Game.net_armed
	net_sign.get_node("Word").text = "Net set"
	timer_sign.visible = pet.night_timer > 0
	timer_sign.get_node("Word").text = UiWords.count(pet.night_timer, "night")
	light_button.caption.text = "Light: on" if pet.light_on else "Light: off"


## The practical benefit of the quib's active coat, accessories and environment.
func _show_traits(pet: Pet) -> void:
	var words: Array[String] = []
	var labels := {"food_gain": "Feed +%d%%", "joy_gain": "Play +%d%%", "clean_gain": "Clean +%d%%", "rest_gain": "Sleep +%d%%", "play_mess_reduction": "Mess -%d%%"}
	for stat in Pet.TRAIT_STATS:
		if pet.trait_stats.has(stat):
			words.append(labels[stat] % int(pet.trait_stats[stat]))
	traits_label.visible = not words.is_empty()
	traits_label.text = "Care bonuses: " + " · ".join(words)


## The most pressing thing to know. A quib can be about to leave for two reasons, and the sooner one counts.
func _show_banner(pet: Pet) -> void:
	var neglected := pet.seconds_to_leaving()
	var unpaid := Game.unpaid_left()
	banner.visible = neglected >= 0.0 or unpaid >= 0.0 or Game.paused
	if Game.paused:
		banner_time.text = "This game is paused"
		banner_help.text = "%s waits for you, just as it is now." % UiWords.pet_name(pet)
	elif neglected >= 0.0 and (unpaid < 0.0 or neglected <= unpaid):
		_warn(pet, UiWords.duration(neglected), UiWords.leaving_line(pet))
	elif unpaid >= 0.0:
		_warn(pet, UiWords.days(unpaid), "Its upkeep is overdue. Once it has left, its asset is destroyed.")


func _warn(pet: Pet, time: String, help: String) -> void:
	banner_time.text = "%s will leave for good\nin %s" % [UiWords.pet_name(pet), time]
	banner_help.text = help


func _show_upkeep() -> void:
	var left := Game.upkeep_left()
	upkeep_button.visible = left < UPKEEP_SOON and not Game.paused
	upkeep_button.theme_type_variation = &"Danger" if left <= 0.0 else &"Quiet"
	upkeep_button.text = "Pay the overdue upkeep" if left <= 0.0 else "Pay the upkeep, due in %s" % UiWords.duration(left)


## Hidden during a warning, which needs the room.
func _show_quib() -> void:
	quib_label.visible = Game.quib.get("name") != null and not banner.visible
	if quib_label.visible:
		quib_label.text = "%s, %s" % [Game.quib.name, str(Game.quib.rarity_name).to_lower()]
		quib_label.add_theme_color_override("font_color", UiTheme.RARITY[int(Game.quib.rarity)])


func _show_bubbles(low: Array[String]) -> void:
	if low == _shown_low:
		return
	_shown_low = low.duplicate()
	for b in bubbles.get_children():
		bubbles.remove_child(b)
		b.queue_free()
	for need in low:
		bubbles.add_child(NeedBubble.new(need))


## Shows a short line in place of the mood text.
func say(text: String) -> void:
	mood_label.text = text
	_toast_until = Time.get_ticks_msec() + int(TOAST * 1000)


func on_event(event: String) -> void:
	var who := UiWords.pet_name(Game.pet)
	if REACTIONS.has(event):
		view.react(REACTIONS[event])
	match event:
		"fed_sun": say("%s drinks up the sunlight." % who)
		"fed_moon": say("%s drinks up the moonlight." % who)
		"played": say("%s had fun with you." % who)
		"wiped": say("%s is shiny again." % who)
		"used_big_sun": say("%s drinks up a big drop of sunlight." % who)
		"used_big_moon": say("%s drinks up a big drop of moonlight." % who)
		"used_soft_brush": say("%s is shiny all over." % who)
		"used_skip_hour", "used_skip_six", "used_skip_day":
			var line := "Time flew by."
			if Game.pet.stage == Pet.Stage.BABY:
				line += " %s grows up in %s." % [who, UiWords.duration(Game.pet.seconds_to_evolve())]
			say(line)
		"used_spark_net": say("The net is set for your next round.")
		"used_night_timer": say("The light will go off at 10 at night, three nights in a row.")
		"woke": say("Good morning. %s is awake." % who)
		"slept": say("%s is getting sleepy." % who)
		"light", "undone": _toast_until = 0
		"gift", "rescue": _tell_gift()


## Waits until Home is showing, in case the gift came during a round.
func _tell_gift() -> void:
	if Game.rescue_news:
		Game.rescue_news = false
		Game.gift_news = false
		Sfx.play("bought")
		say("You had nothing left, so here is a little free help. It is in your bag.")
	elif Game.gift_news:
		Game.gift_news = false
		Sfx.play("bought")
		say("Today's free gift is in your bag: drops and a cleaning cloth.")


func _on_pet() -> void:
	var who := UiWords.pet_name(Game.pet)
	view.react("pet")
	Sfx.play("pet")
	say("%s stirs a little, then settles." % who if Game.pet.is_asleep() else "%s leans into your hand." % who)


func _refuse(why: String) -> void:
	view.react("refuse")
	Sfx.play("refuse")
	say(why)


## Care is for a game that runs and can be reached.
func _care(action: Callable) -> void:
	if Game.blocked() != "":
		_refuse(Game.blocked())
	else:
		action.call()


func _on_feed() -> void:
	if Game.pet.can_feed():
		go.emit("feed")
	else:
		_refuse("%s is full." % UiWords.pet_name(Game.pet))


func _on_play() -> void:
	var who := UiWords.pet_name(Game.pet)
	if Game.pet.can_play():
		go.emit("spark")
	elif Game.pet.is_asleep():
		_refuse("%s is asleep. You can play after 7 in the morning." % who)
	else:
		_refuse("%s has played enough for now." % who)


func _on_clean() -> void:
	if not Game.pet.can_wipe():
		_refuse("%s is already clean." % UiWords.pet_name(Game.pet))
	elif Game.held("cloth") < 1:
		go.emit("bag:cloth")
	else:
		Game.wipe()
