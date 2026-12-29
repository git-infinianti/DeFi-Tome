extends SceneTree
## Writes the shape of every form for the site, which dresses quibs up: Tome/Quibloom/art/forms.json
## godot --headless --path games/quibloom -s tools/export_forms.gd -- <where to write>
## Run it again after changing a sprite.

## Growth of each kind, in the order baby, sun food, moon food, thin care.
const KINDS: Dictionary = {
	"minquib": ["minquib", "solquib", "lunquib", "dusquib"],
	"fernquib": ["fernquib", "bloomquib", "mossquib", "bramquib"],
	"rosquib": ["rosquib", "peonquib", "violquib", "thornquib"],
	"rillquib": ["rillquib", "coralquib", "tidequib", "murkquib"],
}

## Where things are worn, in cells of the 24x24 grid. x is the cell right of the middle line.
## head: the row a brim rests on. eyes: middle of the eye row. neck: the row of a collar.
## held: the side where something is held. back: middle of the back, for wings.
const ANCHORS: Dictionary = {
	"minquib": {"head": [12, 11], "eyes": [12, 14], "neck": [12, 19], "held": [20, 18], "back": [12, 14], "head_width": 10, "neck_width": 14},
	"solquib": {"head": [12, 6], "eyes": [12, 11], "neck": [12, 17], "held": [21, 14], "back": [12, 12], "head_width": 12, "neck_width": 16},
	"lunquib": {"head": [12, 8], "eyes": [12, 13], "neck": [12, 18], "held": [20, 15], "back": [12, 13], "head_width": 10, "neck_width": 9},
	"dusquib": {"head": [12, 7], "eyes": [12, 11], "neck": [12, 16], "held": [20, 15], "back": [12, 11], "head_width": 10, "neck_width": 12},
	"fernquib": {"head": [12, 10], "eyes": [12, 15], "neck": [12, 19], "held": [20, 18], "back": [12, 15], "head_width": 8, "neck_width": 14},
	"bloomquib": {"head": [12, 5], "eyes": [12, 8], "neck": [12, 14], "held": [20, 16], "back": [12, 9], "head_width": 10, "neck_width": 10},
	"mossquib": {"head": [12, 11], "eyes": [12, 15], "neck": [12, 20], "held": [21, 18], "back": [12, 15], "head_width": 11, "neck_width": 16},
	"bramquib": {"head": [12, 10], "eyes": [12, 13], "neck": [12, 18], "held": [21, 18], "back": [12, 14], "head_width": 10, "neck_width": 13},
	"rosquib": {"head": [12, 9], "eyes": [12, 13], "neck": [12, 18], "held": [20, 18], "back": [12, 13], "head_width": 10, "neck_width": 14},
	"peonquib": {"head": [12, 5], "eyes": [12, 8], "neck": [12, 13], "held": [20, 14], "back": [12, 8], "head_width": 10, "neck_width": 10},
	"violquib": {"head": [12, 5], "eyes": [12, 11], "neck": [12, 16], "held": [20, 15], "back": [12, 11], "head_width": 10, "neck_width": 10},
	"thornquib": {"head": [12, 10], "eyes": [12, 14], "neck": [12, 19], "held": [21, 17], "back": [12, 14], "head_width": 12, "neck_width": 13},
	"rillquib": {"head": [12, 12], "eyes": [12, 15], "neck": [12, 19], "held": [21, 18], "back": [12, 15], "head_width": 12, "neck_width": 18},
	"coralquib": {"head": [12, 9], "eyes": [12, 12], "neck": [12, 16], "held": [21, 15], "back": [12, 12], "head_width": 10, "neck_width": 13},
	"tidequib": {"head": [12, 5], "eyes": [12, 9], "neck": [12, 14], "held": [21, 13], "back": [12, 9], "head_width": 12, "neck_width": 20},
	"murkquib": {"head": [12, 9], "eyes": [12, 13], "neck": [12, 18], "held": [21, 17], "back": [12, 13], "head_width": 10, "neck_width": 14},
}

## What grows on top of a head and has to go under a hat: [x, y, width, height].
const TUCK: Dictionary = {
	"fernquib": [[4, 0, 17, 8]], "rillquib": [[9, 3, 7, 8]], "lunquib": [[9, 0, 9, 6]], "mossquib": [[9, 1, 11, 6], [14, 7, 2, 2]],
	"rosquib": [[8, 3, 8, 5]], "violquib": [[8, 0, 8, 4]],
}

## Letters that are not the body itself (petals, leaves, wings), in up to three groups that are coloured together.
const EXTRAS: Dictionary = {
	"egg": ["S", "L", "D"], "fernquib": ["GH"], "rosquib": ["PQ"], "rillquib": ["FE"], "lunquib": ["m"],
	"dusquib": ["Kkj", "aqtT"], "bloomquib": ["PQRr", "GgHfe"], "mossquib": ["CWc", "Ss"],
	"bramquib": ["VvuT", "Hh", "BAaY"], "peonquib": ["PQRqAp", "F"], "violquib": ["PQqR", "GH", "sT"],
	"thornquib": ["SKT", "PQA"], "coralquib": ["RrPQ", "TU"], "tidequib": ["msStu"], "murkquib": ["AVv", "KLW"],
}


func _initialize() -> void:
	var forms: Dictionary = {}
	for form: String in CreatureSprites.BODY:
		var one: Dictionary = {
			"rows": CreatureSprites.BODY[form], "palette": CreatureSprites.PALETTE[form],
			"tint": CreatureSprites.TINT[form], "extras": EXTRAS.get(form, []),
		}
		if form != "egg":
			one["face"] = CreatureSprites.FACE[form].map(func(v: Vector2i) -> Array: return [v.x, v.y])
			one["open_eyes"] = _open_eyes(form)
			one["happy_mouth"] = _happy_mouth(form)
			one["tuck"] = TUCK.get(form, [])
			one.merge(ANCHORS[form])
		forms[form] = one
	var all: Dictionary = {"kinds": KINDS, "eyes": CreatureSprites.EYES, "mouths": CreatureSprites.MOUTHS, "forms": forms}
	var args: PackedStringArray = OS.get_cmdline_user_args()
	var path: String = args[0] if args.size() > 0 else ProjectSettings.globalize_path("res://") + "../../Tome/Quibloom/art/forms.json"
	var file: FileAccess = FileAccess.open(path, FileAccess.WRITE)
	file.store_string(JSON.stringify(all, " ", false).replace(".0,", ",") + "\n")
	file.close()
	print("Wrote ", forms.size(), " forms to ", path)
	quit()


func _open_eyes(form: String) -> String:
	var view: CreatureView = CreatureView.new()
	view.form = form
	var eyes: String = view._open_eyes()
	view.free()
	return eyes


func _happy_mouth(form: String) -> String:
	var view: CreatureView = CreatureView.new()
	view.form = form
	view.mood = "happy"
	var mouth: String = view._mood_mouth()
	view.free()
	return mouth
