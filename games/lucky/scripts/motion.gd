class_name Motion
extends RefCounted
## Movement that a tap can skip. Whoever asked their device for less movement gets none.

static var calm := false
static var skipping := false
static var _tweens: Array[Tween] = []


static func is_off() -> bool:
	return calm or skipping


static func begin() -> void:
	skipping = false


static func skip() -> void:
	skipping = true
	var running := _tweens
	_tweens = []
	for tween in running:
		if tween.is_valid():
			tween.custom_step(1000.0)


## Runs a tween to its end. Everything it moves has its last value afterwards, also when it was skipped.
static func run(tween: Tween) -> void:
	if is_off():
		tween.custom_step(1000.0)
		return
	_tweens.append(tween)
	await tween.finished
	_tweens.erase(tween)


static func wait(node: Node, seconds: float) -> void:
	if is_off():
		return
	var tween := node.create_tween()
	tween.tween_interval(seconds)
	await run(tween)
