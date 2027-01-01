# The Quibery, the game

The player's side of the Quibery in one app, made with Godot 4.7.2 like Quibloom, the casino and Quib Frontier: the ledger, the
order board, the desks with their clerks, and the ranks with the seal. The site (`Tome/Quibery`) keeps each player's vault and its
record, finds the orders, counts the work and works out the rank. Every coin moves in the Counting House
(`Tome/Frontier/house`), with the password on its own pages. **The app never works out a rank, an order or an amount itself.**

- `scripts/keep.gd` (autoload `Keep`) holds what the site last said and sends what the player does. If an answer gets lost, it
  sends the same thing with the same key again, so nothing is done twice.
- `scripts/site.gd` talks to the page, `Tome/Quibery/templates/quibery/frame.html`, which talks to the site
  (`Tome/Quibery/views.py`, `play.py`).
- `scripts/main.gd` is the frame: the rank on top, the four places below. `scripts/screens` has one file for each place.
- `scripts/vault_room.gd` draws the room, which grows with the rank, with the clerks behind the counter.
- Pictures and sounds in `art/` are copies of those of Quib Frontier (`games/frontier/art`).
- In the Godot editor and in the checks, `tests/stand_in_site.gd` plays the site with real answers, recorded in `tests/site.json`.
  After a change in what the site answers, record them again from `Tome`:
  `QUIBERY_RECORD=1 python manage.py test Quibery.tests.test_play.Record`.

## After a change

    godot --headless --path games/quibery --import
    godot --headless --path games/quibery -s tests/test_all.gd
    xvfb-run -a -s "-screen 0 1280x1024x24" godot --path games/quibery --rendering-driver opengl3 -s tests/shot.gd -- 390x640   # pictures, in shots/
    python scripts/build_quibery.py --godot /path/to/godot

The last line writes `Tome/static/quibery/app/index.pck` and `app_version.html` beside `frame.html`. Commit both: the site itself
needs neither Godot nor a build. The app runs on the engine files of Quibloom (`Tome/static/quibloom`), so a player downloads
them once.
