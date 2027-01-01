class_name IntroSheet
extends UiSheet
## A short hello on the first visit: what this town is and how it goes. It can be skipped, and comes only once.

const STEPS := [
	["map", "Welcome to %s", "A small trading town, run by grown quibs. You need to know nothing before you start. Tap a building to go in, and tap a quib to see what it can do."],
	["berry", "Work", "Send your quibs to the meadow, the wood or the caves. After some hours they come back with berries, timber or crystal. You have a free helper to begin with."],
	["stall_berry", "Trade", "Sell what they found at the market. Prices move: when many sell, a good gets cheaper. When it is scarce, it gets dearer. You always see the result before you agree."],
	["lodge", "Save and borrow", "The lodge keeps your coins, and pays you from what others pay to borrow. You can borrow too, with a quib or goods as security. If you don't pay back, you can lose them."],
	["storm", "Storms", "Now and then a storm takes a part of what quibs outside carry. A warning comes half an hour before. Guards on the tower and shutters on your cabin help. No quib is ever hurt."],
]

var step := 0


func _init() -> void:
	super()
	(_title.get_parent().get_child(1) as Button).text = "Skip"
	_draw_step()


func close() -> void:
	if is_queued_for_deletion():
		return
	Town.remember("intro_done", true)
	super()


## Leaves without counting as seen, because the player went elsewhere.
func set_aside() -> void:
	if not is_queued_for_deletion():
		closed.emit()
		queue_free()


## A tap beside it does nothing here: it would be over too easily.
func _gui_input(_event: InputEvent) -> void:
	pass


func _draw_step() -> void:
	UiTheme.clear(body)
	var one: Array = STEPS[step]
	_title.text = one[1] % Town.state.get("title", "town") if "%s" in one[1] else one[1]
	var stage := PanelContainer.new()
	stage.add_theme_stylebox_override("panel", UiTheme.box(Color("151334"), UiTheme.LINE, Color.TRANSPARENT, 14))
	var pictures := UiTheme.row(18)
	pictures.alignment = BoxContainer.ALIGNMENT_CENTER
	var others: Array = [["solquib", one[0], "tidequib"], ["berry", "timber", "crystal"], ["berry", one[0], "coin"], ["coin", one[0], "key"], ["shield", one[0], "shutters"]][step]
	for i in 3:
		pictures.add_child(UiTheme.sprite(others[i], 76 if i == 1 else 50))
	stage.add_child(pictures)
	body.add_child(stage)
	var words: String = one[2]
	if step == 1 and Town.starts_grown():
		words = words.replace("You have a free helper to begin with.", "You start with a quib that you raised to maturity in Quibloom.")
	var text := UiTheme.label(words, UiTheme.BODY)
	# As high for each step, so that the button stays under the finger.
	text.custom_minimum_size.y = 128
	body.add_child(text)
	var dots := UiTheme.row(7)
	dots.alignment = BoxContainer.ALIGNMENT_CENTER
	for i in STEPS.size():
		var dot := ColorRect.new()
		dot.color = UiTheme.GOLD if i == step else UiTheme.LINE
		dot.custom_minimum_size = Vector2(18 if i == step else 7, 7)
		dots.add_child(dot)
	body.add_child(dots)
	var row := UiTheme.row(8)
	body.add_child(row)
	var is_last := step == STEPS.size() - 1
	if step > 0:
		row.add_child(UiTheme.wide_button("Back", "Quiet", func() -> void:
			step -= 1
			_draw_step()))
	row.add_child(UiTheme.wide_button("Let's go" if is_last else "Next", "Primary", func() -> void:
		if is_last:
			close()
			return
		step += 1
		_draw_step()))
