"""Redaction (M8): tracker, box maths, blur, review rules, burn-in through the export."""

import hashlib
import json
import subprocess
from pathlib import Path

import httpx
import numpy as np
import pytest

from casefile.enums import RecordKind
from casefile.export.bundle import build, write
from casefile.media import prep
from casefile.redact import burn, detect, review
from casefile.redact.frames import Geometry, read_frames
from casefile.redact.track import Det, TrackParams, box_at, iou, link, nms, pad
from tests.conftest import NOW, make_request
from tests.exportkit import T0, flag
from tests.mediakit import make_video, needs_ffmpeg

# --- pure maths --------------------------------------------------------------------------------


def d(x, y, w=0.1, h=0.1, s=0.9):
    return Det(x, y, w, h, s)


def test_iou_and_nms_drop_tile_seam_duplicates():
    assert iou((0, 0, 1, 1), (0, 0, 1, 1)) == 1.0
    assert iou((0, 0, 1, 1), (2, 2, 1, 1)) == 0.0
    whole, half, other = d(0.5, 0.5, 0.1, 0.1, 0.9), d(0.5, 0.5, 0.05, 0.1, 0.6), d(0.1, 0.1)
    assert nms([half, whole, other]) == [whole, other]


def test_link_follows_objects_and_splits_on_long_gaps():
    frames = []
    for i in range(10):  # A moves right steadily; B is static; both every 0.1 s
        frames.append((i * 0.1, [d(0.1 + i * 0.01, 0.2), d(0.7, 0.7)], None))
    frames.append((3.0, [d(0.7, 0.7, s=0.5)], None))  # B after a 2.1 s gap: new, weak, lone
    tracks = link(frames, TrackParams(max_gap=1.0, min_hits=3))
    assert [t.hits for t in tracks] == [10, 10]  # the lone weak B is dropped
    a = tracks[0].keyframes(smooth=0)
    assert a[0][1] == pytest.approx(0.1) and a[-1][1] == pytest.approx(0.19)


def test_keyframes_are_plain_floats_for_json():
    import numpy as np

    f32 = np.float32
    (tr,) = link([(0.0, [Det(f32(0.1), f32(0.1), f32(0.1), f32(0.1), f32(0.95))], None)])  # type: ignore[arg-type]  (numpy scalars, as the real models return)
    json.dumps([tr.keyframes(), tr.score_max])  # numpy scalars would raise here


def test_link_keeps_a_strong_single_detection_and_handles_fast_motion():
    frames = [(0.0, [d(0.1, 0.1, s=0.95)], None)]
    assert len(link(frames)) == 1
    # Bodycam swing: the box jumps half its own width with no overlap...
    fast = [(i * 0.1, [d(0.1 + i * 0.09, 0.5)], None) for i in range(5)]
    assert len(link(fast)) == 1  # ...centre-distance fallback keeps one track


def test_merge_joins_fragments_of_one_object():
    # A plate seen in bursts of 2 detections with 3-5 s gaps, drifting slowly; plus a
    # different plate far away during the second gap.
    frames = []
    for start in (0.0, 4.0, 9.0):
        for i in range(2):
            frames.append((start + i * 0.33, [d(0.5 + start * 0.005, 0.5, 0.03, 0.02)], None))
    frames.append((6.0, [d(0.1, 0.1, 0.03, 0.02, s=0.5)], None))
    frames.sort(key=lambda f: f[0])
    loose = link(frames, TrackParams(max_gap=2.0, min_hits=2))
    assert len(loose) == 3  # three fragments (the lone far one is dropped)
    merged = link(frames, TrackParams(max_gap=2.0, min_hits=2, merge_gap=8.0))
    assert [t.hits for t in merged] == [6]  # one review item; the far plate stays apart
    assert link(frames, TrackParams(max_gap=2.0, min_hits=2, merge_gap=3.0))[0].hits == 2


def test_box_at_interpolates_and_holds():
    keys = [[1.0, 0.1, 0.1, 0.2, 0.2], [2.0, 0.3, 0.1, 0.2, 0.2]]
    assert box_at(keys, 1.5) == pytest.approx((0.2, 0.1, 0.2, 0.2))
    assert box_at(keys, 0.8, hold=0.3) == pytest.approx((0.1, 0.1, 0.2, 0.2))
    assert box_at(keys, 0.6, hold=0.3) is None
    assert box_at(keys, 2.29, hold=0.3) == pytest.approx((0.3, 0.1, 0.2, 0.2))


