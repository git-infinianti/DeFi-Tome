extends Node
## Autoload "Game": the pet and the bag as the site knows them. What the player does shows at
## once, goes to the site, and the site's answer decides.

signal changed
## Pet events ("woke", "slept", "evolved", "left") plus "hatched", "fed_sun", "fed_moon",
## "played", "wiped", "light", "gift", "rescue", "used_<item id>", "round_refused" and
## "undone" (what was shown did not happen after all).
signal event(name: String)
## The site refused something. `line` says why.
signal trouble(line: String)
## The site has played a round again. The result is {"score", "counted", "earned"}: empty when
## the round does not count, and without an amount when nobody can tell any more.
signal counted(result: Dictionary)

const STAND_IN := "res://tests/stand_in_site.gd"
const NO_CONNECTION := "No connection. Trying again in a moment."
const PAUSED := "This game is paused. Your pet waits for you, just as it is now."
## Seconds between two looks at the site's state, usually, after something happened, and while
## there is no connection.
const FETCH_EVERY := 120.0
const FETCH_SOON := 3.0
const FETCH_AGAIN := 5.0
## The same while a new quib is being made.
const FETCH_MAKING := 10.0
## Everyday care uses these up. The site gives a new player some.
const BASICS: Array[String] = ["sun_drop", "moon_drop", "cloth"]
## Hours that the pet lives through at once with each time skip.
const SKIPS: Dictionary[String, float] = {"skip_hour": 1.0, "skip_six": 6.0, "skip_day": 24.0}
## How many of an item fit in the bag. Also in Tome/Quibloom/rules.py, where it must be the same.
const BASIC_MAX := 20
const BAG_MAX := 5

var site: Site
var pet: Pet = Pet.new()
## Item id -> how many.
var bag: Dictionary[String, int] = {}
## A spark net is waiting for the next round.
var net_armed: bool = false
## Which baby comes out of the egg. Empty until the site has said so.
var next_baby: String = ""
## The player has no quib, and has to get one to play.
var needs_quib: bool = false
## The asset that the pet is: {"id", "asset", "status", "name", "rarity", "rarity_name", "looks"}. Name and
## rarity are null while it is an egg. Empty for a pet from before there were quibs.
var quib: Dictionary = {}
## How far the upkeep of the quib is paid: {"paid_until", "leaves_at"} and more, in the time of the
## site. Empty where nothing has to be paid.
var upkeep: Dictionary = {}
## What happens to a quib that is not cared for, in the words of the site.
var burn_rule: String = ""
## What happens to coins that are paid for items, in the words of the site.
var pay_rule: String = ""
## What the site says about this game. An admin chose it. Amounts of the coin are text, because
## a float cannot hold them all.
var coin: String = ""
var prices: Dictionary = {}  # item id -> amount
var grown_bonus: String = "0"
var min_collect: String = "0"
var daily_gift: bool = true
## The game is paused: time stands still for the pet, and nothing can be done.
var paused: bool = false
## What was earned and can be collected.
var earned: String = "0"
## What the wallet holds, or "" when nobody knows.
var wallet: String = ""
## What the network asks for buying, and the EVR in the wallet for it, or "" when nobody knows.
var fee: String = ""
var evr: String = ""
var evr_name: String = "EVR"
## What was picked to buy: item id -> how many. Nothing is paid yet.
var basket: Dictionary[String, int] = {}
## Lights caught in a round that can still count today.
var catches_left: int = 0
## The round that the site has begun: seed, width, height and net. Empty while there is none.
var open_round: Dictionary = {}
## The site's state has arrived at least once.
var known: bool = false
## Why the site cannot be reached, or "" while all is well.
var lost: String = ""
## A gift arrived that the player has not been told about yet.
var gift_news: bool = false
## The same for a rescue helping.
var rescue_news: bool = false

## The site's clock minus ours, in seconds.
var _clock_shift: float = 0.0
var _until_fetch: float = FETCH_EVERY
## What the site said last.
var _state: Dictionary = {}
## Actions for the site, oldest first. An empty one asks for the state.
var _queue: Array[Dictionary] = []
var _waiting: bool = false  # for the answer to the first of them
## An action that may have arrived although no answer came.
var _doubtful: Dictionary = {}
## The round_start whose answer is wanted.
var _start: Dictionary = {}


