class_name SettingsButton
extends Button
## Opens the settings. Draws three small pixel sliders.


func _init() -> void:
	theme_type_variation = &"Quiet"
	custom_minimum_size = Vector2(48, 48)
	focus_mode = FOCUS_NONE
	accessibility_name = "Settings"
	pressed.connect(func() -> void: Sfx.play("tap"))


func _draw() -> void:
	var from := (size / 2.0 - Vector2(10, 9)).round()
	for i in 3:
		draw_rect(Rect2(from + Vector2(0, 2 + i * 7), Vector2(20, 2)), UiTheme.MUTED)
		draw_rect(Rect2(from + Vector2([12, 3, 9][i], i * 7), Vector2(5, 6)), UiTheme.GLOW)
