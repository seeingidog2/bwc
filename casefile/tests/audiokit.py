"""Synthetic 'speech-like' audio for sync tests: bursts of shaped noise plus tones."""

import numpy as np

SR = 8000


def scene(seconds: float, seed: int = 0, sr: int = SR) -> np.ndarray:
    """A shared acoustic scene: random-length bursts of noise and tones separated by gaps."""
    rng = np.random.default_rng(seed)
    n = int(seconds * sr)
    out = np.zeros(n)
    t = 0
    while t < n:
        dur = int(rng.uniform(0.05, 0.6) * sr)
        gap = int(rng.uniform(0.02, 0.4) * sr)
        seg = rng.normal(0, 1, dur) * rng.uniform(0.1, 1.0)
        if rng.random() < 0.3:  # voiced-ish: a tone with harmonics
            f = rng.uniform(90, 300)
            tt = np.arange(dur) / sr
            seg += sum(np.sin(2 * np.pi * f * k * tt) / k for k in range(1, 5))
        seg *= np.hanning(dur)
        end = min(n, t + dur)
        out[t:end] += seg[: end - t]
        t = end + gap
    return out


def lowpass(x: np.ndarray, taps: int = 5) -> np.ndarray:
    return np.convolve(x, np.ones(taps) / taps, mode="same")


def take(
    world: np.ndarray,
    start_s: float,
    dur_s: float,
    *,
    gain: float = 1.0,
    snr_db: float | None = 15.0,
    seed: int = 1,
    sr: int = SR,
    colour: bool = False,
) -> np.ndarray:
    """A 'device' recording of the world from start_s for dur_s: own gain, mic colour, noise."""
    a = round(start_s * sr)
    x = world[a : a + int(dur_s * sr)].copy() * gain
    if colour:
        x = lowpass(x)
    if snr_db is not None:
        rng = np.random.default_rng(seed)
        p = np.mean(x**2)
        x += rng.normal(0, np.sqrt(p / 10 ** (snr_db / 10)), len(x))
    return x
