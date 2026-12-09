"""PII and profanity detectors over word-timed transcripts. Pure functions, no DB.

Every hit is only a *suggestion*: `prep.apply_flags` stores it as a `suggested` flag that a
human confirms or rejects. Detectors favour recall over precision; a false positive costs one
click, while a missed name or plate costs a takedown.

Pipeline: segments → token stream (each token has char span + time) → detectors produce
Hits (char- or token-anchored) → hits of the same kind that overlap in time are merged.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from casefile.enums import FlagKind, PersonRole

# --- token stream ---------------------------------------------------------------------------


@dataclass(frozen=True)
class SegIn:
    """A transcript segment as detectors see it (built from TranscriptSegment rows)."""

    id: int | None
    start: float
    end: float
    text: str
    words: Sequence[dict[str, Any]] = ()  # [{"w", "start", "end"}]


@dataclass(frozen=True)
class Tok:
    text: str
    norm: str
    start: float
    end: float
    c0: int
    c1: int
    seg: int  # index into the segment list
    approx: bool = False  # timing interpolated (segment had no word timestamps)


def normalize(word: str) -> str:
    """Lowercase, strip accents and surrounding punctuation; keep inner '*' and digits."""
    w = unicodedata.normalize("NFKD", word)
    w = "".join(ch for ch in w if not unicodedata.combining(ch)).lower()
    w = w.replace("\u2019", "'").replace("'", "")
    return re.sub(r"^[^\w*]+|[^\w*]+$", "", w)


@dataclass
class Doc:
    text: str
    toks: list[Tok]
    segs: list[SegIn]

    def toks_in(self, c0: int, c1: int) -> list[int]:
        return [i for i, t in enumerate(self.toks) if t.c0 < c1 and t.c1 > c0]


def build_doc(segs: Sequence[SegIn]) -> Doc:
    parts: list[str] = []
    toks: list[Tok] = []
    pos = 0

    def add(s: str) -> int:
        nonlocal pos
        parts.append(s)
        start = pos
        pos += len(s)
        return start

    for si, seg in enumerate(segs):
        if si:
            add("\n")
        words = [
            (str(w["w"]), float(w["start"]), float(w["end"]), False)
            for w in seg.words
            if str(w["w"]).strip()
        ]
        if not words:  # no word timing: spread the segment evenly across its words
            raw = seg.text.split()
            span = (seg.end - seg.start) / max(1, len(raw))
            words = [
                (w, seg.start + i * span, seg.start + (i + 1) * span, True)
                for i, w in enumerate(raw)
            ]
        for wi, (w, t0, t1, approx) in enumerate(words):
            text = w.strip()
            if wi and not _glues(parts[-1], text):
                add(" ")
            c0 = add(text)
            toks.append(Tok(text, normalize(text), t0, t1, c0, c0 + len(text), si, approx))
    return Doc("".join(parts), toks, list(segs))


def _glues(prev: str, tok: str) -> bool:
    """Whisper splits "813-555-0142" into "813" "-555" "-0142": rejoin without spaces so the
    regexes see what was said. Same for tokens that are only trailing punctuation."""
    if tok[:1] in ".,!?%)" and not tok[:1].isalnum():
        return True
    return tok[:1] == "-" and prev[-1:].isdigit() and tok[1:2].isdigit()


# --- hits ------------------------------------------------------------------------------------


@dataclass
class Hit:
    kind: FlagKind
    detector: str
    toks: list[int]  # token indices (contiguous run)
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Suggestion:
    """A merged, time-placed hit, ready to become a Flag."""

    kind: FlagKind
    t_start: float
    t_end: float
    text: str
    detectors: list[str]
    segment_ids: list[int]
    context: str
    approx_timing: bool
    extra: dict[str, Any] = field(default_factory=dict)


# --- profanity --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Wordlist:
    name: str
    entries: tuple[tuple[str, ...], ...]  # each entry: tuple of token patterns

    @staticmethod
    def parse(text: str, name: str) -> Wordlist:
        entries = []
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if line:
                entries.append(tuple(normalize_pattern(p) for p in line.split()))
        return Wordlist(name, tuple(entries))

    @staticmethod
    def load(path: str | Path | None) -> Wordlist:
        if path:
            p = Path(path)
            return Wordlist.parse(p.read_text(), f"wordlist:{p.stem}")
        text = resources.files("casefile.data").joinpath("profanity_en.txt").read_text()
        return Wordlist.parse(text, "wordlist:profanity_en")


def normalize_pattern(p: str) -> str:
    lead, trail = p.startswith("*"), p.endswith("*") and len(p) > 1
    core = normalize(p.strip("*"))
    return ("*" if lead else "") + core + ("*" if trail else "")


def token_matches(pattern: str, tok: str) -> bool:
    if not tok:
        return False
    lead, trail = pattern.startswith("*"), pattern.endswith("*")
    core = pattern.strip("*")
    if lead and trail:
        return core in tok
    if trail:
        return tok.startswith(core)
    if lead:
        return tok.endswith(core)
    return tok == core


CENSORED = re.compile(r"^[a-z]+\*+[a-z*]*$|^\*{3,}$")  # f***, s**t, mother****, ****


def detect_profanity(doc: Doc, wl: Wordlist) -> list[Hit]:
    hits: list[Hit] = []
    toks = doc.toks
    for i, t in enumerate(toks):
        if CENSORED.match(t.norm):
            hits.append(Hit(FlagKind.PROFANITY, "censored", [i], {"censored": True}))
            continue
        for entry in wl.entries:
            n = len(entry)
            if i + n > len(toks):
                continue
            if all(token_matches(p, toks[i + k].norm) for k, p in enumerate(entry)):
                hits.append(
                    Hit(
                        FlagKind.PROFANITY,
                        wl.name,
                        list(range(i, i + n)),
                        {"entry": " ".join(entry)},
                    )
                )
                break
    return hits


# --- names from the case ---------------------------------------------------------------------

NAME_STOP = {"jr", "sr", "ii", "iii", "iv", "de", "la", "del", "van", "von", "da", "le"}


@dataclass(frozen=True)
class KnownPerson:
    name: str
    role: str


def name_parts(name: str) -> list[str]:
    return [p for p in (normalize(x) for x in name.split()) if len(p) >= 3 and p not in NAME_STOP]


def detect_names(doc: Doc, people: Iterable[KnownPerson]) -> list[Hit]:
    """Full name runs first, then any single first/last name token."""
    hits: list[Hit] = []
    toks = doc.toks
    taken: set[int] = set()
    people = list(people)
    for p in people:
        parts = name_parts(p.name)
        n = len(parts)
        if n < 2:
            continue
        for i in range(len(toks) - n + 1):
            if all(toks[i + k].norm == parts[k] for k in range(n)):
                idx = list(range(i, i + n))
                hits.append(Hit(FlagKind.PII_NAME, "names:case", idx, {"role": p.role}))
                taken.update(idx)
    for p in people:
        parts = set(name_parts(p.name))
        for i, t in enumerate(toks):
            if i not in taken and t.norm in parts:
                hits.append(Hit(FlagKind.PII_NAME, "names:case", [i], {"role": p.role}))
                taken.add(i)
    return hits


# --- regex detectors over the document text -------------------------------------------------

STREET = (
    r"street|st|avenue|ave|road|rd|drive|dr|lane|ln|court|ct|boulevard|blvd|way|circle|"
    r"cir|place|pl|terrace|ter|highway|hwy|parkway|pkwy|trail|trl|loop|run|path|square"
)

REGEXES: list[tuple[FlagKind, str, re.Pattern[str]]] = [
    (FlagKind.PII_OTHER, "regex:ssn", re.compile(r"(?<![\d-])\d{3}-\d{2}-\d{4}(?![\d-])")),
    (
        FlagKind.PII_PHONE,
        "regex:phone",
        re.compile(
            r"(?<![\d-])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])?\d{3}[\s.-]\d{4}(?![\d-])"
        ),
    ),
    (
        FlagKind.PII_ADDRESS,
        "regex:address",
        re.compile(
            rf"\b\d{{1,6}}(?:\s+[NSEW]\.?)?(?:\s+[A-Za-z0-9']+){{1,4}}?\s+(?:{STREET})\b\.?", re.I
        ),
    ),
    (
        FlagKind.PII_ADDRESS,
        "regex:unit",  # not "unit": on police radio that is a call sign
        re.compile(r"\b(?:apartment|apt\.?|lot|suite)\s*(?:number\s*|#\s*)?\d+[a-z]?\b", re.I),
    ),
    (
        FlagKind.PII_PLATE,
        "regex:plate",
        # A token mixing letters and digits (ABC1234, 1ABC234) or "ABC 1234".
        re.compile(r"\b(?=[A-Z0-9]*\d)(?=[A-Z0-9]*[A-Z])[A-Z0-9]{5,8}\b|\b[A-Z]{3}[\s-]\d{3,4}\b"),
    ),
    (
        FlagKind.PII_OTHER,
        "regex:dl",
        re.compile(r"\b[A-Z]\d{3}[\s-]?\d{3}[\s-]?\d{2}[\s-]?\d{3}[\s-]?\d\b"),  # FL DL format
    ),
]


# "18 USC 111", "Title 49 CFR 392" look like "ABC 123" plates.
LEGAL_CODES = {"USC", "CFR", "FSS", "ARS", "RCW", "ORS", "NRS", "MCL", "ILCS", "TCA", "OCGA"}
_LEGAL_BEFORE = re.compile(r"(?:\btitle\s+\d+|\bsection|\bsec\.|§)\s*$", re.I)


def _is_citation(doc: Doc, m: re.Match[str]) -> bool:
    letters = re.sub(r"[^A-Z]", "", m.group(0))
    before = doc.text[max(0, m.start() - 16) : m.start()]
    return letters in LEGAL_CODES or bool(_LEGAL_BEFORE.search(before))


def detect_regex(doc: Doc) -> list[Hit]:
    hits: list[Hit] = []
    for kind, name, rx in REGEXES:
        for m in rx.finditer(doc.text):
            if kind == FlagKind.PII_PLATE and _is_citation(doc, m):
                continue
            idx = doc.toks_in(m.start(), m.end())
            if idx:
                hits.append(Hit(kind, name, idx, {"match": m.group(0)}))
    return hits


# --- spoken patterns ---------------------------------------------------------------------------

DIGIT_WORDS = {"zero", "oh", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"}
PHONETIC = {
    # NATO
    "alpha",
    "alfa",
    "bravo",
    "charlie",
    "delta",
    "echo",
    "foxtrot",
    "golf",
    "hotel",
    "india",
    "juliet",
    "juliett",
    "kilo",
    "lima",
    "mike",
    "november",
    "oscar",
    "papa",
    "quebec",
    "romeo",
    "sierra",
    "tango",
    "uniform",
    "victor",
    "whiskey",
    "xray",
    "yankee",
    "zulu",
    # APCO (still common on US police radio)
    "adam",
    "boy",
    "charles",
    "david",
    "edward",
    "frank",
    "george",
    "henry",
    "ida",
    "john",
    "king",
    "lincoln",
    "mary",
    "nora",
    "ocean",
    "paul",
    "queen",
    "robert",
    "sam",
    "tom",
    "union",
    "william",
    "young",
    "zebra",
}


def _digits_in(norm: str) -> int:
    if norm in DIGIT_WORDS:
        return 1
    return len(norm) if norm.isdigit() else 0


def detect_spoken(doc: Doc) -> list[Hit]:
    """Runs of spoken digits (phone/DL/SSN read aloud) and phonetic-alphabet spelling
    (plates, names spelled for dispatch). Runs never cross a segment boundary."""
    hits: list[Hit] = []
    toks = doc.toks
    i = 0
    while i < len(toks):
        j, digits, phon = i, 0, 0
        while j < len(toks) and toks[j].seg == toks[i].seg:
            d = _digits_in(toks[j].norm)
            is_phon = toks[j].norm in PHONETIC
            single = len(toks[j].norm) == 1 and toks[j].norm.isalpha()
            if not (d or is_phon or single):
                break
            digits += d
            phon += is_phon
            j += 1
        if j > i:
            run = list(range(i, j))
            if phon >= 3 or (phon >= 2 and digits >= 2):
                hits.append(Hit(FlagKind.PII_PLATE, "pattern:phonetic", run))
            elif digits >= 7:
                hits.append(Hit(FlagKind.PII_OTHER, "pattern:digits", run, {"digits": digits}))
            i = j
        else:
            i += 1
    return hits


# (kind, detector, trigger, window override). A trigger that is a question ("Date of birth?")
# is usually answered by the other person in the next segment; detect_context allows that.
CONTEXT_TRIGGERS: list[tuple[FlagKind, str, re.Pattern[str], int | None]] = [
    (
        FlagKind.PII_OTHER,
        "context:dob",
        re.compile(r"\b(?:date of birth|birth ?date|birthday|born on|d\.?\s?o\.?\s?b\b\.?)", re.I),
        None,
    ),
    (
        FlagKind.PII_OTHER,
        "context:ssn",
        re.compile(r"\bsocial(?: security)?(?: number)?\b", re.I),
        12,
    ),
    (
        FlagKind.PII_OTHER,
        "context:license",
        re.compile(r"\b(?:driver'?s )?licen[cs]e(?: number)?\b|\bD\.?L\.? number\b", re.I),
        12,
    ),
    (
        FlagKind.PII_PHONE,
        "context:phone",
        re.compile(r"\b(?:phone|cell|telephone) number\b|\bnumber is\b", re.I),
        12,
    ),
    (
        FlagKind.PII_ADDRESS,
        "context:address",
        re.compile(r"\b(?:home )?address\b|\bwhere do you live\b|\bI live (?:at|on)\b", re.I),
        None,
    ),
    (FlagKind.PII_PLATE, "context:plate", re.compile(r"\b(?:tag|plate)(?: number)?\b", re.I), None),
    (
        FlagKind.PII_NAME,
        "context:name",
        re.compile(
            r"\bwhat(?:'s| is) your (?:full |last |first )?name\b|\b(?:my|his|her) name is\b"
            r"|\bwho are you\b",
            re.I,
        ),
        4,
    ),
]


SENTENCE_END = re.compile(r"[.?!]['\")]*$")


def detect_context(doc: Doc, window: int = 8, max_gap_s: float = 6.0) -> list[Hit]:
    """After a trigger phrase ("date of birth?", "tag number", "what's your name") flag the
    words that follow, where the spoken value usually is: up to `window` tokens, stopping at
    the end of the answer's sentence. The answer may be the next segment (often the other
    person speaking), as long as it starts within `max_gap_s` of the trigger."""
    hits: list[Hit] = []
    toks = doc.toks
    for kind, name, rx, win in CONTEXT_TRIGGERS:
        for m in rx.finditer(doc.text):
            idx = doc.toks_in(m.start(), m.end())
            if not idx:
                continue
            last = idx[-1]
            limit = toks[last].end + max_gap_s
            after: list[int] = []
            for k in range(last + 1, min(len(toks), last + 1 + (win or window))):
                if toks[k].start > limit:
                    break
                after.append(k)
                if SENTENCE_END.search(toks[k].text):
                    break
            if after:
                hits.append(Hit(kind, name, after, {"trigger": m.group(0)}))
    return hits


# --- NER ---------------------------------------------------------------------------------------

NER = Callable[[str], list[tuple[int, int, str]]]  # text → [(c0, c1, label)]


def spacy_ner(model: str = "en_core_web_sm") -> tuple[str, NER] | None:
    """Local spaCy NER, or None if spaCy / the model is not installed."""
    try:
        import spacy

        nlp = spacy.load(model, disable=["lemmatizer"])
    except (ImportError, OSError):
        return None

    def run(text: str) -> list[tuple[int, int, str]]:
        return [(e.start_char, e.end_char, e.label_) for e in nlp(text).ents]

    return f"ner:{model}", run


def _load_not_names() -> frozenset[str]:
    text = resources.files("casefile.data").joinpath("not_names_en.txt").read_text()
    lines = (ln.split("#", 1)[0] for ln in text.splitlines())
    return frozenset(w for ln in lines for w in ln.split())


NOT_NAMES = _load_not_names()  # see data/not_names_en.txt


def _not_a_name(parts: list[str]) -> bool:
    return any(ch.isdigit() for p in parts for ch in p) or all(p in NOT_NAMES for p in parts)


def detect_ner(doc: Doc, ner: tuple[str, NER], skip_names: set[str]) -> list[Hit]:
    name, fn = ner
    hits: list[Hit] = []
    for c0, c1, label in fn(doc.text):
        if label != "PERSON":
            continue
        idx = doc.toks_in(c0, c1)
        if not idx:
            continue
        parts = {doc.toks[i].norm for i in idx}
        if parts and parts <= skip_names:  # e.g. an officer's own name
            continue
        if _not_a_name([doc.toks[i].norm for i in idx]):
            continue
        hits.append(Hit(FlagKind.PII_NAME, name, idx, {"entity": doc.text[c0:c1]}))
    return hits


# --- orchestration --------------------------------------------------------------------------


@dataclass
class DetectConfig:
    wordlist: Wordlist
    people: list[KnownPerson] = field(default_factory=list)
    ner: tuple[str, NER] | None = None


def detect(segs: Sequence[SegIn], cfg: DetectConfig) -> list[Suggestion]:
    doc = build_doc(segs)
    if not doc.toks:
        return []
    flaggable = [p for p in cfg.people if p.role != PersonRole.OFFICER]
    officer_names = {
        n for p in cfg.people if p.role == PersonRole.OFFICER for n in name_parts(p.name)
    }
    hits = [
        *detect_profanity(doc, cfg.wordlist),
        *detect_names(doc, flaggable),
        *detect_regex(doc),
        *detect_spoken(doc),
        *detect_context(doc),
    ]
    if cfg.ner:
        hits += detect_ner(doc, cfg.ner, officer_names)
    hits = _prefer_specific(hits)
    # A bare digit run is the weakest signal: drop it where a specific PII detector already
    # explains the same words (a phone number shouldn't also show up as "other").
    specific = {
        i
        for h in hits
        if h.kind != FlagKind.PROFANITY and h.detector != "pattern:digits"
        for i in h.toks
    }
    hits = [h for h in hits if h.detector != "pattern:digits" or not specific & set(h.toks)]
    return merge(doc, hits)


def _prefer_specific(hits: list[Hit]) -> list[Hit]:
    """Context windows are a fallback: where a precise detector of the same kind fired inside a
    window, keep the precise span only (a phone regex beats "the 8 words after 'number is'").
    And a phonetic-alphabet run ("Adam Boy Charles") is not a PERSON, whatever NER thinks."""
    specific: dict[FlagKind, set[int]] = {}
    for h in hits:
        if not h.detector.startswith("context:"):
            specific.setdefault(h.kind, set()).update(h.toks)
    phonetic = {i for h in hits if h.detector == "pattern:phonetic" for i in h.toks}
    out = []
    for h in hits:
        if h.detector.startswith("context:") and specific.get(h.kind, set()) & set(h.toks):
            continue
        if h.detector.startswith("ner:") and set(h.toks) <= phonetic:
            continue
        out.append(h)
    return out


def merge(doc: Doc, hits: list[Hit], gap: float = 0.05) -> list[Suggestion]:
    """Merge same-kind hits whose times overlap (or nearly touch) into one suggestion."""
    out: list[Suggestion] = []
    by_kind: dict[FlagKind, list[Hit]] = {}
    for h in hits:
        by_kind.setdefault(h.kind, []).append(h)
    for kind, hs in by_kind.items():
        hs.sort(key=lambda h: (doc.toks[h.toks[0]].start, doc.toks[h.toks[-1]].end))
        groups: list[list[Hit]] = []
        for h in hs:
            if groups:
                prev_end = max(doc.toks[g.toks[-1]].end for g in groups[-1])
                if doc.toks[h.toks[0]].start <= prev_end + gap:
                    groups[-1].append(h)
                    continue
            groups.append([h])
        for g in groups:
            idx = sorted({i for h in g for i in h.toks})
            toks = [doc.toks[i] for i in idx]
            seg_idx = sorted({t.seg for t in toks})
            extra: dict[str, Any] = {}
            for h in g:
                for k, v in h.extra.items():
                    extra.setdefault(k, v)
            out.append(
                Suggestion(
                    kind=kind,
                    t_start=min(t.start for t in toks),
                    t_end=max(t.end for t in toks),
                    text=doc.text[toks[0].c0 : toks[-1].c1].replace("\n", " "),
                    detectors=sorted({h.detector for h in g}),
                    segment_ids=[sid for s in seg_idx if (sid := doc.segs[s].id) is not None],
                    context=" ".join(doc.segs[s].text for s in seg_idx)[:400],
                    approx_timing=any(t.approx for t in toks),
                    extra=extra,
                )
            )
    out.sort(key=lambda s: (s.t_start, s.kind))
    return out
