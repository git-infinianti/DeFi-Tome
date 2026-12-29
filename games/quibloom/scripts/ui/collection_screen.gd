class_name CollectionScreen
extends UiScreen
## Every baby beside the three forms it can grow into. The ones not met yet are silhouettes.

const ABOUT := {  # once met, and before
	"minquib": ["Small, warm and curious about everything.", "Can hatch from any egg."],
	"fernquib": ["Fresh and calm, with leaves that catch dew.", "Can hatch from any egg."],
	"rosquib": ["Soft and cheerful, with ears like petals.", "Can hatch from any egg."],
	"rillquib": ["Playful as a stream, and just as quick.", "Can hatch from any egg."],
	"solquib": ["Warm, bright and full of sunlight.", "Minquib, good care and sun drops."],
	"lunquib": ["Calm, cool and full of moonlight.", "Minquib, good care and moon drops."],
	"dusquib": ["Quiet and dim, but still a friend.", "Minquib, when care has been thin."],
}
const SHADE := "shader_type canvas_item;
void fragment() { COLOR = vec4(0.27, 0.28, 0.45, step(0.6, COLOR.a)); }"

var back_button: Button
var egg_button: Button
var detail: Label
var cards: Dictionary[String, Dictionary] = {}


func _ready() -> void:
	var v := fill(6)
	var top := UiTheme.row(8)
	back_button = UiTheme.button("Back", "Quiet", go.emit.bind("home"))
	back_button.custom_minimum_size.x = 72
	top.add_child(back_button)
	var t := UiTheme.title("Collection", 20)
	t.size_flags_horizontal = SIZE_EXPAND_FILL
	t.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	top.add_child(t)
	var balance := Control.new()
	balance.custom_minimum_size.x = 72
	top.add_child(balance)
	v.add_child(top)
	for kind in Pet.BABY_FORMS:
		v.add_child(_family(kind))
	var met := cards.values().filter(func(card: Dictionary) -> bool: return card.known).size()
	detail = UiTheme.label("You have met %d of %d. Tap one to read about it." % [met, cards.size()], 14, UiTheme.MUTED)
	detail.custom_minimum_size.y = 40
	detail.vertical_alignment = VERTICAL_ALIGNMENT_CENTER
	v.add_child(detail)
	egg_button = UiTheme.button("Start a new egg", "Button", go.emit.bind("confirm_egg"))
	v.add_child(egg_button)


## A baby and its three grown forms in one row.
func _family(baby: String) -> Control:
	var p := PanelContainer.new()
	p.size_flags_vertical = SIZE_EXPAND_FILL
	p.add_theme_stylebox_override("panel", UiTheme.box(Color(UiTheme.PANEL, 0.85), UiTheme.LINE, Color.TRANSPARENT, 4))
	var h := UiTheme.row(0)
	h.add_child(_entry(baby, Game.pet.babies.has(baby)))
	for form: String in Pet.GROWS_INTO[baby]:
		h.add_child(_entry(form, Game.pet.collection.has(form)))
	p.add_child(h)
	return p


func _entry(form: String, known: bool) -> Button:
	var b := Button.new()
	b.flat = true
	b.focus_mode = FOCUS_NONE
	b.size_flags_horizontal = SIZE_EXPAND_FILL
	b.custom_minimum_size = Vector2(76, 96)
	for s: String in ["normal", "hover", "pressed", "hover_pressed", "focus"]:
		b.add_theme_stylebox_override(s, StyleBoxEmpty.new())
	b.accessibility_name = UiWords.name_of(form) if known else "Not met yet"
	var part := UiTheme.column(0)
	part.set_anchors_preset(PRESET_FULL_RECT)
	part.alignment = BoxContainer.ALIGNMENT_CENTER
	part.mouse_filter = MOUSE_FILTER_IGNORE
	var view := _portrait(part, form, 76.0, known)
	var heading := UiTheme.label(UiWords.name_of(form) if known else "?", UiTheme.SMALL, UiTheme.TEXT if known else UiTheme.MUTED)
	heading.autowrap_mode = TextServer.AUTOWRAP_OFF
	part.add_child(heading)
	b.add_child(part)
	b.pressed.connect(_tell.bind(form, known))
	cards[form] = {"known": known, "view": view, "heading": heading, "button": b}
	return b


func _tell(form: String, known: bool) -> void:
	var line: Variant = CreatureSprites.line_of(form)
	var about: Array = line.ABOUT[form] if line else ABOUT[form]
	detail.text = "%s: %s" % [UiWords.name_of(form), about[0]] if known else "Not met yet. %s" % about[1]
	if known:
		cards[form].view.react("pet")


## A creature drawn at full size and scaled into a frame; a silhouette while it is not known.
func _portrait(into: Container, form: String, side: float, known: bool) -> CreatureView:
	var frame := Control.new()
	frame.custom_minimum_size = Vector2(side, side)
	frame.mouse_filter = MOUSE_FILTER_IGNORE
	var view := creature(form)
	view.size = Vector2(200, 200)
	view.pivot_offset = Vector2(100, 100)
	view.scale = Vector2.ONE * side / 200.0
	frame.resized.connect(func() -> void: view.position = frame.size / 2.0 - Vector2(100, 100))
	frame.add_child(view)
	if not known:
		view.glow = 0.0
		view.mood = "ok"
		_shade(view)
	into.add_child(frame)
	return view


func _shade(node: CanvasItem) -> void:
	var m := ShaderMaterial.new()
	m.shader = Shader.new()
	m.shader.code = SHADE
	node.material = m
	for c in node.get_children():
		if c is CanvasItem:
			c.use_parent_material = true