func _ready() -> void:
	process_mode = Node.PROCESS_MODE_ALWAYS
	pet.utc_offset = _utc_offset()  # for the sky while loading
	if site == null:
		site = Site.new() if OS.has_feature("web") else load(STAND_IN).new()
	site.answered.connect(_on_answered)
	site.refresh_asked.connect(fetch)
	site.wallet_told.connect(_on_wallet_told)
	site.fee_told.connect(_on_fee_told)
	site.shown.connect(_on_shown)
	site.open()
	var timer := Timer.new()
	timer.wait_time = 1.0
	timer.autostart = true
	timer.timeout.connect(_on_tick)
	add_child(timer)
	# Wait for the main scene, so that it hears the first answer.
	fetch.call_deferred()


## The time on the site.
func now() -> float:
	return Time.get_unix_time_from_system() + _clock_shift


# --- What the player does -----------------------------------------------------

## Warms the egg by `amount` (1.0 is a full hatch). True when it hatches.
func hatch(amount: float) -> bool:
	if not known or pet.stage != Pet.Stage.EGG:
		return false
	if blocked() != "" or next_baby == "":  # it cannot hatch just now
		amount = minf(amount, 0.999 - pet.hatch_progress)
	pet.utc_offset = _utc_offset()
	var hatched := pet.add_hatch(amount, now(), next_baby)
	if hatched:
		_send({"action": "hatch", "utc_offset": pet.utc_offset})
		_done("hatched")
	else:
		changed.emit()
	return hatched


## Uses up one drop. A refused drop stays in the bag.
func feed(kind: String) -> bool:
	_advance()
	var id := kind + "_drop"
	return _can_use(id) and _acted(pet.feed(kind), "fed_" + kind, {"action": "feed", "kind": kind}, id)


## Uses up one cloth, unless the pet is clean already.
func wipe() -> bool:
	_advance()
	return _can_use("cloth") and _acted(pet.wipe(), "wiped", {"action": "wipe"}, "cloth")


func toggle_light() -> void:
	_advance()
	if not _may_act():
		return
	var before := pet.light_on
	pet.set_light(not before)
	_acted(pet.light_on != before, "light", {"action": "light", "on": pet.light_on})


## Uses one item. When the pet refuses it, the item stays in the bag.
func use(id: String) -> bool:
	match id:
		"sun_drop": return feed("sun")
		"moon_drop": return feed("moon")
		"cloth": return wipe()
	_advance()
	if not _can_use(id):
		return false
	var events: Array[String] = []
	if SKIPS.has(id) and pet.is_alive():
		events = pet.skip(SKIPS[id] * 3600.0)
	elif not _apply(id):
		return false
	_acted(true, "used_" + id, {"action": "use", "item": id}, id)
	for e in events:
		event.emit(e)
	return true


func _apply(id: String) -> bool:
	match id:
		"big_sun": return pet.feed("sun", 2)
		"big_moon": return pet.feed("moon", 2)
		"soft_brush": return pet.wipe(2.0 * Pet.WIPE)
		"night_timer": return pet.set_night_timer()
		"spark_net":
			if net_armed or not pet.is_alive():
				return false
			net_armed = true
			return true
	return false


## Asks the site for a round in a field of this size. It is ready when `open_round` is filled, unless
## "round_refused" comes first. The armed net is used up.
func start_round(width: int, height: int) -> void:
	open_round = {}
	_start = {"action": "round_start", "width": width, "height": height}
	_send(_start)


## The player leaves without a round that counts.
func leave_round() -> void:
	open_round = {}
	_start = {}


## The round is over: the taps and the tick it ended at. True when the pet enjoyed it.
func end_round(taps: Array, end: int) -> bool:
	leave_round()
	_advance()
	var played := pet.play()
	_send({"action": "round_end", "taps": taps, "end": end})
	_done("played" if played else "")
	return played


func held(id: String) -> int:
	return bag.get(id, 0)


## How many of an item fit in the bag.
static func most(id: String) -> int:
	return BASIC_MAX if id in BASICS else BAG_MAX


## How many more of an item fit in the bag.
func room(id: String) -> int:
	return maxi(most(id) - held(id), 0)


## How many of an item are picked to buy.
func picked(id: String) -> int:
	return mini(basket.get(id, 0), room(id))


