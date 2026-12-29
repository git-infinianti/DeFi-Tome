class_name LoadingScreen
extends UiScreen
## Shown until the site has told how the pet is.

var line: Label
var retry_button: Button


func _ready() -> void:
	var v := fill(16)
	v.add_child(UiTheme.spacer())
	v.add_child(UiTheme.icon("spark", 48))
	line = UiTheme.label("", 16, UiTheme.MUTED)
	v.add_child(line)
	retry_button = UiTheme.button("Try again", "Primary", func() -> void: Game.retry())
	retry_button.custom_minimum_size = Vector2(160, 52)
	retry_button.size_flags_horizontal = SIZE_SHRINK_CENTER
	v.add_child(retry_button)
	v.add_child(UiTheme.spacer())
	refresh()


func refresh() -> void:
	retry_button.visible = Game.lost != ""
	if Game.lost == "":
		line.text = "Finding your pet"
	elif Game.lost == Game.NO_CONNECTION:
		line.text = "The game cannot be reached right now. Check your connection and try again."
	else:
		line.text = Game.lost
