class_name UiWords
extends RefCounted
## Every line that depends on the pet's state, in one place.

const ITEMS := {  # name, what it does
	"sun_drop": ["Sun drop", "Food. Helps your pet grow toward the sun."],
	"moon_drop": ["Moon drop", "Food. Helps your pet grow toward the moon."],
	"cloth": ["Cleaning cloth", "One wipe. Used up when you clean."],
	"big_sun": ["Big sun drop", "Very filling. Counts as two sun drops."],
	"big_moon": ["Big moon drop", "Very filling. Counts as two moon drops."],
	"soft_brush": ["Soft brush", "Cleans a lot. Counts as two cloths."],
	"spark_net": ["Spark net", "One round: a catch takes nearby lights too."],
	"night_timer": ["Night timer", "Light goes off at 10 at night, for 3 nights."],
	"skip_hour": ["Skip 1 hour", "1 hour passes at once. Needs drop as usual."],
	"skip_six": ["Skip 6 hours", "6 hours pass at once. Needs drop as usual."],
	"skip_day": ["Skip 1 day", "1 day passes at once. Needs drop as usual."],
}
const PLACES := 8
const SATS := 100_000_000
const FEEL := {"food": "hungry", "joy": "bored", "clean": "messy", "rest": "tired"}


static func name_of(form: String) -> String:
	return form.capitalize()


static func pet_name(pet: Pet) -> String:
	return name_of(pet.left_form if pet.stage == Pet.Stage.GONE and pet.left_form != "" else pet.form)


static func join(parts: Array, word := "and") -> String:
	if parts.size() < 2:
		return "" if parts.is_empty() else str(parts[0])
	return "%s %s %s" % [", ".join(parts.slice(0, -1)), word, parts[-1]]


static func count(n: int, unit: String) -> String:
	return "%d %s%s" % [n, unit, "" if n == 1 else "s"]


static func duration(seconds: float) -> String:
	var minutes := int(seconds / 60.0)
	if minutes < 1:
		return "less than a minute"
	var hours := minutes / 60
	minutes %= 60
	if hours == 0:
		return count(minutes, "minute")
	if minutes == 0:
		return count(hours, "hour")
	return "%s %s" % [count(hours, "hour"), count(minutes, "minute")]


## The same for longer times, which nobody counts in hours.
static func days(seconds: float) -> String:
	return count(int(seconds / 86400.0), "day") if seconds >= 2.0 * 86400.0 else duration(seconds)


static func age(pet: Pet) -> String:
	return "Day %d" % (int(pet.age_seconds / 86400.0) + 1)


static func mood(pet: Pet) -> String:
	if pet.is_asleep():
		return "asleep"
	if not pet.low_needs().is_empty():
		return "sad"
	return "happy" if pet.average() >= 65.0 else "ok"


static func mood_line(pet: Pet) -> String:
	var who := pet_name(pet)
	if pet.is_asleep():
		if pet.light_on:
			return "%s is trying to sleep. Turn the light off so it can rest." % who
		return "%s is asleep until 7 in the morning." % who
	var low := pet.low_needs()
	if not low.is_empty():
		var line := "%s is %s." % [who, join(low.map(func(n: String) -> String: return FEEL[n]))]
		if low.size() == 1 and low[0] == "rest":
			line += " It sleeps from 10 at night with the light off."
		return line
	if pet.average() >= 65.0:
		return "%s is glowing. All is well." % who
	return "%s is doing all right." % who


static func item_name(id: String) -> String:
	return ITEMS[id][0]


## Why this item cannot be bought right now, or "".
static func buy_problem(id: String) -> String:
	if Game.paused:
		return Game.PAUSED
	return "You can hold %d of these at most." % Game.most(id) if Game.held(id) >= Game.most(id) else ""


## The wallet is known to hold too little for this item.
static func too_dear(id: String) -> bool:
	return Game.wallet != "" and Game.wallet.to_float() < Game.prices[id].to_float()


## An amount as text in hundred-millionths, so that nothing is rounded, and back.
static func sats(amount: String) -> int:
	return amount.get_slice(".", 0).to_int() * SATS + (amount.get_slice(".", 1).rpad(PLACES, "0").to_int() if "." in amount else 0)


static func plain(amount: int) -> String:
	var part := str(amount % SATS).lpad(PLACES, "0").rstrip("0")
	return str(amount / SATS) + ("." + part if part != "" else "")


static func price_of(id: String, n: int) -> String:
	return plain(sats(Game.prices[id]) * n)


## What everything that is picked costs.
static func order_total() -> String:
	var total := 0
	var items := Game.order()
	for id: String in items:
		total += sats(Game.prices[id]) * int(items[id])
	return plain(total)


## In a game whose coin is EVR, the network fee comes out of the same money.
static func pays_in_evr() -> bool:
	return Game.coin == Game.evr_name


## The wallet is known to hold too little EVR for the network fee.
static func lacks_fee() -> bool:
	return Game.fee != "" and Game.evr != "" and sats(Game.evr) < sats(Game.fee)


