"""Cut list, narration (drafts, approval, citations), voice takes, edit.json, render staging."""

import json
import subprocess
from pathlib import Path

import pytest
from sqlalchemy import select

from casefile.enums import ActorKind
from casefile.export import bundle
from casefile.export.bundle import build, write
from casefile.mail.llm import LLMResult
from casefile.models import ScriptCitation, ScriptDraft
from casefile.production import cut, narrate, render, tts
from casefile.production.edit import edit_schema_text, edit_validator
from tests.conftest import NOW
from tests.mediakit import needs_ffmpeg

ROOT = Path(__file__).resolve().parents[1]


def cut_msgs(exp) -> list[str]:
    return [c.message for c in exp.checks if c.area == "cut"]


# --- shots -------------------------------------------------------------------------------------


def test_footage_shots_go_to_incident_time(session, case, ready):
    a1, a2 = ready["a1"], ready["a2"]
    cut.add_card(session, case, "casefile", 6, by="t")
    cut.add_footage(session, case, active=a1, t_in=1.0, t_out=9.0, by="t", location="")
    cut.add_footage(
        session,
        case,
        active=a2,
        t_in=3.0,
        t_out=8.0,
        shown=[a2, a1],
        layout="split",
        by="t",
        jump_note="later",
    )
    exp = build(session, case)
    assert [m for m in cut_msgs(exp) if "blocker" in m] == []
    doc = exp.edit.doc
    assert doc is not None and not list(edit_validator().iter_errors(doc))
    card, s1, s2 = doc["shots"]
    assert card == {"id": card["id"], "kind": "card", "card": "casefile", "duration": 6.0}
    # a1's t=0 is incident 30 s; a2's is 32 s
    assert (s1["in"], s1["out"], s1["sources"], s1["location"]) == (
        31.0,
        39.0,
        [f"bwc-{a1.id}"],
        "",
    )
    assert (s2["in"], s2["out"], s2["active"]) == (35.0, 40.0, f"bwc-{a2.id}")
    assert s2["sources"] == [f"bwc-{a2.id}", f"bwc-{a1.id}"] and s2["jumpNote"] == "later"


def test_shot_validation(session, case, ready):
    a1, a2 = ready["a1"], ready["a2"]
    with pytest.raises(ValueError, match="out must be after in"):
        cut.add_footage(session, case, active=a1, t_in=5, t_out=5, by="t")
    with pytest.raises(ValueError, match="layout split shows 2"):
        cut.add_footage(session, case, active=a1, t_in=0, t_out=5, layout="split", by="t")
    with pytest.raises(ValueError, match="outside it"):
        cut.add_footage(session, case, active=a1, t_in=50, t_out=70, by="t")
    with pytest.raises(ValueError, match="must be one of the files shown"):
        cut.add_footage(session, case, active=a1, t_in=0, t_out=5, shown=[a2], by="t")
    with pytest.raises(ValueError, match="1 to 30"):
        cut.add_card(session, case, "advisory", 0.5, by="t")


def test_other_angle_not_covering_the_shot_blocks(session, case, ready):
    a1, a2 = ready["a1"], ready["a2"]
    # a2 starts 2 s after a1: a1's first second has no a2 footage.
    cut.add_footage(
        session, case, active=a1, t_in=0.5, t_out=5, shown=[a1, a2], layout="pip", by="t"
    )
    assert any(f"A-{a2.id} only covers" in m for m in cut_msgs(build(session, case)))


def test_cards_need_their_data(session, case, ready):
    cut.add_card(session, case, "advisory", 5, by="t")
    cut.add_card(session, case, "outcome", 5, by="t")
    msgs = " | ".join(cut_msgs(build(session, case)))
    assert "no advisory items" in msgs and "outcomes are not tracked" in msgs
    case.advisory = ["Graphic content"]
    session.flush()
    exp = build(session, case)
    assert exp.doc["advisory"] == ["Graphic content"]
    assert "no advisory items" not in " | ".join(cut_msgs(exp))


def test_move_and_delete_keep_narration(session, case, ready):
    a = cut.add_card(session, case, "casefile", 5, by="t")
    b = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=4, by="t")
    c = cut.add_card(session, case, "casefile", 3, by="t", position=1)
    assert [s.id for s in cut.shots(session, case)] == [c.id, a.id, b.id]
    cut.move(session, c, +2)
    assert [s.id for s in cut.shots(session, case)] == [a.id, b.id, c.id]
    d = cut.add_narration(session, case, b, "The agent walks up.", 0.5)
    assert cut.delete(session, b) == 1
    assert d.shot_id is None and [s.position for s in cut.shots(session, case)] == [1, 2]
    assert any("not placed" in m for m in cut_msgs(build(session, case)))


# --- narration ---------------------------------------------------------------------------------


