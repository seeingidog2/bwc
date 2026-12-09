"""Content-addressed local storage for originals and derivatives, plus direct-URL download.

Layout under CASEFILE_DATA_DIR/media/:
    originals/<sha[:2]>/<sha><ext>     immutable, never modified after hashing
    audio/<sha>.wav                     16 kHz mono for ASR + sync
    proxies/<sha>.mp4                   720p H.264 for review in the browser (M5)
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote, urlparse

import httpx

CHUNK = 1 << 20


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(CHUNK):
            h.update(chunk)
    return h.hexdigest()


@dataclass(frozen=True)
class MediaStore:
    root: Path  # .../data/media

    def original(self, sha: str, ext: str) -> Path:
        return self.root / "originals" / sha[:2] / f"{sha}{ext.lower()}"

    def audio(self, sha: str) -> Path:
        return self.root / "audio" / f"{sha}.wav"

    def proxy(self, sha: str) -> Path:
        return self.root / "proxies" / f"{sha}.mp4"

    def put(self, src: Path, sha: str, *, move: bool = False) -> Path:
        """Place src at its content address. Copy uses an APFS clone when available (no extra
        disk); the result is made read-only so nothing edits an original in place."""
        dst = self.original(sha, src.suffix)
        if dst.exists():
            return dst
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".part")
        if move:
            shutil.move(src, tmp)
        elif sys.platform == "darwin":
            r = subprocess.run(["cp", "-c", str(src), str(tmp)], capture_output=True, check=False)
            if r.returncode != 0:
                shutil.copy2(src, tmp)
        else:
            shutil.copy2(src, tmp)
        if sha256_file(tmp) != sha:  # paranoia: the source changed while we copied
            tmp.unlink()
            raise OSError(f"{src} changed during copy; try again")
        tmp.replace(dst)
        dst.chmod(0o444)
        return dst


def file_uri(path: Path) -> str:
    return path.resolve().as_uri()


def uri_path(uri: str) -> Path:
    u = urlparse(uri)
    if u.scheme != "file":
        raise ValueError(f"only file:// URIs are stored locally, got {uri!r}")
    return Path(unquote(u.path))


# --- download -----------------------------------------------------------------------------------


class FetchError(RuntimeError):
    pass


def safe_name(name: str) -> str:
    """A bare, harmless filename: no directories, no dotfiles, no control characters."""
    base = Path(name.replace("\\", "/")).name
    base = "".join(ch for ch in base if ch.isprintable() and ch not in '<>:"|?*').strip(" .")
    return base or "download.bin"


def filename_from(resp: httpx.Response, url: str) -> str:
    cd = resp.headers.get("content-disposition", "")
    for part in cd.split(";"):
        k, _, v = part.strip().partition("=")
        if k.lower() == "filename" and v:
            return safe_name(v.strip('"'))
    return safe_name(unquote(urlparse(url).path))


def fetch(
    url: str,
    dest_dir: Path,
    *,
    max_bytes: int,
    timeout_s: float = 60.0,
    client: httpx.Client | None = None,
    progress: Callable[[int], None] | None = None,
) -> Path:
    """Download a *direct file* URL. Refuses HTML pages: share pages (Axon Evidence.com,
    portals) need a human to click through, and v1 deliberately does not scrape them."""
    if urlparse(url).scheme != "https":
        raise FetchError("only https:// URLs are fetched")
    dest_dir.mkdir(parents=True, exist_ok=True)
    own = client is None
    c = client or httpx.Client(
        follow_redirects=True, timeout=timeout_s, headers={"User-Agent": "casefile/0.1"}
    )
    try:
        with c.stream("GET", url) as r:
            if r.status_code != 200:
                raise FetchError(f"HTTP {r.status_code} from {urlparse(url).netloc}")
            ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
            if ctype in ("text/html", "application/xhtml+xml"):
                raise FetchError(
                    "that URL is a web page, not a file (share/portal pages need a human); "
                    "download it in a browser and use `casefile asset add`"
                )
            declared = int(r.headers.get("content-length") or 0)
            if declared > max_bytes:
                raise FetchError(f"file is {declared} bytes, over the {max_bytes} limit")
            name = filename_from(r, str(r.url))
            fd, tmp_name = tempfile.mkstemp(dir=dest_dir, prefix=".fetch-", suffix=".part")
            tmp = Path(tmp_name)
            got = 0
            try:
                with os.fdopen(fd, "wb") as f:
                    for chunk in r.iter_bytes(CHUNK):
                        got += len(chunk)
                        if got > max_bytes:
                            raise FetchError(f"download exceeded the {max_bytes} byte limit")
                        f.write(chunk)
                        if progress:
                            progress(got)
                if declared and got != declared:
                    raise FetchError(f"truncated download: {got} of {declared} bytes")
                final = dest_dir / name
                n = 1
                while final.exists():
                    final = dest_dir / f"{Path(name).stem}-{n}{Path(name).suffix}"
                    n += 1
                tmp.replace(final)
                return final
            except BaseException:
                tmp.unlink(missing_ok=True)
                raise
    except httpx.HTTPError as e:
        raise FetchError(f"download failed: {e}") from e
    finally:
        if own:
            c.close()
