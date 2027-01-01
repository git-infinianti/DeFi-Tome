class_name TownScreen
extends UiScreen
## The village. Everything in the game starts from here, and the line under it says what helps most right now.

const PLACES := {
	"tower": "watch", "lodge": "lodge", "granary": "lodge", "guildhall": "guilds", "harbour": "harbour",
	"stall_berry": "market", "stall_timber": "market", "stall_crystal": "market",
}
const WORK := {"meadow": "berry", "wood": "timber", "caves": "crystal"}

var map: TownMap
var step: NextStep
## What the wild here gives more and less of (specialty.py), under the map. Hidden where the town has neither.
var rich_line: Label
## Opens the economy page of the town on the site: prices over time, money, taxes, land and insurance in figures.
var economy_button: Button
var _band: StormBand
var _band_of := ""
var _intro: IntroSheet
var _heard := ""


func _init() -> void:
	super()
	title = "Your town"
	map = TownMap.new()
	add_child(map)
	rich_line = UiTheme.label("", UiTheme.SMALL, UiTheme.MUTED, true)
	map.place_pressed.connect(enter)
	map.quib_pressed.connect(show_quib)
	map.resized.connect(func() -> void:
		_band_of = ""
		_draw_band())
	var under := UiTheme.row(8)
	under.alignment = BoxContainer.ALIGNMENT_END
	under.add_child(rich_line)
	rich_line.visible = false
	economy_button = UiTheme.button("Town economy", "Quiet", func() -> void: Town.site.go("economy"))
	under.add_child(economy_button)
	add_child(UiTheme.margin(under, 12, 2))
	step = NextStep.new()
	step.wanted.connect(do_it)
	add_child(step)


func _exit_tree() -> void:
	if is_instance_valid(_intro):
		_intro.set_aside()


## Called at first and whenever Town.state is new. The map stays, so that nobody jumps.
func draw_state() -> void:
	map.refresh()
	rich_line.text = specialty_line()
	rich_line.visible = rich_line.text != ""
	step.draw_state()
	_draw_band()
	if not Town.recall("intro_done", false) and not is_instance_valid(_intro):
		_intro = IntroSheet.new()
		sheet_wanted.emit(_intro)


func _process(_delta: float) -> void:
	# A storm that was near is here now, or over.
	if Engine.get_process_frames() % 30 == 0:
		_draw_band()
		step.draw_state()


func _draw_band() -> void:
	if map.size.x < 1.0:
		return
	var storm := StormBand.storm()
	var phase := "" if storm.is_empty() else ("on" if StormBand.is_on(storm) else "near")
	var made_of := phase + str(storm.get("damage", "")) + str(roundi((float(storm.get("left", 0.0)) + Town.since()) / 5.0) if phase != "" else 0)
	if made_of == _band_of:
		return
	_band_of = made_of
	if is_instance_valid(_band):
		_band.queue_free()
		_band = null
	if phase == "":
		_heard = ""
		return
	if phase != _heard:
		_heard = phase
		Sfx.play("storm" if phase == "on" else "warn")
	_band = StormBand.new(storm, map.size.y < 400.0)
	_band.pressed.connect(do_it.bind("outside", {}))
	map.add_child(_band)
	var wide := minf(map.size.x - 16.0, UiTheme.WIDEST)
	_band.set_anchors_preset(PRESET_CENTER_TOP)
	_band.offset_left = -wide / 2.0
	_band.offset_right = wide / 2.0
	_band.offset_top = 8


func enter(place: String) -> void:
	if WORK.has(place):
		do_it("work", {"good": WORK[place]})
	elif place == "cabin":
		do_it("build")
	elif PLACES.has(place):
		go.emit(PLACES[place])


func show_quib(id: int) -> void:
	var one := Town.quib(id)
	if one.is_empty():
		return
	var about := QuibSheet.new(one)
	about.wanted.connect(do_it)
	sheet_wanted.emit(about)


## What the next step, a quib or the storm asked for.
func do_it(what: String, data := {}) -> void:
	match what:
		"place":
			MarketScreen.opens_tab = str(data.get("tab", ""))
			go.emit(data.place)
		"sign_in": Town.site.go("login")
		"wharf": Town.site.go("wharf")
		"work":
			if Town.me().is_empty():
				Town.told.emit("Sign in first, and bring a grown quib from Quibloom." if Town.starts_grown() else "Sign in first. Then your free helper can go to work.", false)
			else:
				_open("work_sheet", [data.get("good", ""), data.get("resident", 0)])
		"build":
			if Town.me().is_empty():
				Town.told.emit("Sign in first. Then a cabin of your own waits here.", false)
			else:
				_open("build_sheet", [])
		"feed":
			if not FeedSheet.food().is_empty():
				_open("feed_sheet", [data.get("resident", 0)])
		"land": _open("land_sheet", [data.get("good", "")])
		"outside":
			var sheet := OutsideSheet.new()
			sheet.wanted.connect(do_it)
			sheet_wanted.emit(sheet)
		"collect": _brought(await Town.do("collect_all"))
		"call_home": _brought(await Town.do("call_home", data))


func _brought(result: Dictionary) -> void:
	if not result.has("done"):
		return
	var parts: Array[String] = []
	var got: Dictionary = result.get("got", {})
	for good: String in got:
		parts.append("%s %s" % [Money.text(got[good]), _many(good)])
	Sfx.play("collect")
	Town.told.emit("Your quibs brought %s." % " and ".join(parts) if parts.size() else "Everybody is home.", true)


## "Rich in Timber, short of Crystal", or "" in a town that is neither.
static func specialty_line() -> String:
	var found: Variant = Town.state.get("work", {}).get("specialty")
	if not found is Dictionary:
		return ""
	var parts: Array[String] = []
	for side: String in ["rich", "poor"]:
		var good: Variant = found.get(side)
		if good is String and good != "":
			parts.append(("rich in %s" if side == "rich" else "short of %s") % Town.name_of(good))
	var text := ", ".join(parts)
	return text.left(1).to_upper() + text.substr(1)


static func _many(good: String) -> String:
	var name_of_it := Town.name_of(good).to_lower()
	return name_of_it.trim_suffix("y") + "ies" if name_of_it.ends_with("rry") else name_of_it


## The sheets of the other parts.
func _open(name: String, args: Array) -> void:
	var path := "res://scripts/ui/%s.gd" % name
	if ResourceLoader.exists(path):
		var sheet: UiSheet = (load(path) as GDScript).new.callv(args)
		if sheet.has_signal("wanted"):
			sheet.connect("wanted", do_it)
		if sheet.has_signal("sheet_wanted"):
			sheet.connect("sheet_wanted", sheet_wanted.emit)
		sheet_wanted.emit(sheet)
	else:
		Town.told.emit("This place opens soon.", false)