def test_pad_grows_clips_and_has_a_minimum():
    assert pad((0.4, 0.4, 0.2, 0.2), 0.5) == pytest.approx((0.3, 0.3, 0.4, 0.4))
    assert pad((0.0, 0.0, 0.2, 0.2), 0.5) == pytest.approx((0.0, 0.0, 0.3, 0.3))
    _, _, w, h = pad((0.5, 0.5, 0.001, 0.001), 0.0, 28, (1000, 1000))
    assert w == pytest.approx(0.028) and h == pytest.approx(0.028)


def test_tiles_cover_the_frame():
    ts = detect.tiles(1920, 1080, 640, 80)
    assert (0, 0) in ts and (1280, 440) in ts
    covered = np.zeros((1080, 1920), bool)
    for x, y in ts:
        covered[y : y + 640, x : x + 640] = True
    assert covered.all()
    assert detect.tiles(600, 400, 640, 80) == [(0, 0)]


def test_geometry_matches_mezzanine_scaling():
    assert Geometry.for_source(1920, 1080) == Geometry(1920, 1080)
    assert Geometry.for_source(3840, 2160) == Geometry(1920, 1080)
    assert Geometry.for_source(1440, 1080) == Geometry(1440, 1080)
    assert Geometry.for_source(161, 121) == Geometry(160, 120)


# --- blur --------------------------------------------------------------------------------------


def checker(h=200, w=300, sq=4):
    yy, xx = np.mgrid[0:h, 0:w]
    return np.repeat((((yy // sq) + (xx // sq)) % 2 * 255).astype(np.uint8)[..., None], 3, axis=2)


@pytest.mark.parametrize("kind", ["face", "plate"])
def test_blur_destroys_detail_inside_and_leaves_outside(kind):
    f = checker()
    orig = f.copy()
    tr = burn.BlurTrack(kind, ((0.0, 0.4, 0.4, 0.2, 0.2),), 0.0)
    assert burn.apply(f, 0.0, [tr]) == 1
    cy, cx = 100, 150  # box centre
    assert f[cy - 10 : cy + 10, cx - 10 : cx + 10].std() < 20  # checkerboard std is ~127
    assert np.array_equal(f[:20, :20], orig[:20, :20])
    assert burn.apply(f, 5.0, [tr]) == 0  # outside the track


def test_blur_of_a_huge_box_is_fast():
    import time

    f = np.random.default_rng(0).integers(0, 255, (1620, 1920), np.uint8)  # 1080p yuv420p
    tr = burn.BlurTrack("face", ((0.0, 0.25, 0.15, 0.34, 0.73),), 0.0)  # seen live
    t = time.perf_counter()
    burn.apply_yuv(f, 0.0, [tr], 1920, 1080)
    assert time.perf_counter() - t < 0.25  # was ~2 s with a size-proportional full-res sigma


def test_blur_digest_tracks_content():
    a = burn.BlurTrack("face", ((0.0, 0.1, 0.1, 0.1, 0.1),), 0.3)
    b = burn.BlurTrack("face", ((0.0, 0.1, 0.1, 0.1, 0.11),), 0.3)
    assert burn.digest([a]) != burn.digest([b]) and burn.digest([a, b]) == burn.digest([b, a])


# --- models ------------------------------------------------------------------------------------


def test_model_missing_and_fetch_is_pinned(tmp_path):
    body = b"onnx-bytes"
    m = detect.ModelFile(
        "x", "x.onnx", hashlib.sha256(body).hexdigest(), "https://e.x/x.onnx", "MIT", 10
    )
    with pytest.raises(detect.ModelError, match="redact models --fetch"):
        detect.model_path(tmp_path, m)
    ok = httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(200, content=body)))
    assert detect.fetch(tmp_path, m, ok).read_bytes() == body
    assert detect.model_path(tmp_path, m).exists()
    bad = httpx.Client(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, content=b"evil"))
    )
    m2 = detect.ModelFile("y", "y.onnx", m.sha256, m.url, "MIT", 10)
    with pytest.raises(detect.ModelError, match="did not match"):
        detect.fetch(tmp_path, m2, bad)
    assert not (tmp_path / "y.onnx").exists() and not (tmp_path / "y.part").exists()


MODELS = Path(__file__).resolve().parents[1] / "data" / "models"


