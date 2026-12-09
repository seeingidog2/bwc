"""Detections → tracks, and box lookup at any time. Pure: no models, no I/O.

Boxes are (x, y, w, h) normalized to the frame. A track is a list of keyframes
[t, x, y, w, h] in the asset's own time. Between keyframes the box is linearly
interpolated; past either end it holds for `hold` seconds, so the blur arrives a little
early and leaves a little late rather than the reverse.

The tracker is deliberately simple (greedy IoU, with a centre-distance fallback for fast
bodycam motion): every track is reviewed by a human, so its job is to group detections
into few, sensible review items, not to be clever.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

Box = tuple[float, float, float, float]


@dataclass(frozen=True)
class Det:
    x: float
    y: float
    w: float
    h: float
    score: float

    @property
    def box(self) -> Box:
        return (self.x, self.y, self.w, self.h)


def iou(a: Box, b: Box) -> float:
    ax2, ay2, bx2, by2 = a[0] + a[2], a[1] + a[3], b[0] + b[2], b[1] + b[3]
    iw = max(0.0, min(ax2, bx2) - max(a[0], b[0]))
    ih = max(0.0, min(ay2, by2) - max(a[1], b[1]))
    inter = iw * ih
    union = a[2] * a[3] + b[2] * b[3] - inter
    return inter / union if union > 0 else 0.0


def nms(dets: Sequence[Det], thr: float = 0.4) -> list[Det]:
    """Greedy non-maximum suppression; also drops a box mostly inside a stronger one
    (tile seams produce a whole face and a half face)."""
    keep: list[Det] = []
    for d in sorted(dets, key=lambda d: -d.score):
        ok = True
        for k in keep:
            if iou(d.box, k.box) > thr or _inside(d.box, k.box) > 0.7 or _near(d.box, k.box, 0.5):
                ok = False
                break
        if ok:
            keep.append(d)
    return keep


def _inside(a: Box, b: Box) -> float:
    """Fraction of a's area inside b."""
    iw = max(0.0, min(a[0] + a[2], b[0] + b[2]) - max(a[0], b[0]))
    ih = max(0.0, min(a[1] + a[3], b[1] + b[3]) - max(a[1], b[1]))
    return iw * ih / (a[2] * a[3]) if a[2] * a[3] > 0 else 0.0


