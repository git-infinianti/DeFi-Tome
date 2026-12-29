class_name FirstMoves extends RefCounted
## How the four babies and Minquib's grown forms move in reactions and drift away when they leave.
## Same shape as `move` and `drift` in the line files.


## [offset in grid cells, squash], or empty for the shared movement.
static func move(form: String, kind: String, p: float) -> Array:
	var fade: float = sin(p * PI)
	match kind:
		"play":
			match form:
				"solquib":  # three quick bounces, each lower than the last
					var hop: float = absf(sin(p * PI * 3.0)) * (1.25 - p * 0.75)
					return [Vector2(0, -roundf(hop * 6.0)), Vector2(1.10 - 0.16 * hop, 0.90 + 0.16 * hop)]
				"lunquib":  # one slow loop through the air
					var turn: float = p * TAU
					return [Vector2(sin(turn) * 4.0, (cos(turn) - 1.0) * 2.5).round(), Vector2(1.0 - 0.06 * fade, 1.0 + 0.06 * fade)]
				"dusquib":  # hides low, then flutters up
					if p < 0.35:
						var low: float = sin(p / 0.35 * PI)
						return [Vector2.ZERO, Vector2(1.0 + 0.12 * low, 1.0 - 0.20 * low)]
					var up: float = sin((p - 0.35) / 0.65 * PI)
					return [Vector2(roundf(sin(p * 22.0) * up), -roundf(up * 4.0)), Vector2(1.0 + 0.05 * sin(p * 44.0), 1.0)]
				"fernquib":  # rocks from side to side
					return [Vector2(roundf(sin(p * TAU * 2.0) * 3.0 * fade), -roundf(absf(sin(p * TAU * 2.0)) * 2.0)), Vector2.ONE]
				"rosquib":  # one big flap of the ears
					return [Vector2(0, -roundf(fade * 6.0)), Vector2(1.0 + 0.10 * sin(p * TAU * 3.0) * fade, 1.0)]
				"rillquib":  # surges like a wave
					var swell: float = sin(p * TAU)
					return [Vector2(roundf(swell * 4.0), -roundf(absf(swell) * 2.0)), Vector2(1.0 + 0.12 * absf(cos(p * TAU)) * fade, 1.0 - 0.10 * absf(cos(p * TAU)) * fade)]
		"eat_sun", "eat_moon":
			if p < 0.4:
				return []
			var t: float = (p - 0.4) / 0.6
			var ease_out: float = 1.0 - t
			match form:
				"solquib":
					var chew: float = sin(t * 34.0) * ease_out
					return [Vector2(0, -roundf(maxf(0.0, chew))), Vector2(1.0 + 0.08 * chew, 1.0 - 0.09 * chew)]
				"lunquib":
					var sip: float = sin(t * TAU * 1.5) * ease_out
					return [Vector2(0, roundf(sip)), Vector2(1.0 - 0.05 * sip, 1.0 + 0.06 * sip)]
				"dusquib":
					var nibble: float = absf(sin(t * 40.0)) * ease_out
					return [Vector2.ZERO, Vector2(1.0 + 0.03 * nibble, 1.0 - 0.05 * nibble)]
				"fernquib":
					var nod: float = sin(t * 22.0) * ease_out
					return [Vector2(roundf(nod), 0), Vector2(1.0, 1.0 - 0.05 * absf(nod))]
				"rosquib":
					var puff: float = sin(t * PI)
					return [Vector2.ZERO, Vector2(1.0 + 0.10 * puff, 1.0 + 0.04 * puff * sin(t * 24.0))]
				"rillquib":
					var ripple: float = sin(t * 16.0) * ease_out
					return [Vector2.ZERO, Vector2(1.0 + 0.09 * ripple, 1.0 - 0.09 * ripple)]
	return []


## How one pixel floats off when the pet leaves: `k` runs from 0 to 1, `h` is that pixel's own chance.
static func drift(form: String, k: float, h: float) -> Vector2:
	match form:
		"solquib":  # bursts outwards like sparks from a fire
			return Vector2(cos(h * TAU) * 7.0 * k, -k * k * (9.0 + h * 9.0))
		"lunquib":  # one long curl
			return Vector2(sin(k * 5.0) * 4.0 * k + h * 2.0 * k, -k * (8.0 + h * 5.0))
		"dusquib":  # sinks a little first, then rises like moths
			return Vector2(sin(k * 9.0 + h * TAU) * 1.8, -k * k * (8.0 + h * 8.0) + sin(k * PI) * 1.5)
		"fernquib":  # seeds on a side wind
			return Vector2(k * k * (6.0 + h * 6.0), -k * (4.0 + h * 5.0))
		"rosquib":  # petals that sway
			return Vector2(sin(k * 7.0 + h * TAU) * 2.5 * k, -k * (3.0 + h * 8.0))
		"rillquib":  # bubbles, straight up
			return Vector2(roundf(sin(k * 8.0 + h * 9.0)) * k, -k * (8.0 + h * 10.0))
	return Vector2(sin(k * 4.0 + h * 6.0) * 2.0 * k, -k * (6.0 + h * 9.0))
