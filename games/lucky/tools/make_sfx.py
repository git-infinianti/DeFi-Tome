"""Makes the casino's sound effects, in the voice of Quibloom's. Run: python3 tools/make_sfx.py"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "quibloom", "tools"))
from sound import A, C, D, E, G, run, write  # noqa: E402

SOUNDS = {
    "tap": (run([A], 0, 0.05, 0.25, "tri"), 0.07, 0),
    "tick": (run([620], 0, 0.045, 0.25, "tri"), 0.06, 0),
    "stop": ([(0, 0.09, 240, 150, 0.5, "tri")], 0.11, 0.05),
    "card": ([(0, 0.06, 320, 210, 0.22, "tri")], 0.09, 0.3),
    "chip": (run([1180, 1560], 0.045, 0.1, 0.2), 0.16, 0),
    "win": (run([C, E, G], 0.09, 0.26, 0.38), 0.5, 0),
    "big": (run([C, E, G, C * 2, E * 2, G * 2], 0.1, 0.45, 0.3), 1.05, 0.03),
    "end": ([(0, 0.14, 230, 170, 0.22, "tri")], 0.17, 0),
    "refuse": ([(0, 0.12, 300, 240, 0.35, "tri"), (0.13, 0.16, 250, 190, 0.35, "tri")], 0.32, 0),
    "light": (run([D, A], 0.06, 0.22, 0.3), 0.32, 0),
    "thorn": ([(0, 0.25, 210, 90, 0.45, "tri")], 0.28, 0.15),
    "turn": (run([G, C * 2], 0.1, 0.25, 0.3), 0.4, 0),
}

if __name__ == "__main__":
    write(SOUNDS, os.path.join(HERE, "..", "art", "sfx"))
