# Quibloom, the game

The pet game of the casino, made with Godot 4.7.2. The site keeps the pets, the bags and the coins
(`Tome/Quibloom`); the game shows them and sends what the player does.

- `scripts/pet.gd` holds the rules of one pet. `Tome/Quibloom/care.py` is the same in Python, so change both.
- `scripts/ui/spark_round.gd` holds the rules of a round. `Tome/Quibloom/round.py` is the same in Python: the site
  plays every round again from its seed and taps. Change both, then make the fixtures again (`tests/record_*.gd`).
- `scripts/game.gd` applies an action at once, sends it, and then takes over what the site answers.
  Prices, rewards and the coin come from the site, because an admin chooses them for each game.
- `scripts/site.gd` talks to the page, `Tome/Quibloom/templates/quibloom/frame.html`, which talks to the site.
- In the Godot editor, `tests/stand_in_site.gd` plays the site. It sells and pays at once and keeps nothing.

## After a change

    godot --headless --path games/quibloom --import
    godot --headless --path games/quibloom -s tests/test_pet.gd     # also test_game, test_spark and test_ui
    python scripts/build_quibloom.py --godot /path/to/godot

The last line writes `Tome/static/quibloom` and the two version files beside `frame.html`. Commit them:
the site itself needs neither Godot nor a build. It needs the Web export template of Godot 4.7.2
(`web_nothreads_release.zip`), which the Godot editor can download.
