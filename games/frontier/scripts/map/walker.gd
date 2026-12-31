class_name MapWalker
extends RefCounted
## One quib on the map. Idle ones stroll along the streets with small hops. The others stand where their job is.

const SPEED := 13.0
const HOP := 3.2

var one: Dictionary
## In cells of the map, at its feet.
var at := Vector2.ZERO
## A sign over its head, or "": "lock", "shield", "spyglass" or the good that it brought home.
var sign_over := ""
var strolls := false
var looks_left := false
var lift := 0.0
var _node := 0
var _before := -1
var _to := Vector2.ZERO
var _wait := 0.0
var _phase := 0.0


## Puts it into the streets, each at a different corner.
func stroll(plan: Dictionary, number: int) -> void:
	if strolls:
		return
	strolls = true
	var nodes: Array = plan.nodes
	_node = (number * 5 + int(one.id) * 3) % nodes.size()
	at = nodes[_node]
	_to = at
	_wait = 0.6 + number * 0.7


func stand(where: Vector2) -> void:
	strolls = false
	at = where
	lift = 0.0


## Moves it on. Returns nothing: the map draws where it is.
func step(delta: float, plan: Dictionary) -> void:
	_phase += delta
	if not strolls:
		# Breathes a little, so that it isn't a statue. One that waits to be noticed hops.
		lift = maxf(0.0, sin(_phase * 5.0)) * 2.4 if sign_over in Town.GOODS else 0.0
		return
	if _wait > 0.0:
		_wait -= delta
		lift = 0.0
		return
	var way := _to - at
	var far := way.length()
	if far <= SPEED * delta:
		at = _to
		_choose(plan)
		return
	at += way / far * SPEED * delta
	if absf(way.x) > 0.5:
		looks_left = way.x < 0.0
	lift = absf(sin(_phase * 7.0)) * HOP


func _choose(plan: Dictionary) -> void:
	var next: Array[int] = []
	for link: Vector2i in plan.links:
		if link.x == _node:
			next.append(link.y)
		elif link.y == _node:
			next.append(link.x)
	if next.size() > 1:
		next.erase(_before)
	_before = _node
	_node = next.pick_random()
	_to = plan.nodes[_node] + Vector2(randf_range(-4, 4), randf_range(-1, 2))
	if randf() < 0.45:
		_wait = randf_range(1.0, 5.0)
