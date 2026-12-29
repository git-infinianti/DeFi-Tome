# Quibloom, the game

The pet game of the casino, made with Godot 4.7.2. The site keeps the pets, the bags and the coins
(`Tome/Quibloom`); the game shows them and sends what the player does.

- `scripts/pet.gd` holds the rules of one pet. `Tome/Quibloom/care.py` is the same in Python, so change both.
- `scripts/ui/spark_round.gd` holds the rules of a round. `Tome/Quibloom/round.py` is the same in Python: the site
  plays every round again from its seed and taps. Change both, then make the fixtures again (`tests/record_*.gd`).
- `scripts/game.gd` applies an action at once, sends it, and then takes over what the site answers.
  Prices, rewards and the coin come from the site, because an admin chooses them for each game.
- `scripts/site.gd` talks to the page, `Tome/Quibloom/templates/quibloom/frame.html`, which talks to the site.
- Each quib has a look of its own. `Tome/Quibloom/art.py` draws it from the shapes in `scripts/creature_sprites.gd` and
  `scripts/forms` (after changing those, run `tools/export_forms.gd`), and the site sends it as layers of pixels.
  `scripts/creature.gd` draws them, with the face, the moods and the movements of the game.
- In the Godot editor, `tests/stand_in_site.gd` plays the site. It sells and pays at once and keeps nothing. Its quibs are in
  `tests/looks.json`, made with `art.looks()`.

## After a change

    godot --headless --path games/quibloom --import
    godot --headless --path games/quibloom -s tests/test_pet.gd     # also test_game, test_spark and test_ui
    xvfb-run -a godot --path games/quibloom --rendering-driver opengl3 -s tests/shot_looks.gd    # pictures of dressed quibs
    python scripts/build_quibloom.py --godot /path/to/godot

The last line writes `Tome/static/quibloom` and the two version files beside `frame.html`. Commit them:
the site itself needs neither Godot nor a build. It needs the Web export template of Godot 4.7.2
(`web_nothreads_release.zip`), which the Godot editor can download.
