"""Helpers for mail tests: synthetic emails and a scripted fake LLM."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime
from typing import Any

from casefile.mail.llm import LLMResult

SENT = datetime(2026, 12, 2, 15, 30, tzinfo=UTC)


def make_eml(
    subject: str,
    text: str | None = None,
    *,
    html: str | None = None,
    from_: str = "Records Unit <records@exampleton-pd.invalid>",
    msgid: str = "<m1@exampleton-pd.invalid>",
    date: datetime = SENT,
    attachments: list[tuple[str, str, bytes]] = (),  # type: ignore[assignment]
) -> bytes:
    m = EmailMessage()
    m["From"] = from_
    m["To"] = "records@example.invalid"
    m["Subject"] = subject
    m["Message-ID"] = msgid
    m["Date"] = format_datetime(date)
    if text is not None:
        m.set_content(text)
    if html is not None:
        if text is None:
            m.set_content(html, subtype="html")
        else:
            m.add_alternative(html, subtype="html")
    for name, ctype, data in attachments:
        maintype, subtype = ctype.split("/")
        m.add_attachment(data, maintype=maintype, subtype=subtype, filename=name)
    return bytes(m)


def cls(**kw: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "is_records_correspondence": True,
        "request_id": None,
        "match_confidence": 0.95,
        "new_status": None,
        "status_confidence": 0.95,
        "fee_amount": None,
        "due_date": None,
        "due_reason": None,
        "portal_ref": None,
        "denial_basis": None,
        "download_links": [],
        "items": [],
        "action_needed": None,
        "summary": "test",
        "evidence": [],
    }
    base.update(kw)
    return base


class FakeLLM:
    """Returns scripted JSON; records prompts so tests can inspect them."""

    def __init__(self, respond: dict[str, Any] | Callable[[str], dict[str, Any]]):
        self.respond = respond
        self.prompts: list[str] = []

    def complete_json(self, system: str, user: str, schema: dict, name: str) -> LLMResult:
        self.prompts.append(user)
        data = self.respond(user) if callable(self.respond) else self.respond
        return LLMResult(data=data, model="fake", meta={"model": "fake", "cost": 0})


class BrokenLLM:
    def complete_json(self, *a: Any, **k: Any) -> LLMResult:
        from casefile.mail.llm import LLMError

        raise LLMError("OpenRouter HTTP 503: upstream down")


def tiny_pdf(text: str) -> bytes:
    """A minimal one-page PDF containing `text` (enough for pypdf to extract)."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return bytes(out)
