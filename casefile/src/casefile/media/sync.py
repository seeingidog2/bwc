"""Multi-angle sync by audio cross-correlation (pure numpy; no DB, no ffmpeg).

Convention, shared with `SyncOffset`: for the same real-world moment,

    t_asset = t_ref + offset_s

so an asset whose recording started D seconds after the reference has offset -D, and it sits
on the reference timeline at `asset_start_in_ref(offset) = -offset`.

Two stages:
1. Coarse: cross-correlate onset envelopes (log-energy rises at 100 Hz). Robust to different
   microphones, gains and codecs, and cheap enough for hour-long files (360k samples/hour).
2. Fine: GCC-PHAT on the raw audio in a short window around the coarse estimate, with
   parabolic interpolation for sub-sample precision. Run at two more windows on long overlaps
   to estimate clock drift between devices.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

ENV_RATE = 100  # Hz; coarse resolution is 10 ms
FINE_WIN_S = 6.0  # short enough that 100 ppm clock drift smears the peak < 1 sample
EPS = 1e-12


class SyncError(ValueError):
    pass


# --- offset algebra ---------------------------------------------------------------------------


def ref_to_asset(t_ref: float, offset_s: float) -> float:
    return t_ref + offset_s


def asset_to_ref(t_asset: float, offset_s: float) -> float:
    return t_asset - offset_s


def asset_start_in_ref(offset_s: float) -> float:
    """Where the asset's t=0 falls on the reference timeline."""
    return -offset_s


def compose(o_ab: float, o_bc: float) -> float:
    """b relative to a, c relative to b → c relative to a (t_c = t_a + o_ab + o_bc)."""
    return o_ab + o_bc


def overlap_in_ref(offset_s: float, ref_dur: float, asset_dur: float) -> tuple[float, float]:
    """Interval of reference time during which both recordings run (may be empty: end < start)."""
    return max(0.0, -offset_s), min(ref_dur, asset_dur - offset_s)


# --- correlation primitives ------------------------------------------------------------------


def _nfft(n: int) -> int:
    return 1 << max(1, (n - 1).bit_length())


def xcorr(a: np.ndarray, b: np.ndarray, *, phat: bool = False) -> tuple[np.ndarray, np.ndarray]:
    """Full cross-correlation c[k] = Σ a[n]·b[n+k] for k in [-(len(a)-1), len(b)-1].

    Returns (corr, lags). A peak at lag k means b is a copy of a delayed by k samples.
    """
    na, nb = len(a), len(b)
    if na == 0 or nb == 0:
        raise SyncError("empty signal")
    n = _nfft(na + nb - 1)
    spec = np.conj(np.fft.rfft(a, n)) * np.fft.rfft(b, n)
    if phat:
        spec /= np.abs(spec) + EPS
    c = np.fft.irfft(spec, n)
    corr = np.concatenate([c[n - (na - 1) :], c[:nb]]) if na > 1 else c[:nb]
    lags = np.arange(-(na - 1), nb)
    return corr, lags


def peak_ratio(corr: np.ndarray, idx: int, exclude: int) -> float:
    """Main peak over the best value outside ±exclude samples of it (a confidence proxy)."""
    peak = float(corr[idx])
    mask = np.ones(len(corr), dtype=bool)
    mask[max(0, idx - exclude) : idx + exclude + 1] = False
    if not mask.any():
        return float("inf")
    second = float(corr[mask].max())
    if second <= 0:
        return float("inf") if peak > 0 else 0.0
    return peak / second


def _parabolic(corr: np.ndarray, i: int) -> float:
    if i <= 0 or i >= len(corr) - 1:
        return 0.0
    y0, y1, y2 = corr[i - 1], corr[i], corr[i + 1]
    denom = y0 - 2 * y1 + y2
    return 0.0 if denom == 0 else float(0.5 * (y0 - y2) / denom)


def envelope(x: np.ndarray, sr: int, rate: int = ENV_RATE) -> np.ndarray:
    """Onset envelope: positive frame-to-frame rises in log energy, zero-mean."""
    if sr % rate:
        raise SyncError(f"sample rate {sr} is not a multiple of {rate}")
    hop = sr // rate
    n = len(x) // hop
    if n < 2:
        raise SyncError("audio too short")
    frames = x[: n * hop].astype(np.float64).reshape(n, hop)
    loge = np.log(np.mean(frames**2, axis=1) + 1e-10)
    onset = np.maximum(np.diff(loge, prepend=loge[:1]), 0.0)
    return onset - onset.mean()