## Why what is picked cannot be paid right now, or "".
static func pay_problem() -> String:
	if Game.blocked() != "":
		return Game.blocked()
	if Game.wallet == "":
		return "Your wallet can't be reached right now. Please try again in a moment."
	if lacks_fee():
		return "You have %s %s, which is not enough for the network fee." % [Game.evr, Game.evr_name]
	var costs := sats(order_total()) + (sats(Game.fee) if pays_in_evr() else 0)
	var short := costs - sats(Game.wallet)
	if short > 0:
		return "That is %s more than you have%s." % [coins(plain(short)), ", with the network fee" if pays_in_evr() else ""]
	return ""


## An amount with its coin: "12.5 Spark".
static func coins(amount: String) -> String:
	return "%s %s" % [amount, Game.coin]


## An amount in little space. What does not fit is left out, never rounded up.
static func brief(amount: String, room := 6) -> String:
	if amount.length() <= room:
		return amount
	var whole := amount.get_slice(".", 0)
	if whole.length() > room:
		return "9".repeat(room - 1) + "+"
	var cut := amount.left(room) if whole.length() < room - 1 else whole
	return cut if cut.to_float() > 0.0 else "<" + cut.left(-1) + "1"


## Why this item cannot be used right now, or "".
static func use_problem(id: String) -> String:
	if Game.blocked() != "":
		return Game.blocked()
	if Game.held(id) < 1:
		return "You have none yet. Buy one first."
	var who := pet_name(Game.pet)
	match id:
		"sun_drop", "moon_drop", "big_sun", "big_moon":
			return "" if Game.pet.can_feed() else "%s is full." % who
		"cloth", "soft_brush":
			return "" if Game.pet.can_wipe() else "%s is already clean." % who
		"spark_net":
			return "A net is already set for your next round." if Game.net_armed else ""
		"night_timer":
			return "" if Game.pet.night_timer == 0 else "The timer is already on for %s." % nights(Game.pet.night_timer)
	return ""


## When something the player reached for has run out: how to get more.
static func out_line(id: String) -> String:
	if too_dear(id):
		var more := "None left. Play or give good care to earn more %s." % Game.coin
		return more + (" A free one also comes each day at 7 in the morning." if Game.daily_gift else "")
	return "None left. Buy one here%s." % (", or wait for the free one that comes each day at 7 in the morning" if Game.daily_gift else "")


## What a time skip would do to the pet, worst news first.
static func skip_warning(pet: Pet, id: String) -> String:
	var who := pet_name(pet)
	var after := pet.after_skip(Game.SKIPS[id] * 3600.0)
	if after.stage == Pet.Stage.GONE:
		var line := "%s will leave for good. Two of its needs would be empty for %s before the skip is over, and it cannot be brought back." % [who, duration(pet.leave_seconds)]
		return line + ("" if Game.quib.is_empty() else " Its asset is then destroyed.")
	var lines: Array[String] = ["%s gets no care during a skip, so its needs drop." % who]
	if after.seconds_to_leaving() >= 0.0:
		lines.append("Two or more will be empty, and you will have %s to help before it leaves for good." % duration(after.seconds_to_leaving()))
	if after.stage != pet.stage:
		lines.append("It will also grow up.")
	elif pet.stage == Pet.Stage.EVOLVED:
		lines.append("It has already grown up, so a skip does not help it.")
	lines.append("Skipped hours earn nothing.")
	return " ".join(lines)


## What an item in use is doing, or "".
static func item_status(id: String) -> String:
	if id == "spark_net" and Game.net_armed:
		return "Set for your next round."
	if id == "night_timer" and Game.pet.night_timer > 0:
		return "On for %s." % nights(Game.pet.night_timer)
	return ""


static func nights(n: int) -> String:
	return count(n, "more night")


## What the player can do about the empty needs, right now.
static func leaving_line(pet: Pet) -> String:
	var asleep := pet.is_asleep()
	var help: Array[String] = []
	var empty := 0
	for need in UiTheme.NEEDS:
		if float(pet.get(need)) > 0.0:
			continue
		empty += 1
		match need:
			"food": help.append("feed it")
			"clean": help.append("clean it")
			"joy": help.append("play with it when it wakes" if asleep else "play with it")
			"rest":
				if asleep and pet.light_on:
					help.append("turn the light off")
	var line := join(help, "or" if empty <= 2 else "and")
	line = "To help it stay, %s." % line if line != "" else "It needs your care."
	return line + ("" if Game.quib.is_empty() else " Once it has left, its asset is destroyed.")


static func evolve_reason(pet: Pet) -> String:
	match Pet.path_of(pet.form):
		0:
			if pet.sun_fed == pet.moon_fed:
				return "You fed it sun and moon drops equally, and the last one was a sun drop."
			return "You cared for it well and fed it more sun drops than moon drops."
		1:
			if pet.sun_fed == pet.moon_fed:
				return "You fed it sun and moon drops equally, and the last one was a moon drop."
			return "You cared for it well and fed it more moon drops than sun drops."
	if pet.sun_fed + pet.moon_fed == 0:
		return "It had no sun or moon drops while it was small."
	return "Its needs were often low while it was small."
