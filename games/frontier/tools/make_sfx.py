"""Makes the sounds that only Quib Frontier has, in the voice of Quibloom's. Run: python3 tools/make_sfx.py"""
import os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "quibloom", "tools"))
from sound import A, C, D, E, G, run, write  # noqa: E402

SOUNDS = {
    "collect": (run([G, C * 2, E * 2], 0.07, 0.24, 0.3), 0.42, 0.02),
    "coin": (run([1320, 1760], 0.06, 0.2, 0.26), 0.28, 0),
    "build": ([(0, 0.09, 260, 170, 0.5, "tri"), (0.16, 0.09, 260, 170, 0.5, "tri"), (0.32, 0.3, G, G, 0.26, "soft"), (0.4, 0.34, C * 2, C * 2, 0.26, "soft")], 0.78, 0.06),
    "storm": ([(0, 1.5, 92, 48, 0.34, "tri"), (0.35, 1.1, 70, 41, 0.24, "tri")], 1.7, 0.42),
    "horn": ([(0, 0.5, G / 4, G / 4, 0.3, "tri"), (0, 0.5, D / 2, D / 2, 0.18, "soft"), (0.48, 0.85, C / 2, C / 2, 0.32, "tri"), (0.48, 0.85, G / 2, G / 2, 0.18, "soft")], 1.38, 0),
    "warn": (run([A, A * 0.75, A], 0.14, 0.24, 0.3, "tri"), 0.55, 0),
}

if __name__ == "__main__":
    write(SOUNDS, os.path.join(HERE, "..", "art", "sfx"))
