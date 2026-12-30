# The casino, the game

The player's side of the casino in one app, made with Godot 4.7.2 like Quibloom: the floor, slot machines, mini games,
card games, the daily wheel and Hold'em. The site (`Tome/Lucky`) decides every result and keeps the chips. The app shows
what the site answers and sends what the player does. **It never works out a result, a prize or a balance itself.**

- `scripts/casino.gd` (autoload `Casino`) holds what the site last said and sends bets. If an answer gets lost, it sends the
  same bet with the same key again, so nothing is paid twice.
- `scripts/site.gd` talks to the page, `Tome/Lucky/templates/lucky/frame.html`, which talks to the site. The app gets its
  data from `Tome/Lucky/app.py`, and bets go to the same addresses as those of the plain pages.
- `scripts/main.gd` opens the screens. `scripts/ui` has the floor, wheel and Hold'em, `scripts/games` one file for each game.
- Paying, wallet passwords and everything for admins stay on the site's own pages. The app opens those.
- Pictures in `art/` are copies of `Tome/static/lucky/sprites`. Sounds come from `tools/make_sfx.py`.
- In the Godot editor and in the checks, `tests/stand_in_site.gd` plays the site with real answers, recorded in `tests/site.json`.
  After a change in what the site answers, record them again from `Tome`:
  `LUCKY_RECORD=1 python manage.py test Lucky.tests_app.SampleTests`.

## After a change

    godot --headless --path games/lucky --import
    godot --headless --path games/lucky -s tests/test_app.gd
    xvfb-run -a godot --path games/lucky --rendering-driver opengl3 -s tests/shot_ui.gd -- 390x640    # pictures, in shots/
    python scripts/build_lucky.py --godot /path/to/godot

The last line writes `Tome/static/lucky/app/index.pck` and `app_version.html` beside `frame.html`. Commit both: the site itself
needs neither Godot nor a build. The app runs on the engine files of Quibloom (`Tome/static/quibloom`), so a player downloads
them once. After an update of Godot, run `scripts/build_quibloom.py` first and then `scripts/build_lucky.py`.