@pytest.mark.skipif(
    not (MODELS / detect.FACE_MODEL.file).exists(),
    reason="models not fetched (casefile redact models --fetch)",
)
def test_real_detectors_run_on_a_blank_frame():
    frame = np.zeros((1080, 1920, 3), np.uint8)
    face = detect.YuNet(detect.model_path(MODELS, detect.FACE_MODEL), coreml=False)
    plate = detect.YoloPlates(detect.model_path(MODELS, detect.PLATE_MODEL))
    assert face(frame) == [] and plate(frame) == []


# --- review rules (DB) -------------------------------------------------------------------------


class FakeFaces:
    """A 'face' at a fixed spot from 1.0 s to 2.0 s."""

    kind, name = "face", "fake-faces"

    def __call__(self, frame):
        self.t = getattr(self, "t", -1) + 1
        return [Det(0.4, 0.4, 0.2, 0.2, 0.9)] if 10 <= self.t <= 20 else []


@pytest.fixture
def video_asset(session, case, settings, tmp_path):
    sr = 48000
    t = np.arange(sr * 4) / sr
    src = make_video(tmp_path / "v.mp4", 0.5 * np.sin(2 * np.pi * 300 * t), sr)
    return prep.add_asset(session, case, src, RecordKind.BWC, settings).asset


@needs_ffmpeg
def test_detect_decide_and_sign_off(session, video_asset, settings):
    a = video_asset
    assert review.blockers(session, a)[0].endswith(f"(casefile redact detect {a.id})")
    (tr,) = review.detect(session, a, prep.original_path(a), [FakeFaces()], settings, by="t")
    assert (tr.t_start, tr.t_end, tr.status, tr.hits) == (1.0, 2.0, "pending", 11)
    assert tr.thumb and Path(tr.thumb).exists()
    assert (review.run_info(a) or {}).get("tracks") == 1
    msgs = " | ".join(review.blockers(session, a))
    assert "1 redaction tracks to review" in msgs and "not signed off" in msgs
    with pytest.raises(review.RedactError, match="still undecided"):
        review.sign_off(session, a, by="t", now=NOW)

    review.decide(tr, "blur", by="ed", now=NOW)
    review.sign_off(session, a, by="ed", now=NOW, note="ok")
    assert review.blockers(session, a) == []
    # Any change after the sign-off makes it stale.
    m = review.add_manual(session, a, "plate", 3.0, (0.1, 0.1, 0.1, 0.05), by="ed", now=NOW)
    assert m.status == "blur" and m.hold_s == review.MANUAL_HOLD
    assert review.state(session, a).stale
    assert any("changed since the sign-off" in b for b in review.blockers(session, a))
    review.add_manual(session, a, "plate", 3.5, (0.2, 0.1, 0.1, 0.05), by="ed", now=NOW, track=m)
    assert [k[0] for k in m.boxes] == [3.0, 3.5]
    with pytest.raises(review.RedactError, match="too small"):
        review.add_manual(session, a, "face", 1.0, (0.1, 0.1, 0.001, 0.1), by="ed", now=NOW)

    # Re-running would throw the decision away: refused unless asked.
    with pytest.raises(review.RedactError, match="already have decisions"):
        review.detect(session, a, prep.original_path(a), [FakeFaces()], settings, by="t")
    rows = review.detect(
        session, a, prep.original_path(a), [FakeFaces()], settings, by="t", replace=True
    )
    assert [r.status for r in rows] == ["pending"]
    assert [t.source for t in review.tracks(session, a)].count("manual") == 1  # kept


@needs_ffmpeg
def test_retrack_uses_saved_detections(session, video_asset, settings, monkeypatch):
    a = video_asset
    review.detect(session, a, prep.original_path(a), [FakeFaces()], settings, by="t")
    assert review.raw_path(settings, a).exists()
    scanned_at = (review.run_info(a) or {}).get("at")

    def no_scan(*_a, **_k):
        raise AssertionError("retrack must not decode the whole file")

    monkeypatch.setattr(review, "read_frames", no_scan)
    strict = review.RunParams(face=TrackParams(min_hits=50, strong=0.99))
    assert review.retrack(session, a, prep.original_path(a), settings, by="t", params=strict) == []
    (tr,) = review.retrack(session, a, prep.original_path(a), settings, by="t")
    assert tr.hits == 11 and tr.thumb and Path(tr.thumb).exists()
    assert (review.run_info(a) or {}).get("at") == scanned_at  # still the same scan


