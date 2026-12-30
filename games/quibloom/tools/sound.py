"""Turns notes into small WAV files. Used by make_sfx.py here and in games/lucky."""
import math, random, struct, wave, os

RATE = 22050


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
def write(sounds, folder):
    os.makedirs(folder, exist_ok=True)
    for name, (notes, length, noise) in sounds.items():
        samples = render(notes, length, noise)
        peak = max(abs(s) for s in samples)
        assert peak < 1.0, name
        with wave.open(os.path.join(folder, name + ".wav"), "wb") as f:
            f.setnchannels(1); f.setsampwidth(2); f.setframerate(RATE)
            f.writeframes(b"".join(struct.pack("<h", int(s * 32000)) for s in samples))
        print(f"{name:9} {length:.2f}s peak {peak:.2f}")
