"""Sync offset math: algebra, correlation primitives and end-to-end alignment."""

import numpy as np
import pytest

from casefile.media import sync
from casefile.media.sync import (
    SyncError,
    align,
    align_many,
    asset_start_in_ref,
    asset_to_ref,
    compose,
    overlap_in_ref,
    ref_to_asset,
    xcorr,
)
from tests.audiokit import SR, scene, take

# --- algebra -----------------------------------------------------------------------------------


def test_offset_convention_round_trips():
    # Asset started 12 s after the reference: ref t=20 is asset t=8, so offset = -12.
    assert ref_to_asset(20.0, -12.0) == 8.0
    assert asset_to_ref(8.0, -12.0) == 20.0
    assert asset_start_in_ref(-12.0) == 12.0


def test_compose_chains_offsets():
    # B starts 10 s after A (o_ab=-10); C starts 5 s after B (o_bc=-5) → C 15 s after A.
    o_ac = compose(-10.0, -5.0)
    assert o_ac == -15.0
    t_a = 40.0
    assert ref_to_asset(ref_to_asset(t_a, -10.0), -5.0) == ref_to_asset(t_a, o_ac)


def test_compose_with_inverse_is_identity():
    assert compose(7.25, -7.25) == 0.0


@pytest.mark.parametrize(
    ("offset", "ref_dur", "asset_dur", "expected"),
    [
        (-10.0, 60.0, 30.0, (10.0, 40.0)),  # asset starts later, ends inside ref
        (5.0, 60.0, 30.0, (0.0, 25.0)),  # asset started before ref
        (-50.0, 60.0, 30.0, (50.0, 60.0)),  # asset runs past the end of ref
        (-70.0, 60.0, 30.0, (70.0, 60.0)),  # no overlap: end < start
    ],
)
def test_overlap_in_ref(offset, ref_dur, asset_dur, expected):
    assert overlap_in_ref(offset, ref_dur, asset_dur) == expected


# --- primitives -------------------------------------------------------------------------------


@pytest.mark.parametrize("k", [0, 3, 17, -5, -40])
def test_xcorr_peak_is_the_delay(k):
    rng = np.random.default_rng(0)
    a = rng.normal(size=200)
    b = np.zeros(300)
    # b[n + k] = a[n]
    lo = max(0, -k)
    hi = min(200, 300 - k)
    b[lo + k : hi + k] = a[lo:hi]
    corr, lags = xcorr(a, b)
    assert len(corr) == len(lags) == 200 + 300 - 1
    assert lags[np.argmax(corr)] == k


def test_xcorr_matches_numpy_correlate():
    rng = np.random.default_rng(1)
    a, b = rng.normal(size=50), rng.normal(size=80)
    corr, lags = xcorr(a, b)
    ref = np.correlate(b, a, mode="full")  # ref[j] = Σ b[n+j-(len(a)-1)]·a[n]
    np.testing.assert_allclose(corr, ref, atol=1e-9)
    assert lags[0] == -(len(a) - 1) and lags[-1] == len(b) - 1


def test_peak_ratio_basics():
    c = np.array([0.1, 0.2, 5.0, 0.2, 0.1, 1.0])
    assert sync.peak_ratio(c, 2, exclude=1) == pytest.approx(5.0)
    assert sync.peak_ratio(np.array([1.0]), 0, exclude=3) == float("inf")


def test_empty_and_silent_inputs_raise():
    with pytest.raises(SyncError):
        xcorr(np.array([]), np.ones(3))
    with pytest.raises(SyncError, match="silent"):
        align(np.zeros(SR * 10), np.zeros(SR * 10), SR)


# --- end to end on synthetic scenes ------------------------------------------------------------


@pytest.mark.parametrize(
    ("ref_start", "asset_start"),
    [(0.0, 12.0), (12.0, 0.0), (3.0, 3.0), (5.0, 41.5)],
)
def test_align_recovers_known_offset(ref_start, asset_start):
    world = scene(120, seed=3)
    ref = take(world, ref_start, 60, seed=10)
    x = take(world, asset_start, 60, gain=0.3, seed=11, colour=True)
    al = align(ref, x, SR)
    # The same moment W is at ref t = W - ref_start and asset t = W - asset_start.
    expected = ref_start - asset_start
    assert al.offset_s == pytest.approx(expected, abs=1e-3)
    assert al.fine
    assert al.peak_ratio > 3


def test_align_sub_sample_precision():
    # Build at 48 kHz, delay by 7 samples there (= 7/6 samples at 8 kHz), then decimate.
    hi = scene(40, seed=5, sr=48000)
    shifted = np.concatenate([np.zeros(7), hi[:-7]])

    def dec(v: np.ndarray) -> np.ndarray:
        return np.convolve(v, np.ones(6) / 6, mode="same")[::6]

    ref, x = dec(hi), dec(shifted)
    al = align(ref, x, SR)
    assert al.offset_s == pytest.approx(7 / 48000, abs=4e-5)  # < 1/3 of an 8 kHz sample


def test_align_rejects_unrelated_audio_with_low_confidence():
    for seed in range(5):
        ref = take(scene(60, seed=seed), 0, 60, seed=100 + seed)
        x = take(scene(60, seed=50 + seed), 0, 60, seed=200 + seed)
        assert align(ref, x, SR).peak_ratio < 1.5


def test_align_respects_max_lag():
    world = scene(200, seed=4)
    ref, x = take(world, 0, 60, seed=1), take(world, 45, 60, seed=2)  # true offset -45
    assert align(ref, x, SR).offset_s == pytest.approx(-45, abs=1e-3)
    bounded = align(ref, x, SR, max_lag_s=30)
    assert abs(bounded.offset_s) <= 30
    assert bounded.peak_ratio < 1.5


def test_align_measures_clock_drift():
    world = scene(400, seed=6)
    ref = take(world, 0, 300, snr_db=None)
    # The asset's clock runs 100 ppm fast: it records 300.03 s of world time as 300 s.
    n = len(ref)
    t_world = np.arange(n) / SR * (1 + 100e-6) + 2.0
    x = np.interp(t_world, np.arange(len(world)) / SR, world)
    al = align(ref, x, SR)
    # 100 ppm = 0.36 s per hour; sign: the asset falls behind the reference over time.
    assert al.drift_s_per_hour == pytest.approx(-0.36, abs=0.05)
    assert al.offset_s == pytest.approx(-2.015, abs=2e-3)  # value at the middle of the overlap
    assert not al.notes  # 30 ms over 5 min: under a frame, so no warning


def test_align_many_places_tracks_through_a_chain():
    world = scene(200, seed=7)
    a = take(world, 0, 60, seed=1)  # reference
    b = take(world, 40, 60, seed=2, gain=0.5)  # overlaps a (40-60) and c
    c = take(world, 90, 60, seed=3, colour=True)  # overlaps only b (90-100)
    placed = align_many({1: a, 2: b, 3: c}, ref_id=1, sr=SR, min_ratio=2.0)
    assert placed[1].offset_s == 0
    assert placed[2].offset_s == pytest.approx(-40, abs=1e-3)
    assert placed[3].offset_s == pytest.approx(-90, abs=1e-3)
    assert placed[3].via == [2]
    assert all(p.confident for p in placed.values())


def test_align_many_marks_unrelated_track_unconfident():
    world = scene(100, seed=8)
    a, b = take(world, 0, 60, seed=1), take(world, 20, 60, seed=2)
    stranger = take(scene(60, seed=99), 0, 60, seed=3)
    placed = align_many({1: a, 2: b, 3: stranger}, ref_id=1, sr=SR)
    assert placed[2].confident
    assert not placed[3].confident