def test_narration_draft_approval_and_edit(session, case, ready):
    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=10, by="t")
    d = cut.add_narration(session, case, sh, "  The agent   walks up. ", 0.5)
    assert d.body == "The agent walks up." and d.is_draft
    cut.approve_narration(session, d, by="ed", now=NOW)
    assert not d.is_draft and d.approved_by == "ed"
    d.tts = {"text_sha256": cut.text_sha(d.body), "path": "/x", "duration_s": 2.0}
    assert cut.voiced(d)
    assert not cut.edit_narration(session, d, text="The agent walks up.", at_s=1.0, shot=sh)
    assert not d.is_draft and d.at_s == 1.0
    assert cut.edit_narration(session, d, text="The agent runs up.", at_s=1.0, shot=sh)
    assert d.is_draft and d.approved_by is None and d.tts is None and d.version == 2


def test_llm_narration_needs_citations_to_approve(session, case, ready):
    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=10, by="t")
    d = cut.add_narration(session, case, sh, "Text.", 0, author=ActorKind.LLM, model="m")
    with pytest.raises(ValueError, match="without source links"):
        cut.approve_narration(session, d, by="ed", now=NOW)
    assert any("LLM-written text without source links" in m for m in cut_msgs(build(session, case)))


def test_narration_with_a_real_name_blocks(session, case, ready):
    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=10, by="t")
    cut.add_narration(session, case, sh, "Agent Whitfield walks up.", 0)
    assert any("'Whitfield'" in c.message for c in build(session, case).blockers)


def test_edit_doc_narration_fields(session, case, ready):
    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=3, by="t")
    cut.add_narration(session, case, sh, " ".join(["word"] * 20), 0.5)
    exp = build(session, case)
    assert exp.edit.doc is not None
    (n,) = exp.edit.doc["narration"]
    assert n["shotId"] == f"s{sh.id}" and n["draft"] and n["author"] == "human"
    assert "audio" not in n and exp.edit.unvoiced == 1 and exp.edit.drafts == 1
    msgs = " | ".join(cut_msgs(exp))
    assert "past its shot" in msgs and "watermarked" in msgs and "not voiced" in msgs


# --- LLM suggestions -----------------------------------------------------------------------------


class FakeLLM:
    def __init__(self, data):
        self.data = data
        self.calls = []

    def complete_json(self, system, user, schema, name):
        self.calls.append((system, user))
        return LLMResult(self.data, "fake/model", {"tokens": 10})


def test_suggest_sees_only_scrubbed_captions_and_cites(session, case, ready):
    a1 = ready["a1"]
    sh = cut.add_footage(session, case, active=a1, t_in=0.5, t_out=7.0, by="t")
    exp = build(session, case)
    llm = FakeLLM({"text": "Agent A orders the driver out.", "citations": [1]})
    d = narrate.suggest(session, case, exp, sh, llm)
    _system, user = llm.calls[0]
    assert "[name]" in user and "Delgado" not in user and "Whitfield" not in user
    assert "Agent A" in user and "[1]" in user and "[2]" in user
    assert d.author == ActorKind.LLM and d.is_draft and d.model == "fake/model"
    (c,) = session.scalars(select(ScriptCitation).where(ScriptCitation.draft_id == d.id))
    assert c.asset_id == a1.id and c.t_start == 1.0 and c.segment_id is not None
    cut.approve_narration(session, d, by="ed", now=NOW)  # cited: approvable
    ed = build(session, case).edit.doc
    assert ed is not None
    n = ed["narration"][0]
    assert n["author"] == "llm" and n["citations"][0]["label"] == f"bwc-{a1.id} 0:01.0"


@pytest.mark.parametrize(
    ("data", "match"),
    [
        ({"text": "Something happened.", "citations": []}, "cited no sources"),
        ({"text": "Something happened.", "citations": [99]}, "do not exist"),
        ({"text": "", "citations": [1]}, "nothing the sources support"),
    ],
)
def test_suggest_refuses_uncited_answers(session, case, ready, data, match):
    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0.5, t_out=7.0, by="t")
    with pytest.raises(narrate.NarrateError, match=match):
        narrate.suggest(session, case, build(session, case), sh, FakeLLM(data))
    assert not list(session.scalars(select(ScriptDraft)))


# --- voice -------------------------------------------------------------------------------------


def mp3_bytes(seconds: float = 1.5) -> bytes:
    p = subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"sine=f=220:d={seconds}", "-f", "mp3", "-"],
        capture_output=True,
        check=True,
    )
    return p.stdout


class FakeSynth:
    voice_id, model, output_format = "voice1", "model1", "mp3_44100_128"

    def __init__(self):
        self.calls = 0
        self.audio = mp3_bytes()

    def synth(self, text):
        self.calls += 1
        return self.audio


