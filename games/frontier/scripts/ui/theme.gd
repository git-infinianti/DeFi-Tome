class_name UiTheme
extends RefCounted
## Colours, type sizes and style boxes shared by every screen. The colours are those of static/css/arcade.css.

const NIGHT := Color("0f0b1f")
const PANEL := Color("241b3f")
const RAISED := Color("2f2452")
const INPUT := Color("130e25")
const LINE := Color("43356b")
const LINE_UP := Color("7a68ad")
const TEXT := Color("f6f0ff")
const MUTED := Color("b9acd6")
const GOLD := Color("ffd36b")
const BLOOM := Color("ff8fb8")
const TIDE := Color("6fe0d0")
const INK := Color("231640")
const WARN := Color("ffc27a")
const FELT := Color("1d4a45")
const KINDS := {"slots": GOLD, "mini": TIDE, "cards": BLOOM}
const SMALL := 13
const BODY := 15
const TITLE := 22
const TOUCH := 46.0
## The widest that one game or one text gets.
const WIDEST := 460.0

static var _theme: Theme
static var _bold: Font


## A chamfered box; the clipped corners suit the pixel look. `glow` adds a soft halo.
static func box(fill: Color, border: Color, glow := Color.TRANSPARENT, pad := 12.0) -> StyleBoxFlat:
	var s := StyleBoxFlat.new()
	s.bg_color = fill
	s.border_color = border
	s.set_border_width_all(1)
	s.set_corner_radius_all(6)
	s.corner_detail = 1
	s.set_content_margin_all(pad)
	if glow.a > 0.0:
		s.shadow_color = glow
		s.shadow_size = 10
	return s


static func bold() -> Font:
	if _bold == null:
		var f := FontVariation.new()
		f.base_font = ThemeDB.fallback_font
		f.variation_embolden = 0.7
		_bold = f
	return _bold


static func build() -> Theme:
	if _theme:
		return _theme
	var t := Theme.new()
	t.default_font_size = BODY
	t.set_color("font_color", "Label", TEXT)
	_button(t, "Button", RAISED, LINE_UP, TEXT)
	_kind(t, "Primary", GOLD, Color("b8701f"), INK)
	t.set_font("font", "Primary", bold())
	t.set_font_size("font_size", "Primary", 17)
	_kind(t, "Quiet", Color(PANEL, 0.6), LINE, MUTED)
	t.set_font_size("font_size", "Quiet", SMALL)
	_kind(t, "Plain", Color.TRANSPARENT, Color.TRANSPARENT, MUTED)
	_kind(t, "Chosen", Color("4a3a1c"), GOLD, GOLD)
	t.set_font_size("font_size", "Chosen", SMALL)
	_kind(t, "Cabinet", PANEL, LINE_UP, TEXT)
	_place(t, "Place", Color.TRANSPARENT, Color.TRANSPARENT, MUTED)
	_place(t, "PlaceChosen", Color("3a2d5c"), GOLD, GOLD)
	var track := box(INPUT, LINE, Color.TRANSPARENT, 0)
	track.set_corner_radius_all(3)
	var done := box(GOLD, Color("fff0b8"), Color.TRANSPARENT, 0)
	done.set_corner_radius_all(3)
	done.set_border_width_all(0)
	done.border_width_top = 2
	t.set_stylebox("background", "ProgressBar", track)
	t.set_stylebox("fill", "ProgressBar", done)
	t.set_stylebox("panel", "PanelContainer", box(PANEL, LINE))
	var field := box(INPUT, LINE_UP, Color.TRANSPARENT, 10)
	t.set_stylebox("normal", "LineEdit", field)
	t.set_stylebox("read_only", "LineEdit", box(PANEL, LINE, Color.TRANSPARENT, 10))
	t.set_stylebox("focus", "LineEdit", box(Color.TRANSPARENT, GOLD, Color.TRANSPARENT, 10))
	t.set_color("font_color", "LineEdit", TEXT)
	t.set_color("font_uneditable_color", "LineEdit", MUTED)
	var thumb := box(LINE_UP, LINE_UP, Color.TRANSPARENT, 2)
	thumb.set_corner_radius_all(2)
	t.set_stylebox("scroll", "VScrollBar", box(Color.TRANSPARENT, Color.TRANSPARENT, Color.TRANSPARENT, 2))
	for state: String in ["grabber", "grabber_highlight", "grabber_pressed"]:
		t.set_stylebox(state, "VScrollBar", thumb)
	var groove := box(INPUT, LINE_UP, Color.TRANSPARENT, 4)
	t.set_stylebox("slider", "HSlider", groove)
	t.set_stylebox("grabber_area", "HSlider", box(GOLD, GOLD, Color.TRANSPARENT, 4))
	t.set_stylebox("grabber_area_highlight", "HSlider", box(GOLD, GOLD, Color.TRANSPARENT, 4))
	_theme = t
	return t


static func _kind(t: Theme, kind: String, fill: Color, border: Color, text: Color) -> void:
	t.add_type(kind)
	t.set_type_variation(kind, "Button")
	_button(t, kind, fill, border, text)


## One of the places at the bottom: a picture over a word, and a line on top of the one that is open.
static func _place(t: Theme, kind: String, fill: Color, border: Color, text: Color) -> void:
	_kind(t, kind, fill, border, text)
	t.set_font_size("font_size", kind, 11)
	t.set_constant("h_separation", kind, 1)
	for state: String in ["normal", "hover", "pressed", "hover_pressed"]:
		var style := box(fill if state == "normal" else Color("3a2d5c"), border, Color.TRANSPARENT, 3)
		style.set_border_width_all(0)
		style.border_width_top = 2
		style.set_corner_radius_all(4)
		style.content_margin_top = 5
		t.set_stylebox(state, kind, style)


