"""Local face and plate detectors (ONNX, run with onnxruntime; nothing leaves the machine).

- Faces: YuNet 2023mar (OpenCV Zoo, MIT). Fixed 640x640 input, so a 1080p frame is seen
  twice: once whole (letterboxed, for close faces) and as 640 px tiles at full resolution
  (for distant ones), merged by NMS.
- Plates: YOLOv9-t 640 end-to-end (ankandrew/open-image-models, MIT). Whole frame plus four
  overlapping half-frame tiles.

Thresholds lean to recall: a false box costs a click, a missed face costs a lot more. A human
reviews every track and watches the file before export anyway.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import cv2
import httpx
import numpy as np

from casefile.redact.track import Det, nms


@dataclass(frozen=True)
class ModelFile:
    name: str
    file: str
    sha256: str
    url: str
    license: str
    bytes: int


FACE_MODEL = ModelFile(
    "yunet-2023mar",
    "face_detection_yunet_2023mar.onnx",
    "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4",
    "https://github.com/opencv/opencv_zoo/raw/main/models/face_detection_yunet/"
    "face_detection_yunet_2023mar.onnx",
    "MIT (OpenCV Zoo)",
    232_589,
)
PLATE_MODEL = ModelFile(
    "yolov9t-640-plates",
    "yolo-v9-t-640-license-plates-end2end.onnx",
    "c3c1026ca7d0585dd88084d68182dd897113712fa734ae1557ca70174440c076",
    "https://github.com/ankandrew/open-image-models/releases/download/assets/"
    "yolo-v9-t-640-license-plates-end2end.onnx",
    "MIT (ankandrew/open-image-models)",
    7_835_770,
)
MODELS = (FACE_MODEL, PLATE_MODEL)


class ModelError(RuntimeError):
    pass


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def model_path(models_dir: Path, m: ModelFile, *, verify: bool = True) -> Path:
    p = models_dir / m.file
    if not p.exists():
        raise ModelError(
            f"{m.name} model missing at {p}: run `casefile redact models --fetch` "
            f"({m.bytes / 1e6:.1f} MB from {m.url.split('/')[2]}, {m.license})"
        )
    if verify and _sha(p) != m.sha256:
        raise ModelError(f"{p} does not match the pinned sha256: delete it and fetch again")
    return p


def fetch(models_dir: Path, m: ModelFile, client: httpx.Client | None = None) -> Path:
    """Download a pinned model; refuses a file whose hash is not the pinned one."""
    models_dir.mkdir(parents=True, exist_ok=True)
    dst = models_dir / m.file
    if dst.exists() and _sha(dst) == m.sha256:
        return dst
    tmp = dst.with_suffix(".part")
    c = client or httpx.Client(follow_redirects=True, timeout=120)
    with c.stream("GET", m.url) as r:
        r.raise_for_status()
        with tmp.open("wb") as f:
            for chunk in r.iter_bytes():
                f.write(chunk)
    if _sha(tmp) != m.sha256:
        tmp.unlink()
        raise ModelError(f"{m.url} did not match the pinned sha256: not installed")
    tmp.replace(dst)
    return dst


class Detector(Protocol):
    kind: str
    name: str

    def __call__(self, frame: np.ndarray) -> list[Det]:
        """Normalized boxes for one BGR frame."""
        ...


def _session(path: Path, coreml: bool):
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.log_severity_level = 3
    prov = (["CoreMLExecutionProvider"] if coreml else []) + ["CPUExecutionProvider"]
    return ort.InferenceSession(str(path), sess_options=opts, providers=prov)


def letterbox(img: np.ndarray, size: int = 640, fill: int = 114) -> tuple[np.ndarray, float]:
    """Scale to fit sizexsize, pad right/bottom. Returns (image, scale)."""
    h, w = img.shape[:2]
    r = min(size / h, size / w)
    nw, nh = round(w * r), round(h * r)
    out = np.full((size, size, 3), fill, np.uint8)
    out[:nh, :nw] = cv2.resize(
        img, (nw, nh), interpolation=cv2.INTER_AREA if r < 1 else cv2.INTER_LINEAR
    )
    return out, r


def tiles(w: int, h: int, size: int, overlap: int) -> list[tuple[int, int]]:
    """Top-left corners of sizexsize tiles covering a wxh frame with ≥ overlap px shared."""

    def axis(n: int) -> list[int]:
        if n <= size:
            return [0]
        step = size - overlap
        xs = list(range(0, n - size, step))
        return [*xs, n - size]

    return [(x, y) for y in axis(h) for x in axis(w)]


class YuNet:
    kind = "face"

    def __init__(self, path: Path, *, threshold: float = 0.5, coreml: bool = True):
        self.s = _session(path, coreml)
        self.out = [o.name for o in self.s.get_outputs()]
        self.thr = threshold
        self.name = f"{FACE_MODEL.name}/tiles640@{threshold}"

    def _run(self, img640: np.ndarray) -> list[tuple[float, float, float, float, float]]:
        x = img640.transpose(2, 0, 1)[None].astype(np.float32)
        o = {
            k: np.asarray(v) for k, v in zip(self.out, self.s.run(None, {"input": x}), strict=True)
        }
        found = []
        for st in (8, 16, 32):
            cols = 640 // st
            sc = np.sqrt(
                np.clip(o[f"cls_{st}"][0, :, 0], 0, 1) * np.clip(o[f"obj_{st}"][0, :, 0], 0, 1)
            )
            bb = o[f"bbox_{st}"][0]
            for i in np.nonzero(sc >= self.thr)[0]:
                r, c = divmod(int(i), cols)
                cx, cy = (c + bb[i, 0]) * st, (r + bb[i, 1]) * st
                w, h = float(np.exp(bb[i, 2]) * st), float(np.exp(bb[i, 3]) * st)
                found.append((float(cx - w / 2), float(cy - h / 2), w, h, float(sc[i])))
        return found

    def __call__(self, frame: np.ndarray) -> list[Det]:
        H, W = frame.shape[:2]
        dets: list[Det] = []
        lb, r = letterbox(frame, fill=0)
        for x, y, w, h, s in self._run(lb):
            dets.append(Det(x / r / W, y / r / H, w / r / W, h / r / H, s))
        if max(W, H) > 640:
            for tx, ty in tiles(W, H, 640, 80):
                tile = frame[ty : ty + 640, tx : tx + 640]
                if tile.shape[:2] != (640, 640):
                    tile, _ = letterbox(tile, fill=0)
                for x, y, w, h, s in self._run(np.ascontiguousarray(tile)):
                    dets.append(Det((x + tx) / W, (y + ty) / H, w / W, h / H, s))
        return _clip(nms(dets))


class YoloPlates:
    kind = "plate"

    def __init__(self, path: Path, *, threshold: float = 0.35):
        # CoreML rejects this graph's empty-result shapes (no plates in frame): CPU only.
        self.s = _session(path, coreml=False)
        self.inp = self.s.get_inputs()[0].name
        self.thr = threshold
        self.name = f"{PLATE_MODEL.name}/halves@{threshold}"

    def _run(self, img: np.ndarray) -> list[tuple[float, float, float, float, float]]:
        lb, r = letterbox(img)
        x = (lb[:, :, ::-1].transpose(2, 0, 1)[None] / 255.0).astype(np.float32)
        out = np.asarray(self.s.run(None, {self.inp: x})[0])
        return [
            (a[1] / r, a[2] / r, (a[3] - a[1]) / r, (a[4] - a[2]) / r, float(a[6]))
            for a in out
            if a[6] >= self.thr
        ]

    def __call__(self, frame: np.ndarray) -> list[Det]:
        H, W = frame.shape[:2]
        dets = [Det(x / W, y / H, w / W, h / H, s) for x, y, w, h, s in self._run(frame)]
        tw, th = W * 3 // 5, H * 3 // 5  # four 60 % tiles: plates at 1.7x the whole-frame scale
        for tx, ty in ((0, 0), (W - tw, 0), (0, H - th), (W - tw, H - th)):
            part = np.ascontiguousarray(frame[ty : ty + th, tx : tx + tw])
            for x, y, w, h, s in self._run(part):
                dets.append(Det((x + tx) / W, (y + ty) / H, w / W, h / H, s))
        return _clip(nms(dets))


def _clip(dets: list[Det]) -> list[Det]:
    out = []
    for d in dets:
        x0, y0 = max(0.0, d.x), max(0.0, d.y)
        x1, y1 = min(1.0, d.x + d.w), min(1.0, d.y + d.h)
        if x1 - x0 > 0.002 and y1 - y0 > 0.002:
            out.append(Det(x0, y0, x1 - x0, y1 - y0, d.score))
    return out
