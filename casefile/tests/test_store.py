"""Content-addressed store and the direct-link downloader (httpx MockTransport, no network)."""

import hashlib

import httpx
import pytest

from casefile.media.ffmpeg import filename_hints
from casefile.media.store import FetchError, MediaStore, fetch, safe_name, sha256_file, uri_path

BODY = b"\x00\x00\x00\x18ftypmp42" + b"x" * 5000


def client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=True)


def test_put_is_content_addressed_and_idempotent(tmp_path):
    src = tmp_path / "clip.MP4"
    src.write_bytes(BODY)
    sha = sha256_file(src)
    assert sha == hashlib.sha256(BODY).hexdigest()
    st = MediaStore(tmp_path / "media")
    dst = st.put(src, sha)
    assert dst == tmp_path / "media" / "originals" / sha[:2] / f"{sha}.mp4"
    assert dst.read_bytes() == BODY and src.exists()
    assert st.put(src, sha) == dst  # second put is a no-op
    moved = tmp_path / "again.mp4"
    moved.write_bytes(BODY)
    st.put(moved, sha, move=True)  # already stored: source left alone
    assert moved.exists()


def test_put_detects_wrong_hash(tmp_path):
    src = tmp_path / "a.bin"
    src.write_bytes(b"abc")
    with pytest.raises(OSError, match="changed during copy"):
        MediaStore(tmp_path / "m").put(src, "0" * 64)
    assert not list((tmp_path / "m").rglob("*.part"))


def test_uri_roundtrip(tmp_path):
    p = tmp_path / "with space.mp4"
    assert uri_path(p.resolve().as_uri()) == p.resolve()
    with pytest.raises(ValueError):
        uri_path("gs://bucket/x.mp4")


def test_fetch_direct_file(tmp_path):
    def h(req: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            content=BODY,
            headers={
                "content-type": "video/mp4",
                "content-disposition": 'attachment; filename="../../Axon Body 3.mp4"',
            },
        )

    got = fetch(
        "https://files.example.invalid/x?sig=1", tmp_path, max_bytes=10**6, client=client(h)
    )
    assert got == tmp_path / "Axon Body 3.mp4" and got.read_bytes() == BODY
    again = fetch("https://files.example.invalid/x", tmp_path, max_bytes=10**6, client=client(h))
    assert again.name == "Axon Body 3-1.mp4"


def test_fetch_refuses_web_pages(tmp_path):
    def h(req):
        return httpx.Response(
            200,
            text="<html>Sign in to Evidence.com</html>",
            headers={"content-type": "text/html; charset=utf-8"},
        )

    with pytest.raises(FetchError, match="web page"):
        fetch("https://agency.evidence.com/share/abc", tmp_path, max_bytes=10**6, client=client(h))
    assert list(tmp_path.iterdir()) == []


def test_fetch_size_limits(tmp_path):
    def big_declared(req):
        return httpx.Response(200, content=BODY, headers={"content-length": "999999999"})

    with pytest.raises(FetchError, match="over the"):
        fetch("https://x.invalid/a", tmp_path, max_bytes=1000, client=client(big_declared))

    def undeclared(req):  # chunked: no content-length to check up front
        return httpx.Response(
            200, content=iter([BODY[:600], BODY[600:]]), headers={"content-type": "video/mp4"}
        )

    with pytest.raises(FetchError, match="exceeded"):
        fetch("https://x.invalid/a", tmp_path, max_bytes=1000, client=client(undeclared))
    assert not any(tmp_path.iterdir())  # partial file removed


def test_fetch_http_errors(tmp_path):
    with pytest.raises(FetchError, match="HTTP 403"):
        fetch(
            "https://x.invalid/a",
            tmp_path,
            max_bytes=10,
            client=client(lambda r: httpx.Response(403)),
        )
    with pytest.raises(FetchError, match="https"):
        fetch("http://x.invalid/a", tmp_path, max_bytes=10)


@pytest.mark.parametrize(
    ("raw", "safe"),
    [
        ("..", "download.bin"),
        ("../../etc/passwd", "passwd"),
        (".bashrc", "bashrc"),
        ("a\\b\\c.mp4", "c.mp4"),
        ('bad<>:"|?*.mp4', "bad.mp4"),
        ("", "download.bin"),
    ],
)
def test_safe_name(raw, safe):
    assert safe_name(raw) == safe


def test_filename_hints():
    h = filename_hints("Axon_Body_3_Video_2026-11-02_2214_X60123456.mp4")
    assert h == {"device_serial": "X60123456", "datetime": "2026-11-02T22:14:00", "vendor": "axon"}
    assert filename_hints("clip.mp4") == {}