static func _button(t: Theme, kind: String, fill: Color, border: Color, text: Color) -> void:
	t.set_stylebox("normal", kind, _raised(fill, border, 3))
	t.set_stylebox("hover", kind, _raised(fill.lightened(0.08), border, 3))
	for state: String in ["pressed", "hover_pressed"]:
		var down := _raised(fill.lightened(0.18), GOLD, 1)
		down.shadow_color = Color(GOLD, 0.25)
		down.shadow_size = 10
		t.set_stylebox(state, kind, down)
	t.set_stylebox("disabled", kind, _raised(Color(fill, fill.a * 0.35), Color(border, border.a * 0.4), 1))
	var focus := box(Color.TRANSPARENT, TEXT, Color.TRANSPARENT, 8)
	focus.draw_center = false
	t.set_stylebox("focus", kind, focus)
	for c: String in ["font_color", "font_hover_color", "font_pressed_color", "font_focus_color", "font_hover_pressed_color"]:
		t.set_color(c, kind, text)
	t.set_color("font_disabled_color", kind, Color(MUTED, 0.7))


## A button has a thick lower edge that goes flat when it is pressed. The text goes down with it.
static func _raised(fill: Color, border: Color, lip: int) -> StyleBoxFlat:
	var style := box(fill, border, Color.TRANSPARENT, 8)
	if border.a > 0.0:
		style.border_width_bottom = lip
		style.content_margin_top = 10 - lip
		style.content_margin_bottom = 6 + lip
	return style


# Small builders so the screens stay short.

static func label(text: String, size := BODY, color := TEXT, centre := false) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_color", color)
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	l.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	if centre:
		l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	return l


static func title(text: String, size := TITLE, color := TEXT, centre := false) -> Label:
	var l := label(text, size, color, centre)
	l.add_theme_font_override("font", bold())
	return l


## One line that is never wrapped and is as wide as its text.
static func word(text: String, size := BODY, color := TEXT, is_bold := false) -> Label:
	var l := title(text, size, color) if is_bold else label(text, size, color)
	l.autowrap_mode = TextServer.AUTOWRAP_OFF
	l.size_flags_horizontal = Control.SIZE_SHRINK_BEGIN
	return l


## Buttons let a finger that scrolls pass, so that lists can be moved from anywhere.
static func button(text: String, kind := "Button", action := Callable()) -> Button:
	var b := Button.new()
	b.text = text
	b.theme_type_variation = &"" if kind == "Button" else StringName(kind)
	b.custom_minimum_size = Vector2(TOUCH, TOUCH)
	b.mouse_filter = Control.MOUSE_FILTER_PASS
	b.focus_mode = Control.FOCUS_NONE
	b.pressed.connect(func() -> void: Sfx.play("tap"))
	if action.is_valid():
		b.pressed.connect(action)
	return b


## The same for longer texts, which may take two lines.
static func wide_button(text: String, kind := "Button", action := Callable()) -> Button:
	var b := button(text, kind, action)
	b.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	b.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	return b


static func column(gap := 8) -> VBoxContainer:
	var v := VBoxContainer.new()
	v.add_theme_constant_override("separation", gap)
	v.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return v


static func row(gap := 8) -> HBoxContainer:
	var h := HBoxContainer.new()
	h.add_theme_constant_override("separation", gap)
	h.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return h


static func margin(child: Control, sides := 12, ends := 0) -> MarginContainer:
	var m := MarginContainer.new()
	for side: String in ["left", "right"]:
		m.add_theme_constant_override("margin_" + side, sides)
	for side: String in ["top", "bottom"]:
		m.add_theme_constant_override("margin_" + side, ends)
	m.mouse_filter = Control.MOUSE_FILTER_IGNORE
	m.add_child(child)
	return m


static func panel(body: Control, edge := LINE, fill := PANEL) -> PanelContainer:
	var p := PanelContainer.new()
	p.add_theme_stylebox_override("panel", box(fill, edge))
	p.mouse_filter = Control.MOUSE_FILTER_PASS
	p.add_child(body)
	return p


static func picture(texture: Texture2D, px: float) -> TextureRect:
	var t := TextureRect.new()
	t.texture = texture
	t.custom_minimum_size = Vector2(px, px)
	t.expand_mode = TextureRect.EXPAND_IGNORE_SIZE
	t.stretch_mode = TextureRect.STRETCH_KEEP_ASPECT_CENTERED
	t.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	t.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	t.texture_filter = CanvasItem.TEXTURE_FILTER_LINEAR_WITH_MIPMAPS
	t.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return t


static func sprite(name: String, px: float) -> TextureRect:
	return picture(Art.sprite(name), px)


static func clear(node: Node) -> void:
	for child in node.get_children():
		node.remove_child(child)
		child.queue_free()


## A row with an icon, a text and something on the right, such as an amount or a button.
static func line(sprite_name: String, text: String, right: Control = null) -> HBoxContainer:
	var h := row(8)
	if sprite_name != "":
		h.add_child(sprite(sprite_name, 26))
	var l := label(text)
	l.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	h.add_child(l)
	if right:
		right.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		h.add_child(right)
	return h
