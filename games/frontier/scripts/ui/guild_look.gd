class_name GuildLook
extends RefCounted
## How guilds and regions look, and the small rows that several screens of the guilds share.

const CRESTS := 12
const COLOURS: Array[Color] = [
	Color("6f7fe8"), Color("ea5563"), Color("5cc95f"), Color("a583f0"), Color("f59a3a"), Color("4fa3f0"),
	Color("c45a9c"), Color("3fc4b0"), Color("aaa6cc"), Color("e3c55a"), Color("7fd8f5"), Color("d0532c"),
]
const SPRITES := {"berry": "berry", "timber": "timber", "crystal": "crystal", "lodge": "lodge", "harbour": "ship"}
const SOURCES := {
	"berry": "A small part of every trade at the berry stall.",
	"timber": "A small part of every trade at the timber stall.",
	"crystal": "A small part of every trade at the crystal stall.",
	"lodge": "A small part of the interest that borrowers pay at the lodge.",
	"harbour": "A small part of the coins that failed expeditions lose.",
}


static func colour(guild: Variant) -> Color:
	return COLOURS[int(guild.crest) % CRESTS] if guild is Dictionary else UiTheme.MUTED


static func crest(guild: Variant, px: float) -> TextureRect:
	return UiTheme.sprite("crest_%d" % (int(guild.crest) % CRESTS), px) if guild is Dictionary else UiTheme.sprite("flag", px)


## An amount for a quick look: 1,250 or 46.7
static func about(amount: Variant) -> String:
	var sats := maxi(0, Money.to_sats(amount))
	var step := Money.SATS if sats >= 100 * Money.SATS else 10000000 if sats >= Money.SATS else 1000000
	@warning_ignore("integer_division")
	return Money.show(sats / step * step)


static func coins(amount: Variant) -> String:
	return "%s %s" % [about(amount), Town.name_of("coin")]


## 172.4 -> "172"
static func power(value: Variant) -> String:
	return Money.thousands(str(roundi(float(value))))


## A picture, a heading with a smaller text under it, and something on the right.
static func entry(icon: Control, heading: String, text: String, right: Control = null, color := UiTheme.TEXT) -> HBoxContainer:
	var row := UiTheme.row(10)
	icon.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	row.add_child(icon)
	var words := UiTheme.column(1)
	words.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	words.size_flags_vertical = Control.SIZE_SHRINK_CENTER
	words.add_child(UiTheme.title(heading, UiTheme.BODY, color))
	if text != "":
		words.add_child(UiTheme.label(text, UiTheme.SMALL, UiTheme.MUTED))
	row.add_child(words)
	if right:
		right.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		row.add_child(right)
	return row


## A small heading above a group of things.
static func heading(text: String) -> Label:
	return UiTheme.title(text, 17, UiTheme.GOLD)


static func note(text: String) -> Label:
	return UiTheme.label(text, UiTheme.SMALL, UiTheme.MUTED)
