"""Incident-clock placement: casefile's ref-relative sync offsets → case-file source offsets."""

from datetime import UTC, datetime, timedelta

import pytest

from casefile.export.clock import ClockInput, SyncInfo, place, to_asset, to_incident
from casefile.media.sync import asset_start_in_ref, ref_to_asset

T0 = datetime(2025, 2, 13, 0, 43, 0, tzinfo=UTC)


def sync(ref, off, confident=True):
    return SyncInfo(ref, off, confident, "onset_xcorr+gcc_phat")


def test_ref_placed_by_its_clock_and_synced_asset_follows():
    # Ref (A-1) started 30 s after t0; A-2 started 1.93 s after the ref → offset_s = -1.93.
    items = [
        ClockInput(1, T0 + timedelta(seconds=30), sync(1, 0.0)),
        ClockInput(2, None, sync(1, -1.93)),
    ]
    out, issues = place(T0, None, items)
    assert not issues
    assert out[1].offset == pytest.approx(30.0)
    assert out[2].offset == pytest.approx(31.93)
    # Cross-check with media/sync.py: the same instant has the same incident time in both.
    t_ref = 40.0
    t_a2 = ref_to_asset(t_ref, -1.93)
    assert to_incident(t_ref, out[1].offset) == pytest.approx(to_incident(t_a2, out[2].offset))
    assert out[2].offset - out[1].offset == pytest.approx(asset_start_in_ref(-1.93))


def test_anchor_beats_clock_and_pins_t0_to_a_moment():
    # "12.5 s into A-2 is t0". A-2: t_a2 = t_ref + 4 → ref time 8.5 is t0 → r0 = -8.5.
    items = [
        ClockInput(1, T0 + timedelta(seconds=99), sync(1, 0.0)),
        ClockInput(2, None, sync(1, 4.0)),
    ]
    out, issues = place(T0, (2, 12.5), items)
    assert not issues
    assert to_incident(12.5, out[2].offset) == pytest.approx(0.0)
    assert out[1].offset == pytest.approx(-8.5)
    assert to_asset(0.0, out[1].offset) == pytest.approx(8.5)
    assert "anchor in A-2" in out[1].basis


def test_unsynced_assets_use_anchor_or_clock_and_warn():
    items = [
        ClockInput(1, None, None),
        ClockInput(2, T0 - timedelta(seconds=5), None),
        ClockInput(3, None, None, document=True),
    ]
    out, issues = place(T0, (1, 3.0), items)
    assert out[1].offset == pytest.approx(-3.0)
    assert out[2].offset == pytest.approx(-5.0) and not out[2].precise
    assert out[3].offset == 0.0
    assert [i.blocker for i in issues] == [False]  # A-2: clock only


def test_unplaceable_and_missing_t0_block():
    out, issues = place(None, None, [ClockInput(1, None, None)])
    assert not out and issues[0].blocker and "t0" in issues[0].message
    items = [ClockInput(1, None, sync(1, 0.0)), ClockInput(2, None, sync(1, 2.0))]
    out, issues = place(T0, None, items)
    assert not out and all(i.blocker for i in issues) and len(issues) == 2


def test_low_confidence_sync_warns():
    items = [ClockInput(1, T0, sync(1, 0.0)), ClockInput(2, None, sync(1, -1.0, confident=False))]
    out, issues = place(T0, None, items)
    assert out[2].offset == pytest.approx(1.0) and not out[2].precise
    assert len(issues) == 1 and not issues[0].blocker and "not confident" in issues[0].message


def test_anchor_on_unknown_asset_blocks():
    _, issues = place(T0, (99, 1.0), [ClockInput(1, T0, None)])
    assert any(i.blocker and "A-99" in i.message for i in issues)
