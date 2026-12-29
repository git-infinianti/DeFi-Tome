extends Node
## Autoload "Sfx": plays short sounds and remembers whether sound is on.

const NAMES: Array[String] = [
	"tap", "fed_sun", "fed_moon", "played", "wiped", "pet", "refuse", "light", "spark", "hatched", "evolved", "left",
	"bought", "used",
]
const VOICES := 4

var enabled := true: set = _set_enabled
var last_played := ""  # for tests
var _sounds: Dictionary[String, AudioStream] = {}
var _voices: Array[AudioStreamPlayer] = []
var _next := 0


func _ready() -> void:
	for n in NAMES:
		_sounds[n] = load("res://art/sfx/%s.wav" % n)
	for i in VOICES:
		var voice := AudioStreamPlayer.new()
		voice.volume_db = -6.0
		add_child(voice)
		_voices.append(voice)
	var file := ConfigFile.new()
	if file.load(_path()) == OK:
		enabled = bool(file.get_value("sound", "on", true))


## Unknown names are ignored, so any game event can be passed in.
func play(sound: String, pitch := 1.0) -> void:
	if not enabled or not _sounds.has(sound):
		return
	last_played = sound
	var voice := _voices[_next]
	_next = (_next + 1) % VOICES
	voice.stream = _sounds[sound]
	voice.pitch_scale = pitch
	voice.play()


func _set_enabled(on: bool) -> void:
	if on == enabled:
		return
	enabled = on
	if not on:
		for voice in _voices:
			voice.stop()
	var file := ConfigFile.new()
	file.load(_path())  # keep the other settings
	file.set_value("sound", "on", on)
	file.save(_path())


func _path() -> String:
	var custom := OS.get_environment("QUIBLOOM_SAVE")
	return custom + ".cfg" if custom != "" else "user://settings.cfg"
