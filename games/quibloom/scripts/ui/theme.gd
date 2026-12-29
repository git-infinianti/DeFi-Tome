class_name UiTheme
extends RefCounted
## Colours, type sizes and style boxes shared by every screen.

const BG := Color("08080f")
const PANEL := Color("141527")
const PANEL_UP := Color("1d1f38")
const LINE := Color("363a60")
const TEXT := Color("f4f2ff")
const MUTED := Color("b4b6d6")
const GLOW := Color("ffe39a")
const WARN := Color("ff9b7a")
const NEEDS: Array[String] = ["food", "joy", "clean", "rest"]
const NEED_COLORS := {
	"food": Color("ffc46b"), "joy": Color("ff9ecb"), "clean": Color("86ecd2"), "rest": Color("b5a8ff"),
	"sun": Color("ffd45e"), "moon": Color("a9c4ff"), "light": Color("ffe39a"), "play": Color("ff9ecb"),
	"sun_drop": Color("ffd45e"), "moon_drop": Color("a9c4ff"), "cloth": Color("86ecd2"),
	"spark": Color("ffe39a"), "big_sun": Color("ffd45e"), "big_moon": Color("a9c4ff"),
	"soft_brush": Color("86ecd2"), "spark_net": Color("ff9ecb"), "night_timer": Color("b5a8ff"),
	"skip_hour": Color("a9c4ff"), "skip_six": Color("b5a8ff"), "skip_day": Color("ffe39a"),
}
## Common, uncommon, rare, epic and ultra rare.
const RARITY: Array[Color] = [Color("c9cbe6"), Color("8fe6a2"), Color("7cc4ff"), Color("d49bff"), Color("ffd45e")]
const SMALL := 13
const BODY := 15
const TITLE := 24
const TOUCH := 48.0

static var _theme: Theme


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
	var f := FontVariation.new()
	f.base_font = ThemeDB.fallback_font
	f.variation_embolden = 0.7
	return f


static func build() -> Theme:
	if _theme:
		return _theme
	var t := Theme.new()
	t.default_font_size = BODY
	t.set_color("font_color", "Label", TEXT)
	_button(t, "Button", PANEL_UP, LINE, TEXT, Color.TRANSPARENT)
	t.add_type("Primary")
	t.set_type_variation("Primary", "Button")
	_button(t, "Primary", GLOW, GLOW, Color("1c1730"), Color(GLOW, 0.22))
	t.set_font("font", "Primary", bold())
	t.add_type("Danger")
	t.set_type_variation("Danger", "Button")
	_button(t, "Danger", Color("2c1620"), WARN, Color("ffc4b0"), Color.TRANSPARENT)
	t.add_type("Quiet")
	t.set_type_variation("Quiet", "Button")
	_button(t, "Quiet", Color(PANEL, 0.75), Color(LINE, 0.8), MUTED, Color.TRANSPARENT)
	t.set_font_size("font_size", "Quiet", SMALL)
	t.set_stylebox("panel", "PanelContainer", box(PANEL, LINE))
	var track := box(Color("23253f"), Color("23253f"), Color.TRANSPARENT, 0)
	track.set_corner_radius_all(2)
	t.set_stylebox("background", "ProgressBar", track)
	t.set_stylebox("fill", "ProgressBar", bar_fill(GLOW))
	_theme = t
	return t


static func bar_fill(c: Color) -> StyleBoxFlat:
	var s := box(c, c, Color(c, 0.2), 0)
	s.set_corner_radius_all(2)
	s.shadow_size = 4
	return s


static func _button(t: Theme, kind: String, fill: Color, border: Color, text: Color, glow: Color) -> void:
	t.set_stylebox("normal", kind, box(fill, border, glow, 10))
	t.set_stylebox("hover", kind, box(fill, border, glow, 10))
	t.set_stylebox("pressed", kind, box(fill.lightened(0.15), GLOW, Color(GLOW, 0.3), 10))
	t.set_stylebox("hover_pressed", kind, box(fill.lightened(0.15), GLOW, Color(GLOW, 0.3), 10))
	t.set_stylebox("disabled", kind, box(Color(fill, 0.4), Color(border, 0.4), Color.TRANSPARENT, 10))
	var focus := box(Color.TRANSPARENT, TEXT, Color.TRANSPARENT, 10)
	focus.draw_center = false
	t.set_stylebox("focus", kind, focus)
	for c: String in ["font_color", "font_hover_color", "font_pressed_color", "font_focus_color", "font_hover_pressed_color"]:
		t.set_color(c, kind, text)
	t.set_color("font_disabled_color", kind, MUTED)


# Small builders so the screens stay short.

static func label(text: String, size := BODY, color := TEXT, centre := true) -> Label:
	var l := Label.new()
	l.text = text
	l.add_theme_font_size_override("font_size", size)
	l.add_theme_color_override("font_color", color)
	l.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	l.mouse_filter = Control.MOUSE_FILTER_IGNORE
	if centre:
		l.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
	return l


static func title(text: String, size := TITLE, color := TEXT) -> Label:
	var l := label(text, size, color)
	l.add_theme_font_override("font", bold())
	return l


static func button(text: String, kind := "Button", action := Callable()) -> Button:
	var b := Button.new()
	b.text = text
	b.theme_type_variation = &"" if kind == "Button" else StringName(kind)
	b.custom_minimum_size = Vector2(TOUCH, TOUCH)
	b.focus_mode = Control.FOCUS_NONE
	b.pressed.connect(func() -> void: Sfx.play("tap"))
	if action.is_valid():
		b.pressed.connect(action)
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


static func spacer(ratio := 1.0) -> Control:
	var c := Control.new()
	c.size_flags_vertical = Control.SIZE_EXPAND_FILL
	c.size_flags_stretch_ratio = ratio
	c.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return c


static func icon(need: String, px: float) -> NeedIcon:
	var i := NeedIcon.new()
	i.need = need
	i.color = NEED_COLORS[need]
	i.custom_minimum_size = Vector2(px, px)
	i.size_flags_horizontal = Control.SIZE_SHRINK_CENTER
	i.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	i.mouse_filter = Control.MOUSE_FILTER_IGNORE
	return i
