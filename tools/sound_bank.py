"""Render the mono sound bank used by the Web Audio player."""
from array import array
from math import exp, pi, sin
from pathlib import Path
from random import Random
import sys
import wave

RATE = 32000
RNG = Random(87)
SIZES = [55, 45, 105, 90, 118, 205, 175, 115, 130, 198, 148, 86, 98, 64, 78, 120, 100]
BANK = array("h", [0]) * round(13.31 * RATE)


def mix(start, signal, peak):
    offset = round(start * RATE)
    scale = peak * 32767 / max(map(abs, signal))
    for i, value in enumerate(signal):
        BANK[offset + i] = round(scale * value)


def ceramic(size):
    # Slightly split resonances give each bowl a different beat frequency.
    f = 950 * (100 / size) ** .56 * RNG.uniform(.94, 1.06)
    modes = [(1, 1, .21), (RNG.uniform(1.004, 1.018), .45, .18),
             (RNG.uniform(2.41, 2.79), .46, .10), (4.38, .19, .052), (6.12, .08, .02)]
    samples = []
    for i in range(round(.58 * RATE)):
        t = i / RATE
        tone = sum(a * sin(2 * pi * f * ratio * t) * exp(-t / decay)
                   for ratio, a, decay in modes)
        tap = RNG.uniform(-.35, .35) * exp(-t / .003)
        samples.append((tone + tap) * min(1, t * 1100, (.58 - t) * 12))
    return samples


def water(duration):
    # A small group of bubbles, each rising in pitch as it decays.
    signal = [0.] * round(duration * RATE)
    for _ in range(65):
        start = round(RNG.uniform(0, duration - .14) * RATE)
        f = RNG.uniform(340, 1850)
        level = RNG.random() ** 2 / f
        for i in range(round(.14 * RATE)):
            t = i / RATE
            signal[start + i] += level * sin(2 * pi * f * t * (1 + 1.7 * t)) * min(1, t * 360) * exp(-52 * t)
    return signal


if __name__ == "__main__":
    for offset, duration in [(0, .89), (.99, .82), (1.91, 1.1)]:
        mix(offset, water(duration), .55)
    for index, diameter in enumerate(SIZES):
        mix(3.11 + .6 * index, ceramic(diameter), .72)
    if sys.byteorder == "big":
        BANK.byteswap()
    with wave.open(str(Path(__file__).resolve().parents[1] / "site/ceramics.wav"), "wb") as output:
        output.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        output.writeframes(BANK.tobytes())
