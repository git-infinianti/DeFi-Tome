class_name GuildFoundSheet
extends UiSheet
## A name and a crest for a new guild.

signal chosen(name: String, crest: int)

var crest := 0
var field := LineEdit.new()
var _big := UiTheme.column(0)
var _crests := GridContainer.new()
var _done: Button


func _init(price: String) -> void:
	super("Found a guild")
	crest = randi() % GuildLook.CRESTS
	body.add_child(_big)
	field.placeholder_text = "Name of your guild"
	field.max_length = 24
	field.alignment = HORIZONTAL_ALIGNMENT_CENTER
	field.custom_minimum_size.y = UiTheme.TOUCH
	field.text_changed.connect(func(_text: String) -> void: _look())
	body.add_child(field)
	body.add_child(GuildLook.note("3 to 24 plain letters, digits and spaces. Everybody can read it."))
	_crests.columns = 6
	_crests.add_theme_constant_override("h_separation", 6)
	_crests.add_theme_constant_override("v_separation", 6)
	body.add_child(_crests)
	body.add_child(GuildLook.note("It costs %s, which go to the chest of the town and don't come back." % GuildLook.coins(price)))
	_done = add_button("Found it for %s" % GuildLook.coins(price), "Primary", func() -> void: chosen.emit(plain_name(), crest))
	_pick(crest)


func plain_name() -> String:
	return " ".join(field.text.split(" ", false))


func _pick(which: int) -> void:
	crest = which
	UiTheme.clear(_big)
	_big.add_child(UiTheme.sprite("crest_%d" % crest, 72))
	UiTheme.clear(_crests)
	for i in GuildLook.CRESTS:
		var button := UiTheme.button("", "Chosen" if i == crest else "Quiet", _pick.bind(i))
		button.icon = Art.sprite("crest_%d" % i)
		button.expand_icon = true
		button.icon_alignment = HORIZONTAL_ALIGNMENT_CENTER
		button.size_flags_horizontal = SIZE_EXPAND_FILL
		_crests.add_child(button)
	_look()


func _look() -> void:
	var name_now := plain_name()
	var is_plain := name_now.length() >= 3 and RegEx.create_from_string("^[A-Za-z0-9 ]*[A-Za-z][A-Za-z0-9 ]*$").search(name_now) != null
	_done.disabled = not is_plain
