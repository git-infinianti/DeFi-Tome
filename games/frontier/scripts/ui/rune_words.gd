class_name RuneWords
extends RefCounted
## Words and small pictures about runes that several screens need.

const COLORS: Array[Color] = [Color("bbbcdc"), Color("5ccb69"), Color("66b8fa"), Color("c3a6ff"), Color("ffd36b")]
const RESULTS := {"good": ["Good as new", UiTheme.TIDE], "poor": ["It didn't go very well", UiTheme.WARN], "better": ["Better than before!", UiTheme.GOLD]}


static func evr(text: Variant) -> String:
	return "%s %s" % [Money.text(text), Town.name_of("evr")]


static func money(text: Variant, unit: String) -> String:
	return evr(text) if unit == "evr" else LodgeWords.coins(text)


static func state() -> Dictionary:
	return Town.state.get("runes", {})


static func mine() -> Dictionary:
	return state().mine if state().get("mine") is Dictionary else {}


## The runes of the player that lie in the town. Only unused ones if asked.
static func all(only_free := false) -> Array:
	return mine().get("runes", []).filter(func(one: Dictionary) -> bool:
		return one.status == "here" and (not only_free or one.on == null))


static func worn_by(resident: int) -> Array:
	return all().filter(func(one: Dictionary) -> bool: return one.on != null and int(one.on) == resident)


static func artisan(resident: int) -> Dictionary:
	for one: Dictionary in mine().get("artisans", []):
		if int(one.resident) == resident:
			return one
	return {}


static func sprite(rune: Dictionary) -> String:
	return "rune_%s_%d" % [rune.kind, int(rune.level)]


## "312 of 400 hours left"
static func hours(rune: Dictionary) -> String:
	if float(rune.left) <= 0.0:
		return "Worn out"
	return "%s of %s hours left" % [String.num(float(rune.left), 1).trim_suffix(".0"), String.num(float(rune.full), 1).trim_suffix(".0")]


## A rune with its name, what it does and something on the right.
static func row(rune: Dictionary, below: String, right: Control = null, px := 46.0) -> HBoxContainer:
	var line := UiTheme.row(8)
	line.add_child(UiTheme.sprite(sprite(rune), px))
	var words := LodgeWords.two_lines(rune.name, below)
	(words.get_child(0) as Label).add_theme_color_override("font_color", COLORS[int(rune.level)])
	line.add_child(words)
	if right:
		right.size_flags_vertical = Control.SIZE_SHRINK_CENTER
		line.add_child(right)
	return line


static func bar(rune: Dictionary) -> WatchBar:
	return WatchBar.new(float(rune.left) / maxf(1.0, float(rune.new)), COLORS[int(rune.level)], float(rune.full) / maxf(1.0, float(rune.new)))


## The chance of each rarity, as coloured words: "Common 60%"
static func odds(chances: Array) -> Control:
	var flow := HFlowContainer.new()
	flow.add_theme_constant_override("h_separation", 12)
	flow.add_theme_constant_override("v_separation", 2)
	var levels: Array = state().levels
	for level in chances.size():
		flow.add_child(UiTheme.word("%s %s" % [levels[level].name, percent(chances[level])], UiTheme.SMALL, COLORS[level], true))
	return flow


static func percent(value: Variant) -> String:
	return String.num(float(value), 2).trim_suffix(".0") + "%"


## What goods somebody needs, each in the color of whether the player has them.
static func goods(needs: Dictionary) -> Control:
	var flow := HFlowContainer.new()
	flow.add_theme_constant_override("h_separation", 12)
	flow.add_theme_constant_override("v_separation", 2)
	for good in Town.GOODS:
		if not needs.has(good):
			continue
		var one := UiTheme.row(4)
		one.add_child(UiTheme.sprite(good, 22))
		one.add_child(UiTheme.word("%s %s" % [Money.text(needs[good]), Town.name_of(good)], UiTheme.SMALL,
			UiTheme.TEXT if Town.has(good) >= Money.to_sats(needs[good]) else UiTheme.WARN))
		flow.add_child(one)
	return flow


static func has_goods(needs: Dictionary) -> bool:
	return needs.keys().all(func(good: String) -> bool: return Town.has(good) >= Money.to_sats(needs[good]))


## How anybody can check what was drawn.
static func proof(one: Dictionary, what: String) -> String:
	return ("The result came from block %s of the Evrmore network, which nobody had mined when the work began. SHA-256 of its hash, a colon and the word gives 64 letters and digits. "
		+ "The first 12 of them as a number, modulo %s\n\nBlock hash: %s\n\nWord, the SHA-256 of these lines: %s\n\n%s") % [
		Money.thousands(int(one.block)), what, one.secret, one.word, one.facts]