def _near(a: Box, b: Box, k: float, floor: float = 0.0) -> bool:
    """Same-looking box nearby: centres within k x its size (or `floor` of the frame, for
    small objects that move far relative to their size), areas within 2x."""
    ax, ay = a[0] + a[2] / 2, a[1] + a[3] / 2
    bx, by = b[0] + b[2] / 2, b[1] + b[3] / 2
    size = max(a[2], a[3], b[2], b[3])
    similar = 0.5 <= (a[2] * a[3]) / max(b[2] * b[3], 1e-9) <= 2.0
    return similar and ((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5 <= max(k * size, floor)


@dataclass
class Track:
    keys: list[tuple[float, Det]] = field(default_factory=list)
    best: int = 0  # index of the highest-scoring key (thumbnail)
    tag: object = None  # caller data for the best key (e.g. a thumbnail crop)

    @property
    def last(self) -> tuple[float, Det]:
        return self.keys[-1]

    @property
    def score_max(self) -> float:
        return float(max(d.score for _, d in self.keys))

    @property
    def hits(self) -> int:
        return len(self.keys)

    def keyframes(self, smooth: int = 2) -> list[list[float]]:
        """[t, x, y, w, h] per key, centre and size averaged over ±smooth keys."""
        out: list[list[float]] = []
        n = len(self.keys)
        for i, (t, _) in enumerate(self.keys):
            lo, hi = max(0, i - smooth), min(n, i + smooth + 1)
            win = [d for _, d in self.keys[lo:hi]]
            cx = sum(d.x + d.w / 2 for d in win) / len(win)
            cy = sum(d.y + d.h / 2 for d in win) / len(win)
            w = sum(d.w for d in win) / len(win)
            h = sum(d.h for d in win) / len(win)
            vals = (cx - w / 2, cy - h / 2, w, h)
            out.append([round(float(t), 3), *(round(float(v), 5) for v in vals)])
        return out


@dataclass(frozen=True)
class TrackParams:
    iou_min: float = 0.2
    near_k: float = 1.0  # centre within k x box size counts as the same object
    max_gap: float = 1.0  # seconds without a detection before a track ends
    min_hits: int = 3
    strong: float = 0.8  # a single detection this confident is kept even if alone
    # Second pass: join fragments of one object across longer gaps when it reappears near
    # where it was (missed detections, camera swings). Blurring across the gap over-covers,
    # which is the safe direction; it also cuts the review list by an order of magnitude.
    merge_gap: float = 0.0
    merge_k: float = 2.5
    move_floor: float = 0.0  # frame fraction a small object may move between samples
    merge_floor: float = 0.0


def link(
    frames: Iterable[tuple[float, Sequence[Det], Sequence[object] | None]],
    p: TrackParams = TrackParams(),
) -> list[Track]:
    """frames: (t, detections, per-detection tags or None), t increasing."""
    active: list[Track] = []
    done: list[Track] = []
    for t, dets, tags in frames:
        still: list[Track] = []
        for tr in active:
            (done if t - tr.last[0] > p.max_gap else still).append(tr)
        active = still
        pairs = sorted(
            (
                (iou(tr.last[1].box, d.box), ti, di)
                for ti, tr in enumerate(active)
                for di, d in enumerate(dets)
            ),
            reverse=True,
        )
        used_t: set[int] = set()
        used_d: set[int] = set()
        for score, ti, di in pairs:
            if ti in used_t or di in used_d:
                continue
            near = _near(active[ti].last[1].box, dets[di].box, p.near_k, p.move_floor)
            if score < p.iou_min and not near:
                continue
            used_t.add(ti)
            used_d.add(di)
            _add(active[ti], t, dets[di], tags[di] if tags else None)
        for di, d in enumerate(dets):
            if di not in used_d:
                tr = Track()
                _add(tr, t, d, tags[di] if tags else None)
                active.append(tr)
    done += active
    if p.merge_gap > 0:
        done = merge(done, p.merge_gap, p.merge_k, p.merge_floor)
    kept = [tr for tr in done if tr.hits >= p.min_hits or tr.score_max >= p.strong]
    return sorted(kept, key=lambda tr: tr.keys[0][0])


def merge(tracks: list[Track], gap: float, k: float, floor: float = 0.0) -> list[Track]:
    """Append a track to an earlier one that ended within `gap` s, near its first box."""
    out: list[Track] = []
    for tr in sorted(tracks, key=lambda t: t.keys[0][0]):
        t0, first = tr.keys[0]
        best: Track | None = None
        best_dt = gap
        for prev in out:
            dt = t0 - prev.last[0]
            if 0 < dt <= best_dt and _near(prev.last[1].box, first.box, k, floor):
                best, best_dt = prev, dt
        if best is None:
            out.append(tr)
            continue
        base = len(best.keys)
        best.keys.extend(tr.keys)
        if tr.keys[tr.best][1].score > best.keys[best.best][1].score:
            best.best, best.tag = base + tr.best, tr.tag
    return out


def _add(tr: Track, t: float, d: Det, tag: object) -> None:
    tr.keys.append((t, d))
    if d.score >= tr.keys[tr.best][1].score or len(tr.keys) == 1:
        tr.best = len(tr.keys) - 1
        tr.tag = tag


def box_at(keys: Sequence[Sequence[float]], t: float, hold: float = 0.0) -> Box | None:
    """The box at time t, or None outside [first - hold, last + hold]."""
    if not keys or t < keys[0][0] - hold or t > keys[-1][0] + hold:
        return None
    if t <= keys[0][0]:
        return tuple(keys[0][1:5])  # type: ignore[return-value]
    if t >= keys[-1][0]:
        return tuple(keys[-1][1:5])  # type: ignore[return-value]
    lo, hi = 0, len(keys) - 1
    while hi - lo > 1:
        mid = (lo + hi) // 2
        if keys[mid][0] <= t:
            lo = mid
        else:
            hi = mid
    a, b = keys[lo], keys[hi]
    f = (t - a[0]) / (b[0] - a[0]) if b[0] > a[0] else 0.0
    return tuple(a[i] + (b[i] - a[i]) * f for i in range(1, 5))  # type: ignore[return-value]


def pad(box: Box, frac: float, min_px: float = 0.0, size: tuple[int, int] = (1, 1)) -> Box:
    """Grow a box by `frac` of its size on every side (and to at least min_px square),
    clipped to the frame."""
    x, y, w, h = box
    W, H = size
    w2 = max(w * (1 + 2 * frac), min_px / W)
    h2 = max(h * (1 + 2 * frac), min_px / H)
    cx, cy = x + w / 2, y + h / 2
    x0, y0 = max(0.0, cx - w2 / 2), max(0.0, cy - h2 / 2)
    x1, y1 = min(1.0, cx + w2 / 2), min(1.0, cy + h2 / 2)
    return (x0, y0, max(0.0, x1 - x0), max(0.0, y1 - y0))
