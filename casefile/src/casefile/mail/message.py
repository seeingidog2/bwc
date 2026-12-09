"""Parse RFC 822 messages into a MailMessage: plain text, links, attachments."""

from __future__ import annotations

import hashlib
import io
import re
from dataclasses import dataclass, field
from datetime import datetime
from email import policy
from email.message import EmailMessage
from email.parser import BytesParser
from email.utils import parsedate_to_datetime
from html import unescape
from html.parser import HTMLParser

URL_RE = re.compile(r"https?://[^\s<>\"')\]]+", re.I)
MAX_ATTACHMENT_TEXT = 20_000


@dataclass
class Attachment:
    filename: str
    content_type: str
    data: bytes
    text: str | None = None  # extracted text (PDF / plain)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass
class MailMessage:
    source: str
    message_id: str
    raw: bytes
    thread_id: str | None = None
    from_addr: str | None = None
    to_addr: str | None = None
    subject: str | None = None
    received_at: datetime | None = None
    text: str = ""
    links: list[str] = field(default_factory=list)
    attachments: list[Attachment] = field(default_factory=list)

    @property
    def raw_sha256(self) -> str:
        return hashlib.sha256(self.raw).hexdigest()

    def full_text(self) -> str:
        """Body plus extracted attachment text: what the classifier sees and is checked against."""
        parts = [self.text]
        for a in self.attachments:
            if a.text:
                parts.append(f"\n--- attachment: {a.filename} ---\n{a.text}")
        return "\n".join(parts)


class _HTMLText(HTMLParser):
    BLOCK = frozenset({"p", "div", "br", "tr", "li", "h1", "h2", "h3", "h4", "table", "blockquote"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.out: list[str] = []
        self.links: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in ("script", "style"):
            self._skip += 1
        if tag == "a":
            href = dict(attrs).get("href")
            if href and href.lower().startswith(("http://", "https://")):
                self.links.append(href)
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style"):
            self._skip = max(0, self._skip - 1)
        if tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data: str) -> None:
        if not self._skip:
            self.out.append(data)


def html_to_text(html: str) -> tuple[str, list[str]]:
    p = _HTMLText()
    p.feed(html)
    text = unescape("".join(p.out))
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip(), p.links


def extract_links(text: str) -> list[str]:
    return [u.rstrip(".,;:") for u in URL_RE.findall(text)]


def _dedupe(xs: list[str]) -> list[str]:
    return list(dict.fromkeys(xs))


def _pdf_text(data: bytes) -> str | None:
    try:
        from pypdf import PdfReader

        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        return text[:MAX_ATTACHMENT_TEXT] or None
    except Exception:  # malformed PDFs are common; the human still has the file
        return None


def parse_eml(
    raw: bytes, *, source: str, message_id: str | None = None, thread_id: str | None = None
) -> MailMessage:
    msg: EmailMessage = BytesParser(policy=policy.default).parsebytes(raw)  # type: ignore[assignment]
    plain: list[str] = []
    html_texts: list[str] = []
    links: list[str] = []
    attachments: list[Attachment] = []

    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        disp = part.get_content_disposition()
        decoded = part.get_payload(decode=True)
        payload = decoded if isinstance(decoded, bytes) else b""
        if disp == "attachment" or (disp == "inline" and part.get_filename()):
            att = Attachment(part.get_filename() or "attachment", ctype, payload)
            if ctype == "application/pdf":
                att.text = _pdf_text(payload)
            elif ctype == "text/plain":
                att.text = payload.decode(part.get_content_charset() or "utf-8", "replace")
            attachments.append(att)
            continue
        if ctype == "text/plain":
            plain.append(part.get_content())
        elif ctype == "text/html":
            t, hrefs = html_to_text(part.get_content())
            html_texts.append(t)
            links.extend(hrefs)

    text = "\n\n".join(plain) if plain else "\n\n".join(html_texts)
    links = _dedupe([*links, *extract_links(text)])

    received = None
    if msg["Date"]:
        try:
            received = parsedate_to_datetime(str(msg["Date"]))
        except (TypeError, ValueError):
            received = None

    mid = message_id or str(msg["Message-ID"] or "").strip() or hashlib.sha256(raw).hexdigest()
    return MailMessage(
        source=source,
        message_id=mid,
        thread_id=thread_id,
        raw=raw,
        from_addr=str(msg["From"]) if msg["From"] else None,
        to_addr=str(msg["To"]) if msg["To"] else None,
        subject=str(msg["Subject"]) if msg["Subject"] else None,
        received_at=received,
        text=text.strip(),
        links=links,
        attachments=attachments,
    )


def sender_domain(from_addr: str | None) -> str | None:
    if not from_addr:
        return None
    m = re.search(r"@([A-Za-z0-9.-]+)", from_addr)
    return m.group(1).lower() if m else None