@needs_ffmpeg
def test_trim_and_cli(run, session, video_asset, settings):
    a = video_asset
    (tr,) = review.detect(session, a, prep.original_path(a), [FakeFaces()], settings, by="t")
    review.trim(tr, 1.2, 1.5)
    assert (tr.t_start, tr.t_end) == (1.2, 1.5)
    with pytest.raises(review.RedactError, match="no boxes left"):
        review.trim(tr, 3, 4)
    run("redact", "decide", f"R-{tr.id}", "keep", "--note", "officer")
    assert tr.status == "keep" and tr.note == "officer"
    run("redact", "signoff", str(a.id))
    out = run("redact", "list", str(a.id)).output
    assert f"R-{tr.id}" in out and "1 keep" in out and "signed off" in out


# --- burn-in through the export ----------------------------------------------------------------


@needs_ffmpeg
def test_export_burns_blur_and_keeps_mutes(session, case, agency, settings, video_asset, tmp_path):
    a = video_asset
    a.recorded_at = T0
    case.incident_t0, case.timezone, case.incident_type = T0, "UTC", "Test"
    case.city, case.county, case.lat, case.lon = "X", "Y", 1.0, 2.0
    make_request(session, case, agency)
    flag(session, a, "profanity", 1.0, 1.5)
    (tr,) = review.detect(session, a, prep.original_path(a), [FakeFaces()], settings, by="t")
    review.decide(tr, "blur", by="ed", now=NOW)
    review.sign_off(session, a, by="ed", now=NOW)
    out = write(build(session, case), tmp_path / "b", settings, operator="t")
    man = json.loads((out / "manifest.json").read_text())
    (src,) = man["sources"]
    assert src["redaction"]["blur_tracks"] == [tr.id] and src["redaction"]["recipe"] == burn.RECIPE
    mp4 = out / src["file"]

    g = Geometry(160, 120)
    frames = dict(read_frames(mp4, a0=0.0, fps=30, g=g))
    orig = dict(read_frames(prep.original_path(a), a0=0.0, fps=30, g=g))

    def region(f):
        return f[50:70, 66:94].astype(float)

    inside = frames[1.5]
    assert region(inside).std() < 0.5 * region(orig[1.5]).std()  # blurred
    assert np.abs(frames[3.0].astype(float) - orig[3.0]).mean() < 6  # after the track: untouched

    # audio still there, and the mute still applied
    def rms(t0, t1):
        p = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                str(t0),
                "-to",
                str(t1),
                "-i",
                str(mp4),
                "-f",
                "f32le",
                "-ac",
                "1",
                "-",
            ],
            capture_output=True,
            check=True,
        )
        x = np.frombuffer(p.stdout, np.float32)
        return float(np.sqrt((x**2).mean()))

    assert rms(1.1, 1.4) < 1e-3 < rms(2.5, 3.0)

    # Undo the blur: a different cache key, a plain re-encode, the old file removed.
    review.decide(tr, "keep", by="ed", now=NOW)
    review.sign_off(session, a, by="ed", now=NOW)
    man2 = json.loads(
        (write(build(session, case), out, settings, operator="t") / "manifest.json").read_text()
    )
    assert man2["sources"][0]["redaction"]["blur_tracks"] == []
    assert man2["sources"][0]["file_sha256"] != src["file_sha256"]


@needs_ffmpeg
def test_prune_lists_then_deletes_unused_cache(
    run, session, case, agency, settings, video_asset, tmp_path
):
    from casefile.export.bundle import cache_dir

    a = video_asset
    a.recorded_at = T0
    case.incident_t0, case.timezone, case.incident_type = T0, "UTC", "Test"
    case.city, case.county, case.lat, case.lon = "X", "Y", 1.0, 2.0
    make_request(session, case, agency)
    (tr,) = review.detect(session, a, prep.original_path(a), [FakeFaces()], settings, by="t")
    review.decide(tr, "blur", by="ed", now=NOW)
    review.sign_off(session, a, by="ed", now=NOW)
    write(build(session, case), tmp_path / "b", settings, operator="t")
    review.decide(tr, "false", by="ed", now=NOW)
    review.sign_off(session, a, by="ed", now=NOW)
    write(build(session, case), tmp_path / "b", settings, operator="t")

    def media():
        return sorted(f.name for f in cache_dir(settings).glob("*.mp4"))

    assert len(media()) == 2
    assert "1 cached files" in run("export", "prune").output
    assert len(media()) == 2  # listing deletes nothing
    run("export", "prune", "--delete")
    (left,) = media()
    assert {f.name for f in cache_dir(settings).iterdir()} <= {left, left + ".sha256"}
    placed = tmp_path / "b" / "media" / f"bwc-{a.id}.mp4"
    assert placed.stat().st_size == (cache_dir(settings) / left).stat().st_size