@needs_ffmpeg
def test_voice_take_is_cached_and_bundled(session, case, ready, settings, tmp_path):
    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=10, by="t")
    d = cut.add_narration(session, case, sh, "The agent walks up.", 0.5)
    synth = FakeSynth()
    take = tts.voice(d, synth, settings, by="ed")
    assert not take.cached and synth.calls == 1 and take.duration_s == pytest.approx(1.5, abs=0.1)
    assert (
        d.tts is not None
        and cut.voiced(d)
        and d.tts["chars"] == len(d.body)
        and d.tts["voice_id"] == "voice1"
    )
    d2 = cut.add_narration(session, case, sh, "The agent walks up.", 5)
    assert tts.voice(d2, synth, settings, by="ed").cached and synth.calls == 1  # not billed again

    out = write(build(session, case), tmp_path / "b", settings, operator="t", encode=False)
    ed = json.loads((out / "edit.json").read_text())
    n = ed["narration"][0]
    assert n["audio"] == f"narration/n{d.id}.mp3" and n["duration"] == pytest.approx(1.5, abs=0.1)
    assert (out / n["audio"]).read_bytes() == synth.audio
    man = json.loads((out / "manifest.json").read_text())
    assert man["edit"]["shots"] == 1 and man["edit"]["narration"] == 2
    # Changing the text drops the take; the stale file leaves the bundle on the next export.
    cut.edit_narration(session, d, text="The agent runs up.", at_s=0.5, shot=sh)
    session.delete(d2)
    session.flush()
    write(build(session, case), out, settings, operator="t", encode=False)
    assert not (out / n["audio"]).exists()


def test_elevenlabs_client_requires_config(settings):
    with pytest.raises(tts.TTSError, match="ELEVENLABS_API_KEY"):
        tts.ElevenLabs(settings)


def test_elevenlabs_request_shape(monkeypatch):
    import httpx

    from casefile.config import get_settings

    monkeypatch.setenv("ELEVENLABS_API_KEY", "k-test")
    monkeypatch.setenv("CASEFILE_ELEVENLABS_VOICE_ID", "v123")
    get_settings.cache_clear()
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen.update(url=str(req.url), key=req.headers["xi-api-key"], body=json.loads(req.content))
        return httpx.Response(200, content=b"ID3audio")

    s = get_settings()
    client = httpx.Client(
        base_url=s.elevenlabs_base_url,
        transport=httpx.MockTransport(handler),
        headers={"xi-api-key": "k-test"},
    )
    el = tts.ElevenLabs(s, client=client)
    assert el.synth("Hello.") == b"ID3audio"
    assert seen["url"].endswith("/v1/text-to-speech/v123?output_format=mp3_44100_128")
    assert seen["body"] == {"text": "Hello.", "model_id": "eleven_multilingual_v2"}

    def deny(req):
        return httpx.Response(401, json={"detail": {"message": "invalid api key"}})

    el.client = httpx.Client(base_url=s.elevenlabs_base_url, transport=httpx.MockTransport(deny))
    with pytest.raises(tts.TTSError, match="401: invalid api key"):
        el.synth("Hello.")


# --- contract + render staging -----------------------------------------------------------------


def test_vendored_edit_schema_matches_style_guide():
    upstream = ROOT.parent / "style-guide" / "fixtures" / "edit.schema.json"
    if not upstream.exists():
        pytest.skip("../style-guide not checked out next to casefile")
    assert edit_schema_text() == upstream.read_text(), "edit schema drift: copy it again"


def test_stage_links_bundle_and_drops_stale_files(tmp_path):
    b = tmp_path / "bundle"
    (b / "media").mkdir(parents=True)
    (b / "case.json").write_text("{}")
    (b / "media" / "x.mp4").write_bytes(b"x")
    rdir = tmp_path / "remotion"
    staged = render.stage(b, rdir, "slug")
    assert (staged / "media" / "x.mp4").read_bytes() == b"x"
    assert (staged / "case.json").stat().st_ino == (b / "case.json").stat().st_ino  # hard link
    (b / "media" / "x.mp4").unlink()
    render.stage(b, rdir, "slug")
    assert not (staged / "media").exists() and (staged / "case.json").exists()


def test_render_refuses_drafts_for_final(run, session, case, ready, settings, monkeypatch):
    monkeypatch.setattr(render, "remotion_dir", lambda s: Path("/nonexistent"))
    sh = cut.add_footage(session, case, active=ready["a1"], t_in=0, t_out=10, by="t")
    cut.add_narration(session, case, sh, "The agent walks up.", 0.5)
    res = run("render", case.slug, "--final", ok=False)
    assert res.exit_code == 1 and "1 draft and 1 unvoiced" in res.output


def test_render_without_cut_says_so(run, session, case, ready, monkeypatch):
    monkeypatch.setattr(render, "remotion_dir", lambda s: Path("/nonexistent"))
    res = run("render", case.slug, ok=False)
    assert "no cut list yet" in res.output
    assert bundle.default_out  # imported for the check above


def test_modules_import_cleanly_in_any_order():
    # A cycle (export -> production -> cli -> export) once only showed up outside pytest.
    for mod in ("casefile.export.bundle", "casefile.production.narrate", "casefile.web.cut"):
        r = subprocess.run(["python", "-c", f"import {mod}"], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