func pick(id: String, count: int) -> void:
	basket[id] = clampi(count, 0, room(id))
	changed.emit()


## Everything that is picked: item id -> how many.
func order() -> Dictionary:
	var items := {}
	for id: String in prices:
		if picked(id) > 0:
			items[id] = picked(id)
	return items


## Asks the page around the game to look in the wallet again.
func look_in_wallet() -> void:
	site.tell({"quibloom": "wallet"})


## The page around the game takes the payment, and the site asks for the password when it has to.
func buy() -> void:
	site.tell({"quibloom": "buy", "items": order()})


## The page around the game shows where to receive EVR.
func receive_evr() -> void:
	site.tell({"quibloom": "receive"})


## The page around the game shows what a new quib costs, and sells it.
func adopt() -> void:
	site.tell({"quibloom": "adopt"})


## The page around the game shows what is lost and what it costs, and asks before anything is burned.
func reroll() -> void:
	site.tell({"quibloom": "reroll"})


## There is a hatched quib that could be burned for a new one.
func can_reroll() -> bool:
	return blocked() == "" and pet.is_alive() and quib.get("status") == "playing"


## The page around the game takes the upkeep.
func pay_upkeep() -> void:
	site.tell({"quibloom": "upkeep"})


## Seconds until the upkeep is due, below 0 once it is overdue. INF where nothing has to be paid.
func upkeep_left() -> float:
	return upkeep.paid_until - _upkeep_time() if upkeep else INF


## Seconds until the quib leaves because its upkeep is overdue, or -1 while it is not.
func unpaid_left() -> float:
	return maxf(upkeep.leaves_at - _upkeep_time(), 0.0) if upkeep_left() <= 0.0 else -1.0


## While time stands still for the pet, it does for the upkeep too.
func _upkeep_time() -> float:
	return now() if blocked() == "" else float(_state.now)


## A new quib is paid for, and its egg is on the way.
func is_making() -> bool:
	return quib.get("status") == "making"


func collect() -> void:
	site.tell({"quibloom": "collect"})


## Why nothing can be done right now, or "".
func blocked() -> String:
	return lost if lost != "" else PAUSED if paused else ""


## The same, but tells the player why not.
func _may_act() -> bool:
	if paused:
		trouble.emit(PAUSED)
	return known and blocked() == ""


func _can_use(id: String) -> bool:
	return known and blocked() == "" and held(id) > 0


func _acted(ok: bool, event_name: String, action: Dictionary, uses := "") -> bool:
	if ok:
		if uses != "":
			bag[uses] -= 1
		_send(action)
		_done(event_name)
	return ok


func _done(event_name: String) -> void:
	changed.emit()
	if event_name != "":
		event.emit(event_name)


# --- Talking with the site ----------------------------------------------------

## Asks for the state.
func fetch() -> void:
	_until_fetch = FETCH_EVERY if lost == "" else FETCH_AGAIN
	if _waiting and lost != "":
		return
	if lost != "":
		_queue.push_front({})  # what waits behind it goes out once the site is back
	else:
		_queue.append({})
	_send_next()


## The player asked for another try.
func retry() -> void:
	lost = ""
	changed.emit()
	fetch()


func _send(action: Dictionary) -> void:
	_queue.append(action)
	if lost == "":
		_send_next()


func _send_next() -> void:
	if not _waiting and not _queue.is_empty():
		_waiting = true
		site.send(_queue[0])


func _on_answered(reply: Dictionary) -> void:
	var action: Dictionary = _queue.pop_front()
	_waiting = false
	if reply.get("state") is Dictionary:
		_on_state(action, reply)
	else:
		_on_lost(action, str(reply.get("problem", "")))


func _on_state(action: Dictionary, reply: Dictionary) -> void:
	lost = ""
	_state = reply.state
	_clock_shift = float(_state.now) - Time.get_unix_time_from_system()
	_read_game()
	if _queue.is_empty():
		_adopt()
	changed.emit()
	if not reply.get("ok", false):
		_on_refused(action, str(reply.get("problem", "")))
	elif is_same(action, _start):
		open_round = _state.round
		net_armed = false
	elif action.get("action") == "round_end":
		counted.emit(reply.get("round_result", {}))
	if _state.gift:
		gift_news = true
		event.emit("gift")
	if _state.rescue:
		rescue_news = true
		event.emit("rescue")
	_send_next()


