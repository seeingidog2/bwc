"""Cut page (M7): build the episode's shot list and its narration.

Scrub a file in the player, mark in/out, add the shot. Shots play in order; video time is
derived. Narration sits on a shot: write it, or ask the LLM for a cited draft; approve it
(a human has checked it against its sources); voice it with ElevenLabs (paid, cached).
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Annotated, Any
from urllib.parse import quote

from fastapi import FastAPI, Form, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.cli.common import now_local, operator, ts_seconds
from casefile.config import get_settings
from casefile.enums import CardKind, Layout, ShotKind
from casefile.export import bundle
from casefile.mail.llm import OpenRouterLLM
from casefile.models import Asset, Case, CutShot, ScriptCitation, ScriptDraft
from casefile.production import cut, narrate, tts
from casefile.production.edit import shot_id as edit_shot_id


def _ts(v: str, what: str) -> float:
    try:
        return ts_seconds(v)
    except ValueError as e:
        raise ValueError(f"{what}: {e}") from e


def _offset(plans: dict[int, Any], aid: int) -> float | None:
    p = plans.get(aid)
    return p.placement.offset if p is not None and p.placement is not None else None


def register(app: FastAPI, db: Callable[[], Any], page: Callable[..., HTMLResponse]) -> None:
    def llm_factory() -> Any:
        f = getattr(app.state, "llm_factory", None)
        return f() if f else OpenRouterLLM(get_settings())

    def tts_factory() -> Any:
        f = getattr(app.state, "tts_factory", None)
        return f() if f else tts.ElevenLabs(get_settings())

    def _case(s: Session, slug: str) -> Case:
        c = s.scalar(select(Case).where(Case.slug == slug))
        if c is None:
            raise HTTPException(404, f"no case {slug}")
        return c

    def _shot(s: Session, c: Case, sid: int) -> CutShot:
        sh = s.get(CutShot, sid)
        if sh is None or sh.case_id != c.id:
            raise ValueError("no such shot")
        return sh

    def _draft(s: Session, c: Case, nid: int) -> ScriptDraft:
        d = s.get(ScriptDraft, nid)
        if d is None or d.case_id != c.id:
            raise ValueError("no such narration")
        return d

    def _asset(s: Session, c: Case, aid: str | int) -> Asset:
        a = s.get(Asset, int(aid))
        if a is None or a.case_id != c.id:
            raise ValueError("no such file on this case")
        return a

    def _render(
        request: Request, s: Session, c: Case, *, error: str | None = None, code: int = 200
    ) -> HTMLResponse:
        exp = bundle.build(s, c)
        plans = {p.asset.id: p for p in exp.sources}
        assets = list(s.scalars(select(Asset).where(Asset.case_id == c.id).order_by(Asset.id)))
        video = [a for a in assets if ((a.meta or {}).get("probe") or {}).get("has_video")]
        shots = cut.shots(s, c)
        doc_shots = {d["id"]: d for d in (exp.edit.doc or {}).get("shots", [])}
        drafts = list(
            s.scalars(
                select(ScriptDraft)
                .where(ScriptDraft.case_id == c.id)
                .order_by(ScriptDraft.at_s, ScriptDraft.id)
            )
        )
        cites: dict[int, list[ScriptCitation]] = {}
        for ct in s.scalars(
            select(ScriptCitation).where(ScriptCitation.draft_id.in_([d.id for d in drafts]))
        ):
            cites.setdefault(ct.draft_id, []).append(ct)
        rows = []
        v = 0.0
        for i, sh in enumerate(shots, 1):
            length = cut.shot_length(sh)
            rows.append(
                {
                    "n": i,
                    "shot": sh,
                    "start": v,
                    "length": length,
                    "doc": doc_shots.get(edit_shot_id(sh)),
                    "narration": [d for d in drafts if d.shot_id == sh.id],
                }
            )
            v += length
        settings = get_settings()
        player = {
            "assets": [
                {
                    "id": a.id,
                    "label": f"A-{a.id} {plans[a.id].source_id}" if a.id in plans else f"A-{a.id}",
                    "duration": a.duration_s,
                    "offset": _offset(plans, a.id),
                    "proxy": bool((a.meta or {}).get("proxy")),
                }
                for a in video
            ],
            "t0": c.incident_t0.isoformat() if c.incident_t0 else None,
        }
        return page(
            request,
            "cut.html",
            status_code=code,
            case=c,
            exp=exp,
            rows=rows,
            total=v,
            unplaced=[d for d in drafts if d.shot_id is None],
            cites=cites,
            video=video,
            plans=plans,
            player=player,
            layouts=[x.value for x in Layout],
            cards=[x.value for x in CardKind],
            voiced=cut.voiced,
            tts_ready=bool(settings.elevenlabs_api_key and settings.elevenlabs_voice_id),
            llm_ready=bool(settings.openrouter_api_key) or hasattr(app.state, "llm_factory"),
            cut_checks=[ch for ch in exp.checks if ch.area == "cut"],
            other_blockers=[ch for ch in exp.blockers if ch.area != "cut"],
            error=error,
            flash=request.query_params.get("ok"),
        )

    def _apply(
        request: Request, slug: str, fn: Callable[[Session, Case], str], anchor: str = ""
    ) -> Response:
        with db() as s:
            c = _case(s, slug)
            try:
                with s.begin_nested():
                    msg = fn(s, c)
            except (ValueError, tts.TTSError, narrate.NarrateError) as e:
                return _render(request, s, c, error=str(e), code=400)
            return RedirectResponse(f"/cases/{c.slug}/cut?ok={quote(msg)}{anchor}", 303)

    @app.get("/cases/{slug}/cut", response_class=HTMLResponse)
    def cut_page(request: Request, slug: str) -> HTMLResponse:
        with db() as s:
            return _render(request, s, _case(s, slug))

    def _footage_fields(
        s: Session, c: Case, active: str, shown: list[str], t_in: str, t_out: str
    ) -> tuple[Asset, list[Asset], float, float]:
        if not active:
            raise ValueError("choose the file whose sound plays (active)")
        a = _asset(s, c, active)
        others = [_asset(s, c, x) for x in shown if x and int(x) != a.id]
        return a, [a, *others], _ts(t_in, "in"), _ts(t_out, "out")

    @app.post("/cases/{slug}/cut/footage")
    def add_footage(
        request: Request,
        slug: str,
        active: Annotated[str, Form()] = "",
        shown: Annotated[list[str] | None, Form()] = None,
        t_in: Annotated[str, Form()] = "",
        t_out: Annotated[str, Form()] = "",
        layout: Annotated[str, Form()] = "single",
        captions: Annotated[str, Form()] = "",
        location: Annotated[str, Form()] = "",
        show_location: Annotated[str, Form()] = "",
        jump_note: Annotated[str, Form()] = "",
        position: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            a, files, i, o = _footage_fields(s, c, active, shown or [], t_in, t_out)
            sh = cut.add_footage(
                s,
                c,
                active=a,
                t_in=i,
                t_out=o,
                shown=files,
                layout=layout,
                captions=bool(captions),
                location=location.strip() if show_location else None,
                jump_note=jump_note.strip() or None,
                by=operator(),
                position=int(position) if position.strip() else None,
            )
            return f"Shot {sh.position} added."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/cut/card")
    def add_card(
        request: Request,
        slug: str,
        card: Annotated[str, Form()] = "",
        duration: Annotated[str, Form()] = "5",
        position: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            try:
                dur = float(duration)
            except ValueError as e:
                raise ValueError("card length: not a number") from e
            sh = cut.add_card(
                s, c, card, dur, by=operator(), position=int(position) if position.strip() else None
            )
            return f"Card added as shot {sh.position}."

        return _apply(request, slug, do)

    @app.post("/cases/{slug}/cut/{sid}/update")
    def update_shot(
        request: Request,
        slug: str,
        sid: int,
        active: Annotated[str, Form()] = "",
        shown: Annotated[list[str] | None, Form()] = None,
        t_in: Annotated[str, Form()] = "",
        t_out: Annotated[str, Form()] = "",
        layout: Annotated[str, Form()] = "single",
        captions: Annotated[str, Form()] = "",
        location: Annotated[str, Form()] = "",
        show_location: Annotated[str, Form()] = "",
        jump_note: Annotated[str, Form()] = "",
        duration: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            sh = _shot(s, c, sid)
            if sh.kind == ShotKind.CARD:
                try:
                    dur = float(duration)
                except ValueError as e:
                    raise ValueError("card length: not a number") from e
                if not 1 <= dur <= 30:
                    raise ValueError("a card lasts 1 to 30 s")
                sh.duration_s = dur
                return f"Shot {sh.position} saved."
            a, files, i, o = _footage_fields(s, c, active, shown or [], t_in, t_out)
            cut.update_footage(
                s,
                sh,
                active=a,
                t_in=i,
                t_out=o,
                shown=files,
                layout=layout,
                captions=bool(captions),
                location=location.strip() if show_location else None,
                jump_note=jump_note.strip() or None,
            )
            return f"Shot {sh.position} saved."

        return _apply(request, slug, do, f"#shot-{sid}")

    @app.post("/cases/{slug}/cut/{sid}/move")
    def move_shot(
        request: Request, slug: str, sid: int, delta: Annotated[int, Form()] = 0
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            cut.move(s, _shot(s, c, sid), delta)
            return "Moved."

        return _apply(request, slug, do, f"#shot-{sid}")

    @app.post("/cases/{slug}/cut/{sid}/delete")
    def delete_shot(request: Request, slug: str, sid: int) -> Response:
        def do(s: Session, c: Case) -> str:
            kept = cut.delete(s, _shot(s, c, sid))
            return "Shot removed." + (
                f" Its {kept} narration blocks are kept, unplaced." if kept else ""
            )

        return _apply(request, slug, do)

    # --- narration ---------------------------------------------------------------------------

    @app.post("/cases/{slug}/cut/{sid}/narration")
    def add_narration(
        request: Request,
        slug: str,
        sid: int,
        text: Annotated[str, Form()] = "",
        at: Annotated[str, Form()] = "0",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            d = cut.add_narration(s, c, _shot(s, c, sid), text, _ts(at or "0", "starts at"))
            return f"Narration n{d.id} added (draft)."

        return _apply(request, slug, do, f"#shot-{sid}")

    @app.post("/cases/{slug}/cut/{sid}/suggest")
    def suggest(request: Request, slug: str, sid: int) -> Response:
        def do(s: Session, c: Case) -> str:
            sh = _shot(s, c, sid)
            exp = bundle.build(s, c)
            d = narrate.suggest(s, c, exp, sh, llm_factory())
            return f"LLM draft n{d.id} added: check it against its sources before approving."

        return _apply(request, slug, do, f"#shot-{sid}")

    @app.post("/cases/{slug}/narration/{nid}/update")
    def update_narration(
        request: Request,
        slug: str,
        nid: int,
        text: Annotated[str, Form()] = "",
        at: Annotated[str, Form()] = "0",
        shot: Annotated[str, Form()] = "",
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            d = _draft(s, c, nid)
            target = _shot(s, c, int(shot)) if shot else None
            changed = cut.edit_narration(
                s, d, text=text, at_s=_ts(at or "0", "starts at"), shot=target
            )
            return f"n{d.id} saved." + (
                " Text changed: it is a draft again and needs a new take." if changed else ""
            )

        return _apply(request, slug, do, f"#n-{nid}")

    @app.post("/cases/{slug}/narration/{nid}/approve")
    def approve_narration(
        request: Request, slug: str, nid: int, decision: Annotated[str, Form()] = "approve"
    ) -> Response:
        def do(s: Session, c: Case) -> str:
            d = _draft(s, c, nid)
            if decision == "approve":
                cut.approve_narration(s, d, by=operator(), now=now_local())
                return f"n{d.id} approved by {operator()}."
            cut.unapprove_narration(s, d)
            return f"n{d.id} is a draft again."

        return _apply(request, slug, do, f"#n-{nid}")

    @app.post("/cases/{slug}/narration/{nid}/voice")
    def voice_narration(request: Request, slug: str, nid: int) -> Response:
        def do(s: Session, c: Case) -> str:
            d = _draft(s, c, nid)
            take = tts.voice(d, tts_factory(), get_settings(), by=operator())
            how = "reused a cached take" if take.cached else f"{len(d.body)} characters billed"
            return f"n{d.id} voiced: {take.duration_s:.1f} s ({how})."

        return _apply(request, slug, do, f"#n-{nid}")

    @app.get("/narration/{nid}.mp3")
    def narration_audio(nid: int) -> FileResponse:
        with db() as s:
            d = s.get(ScriptDraft, nid)
            path = (d.tts or {}).get("path") if d is not None else None
        if not path or not Path(path).is_file():
            raise HTTPException(404, "not voiced")
        return FileResponse(path, media_type="audio/mpeg")

    @app.post("/cases/{slug}/narration/{nid}/delete")
    def delete_narration(request: Request, slug: str, nid: int) -> Response:
        def do(s: Session, c: Case) -> str:
            d = _draft(s, c, nid)
            for ct in s.scalars(select(ScriptCitation).where(ScriptCitation.draft_id == d.id)):
                s.delete(ct)
            s.delete(d)
            return f"n{nid} deleted."

        return _apply(request, slug, do)
