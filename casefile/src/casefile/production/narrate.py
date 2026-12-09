"""LLM-suggested narration for a shot (M7). Always a draft, always cited.

What the model sees is the export's own view of the shot: scrubbed captions (PII already
replaced, speakers by role label), timeline beats in range and the case's public facts. Real
names never leave casefile. The answer must cite the numbered lines/events it rests on;
uncited or out-of-range citations are refused, and the result is stored as a draft with a
ScriptCitation per source.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from casefile.enums import ActorKind, CitationKind, ShotKind
from casefile.export.bundle import Export
from casefile.mail.llm import JSONLLM, LLMError
from casefile.models import Case, CutShot, ScriptCitation, ScriptDraft
from casefile.production import cut
from casefile.timefmt import fmt_ts

SYSTEM = """You write narration for a documentary-style YouTube channel that reconstructs police \
body-camera incidents from public records. Your text is a draft a human editor will check.

Rules:
- State only what the numbered source lines and events support. Cite every source you use by \
its number. No source, no claim.
- Neutral, plain, past tense. No adjectives about guilt or character, no speculation about \
motives, no verdicts. Charges are "alleged".
- Refer to people only by the role labels shown (e.g. "Agent A", "Driver"). Never invent \
names. "[name]" and similar placeholders mark removed personal details: never guess them.
- 1 to 3 short sentences, at most {max_words} words, so it fits the shot ({seconds:.0f} s). \
Narration plays over the footage, so do not repeat what the audio already says verbatim.
- If the sources do not support any useful narration, return an empty text."""

SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["text", "citations"],
    "properties": {
        "text": {"type": "string"},
        "citations": {"type": "array", "items": {"type": "integer"}},
    },
}


class NarrateError(ValueError):
    pass


@dataclass
class Source:
    n: int
    kind: str  # line | event
    text: str
    asset_id: int | None
    segment_id: int | None
    t_asset: float | None
    t_end: float | None


def shot_sources(exp: Export, shot: CutShot, pad: float = 3.0) -> tuple[list[Source], float]:
    """Caption lines of the shot's files and timeline beats within the shot (± pad)."""
    if shot.kind != ShotKind.FOOTAGE:
        raise NarrateError("suggestions need a footage shot (cards have no sources)")
    plan = {p.asset.id: p for p in exp.sources}
    act = plan.get(shot.active_asset_id or 0)
    if act is None or act.placement is None or shot.t_in is None or shot.t_out is None:
        raise NarrateError("the shot's file is not on the incident clock yet")
    t0 = shot.t_in + act.placement.offset - pad
    t1 = shot.t_out + act.placement.offset + pad
    shown = {plan[a].source_id for a in shot.asset_ids if a in plan}
    labels = {p["id"]: p["label"] for p in exp.doc["people"]}
    out: list[Source] = []
    for line, ref in zip(exp.doc["transcript"], exp.caption_refs, strict=True):
        if line["sourceId"] in shown and line["end"] >= t0 and line["t"] <= t1:
            who = labels.get(line["speakerId"], "?")
            out.append(
                Source(
                    len(out) + 1,
                    "line",
                    f'{fmt_ts(line["t"] - t0 - pad)} {who}: "{line["text"]}"',
                    ref[0],
                    ref[1],
                    ref[2],
                    ref[3],
                )
            )
    for e in exp.doc["timeline"]:
        if t0 <= e["t"] <= t1:
            det = f" ({e['detail']})" if e.get("detail") else ""
            out.append(
                Source(len(out) + 1, "event", f"event: {e['title']}{det}", None, None, None, None)
            )
    return out, (shot.t_out - shot.t_in)


def suggest(
    s: Session, case: Case, exp: Export, shot: CutShot, llm: JSONLLM, *, at_s: float = 0.5
) -> ScriptDraft:
    sources, seconds = shot_sources(exp, shot)
    if not sources:
        raise NarrateError("nothing to narrate from: no caption lines or timeline events here")
    inc = exp.doc["incident"]
    max_words = max(8, min(60, int(seconds * 2.3)))
    user = (
        f"Case: {inc['title']} ({inc['type']}), {inc['location']['city']}, "
        f"{inc['location']['stateAbbr']}. Agency: {inc['agency']}.\n"
        f"Shot length: {seconds:.1f} s. Times below are seconds into the shot.\n\n"
        "Sources:\n" + "\n".join(f"[{x.n}] {x.text}" for x in sources)
    )
    try:
        res = llm.complete_json(
            SYSTEM.format(max_words=max_words, seconds=seconds), user, SCHEMA, "narration"
        )
    except LLMError as e:
        raise NarrateError(f"LLM unavailable: {e}") from e
    text = " ".join(str(res.data.get("text", "")).split())
    cited = res.data.get("citations") or []
    if not text:
        raise NarrateError("the model found nothing the sources support for this shot")
    by_n = {x.n: x for x in sources}
    bad = [c for c in cited if c not in by_n]
    if bad or not cited:
        raise NarrateError(
            "the suggestion was refused: it cited no sources"
            if not cited
            else f"the suggestion was refused: it cited sources that do not exist ({bad})"
        )
    if len(text.split()) > max_words + 10:
        raise NarrateError(f"the suggestion was too long for the shot ({len(text.split())} words)")
    d = cut.add_narration(
        s,
        case,
        shot,
        text,
        at_s,
        author=ActorKind.LLM,
        model=res.model,
        llm_meta={**res.meta, "prompt_sources": len(sources)},
    )
    for n in sorted(set(cited)):
        x = by_n[n]
        if x.kind == "line":
            s.add(
                ScriptCitation(
                    draft_id=d.id,
                    span_start=0,
                    span_end=len(text),
                    kind=CitationKind.TRANSCRIPT,
                    asset_id=x.asset_id,
                    segment_id=x.segment_id,
                    t_start=x.t_asset,
                    t_end=x.t_end,
                    quote=x.text[:500],
                )
            )
        else:
            # Timeline beats are editorial; cite the moment in the footage they are placed at.
            ev = next(
                (e for e in exp.doc["timeline"] if x.text.startswith(f"event: {e['title']}")), None
            )
            src = next((p for p in exp.sources if ev and p.source_id == ev.get("sourceId")), None)
            if src is not None and src.placement is not None and ev is not None:
                s.add(
                    ScriptCitation(
                        draft_id=d.id,
                        span_start=0,
                        span_end=len(text),
                        kind=CitationKind.ASSET_TIME,
                        asset_id=src.asset.id,
                        t_start=ev["t"] - src.placement.offset,
                        quote=x.text[:500],
                    )
                )
    s.flush()
    return d
