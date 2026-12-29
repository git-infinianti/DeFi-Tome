"""Makes the game's sound effects as small WAV files. Run: python3 tools/make_sfx.py"""
import math, random, struct, wave, os

RATE = 22050
OUT = os.path.join(os.path.dirname(__file__), "..", "art", "sfx")


def tone(freq, t, kind):
    phase = freq * t % 1.0
    if kind == "soft":  # a sine with a little sparkle on top
        return math.sin(math.tau * phase) * 0.8 + math.sin(math.tau * phase * 2) * 0.2
    return (4 * abs(phase - 0.5) - 1) * 0.9  # triangle


def render(notes, length, noise=0.0):
    """notes: (start, duration, from Hz, to Hz, volume, kind)"""
    rng = random.Random(7)
    out = [0.0] * int(length * RATE)
    for start, dur, f0, f1, vol, kind in notes:
        t = 0.0
        phase = 0.0
        for i in range(int(dur * RATE)):
            at = int(start * RATE) + i
            if at >= len(out):
                break
            p = i / (dur * RATE)
            phase += (f0 * (f1 / f0) ** p) / RATE
            env = min(1.0, i / (0.006 * RATE)) * (1 - p) ** 1.8
            out[at] += tone(1.0, phase, kind) * env * vol
    if noise:
        low = 0.0
        for i in range(len(out)):
            p = i / len(out)
            low += (rng.uniform(-1, 1) - low) * 0.35
            out[i] += low * noise * math.sin(math.pi * p) * (0.6 + 0.4 * math.sin(p * 40))
    fade = int(0.01 * RATE)
    for i in range(fade):
        out[-1 - i] *= i / fade
    return out


def run(freqs, step, dur, vol, kind="soft", start=0.0):
    return [(start + i * step, dur, f, f, vol, kind) for i, f in enumerate(freqs)]


C, D, E, G, A = 523.25, 587.33, 659.25, 783.99, 880.0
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

os.makedirs(OUT, exist_ok=True)
for name, (notes, length, noise) in SOUNDS.items():
    samples = render(notes, length, noise)
    peak = max(abs(s) for s in samples)
    assert peak < 1.0, name
    with wave.open(os.path.join(OUT, name + ".wav"), "wb") as f:
        f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
        f.writeframes(b"".join(struct.pack("<h", int(s * 32000)) for s in samples))
    print(f"{name:9} {length:.2f}s peak {peak:.2f}")
