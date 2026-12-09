"""Where emails come from. Both yield MailMessage and skip ids already stored."""

from __future__ import annotations

import base64
from collections.abc import Iterable, Iterator
from pathlib import Path
from typing import Any, Protocol

from casefile.mail.message import MailMessage, parse_eml

GMAIL_SCOPES = ["https://www.googleapis.com/auth/gmail.readonly"]  # read-only on purpose


class Source(Protocol):
    def fetch(self, known_ids: set[str], limit: int | None = None) -> Iterator[MailMessage]: ...


class EmlSource:
    """.eml files (exported or forwarded mail). Also what the tests use."""

    def __init__(self, paths: Iterable[Path]):
        self.paths: list[Path] = []
        for p in paths:
            self.paths.extend(sorted(p.glob("*.eml")) if p.is_dir() else [p])

    def fetch(self, known_ids: set[str], limit: int | None = None) -> Iterator[MailMessage]:
        n = 0
        for p in self.paths:
            m = parse_eml(p.read_bytes(), source="eml")
            if m.message_id in known_ids:
                continue
            yield m
            n += 1
            if limit and n >= limit:
                return


def gmail_credentials(client_secrets: Path, token_path: Path, *, interactive: bool) -> Any:
    from casefile.google_auth import credentials

    return credentials(client_secrets, token_path, GMAIL_SCOPES, interactive=interactive,
                       api="Gmail API", auth_cmd="casefile inbox auth")  # fmt: skip


class GmailSource:
    """Messages carrying one Gmail label (set a filter to label agency replies)."""

    def __init__(self, service: Any, label: str):
        self.service = service  # googleapiclient Resource; injectable for tests
        self.label = label

    @classmethod
    def connect(cls, client_secrets: Path, token_path: Path, label: str) -> GmailSource:
        from googleapiclient.discovery import build

        creds = gmail_credentials(client_secrets, token_path, interactive=False)
        return cls(build("gmail", "v1", credentials=creds, cache_discovery=False), label)

    def _label_id(self) -> str:
        labels = self.service.users().labels().list(userId="me").execute().get("labels", [])
        for lab in labels:
            if lab["name"] == self.label:
                return lab["id"]
        raise LookupError(f"Gmail label {self.label!r} not found")

    def fetch(self, known_ids: set[str], limit: int | None = None) -> Iterator[MailMessage]:
        users = self.service.users()
        label_id = self._label_id()
        token: str | None = None
        n = 0
        while True:
            resp = (
                users.messages()
                .list(userId="me", labelIds=[label_id], maxResults=100, pageToken=token)
                .execute()
            )
            for ref in resp.get("messages", []):
                if ref["id"] in known_ids:
                    continue
                full = users.messages().get(userId="me", id=ref["id"], format="raw").execute()
                raw = base64.urlsafe_b64decode(full["raw"])
                yield parse_eml(raw, source="gmail", message_id=ref["id"],
                                thread_id=full.get("threadId"))  # fmt: skip
                n += 1
                if limit and n >= limit:
                    return
            token = resp.get("nextPageToken")
            if not token:
                return