func _on_refused(action: Dictionary, why: String) -> void:
	if is_same(action, _doubtful):
		# It had arrived the first time. What it earned is in the state.
		if action.get("action") == "round_end":
			counted.emit({"score": 0, "counted": 0, "earned": ""})
		return
	if why != "":
		trouble.emit(why)
	event.emit("undone")
	if action.get("action") == "round_end":
		counted.emit({})
	_forget_start(action)


func _forget_start(action: Dictionary) -> void:
	if is_same(action, _start):
		leave_round()
		event.emit("round_refused")


## Goes back to what the site said last. The end of a round is sent again once the site can be
## reached, because sending it twice does no harm. Anything else is for the player to repeat.
func _on_lost(action: Dictionary, why: String) -> void:
	lost = why if why != "" else NO_CONNECTION
	_until_fetch = FETCH_AGAIN
	_queue.push_front(action)
	_queue = _queue.filter(func(a: Dictionary) -> bool: return a.get("action") == "round_end")
	if not action.is_empty():
		_doubtful = action
	if known and not action.is_empty():
		_adopt()
		event.emit("undone")
	_forget_start(action)
	changed.emit()


## Takes over what the site says about the game and the coins.
func _read_game() -> void:
	needs_quib = _state.needs_quib
	burn_rule = _state.burn_rule
	pay_rule = _state.pay_rule
	upkeep = _state.upkeep if _state.upkeep else {}
	_read_quib(_state.quib if _state.quib else {})
	if is_making():
		_until_fetch = minf(_until_fetch, FETCH_MAKING)
	coin = _state.coin
	prices = _state.prices
	grown_bonus = _state.grown_bonus
	min_collect = _state.min_collect
	daily_gift = _state.daily_gift
	paused = _state.paused
	catches_left = int(_state.catches_left_today)
	if _state.earned != earned or not known:
		earned = _state.earned
		site.tell({"quibloom": "earned", "earned": earned})


## The look is kept as it is while it stays the same, because drawing it anew takes time.
func _read_quib(now_is: Dictionary) -> void:
	if now_is.get("looks") == quib.get("looks") and not quib.is_empty():
		now_is.looks = quib.looks
	quib = now_is


## Takes over the pet and the bag from the site.
func _adopt() -> void:
	var warmth := pet.hatch_progress if pet.stage == Pet.Stage.EGG else 0.0
	pet = Pet.from_dict(_state.pet, _state.speed_percent, _state.grow_hours, _state.leave_hours)
	if pet.stage == Pet.Stage.EGG:
		pet.hatch_progress = warmth  # only this browser knows how long the egg was held
		pet.utc_offset = _utc_offset()
	bag.clear()
	for id: String in _state.bag:
		bag[id] = int(_state.bag[id])
	net_armed = _state.net_armed
	next_baby = str(_state.next_baby)
	known = true
	_advance()


func _on_wallet_told(amount: String) -> void:
	wallet = amount
	changed.emit()


func _on_fee_told(asked: String, in_wallet: String, name_of_evr: String) -> void:
	fee = asked
	evr = in_wallet
	if name_of_evr != "":
		evr_name = name_of_evr
	changed.emit()


## Browsers stop hidden tabs. The screens know what to do from the days of the phone app.
func _on_shown(visible: bool) -> void:
	get_tree().root.propagate_notification(NOTIFICATION_APPLICATION_RESUMED if visible else NOTIFICATION_APPLICATION_PAUSED)
	if visible:
		_advance()
		fetch()


func _utc_offset() -> float:
	return float(Time.get_time_zone_from_system().get("bias", 0)) * 60.0


## Brings the pet up to date and passes on what happened. Without the site nobody knows whether time
## goes on, and only the site can say that a pet has left.
func _advance() -> void:
	if not known or blocked() != "":
		return
	if pet.is_alive() and not pet.after_skip(now() - pet.last_time).is_alive():
		_until_fetch = minf(_until_fetch, FETCH_SOON)
		return
	var events := pet.advance_to(now())
	if not events.is_empty():
		_until_fetch = minf(_until_fetch, FETCH_SOON)
	changed.emit()
	for e in events:
		event.emit(e)


func _on_tick() -> void:
	_advance()
	_until_fetch -= 1.0
	if _until_fetch <= 0.0 and (known or lost == ""):
		fetch()
