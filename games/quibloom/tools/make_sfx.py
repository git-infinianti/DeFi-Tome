"""Makes the game's sound effects as small WAV files. Run: python3 tools/make_sfx.py"""
import os

from sound import A, C, D, E, G, run, write

OUT = os.path.join(os.path.dirname(__file__), "..", "art", "sfx")
SOUNDS = {
    "tap": (run([A], 0, 0.05, 0.25, "tri"), 0.07, 0),
    "fed_sun": (run([C, E, G], 0.08, 0.22, 0.4), 0.45, 0),
    "fed_moon": (run([G, E, C], 0.09, 0.28, 0.4), 0.52, 0),
    "played": (run([C, G, E, C * 2], 0.08, 0.2, 0.38, "tri"), 0.5, 0),
    "wiped": (run([G * 2, C * 4], 0.12, 0.25, 0.14, "soft", 0.2), 0.6, 0.3),
    "pet": ([(0, 0.18, 440, 620, 0.35, "soft"), (0.12, 0.22, 560, 760, 0.3, "soft")], 0.38, 0),
    "refuse": ([(0, 0.12, 300, 240, 0.35, "tri"), (0.13, 0.16, 250, 190, 0.35, "tri")], 0.32, 0),
    "light": ([(0, 0.05, 900, 500, 0.35, "tri")], 0.08, 0),
    "bought": (run([E, G, E * 2], 0.07, 0.2, 0.36, "tri"), 0.38, 0),
    "used": (run([D, A], 0.07, 0.3, 0.34, "soft", 0.12) + [(0, 0.2, 300, 700, 0.28, "tri")], 0.52, 0),
    "spark": ([(0, 0.16, A, A * 1.5, 0.35, "soft")], 0.18, 0),
    "hatched": (run([C, E, G, C * 2], 0.1, 0.4, 0.34, "soft", 0.3) + [(0, 0.3, 200, 600, 0.3, "tri")], 1.1, 0.06),
    "evolved": ([(0, 1.5, 220, 880, 0.22, "tri")] + run([C, E, G, C * 2, E * 2, G * 2], 0.1, 0.55, 0.28, "soft", 1.5), 2.7, 0),
    "left": (run([G, E, D, C, G / 2], 0.38, 0.8, 0.3), 2.5, 0),
}

if __name__ == "__main__":
    write(SOUNDS, OUT)
