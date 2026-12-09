"""Place every source on the incident clock.

casefile's sync stores, per asset, `t_asset = t_ref + offset_s` relative to a reference asset
(media/sync.py). The Remotion case file wants each source's `offset`: the incident time of the
source's own t=0, so `t_incident = t_source + offset`. With the reference's t=0 at incident
time r0, an asset's t=0 is at ref time -offset_s, i.e. at incident time `r0 - offset_s`.

r0 comes from, in order:
  1. an anchor: "time `anchor_s` in asset X is incident t0", for X synced to the reference
     (r0 = offset_s(X) - anchor_s);
  2. the reference's recorded_at clock (r0 = recorded_at - t0).

Unsynced assets fall back to their own anchor or clock; documents (CAD, reports) sit at 0.
Everything here is pure, so the sign conventions are pinned by unit tests.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class SyncInfo:
    ref_id: int
    offset_s: float  # t_asset = t_ref + offset_s
    confident: bool
    method: str


@dataclass(frozen=True)
class ClockInput:
    id: int
    recorded_at: datetime | None
    sync: SyncInfo | None
    document: bool = False  # no timeline of its own (CAD export, report PDF)


@dataclass(frozen=True)
class Placement:
    offset: float  # incident time of the asset's t=0
    basis: str  # human-readable: how the offset was derived
    precise: bool  # sample-accurate relative to the other footage (confident audio sync)


@dataclass(frozen=True)
class ClockIssue:
    asset_id: int | None
    blocker: bool
    message: str


def to_incident(t_asset: float, offset: float) -> float:
    return t_asset + offset


def to_asset(t_incident: float, offset: float) -> float:
    return t_incident - offset


def place(
    t0: datetime | None,
    anchor: tuple[int, float] | None,
    items: list[ClockInput],
) -> tuple[dict[int, Placement], list[ClockIssue]]:
    out: dict[int, Placement] = {}
    issues: list[ClockIssue] = []
    if t0 is None:
        return out, [ClockIssue(None, True, "incident clock (t0) is not set")]
    by_id = {i.id: i for i in items}
    if anchor is not None and anchor[0] not in by_id:
        issues.append(
            ClockIssue(anchor[0], True, f"t0 anchor points at A-{anchor[0]}, not a source")
        )
        anchor = None

    groups: dict[int, list[ClockInput]] = defaultdict(list)
    for i in items:
        if i.document:
            out[i.id] = Placement(0.0, "document (no timeline)", True)
        elif i.sync is not None:
            groups[i.sync.ref_id].append(i)

    for ref_id, members in groups.items():
        anchored = next((m for m in members if anchor and m.id == anchor[0]), None)
        ref = by_id.get(ref_id)
        if anchored is not None and anchor is not None and anchored.sync is not None:
            r0 = anchored.sync.offset_s - anchor[1]
            how = f"anchor in A-{anchored.id}"
        elif ref is not None and ref.recorded_at is not None:
            r0 = (ref.recorded_at - t0).total_seconds()
            how = f"A-{ref_id} recorded_at"
        else:
            for m in members:
                issues.append(
                    ClockIssue(
                        m.id,
                        True,
                        f"A-{m.id} is synced to A-{ref_id}, but that group has no anchor and "
                        f"A-{ref_id} has no recorded_at: set the t0 anchor",
                    )
                )
            continue
        for m in members:
            assert m.sync is not None
            via = "" if m.id == ref_id else f", synced to A-{ref_id} ({m.sync.method})"
            out[m.id] = Placement(r0 - m.sync.offset_s, how + via, m.sync.confident)
            if not m.sync.confident:
                issues.append(
                    ClockIssue(
                        m.id,
                        False,
                        f"A-{m.id}: sync to A-{ref_id} is not confident ({m.sync.method}); "
                        "check the angles line up before cutting between them",
                    )
                )

    for i in items:
        if i.id in out or i.document or i.sync is not None:
            continue
        if anchor is not None and anchor[0] == i.id:
            out[i.id] = Placement(-anchor[1], "anchor", True)
        elif i.recorded_at is not None:
            out[i.id] = Placement((i.recorded_at - t0).total_seconds(), "recorded_at only", False)
            if len(items) > 1:
                issues.append(
                    ClockIssue(
                        i.id, False, f"A-{i.id} is placed by its own clock only (typically ±1 s)"
                    )
                )
        else:
            issues.append(
                ClockIssue(
                    i.id,
                    True,
                    f"A-{i.id} has no sync, no recorded_at and is not the anchor: "
                    "cannot place it on the incident clock",
                )
            )
    return out, issues
