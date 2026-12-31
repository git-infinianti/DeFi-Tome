class_name WatchScreen
extends UiScreen


func _init() -> void:
	super()
	title = "Watchtower"


## Called at first and whenever Town.state is new.
func draw_state() -> void:
	UiTheme.clear(self)
	var list := UiScroll.new()
	list.body.add_child(UiTheme.label("Coming together."))
	add_child(list)
