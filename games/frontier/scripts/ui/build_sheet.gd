class_name BuildSheet
extends UiSheet
## What a player can build: what each building gives now and after the next level, and what that costs.

const WHAT := {
	"cabin": ["Your quibs live here.", "Room for %d quibs", "Room for %d"],
	"cart": ["Your quibs carry more home from every trip.", "%d%% more from every trip", "%d%% more"],
	"shutters": ["Storms take less from what your quibs carry.", "Storms take %d%% less from you", "%d%% less"],
}


func _init() -> void:
	super("Build")
	draw_state()


func _ready() -> void:
	super()
	Town.changed.connect(draw_state)


func draw_state() -> void:
	var at := _scroll.scroll_vertical
	UiTheme.clear(body)
	body.add_child(UiTheme.label("Buildings are yours for good. The timber and crystal you pay grow back in the wild, and the %s goes to the town chest, which pays wages."
		% Town.name_of("coin"), UiTheme.SMALL, UiTheme.MUTED))
	for one: Dictionary in Town.state.get("build", {}).get("buildings", []):
		body.add_child(_building(one))
	_scroll.set_deferred("scroll_vertical", at)


func _building(one: Dictionary) -> Control:
	var texts: Array = WHAT.get(one.what, ["", "%d", "%d"])
	var column := UiTheme.column(8)
	var head := UiTheme.row(12)
	head.add_child(UiTheme.sprite(one.what, 56))
	var words := UiTheme.column(2)
	words.size_flags_horizontal = SIZE_EXPAND_FILL
	words.size_flags_vertical = SIZE_SHRINK_CENTER
	var top := UiTheme.row(8)
	top.add_child(UiTheme.title(one.name, 17))
	top.add_child(_pips(int(one.level), int(one.most)))
	words.add_child(top)
	words.add_child(UiTheme.label(texts[0], UiTheme.SMALL, UiTheme.MUTED))
	if int(one.gives) > 0:
		words.add_child(UiTheme.label("Now: " + texts[1] % int(one.gives), UiTheme.SMALL, UiTheme.TIDE))
	head.add_child(words)
	column.add_child(head)
	if one.price == null:
		column.add_child(UiTheme.label("This is as good as it gets.", UiTheme.SMALL, UiTheme.GOLD, true))
		return UiTheme.panel(column, UiTheme.LINE, UiTheme.RAISED)
	var price := UiTheme.row(6)
	price.alignment = BoxContainer.ALIGNMENT_CENTER
	for unit: String in ["timber", "crystal", "coin"]:
		var part := UiTheme.row(4)
		part.size_flags_horizontal = SIZE_EXPAND_FILL
		part.alignment = BoxContainer.ALIGNMENT_CENTER
		part.add_child(UiTheme.sprite(unit, 20))
		var amount := UiTheme.word(Money.text(one.price[unit]), UiTheme.SMALL, UiTheme.WARN if one.missing.has(unit) else UiTheme.TEXT, true)
		amount.size_flags_vertical = SIZE_SHRINK_CENTER
		part.add_child(amount)
		price.add_child(part)
	column.add_child(price)
	var is_short: bool = not one.missing.is_empty()
	var button := UiTheme.wide_button("Build level %d: %s" % [int(one.level) + 1, texts[2] % int(one.next)], "Primary", _build.bind(one))
	button.disabled = is_short or Town.me().is_empty()
	button.add_theme_font_size_override("font_size", UiTheme.BODY)
	column.add_child(button)
	if Town.me().is_empty():
		column.add_child(UiTheme.label("Sign in to build.", UiTheme.SMALL, UiTheme.MUTED, true))
	elif is_short:
		var missing: PackedStringArray = []
		for unit: String in one.missing:
			missing.append("%s %s" % [Money.text(one.missing[unit]), Town.name_of(unit)])
		column.add_child(UiTheme.label("You still need " + " and ".join(PackedStringArray([", ".join(missing.slice(0, -1)), missing[-1]]) if missing.size() > 1
			else missing) + ".", UiTheme.SMALL, UiTheme.WARN, true))
	return UiTheme.panel(column, UiTheme.LINE_UP, UiTheme.RAISED)


func _pips(level: int, most: int) -> Control:
	var row := UiTheme.row(3)
	row.size_flags_vertical = SIZE_SHRINK_CENTER
	for i in most:
		var pip := Panel.new()
		pip.custom_minimum_size = Vector2(11, 11)
		var style := UiTheme.box(UiTheme.GOLD if i < level else UiTheme.INPUT, UiTheme.GOLD if i < level else UiTheme.LINE_UP, Color.TRANSPARENT, 0)
		style.set_corner_radius_all(2)
		pip.add_theme_stylebox_override("panel", style)
		pip.size_flags_vertical = SIZE_SHRINK_CENTER
		pip.mouse_filter = MOUSE_FILTER_IGNORE
		row.add_child(pip)
	return row


func _build(one: Dictionary) -> void:
	var done: Dictionary = await Town.do("build", {"what": one.what, "level": int(one.level) + 1})
	if done.has("done"):
		Sfx.play("build")
		Town.told.emit("%s: level %d is ready." % [one.name, int(one.level) + 1], true)
