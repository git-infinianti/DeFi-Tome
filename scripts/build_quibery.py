#!/usr/bin/env python3
"""Build the Quibery for the browser and put it in Tome/static/quibery/app.

    python scripts/build_quibery.py --godot /path/to/godot

Needed only after a change in games/quibery. The result is committed, so the site runs without Godot.
The Quibery uses the engine that Quibloom already has on the site, so a player downloads it once for both
and only the small package of the game is new. Both have to be made with the same Godot.
"""

import argparse
import gzip
import shutil
import sys
import tempfile
from pathlib import Path

from build_quibloom import ROOT, STATIC as ENGINE, export, version_of

GAME = ROOT / 'games' / 'quibery'
PACKAGE = ROOT / 'Tome' / 'static' / 'quibery' / 'app' / 'index.pck'
VERSION = ROOT / 'Tome' / 'Quibery' / 'templates' / 'quibery' / 'app_version.html'


def build(program):
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        export(program, out, game=GAME)
        if (out / 'index.wasm').read_bytes() != gzip.decompress((ENGINE / 'engine.bin').read_bytes()):
            sys.exit('The site has another engine than this Godot makes. Run scripts/build_quibloom.py with it first.')
        PACKAGE.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(out / 'index.pck', PACKAGE)
    VERSION.write_text(version_of(PACKAGE))


def main():
    parser = argparse.ArgumentParser(description="Build the Quibery for the browser.")
    parser.add_argument('--godot', required=True, help='the Godot 4.7.2 program')
    build(str(Path(parser.parse_args().godot).resolve()))
    print(f'{PACKAGE.stat().st_size:>10,}  {PACKAGE.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
