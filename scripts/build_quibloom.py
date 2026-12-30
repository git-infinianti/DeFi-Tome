#!/usr/bin/env python3
"""Build the Quibloom game for the browser and put it in Tome/static/quibloom.

    python scripts/build_quibloom.py --godot /path/to/godot

Needed only after a change in games/quibloom. The result is committed, so the site runs without
Godot. It takes Godot 4.7.2 with its Web export template (web_nothreads_release.zip).
"""

import argparse
import gzip
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GAME = ROOT / 'games' / 'quibloom'
STATIC = ROOT / 'Tome' / 'static' / 'quibloom'
TEMPLATES = ROOT / 'Tome' / 'Quibloom' / 'templates' / 'quibloom'
GODOT_VERSION = '4.7.2.stable'
SCRIPTS = ('index.js', 'index.audio.worklet.js', 'index.audio.position.worklet.js')


def godot(program, *arguments, game=GAME):
    """Run Godot on a game and return what it printed; stop here if it fails."""
    result = subprocess.run(
        [program, '--headless', '--path', str(game), *arguments],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    if result.returncode or 'SCRIPT ERROR' in result.stdout:
        sys.exit(f'{result.stdout}\nGodot failed, so nothing was changed. See the message above.')
    return result.stdout


def version_of(*files):
    """A short name for exactly this content. Browsers load a file again when it changes."""
    digest = hashlib.sha256()
    for file in files:
        digest.update(file.read_bytes())
    return digest.hexdigest()[:12]


def export(program, out, game=GAME):
    """Export a game for the browser into the folder out."""
    if not godot(program, '--version', game=game).startswith(GODOT_VERSION):
        sys.exit(f'This needs Godot {GODOT_VERSION}.')
    godot(program, '--import', game=game)
    godot(program, '--export-release', 'Web', str(out / 'index.html'), game=game)
    if not (out / 'index.pck').exists() or not (out / 'index.wasm').exists():
        sys.exit('Godot exported nothing. Is its Web export template installed?')


def build(program):
    with tempfile.TemporaryDirectory() as folder:
        out = Path(folder)
        export(program, out)
        # Packed, the engine is a quarter of the size. Without a time in it, the same engine gives the same file.
        (out / 'engine.bin').write_bytes(gzip.compress((out / 'index.wasm').read_bytes(), 9, mtime=0))
        STATIC.mkdir(parents=True, exist_ok=True)
        for name in (*SCRIPTS, 'engine.bin', 'index.pck'):
            shutil.copyfile(out / name, STATIC / name)
    shutil.copyfile(GAME / 'ENGINE_LICENSE.txt', STATIC / 'LICENSE')
    # The pages of the games include these two.
    engine = version_of(*(STATIC / name for name in (*SCRIPTS, 'engine.bin')))
    (TEMPLATES / 'engine_version.html').write_text(engine)
    (TEMPLATES / 'game_version.html').write_text(version_of(STATIC / 'index.pck'))


def main():
    parser = argparse.ArgumentParser(description='Build the Quibloom game for the browser.')
    parser.add_argument('--godot', required=True, help='the Godot 4.7.2 program')
    build(str(Path(parser.parse_args().godot).resolve()))
    for file in sorted(STATIC.iterdir()):
        print(f'{file.stat().st_size:>10,}  {file.relative_to(ROOT)}')


if __name__ == '__main__':
    main()
