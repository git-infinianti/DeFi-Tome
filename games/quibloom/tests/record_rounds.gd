extends SceneTree
## Plays rounds with a clumsy or a clever thumb and writes down how they went, so that the site's
## copy of the rules (Tome/Quibloom/round.py) can be compared with SparkRound:
##   godot --headless --path games/quibloom -s tests/record_rounds.gd -- <how many> <file>
## The fixture of the site's tests, Tome/Quibloom/fixtures_rounds.json, has 24.

const Round := preload("res://scripts/ui/spark_round.gd")


func _init() -> void:
	var args := OS.get_cmdline_user_args()
	var lines: Array[String] = []
	for n in int(args[0]):
		lines.append(JSON.stringify(_play(n)))
	var file := FileAccess.open(args[1], FileAccess.WRITE)
	file.store_string("[\n" + ",\n".join(lines) + "\n]\n")
	file.close()
	quit()


func _play(number: int) -> Dictionary:
	var rng := RandomNumberGenerator.new()
	rng.seed = number
	var seed_hex := ("quibloom round %d" % number).sha256_text()
	var width := rng.randi_range(240, 1400) if number % 3 == 0 else 328
	var height := rng.randi_range(240, 1400) if number % 3 == 0 else 500
	var play := Round.new(seed_hex, width, height, number % 2 == 1)
	var every: int = [40, 20, 12, 6][number % 4]  # ticks between two taps
	var slips: float = [0.2, 0.05, 0.02, 0.0][(number / 4) % 4]  # how often it goes for a static, or just anywhere
	var quit_at := 1500 if number % 7 == 3 else play.MAX_TICKS
	var sum := 0
	while not play.finished:
		play.tick()
		if play.clock % every == 0:
			if rng.randf() < slips:
				play.tap(rng.randi_range(0, width), rng.randi_range(0, height))
				if not play.statics.is_empty():
					play.tap(play.statics[0].x / 1000, play.statics[0].y / 1000)
			elif not play.sparks.is_empty():
				play.tap(clampi(play.sparks[0].x / 1000 + rng.randi_range(-30, 30), 0, width), play.sparks[0].y / 1000)
		if play.clock >= quit_at:
			play.stop()
		# Every light on every tick leaves its mark in this number.
		for s in play.sparks + play.statics:
			sum = (sum * 31 + s.x * 7 + s.y + s.life) & 0xFFFFFFFF
	return {
		"seed": seed_hex, "width": width, "height": height, "net": play.net, "taps": play.taps, "end": play.clock,
		"score": play.score, "best_streak": play.best_streak, "overtime": play.overtime, "sum": sum,
	}