# --- alignment ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class Alignment:
    offset_s: float  # t_asset = t_ref + offset_s
    peak_ratio: float  # coarse-stage confidence; ≳3 is solid, <1.5 is a guess
    coarse_offset_s: float
    fine: bool  # fine stage agreed with coarse and was used
    fine_ratio: float | None
    overlap_s: float
    drift_s_per_hour: float | None = None
    notes: list[str] = field(default_factory=list)

    def meta(self) -> dict[str, object]:
        return {
            "coarse_offset_s": round(self.coarse_offset_s, 4),
            "fine": self.fine,
            "fine_ratio": None if self.fine_ratio is None else round(self.fine_ratio, 2),
            "overlap_s": round(self.overlap_s, 2),
            "drift_s_per_hour": (
                None if self.drift_s_per_hour is None else round(self.drift_s_per_hour, 4)
            ),
            "notes": self.notes,
        }


def coarse(
    ref: np.ndarray,
    x: np.ndarray,
    sr: int,
    *,
    max_lag_s: float | None = None,
    min_overlap_s: float = 5.0,
) -> tuple[float, float]:
    """(offset_s, peak_ratio) from onset-envelope correlation."""
    ea, eb = envelope(ref, sr), envelope(x, sr)
    if not ea.any() or not eb.any():
        raise SyncError("no audio energy to correlate (silent track?)")
    corr, lags = xcorr(ea, eb)
    # Score each lag as a z-score: the Pearson-like correlation over the overlapping parts
    # times sqrt(overlap). Under "unrelated audio" every lag then has roughly the same spread, so
    # a true peak with a short overlap is not beaten by chance alignments with a long one, and
    # tiny overlaps are not favoured either.
    na, nb = len(ea), len(eb)
    ca = np.concatenate([[0.0], np.cumsum(ea**2)])
    cb = np.concatenate([[0.0], np.cumsum(eb**2)])
    e_a = ca[np.minimum(na, nb - lags)] - ca[np.maximum(0, -lags)]
    e_b = cb[np.minimum(nb, na + lags)] - cb[np.maximum(0, lags)]
    overlap = np.minimum(na + lags, nb) - np.maximum(lags, 0)
    corr = corr / np.sqrt(np.maximum(e_a * e_b, EPS)) * np.sqrt(np.maximum(overlap, 1))
    valid = overlap >= min(min_overlap_s * ENV_RATE, 0.5 * min(len(ea), len(eb)))
    if max_lag_s is not None:
        valid &= np.abs(lags) <= max_lag_s * ENV_RATE
    if not valid.any():
        raise SyncError("no lag satisfies the overlap / max-lag constraints")
    masked = np.where(valid, corr, -np.inf)
    i = int(np.argmax(masked))
    ratio = peak_ratio(np.where(valid, corr, 0.0), i, exclude=ENV_RATE // 2)
    return float((lags[i] + _parabolic(corr, i)) / ENV_RATE), float(ratio)


def refine(
    ref: np.ndarray,
    x: np.ndarray,
    sr: int,
    guess_s: float,
    center_ref_s: float,
    *,
    win_s: float = FINE_WIN_S,
    search_s: float = 0.1,
) -> tuple[float, float] | None:
    """GCC-PHAT around `guess_s` using a ref window centred at `center_ref_s`.

    Returns (offset_s, ratio), or None if the window does not fit in both signals.
    """
    w, s = int(win_s * sr), int(search_s * sr)
    a0 = max(0, int(center_ref_s * sr) - w // 2)
    a1 = min(len(ref), a0 + w)
    b0 = a0 + round(guess_s * sr) - s
    b1 = b0 + (a1 - a0) + 2 * s
    if b0 < 0:  # shrink the window from the left to stay inside x
        a0, b0 = a0 - b0, 0
    if b1 > len(x):
        a1, b1 = a1 - (b1 - len(x)), len(x)
    if a1 - a0 < sr:  # under a second of usable audio
        return None
    seg_a, seg_b = ref[a0:a1].astype(np.float64), x[b0:b1].astype(np.float64)
    if not seg_a.any() or not seg_b.any():
        return None
    corr, lags = xcorr(seg_a, seg_b, phat=True)
    keep = (lags >= 0) & (lags <= 2 * s)  # only the ±search window around the guess
    local = np.where(keep, corr, -np.inf)
    i = int(np.argmax(local))
    ratio = peak_ratio(np.where(keep, corr, 0.0), i, exclude=max(2, sr // 1000))
    lag = (b0 - a0) + lags[i] + _parabolic(corr, i)
    return float(lag / sr), float(ratio)


def align(
    ref: np.ndarray,
    x: np.ndarray,
    sr: int,
    *,
    max_lag_s: float | None = None,
    min_overlap_s: float = 5.0,
    drift_min_overlap_s: float = 120.0,
) -> Alignment:
    """Align `x` (asset) against `ref`. Raises SyncError if there is nothing to correlate."""
    off_c, ratio = coarse(ref, x, sr, max_lag_s=max_lag_s, min_overlap_s=min_overlap_s)
    lo, hi = overlap_in_ref(off_c, len(ref) / sr, len(x) / sr)
    overlap = float(max(0.0, hi - lo))
    notes: list[str] = []
    tol = 3.0 / ENV_RATE  # fine must land within 30 ms of coarse to be trusted

    def fine_at(center: float) -> tuple[float, float] | None:
        r = refine(ref, x, sr, off_c, center, win_s=min(FINE_WIN_S, overlap))
        if r is None or abs(r[0] - off_c) > tol or r[1] < 1.5:
            return None
        return r

    mid = fine_at((lo + hi) / 2) if overlap > 1 else None
    offset, fine_ratio = mid if mid else (off_c, None)
    if mid is None:
        notes.append("fine stage inconclusive; using 10 ms coarse estimate")

    drift = None
    if mid and overlap >= drift_min_overlap_s:
        early = fine_at(lo + 0.1 * overlap)
        late = fine_at(lo + 0.9 * overlap)
        if early and late:
            drift = float((late[0] - early[0]) / (0.8 * overlap) * 3600)
            if abs(drift) * overlap / 3600 > 0.04:  # > ~1 frame at 25 fps across the overlap
                notes.append("clock drift exceeds one frame over the overlap; re-sync per section")
    return Alignment(
        offset_s=offset,
        peak_ratio=ratio,
        coarse_offset_s=off_c,
        fine=mid is not None,
        fine_ratio=fine_ratio,
        overlap_s=overlap,
        drift_s_per_hour=drift,
        notes=notes,
    )


@dataclass(frozen=True)
class Placed:
    asset: int
    offset_s: float  # relative to the case reference asset
    peak_ratio: float
    via: list[int]  # chain of asset ids from the reference (excluding it) when composed
    alignment: Alignment | None  # the last hop's alignment (None for the reference)
    confident: bool


def align_many(
    audio: dict[int, np.ndarray],
    ref_id: int,
    sr: int,
    *,
    min_ratio: float = 2.0,
    max_lag_s: float | None = None,
) -> dict[int, Placed]:
    """Place every track on the reference timeline.

    Greedy: repeatedly take the best-confidence alignment from any already-placed track to any
    unplaced one, so a track that never overlaps the reference can still be placed through a
    track that overlaps both (offsets compose). Tracks that never reach `min_ratio` get their
    best guess with confident=False.
    """
    placed: dict[int, Placed] = {ref_id: Placed(ref_id, 0.0, float("inf"), [], None, True)}
    cache: dict[tuple[int, int], Alignment | None] = {}

    def pair(a: int, b: int) -> Alignment | None:
        if (a, b) not in cache:
            try:
                cache[(a, b)] = align(audio[a], audio[b], sr, max_lag_s=max_lag_s)
            except SyncError:
                cache[(a, b)] = None
        return cache[(a, b)]

    pending = set(audio) - {ref_id}
    while pending:
        best: tuple[float, int, int, Alignment] | None = None
        for b in sorted(pending):
            for a in sorted(placed):
                if not placed[a].confident:
                    continue
                al = pair(a, b)
                if al is not None and (best is None or al.peak_ratio > best[0]):
                    best = (al.peak_ratio, a, b, al)
        if best is None:
            break
        ratio, a, b, al = best
        confident = ratio >= min_ratio
        base = placed[a]
        placed[b] = Placed(
            asset=b,
            offset_s=compose(base.offset_s, al.offset_s),
            peak_ratio=min(ratio, base.peak_ratio),
            via=[*base.via, a] if a != ref_id else [],
            alignment=al,
            confident=confident,
        )
        pending.discard(b)
        if not confident:
            # Everything left is at most this good; record best guesses and stop.
            for rest in sorted(pending):
                guesses = [
                    (al2.peak_ratio, a2, al2)
                    for a2 in placed
                    if placed[a2].confident
                    if (al2 := pair(a2, rest)) is not None
                ]
                if guesses:
                    r2, a2, al2 = max(guesses, key=lambda g: g[0])
                    b2 = placed[a2]
                    placed[rest] = Placed(
                        rest,
                        compose(b2.offset_s, al2.offset_s),
                        r2,
                        [*b2.via, a2] if a2 != ref_id else [],
                        al2,
                        False,
                    )
            break
    return placed
