"""Captions and mute windows from word timings and human-confirmed flags (pure functions).

- Profanity: the word stays in the caption text and gets a muted character range (the
  overlay draws a flat line), and its time window is silenced in the media.
- PII (names, addresses, phones, plates): the words are *replaced* in the text by a
  placeholder such as "[name]" (muted too), so the real value never reaches the case file.
- Only confirmed flags count. Suggested flags block the export; rejected ones are ignored.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any

from casefile.enums import FlagKind

PLACEHOLDER = {
    FlagKind.PII_NAME: "[name]",
    FlagKind.PII_ADDRESS: "[address]",
    FlagKind.PII_PHONE: "[phone]",
    FlagKind.PII_PLATE: "[plate]",
    FlagKind.PII_OTHER: "[redacted]",
}
AUDIO_KINDS = {FlagKind.PROFANITY, *PLACEHOLDER}  # FACE is visual: M8
MERGE_GAP_S = 0.05


@dataclass(frozen=True)
class FlagWindow:
    """A confirmed flag. t0/t1 is the padded window that gets silenced; core is the unpadded
    detector hit (payload["raw"]) used to find the words in the caption, so the padding does
    not swallow short neighbouring words. Manual regions have no core: the window is it."""

    id: int
    kind: str
    t0: float
    t1: float
    core: tuple[float, float] | None = None

    @property
    def c0(self) -> float:
        return self.core[0] if self.core else self.t0

    @property
    def c1(self) -> float:
        return self.core[1] if self.core else self.t1

    @property
    def pii(self) -> bool:
        return self.kind != FlagKind.PROFANITY


@dataclass
class Caption:
    text: str
    muted: list[tuple[int, int]] = field(default_factory=list)
    hit: set[int] = field(default_factory=set)  # flag ids that landed on a word


def locate_words(
    text: str, words: Sequence[dict[str, Any]]
) -> list[tuple[int, int, dict[str, Any]]]:
    """Character span of each word in `text`, searched left to right. Words Whisper returned
    that are not found verbatim (rare punctuation differences) are skipped."""
    spans: list[tuple[int, int, dict[str, Any]]] = []
    cur = 0
    for w in words:
        tok = str(w.get("w", "")).strip()
        if not tok:
            continue
        i = text.find(tok, cur)
        if i < 0:
            continue
        spans.append((i, i + len(tok), w))
        cur = i + len(tok)
    return spans


def _covers(f: FlagWindow, start: float, end: float) -> bool:
    """The flag's core covers the word if it overlaps at least half of it (or contains it,
    for zero-length words)."""
    dur = end - start
    if dur <= 0:
        return f.c0 <= start <= f.c1
    overlap = min(end, f.c1) - max(start, f.c0)
    return overlap >= 0.5 * dur


def caption(text: str, words: Sequence[dict[str, Any]], flags: Sequence[FlagWindow]) -> Caption:
    text = text.strip()
    spans = locate_words(text, words)
    out: list[str] = []
    muted: list[tuple[int, int]] = []
    hit: set[int] = set()
    pos = 0  # in the source text
    n = 0  # length of `out` so far
    i = 0
    while i < len(spans):
        a, b, w = spans[i]
        try:
            ws, we = float(w["start"]), float(w["end"])
        except (KeyError, TypeError, ValueError):
            i += 1
            continue
        covering = [f for f in flags if _covers(f, ws, we)]
        if not covering:
            i += 1
            continue
        hit.update(f.id for f in covering)
        pii = next((f for f in covering if f.pii), None)
        if pii is None:  # profanity: keep the word, mute its characters
            out.append(text[pos:a])
            n += a - pos
            muted.append((n, n + (b - a)))
            out.append(text[a:b])
            n += b - a
            pos = b
            i += 1
            continue
        # PII: swallow this word and following words covered by the same flag.
        j = i
        while j + 1 < len(spans):
            _, _, nw = spans[j + 1]
            try:
                ns, ne = float(nw["start"]), float(nw["end"])
            except (KeyError, TypeError, ValueError):
                break
            if not _covers(pii, ns, ne):
                break
            j += 1
        end = spans[j][1]
        # Keep trailing punctuation that is part of the last token ("Reyes," → "[name],").
        tail = re.search(r"[.,!?;:]+$", text[a:end])
        cut_end = end - (len(tail.group()) if tail else 0)
        out.append(text[pos:a])
        n += a - pos
        ph = PLACEHOLDER.get(FlagKind(pii.kind), "[redacted]")
        muted.append((n, n + len(ph)))
        out.append(ph)
        n += len(ph)
        pos = cut_end
        i = j + 1
    out.append(text[pos:])
    return Caption("".join(out), _merge_ranges(muted), hit)


def _merge_ranges(rs: list[tuple[int, int]]) -> list[tuple[int, int]]:
    merged: list[tuple[int, int]] = []
    for a, b in sorted(rs):
        if merged and a <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return merged


@dataclass(frozen=True)
class MuteWindow:
    t0: float
    t1: float
    kind: str  # "language" | "pii" (case-file vocabulary)


def mute_windows(flags: Iterable[FlagWindow], gap: float = MERGE_GAP_S) -> list[MuteWindow]:
    """Merge overlapping or nearly touching flag windows; a window is "pii" if any part is."""
    out: list[MuteWindow] = []
    for f in sorted(flags, key=lambda f: (f.t0, f.t1)):
        kind = "pii" if f.pii else "language"
        if out and f.t0 <= out[-1].t1 + gap:
            last = out[-1]
            out[-1] = MuteWindow(
                last.t0, max(last.t1, f.t1), "pii" if "pii" in (last.kind, kind) else "language"
            )
        else:
            out.append(MuteWindow(f.t0, f.t1, kind))
    return out


def name_tokens(name: str, ignore: frozenset[str] = frozenset()) -> list[str]:
    """Parts of a real name worth searching for (3+ letters, not a role word)."""
    return [t for t in re.findall(r"[A-Za-z][A-Za-z'\-]{2,}", name) if t.lower() not in ignore]


def find_names(text: str, tokens: Iterable[str]) -> list[str]:
    """Name tokens that appear in text as whole words, matched case-sensitively as written
    (title case), so "will" in a sentence does not match a person called Will."""
    return [t for t in tokens if re.search(rf"(?<![\w-]){re.escape(t)}(?![\w-])", text)]
