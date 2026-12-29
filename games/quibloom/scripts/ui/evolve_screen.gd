class_name EvolveScreen
extends UiScreen
## Shown once when the pet takes its grown form.

var view: CreatureView
var done_button: Button
var heading: Label
var reason: Label


func _ready() -> void:
	var pet := Game.pet
	var v := fill(12)
	v.add_child(UiTheme.spacer(0.6))
	v.add_child(UiTheme.label("Your %s has grown up" % UiWords.name_of(pet.baby), 16, UiTheme.MUTED))
	heading = UiTheme.title("It's a %s!" % UiWords.name_of(pet.form), 30, UiTheme.GLOW)
	v.add_child(heading)
	view = creature(pet.form, 240)
	view.was = pet.baby
	view.size_flags_vertical = SIZE_EXPAND_FILL
	view.size_flags_stretch_ratio = 2.0
	v.add_child(view)
	reason = UiTheme.label(UiWords.evolve_reason(pet), 16)
	v.add_child(reason)
	v.add_child(UiTheme.label("It is now in your collection.", UiTheme.BODY, UiTheme.MUTED))
	if Pet.path_of(pet.form) < 2 and Game.grown_bonus != "0":
		v.add_child(UiTheme.label("You earned %s for raising it well." % UiWords.coins(Game.grown_bonus), UiTheme.BODY, UiTheme.GLOW))
	v.add_child(UiTheme.spacer(0.4))
	done_button = UiTheme.button("Keep caring for it", "Primary", go.emit.bind("evolve_seen"))
	done_button.custom_minimum_size.y = 56
	v.add_child(done_button)
	view.react.call_deferred("evolve")
	Sfx.play("evolved")
