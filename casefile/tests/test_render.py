"""Template validator + rendering. Pure: no database."""

from datetime import date, time
from typing import Any

import pytest

from casefile.config import Settings
from casefile.enums import PersonRole, RecordKind
from casefile.models import Agency, Case, CasePerson
from casefile.render import (
    DEFAULT_KINDS,
    STATES,
    DraftInput,
    PersonIn,
    TemplateValidationError,
    build_input,
    render,
    validate,
)

TODAY = date(2026, 12, 6)


def full(state: str = "FL", **kw) -> DraftInput:
    base: dict[str, Any] = dict(
        state=state,
        agency_name="Example Police Department",
        incident_date=date(2026, 11, 2),
        incident_time=time(21, 40),
        location="1200 N Main St, Exampleton",
        people=[PersonIn(name="John Q. Example", role=PersonRole.SUBJECT)],
        reply_to="records@example.invalid",
        today=TODAY,
    )
    base.update(kw)
    return DraftInput(**base)


def errors(d: DraftInput) -> list[str]:
    return validate(d).errors


# --- common rules ---------------------------------------------------------------------------


@pytest.mark.parametrize("state", sorted(STATES))
def test_complete_input_is_valid_everywhere(state):
    res = validate(full(state))
    assert res.ok, res.errors
    assert res.warnings == []


@pytest.mark.parametrize("state", sorted(STATES))
@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"reply_to": None}, "reply_to"),
        ({"reply_to": "not-an-email"}, "reply_to"),
        ({"incident_date": None}, "incident_date"),
        ({"incident_date": date(2027, 1, 1)}, "incident_date"),
        ({"kinds": []}, "kinds"),
    ],
)
def test_common_required_fields(state, override, field):
    errs = errors(full(state, **override))
    assert any(e.startswith(f"{field}:") for e in errs), errs


def test_render_refuses_and_reports_every_error_at_once():
    with pytest.raises(TemplateValidationError) as ei:
        render(full("TX", incident_time=None, location=None, people=[], reply_to=None))
    fields = {e.split(":")[0] for e in ei.value.result.errors}
    assert fields == {"incident_time", "location", "people", "reply_to"}


def test_unknown_state_is_refused():
    errs = errors(full("ZZ"))
    assert len(errs) == 1 and "no template for state 'ZZ'" in errs[0]


# --- Florida -------------------------------------------------------------------------------


def test_fl_minimal_renders_with_warnings_only():
    d = full("FL", incident_time=None, location=None, people=[])
    r = render(d)
    assert {w.split(":")[0] for w in r.warnings} == {"location", "incident_time"}
    assert "Chapter 119, Florida Statutes" in r.body
    assert r.statute == "Fla. Stat. ch. 119"


def test_fl_anonymous_by_default():
    body = render(full("FL")).body
    assert "Sincerely" not in body
    assert body.rstrip().endswith("Thank you.")


def test_fl_signed_when_requester_name_set():
    body = render(full("FL", requester_name="Casefile Media")).body
    assert body.rstrip().endswith("Sincerely,\nCasefile Media")


def test_fl_time_warning_only_when_bwc_requested():
    res = validate(full("FL", incident_time=None, kinds=[RecordKind.REPORT]))
    assert res.warnings == []


# --- Texas ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("override", "field"),
    [
        ({"incident_time": None}, "incident_time"),
        ({"location": None}, "location"),
        ({"location": "   "}, "location"),
        ({"people": []}, "people"),
    ],
)
def test_tx_1701_661_fields_required_for_bwc(override, field):
    errs = errors(full("TX", **override))
    assert [e.split(":")[0] for e in errs] == [field]
    assert "1701.661" in errs[0]


def test_tx_1701_661_fields_not_required_without_bwc():
    d = full("TX", incident_time=None, location=None, people=[], kinds=[RecordKind.REPORT])
    r = render(d)
    assert r.statute == "Tex. Gov't Code ch. 552"
    assert "1701.661" not in r.body


def test_tx_statute_includes_occupations_code_with_bwc():
    r = render(full("TX"))
    assert r.statute == "Tex. Gov't Code ch. 552; Tex. Occ. Code § 1701.661"
    assert "Name of at least one person who is a subject of the recording: John Q. Example" in (
        r.body
    )
    assert "Approximate time of the recording: 9:40 PM" in r.body


def test_tx_vague_location_is_a_warning_not_an_error():
    res = validate(full("TX", location="Austin"))
    assert res.ok
    assert [w.split(":")[0] for w in res.warnings] == ["location"]


@pytest.mark.parametrize(
    "loc", ["5th St & Congress Ave", "Lamar Blvd and 6th St", "I-35 at Exit 234"]
)
def test_tx_specific_locations_accepted(loc):
    assert validate(full("TX", location=loc)).warnings == []


def test_tx_officer_name_satisfies_subject_requirement():
    assert validate(full("TX", people=[PersonIn(name="Ofc. Doe", role=PersonRole.OFFICER)])).ok


@pytest.mark.parametrize("role", [PersonRole.VICTIM, PersonRole.WITNESS, PersonRole.OTHER])
def test_tx_victim_or_witness_alone_does_not_satisfy(role):
    assert not validate(full("TX", people=[PersonIn(name="Jane Roe", role=role)])).ok


# --- content -------------------------------------------------------------------------------


@pytest.mark.parametrize("state", sorted(STATES))
def test_victims_and_witnesses_never_appear_in_text(state):
    people = [
        PersonIn(name="John Q. Example", role=PersonRole.SUBJECT),
        PersonIn(name="Victoria Victim", role=PersonRole.VICTIM),
        PersonIn(name="Walter Witness", role=PersonRole.WITNESS),
    ]
    body = render(full(state, people=people)).body
    assert "John Q. Example" in body
    assert "Victoria" not in body and "Walter" not in body


@pytest.mark.parametrize("state", sorted(STATES))
@pytest.mark.parametrize("kind", list(RecordKind))
def test_each_kind_renders_alone(state, kind):
    body = render(full(state, kinds=[kind])).body
    assert "1. " in body and "2. " not in body


@pytest.mark.parametrize("state", sorted(STATES))
def test_only_requested_kinds_are_listed(state):
    body = render(full(state, kinds=[RecordKind.CALL_911, RecordKind.REPORT])).body
    assert "body-worn" not in body and "dash" not in body
    assert "1. Audio recordings of all 911" in body
    assert "2. The incident report" in body
    assert "3. " not in body


def test_incident_ref_and_formatting():
    body = render(full("FL", incident_ref="26-123456", incident_time=time(0, 5))).body
    assert "(your case/report number 26-123456)" in body
    assert "approximately 12:05 AM" in body
    assert "November 2, 2026" in body
    assert "\n\n\n" not in body


def test_default_kinds_are_the_five_core_records():
    assert set(DEFAULT_KINDS) == {
        RecordKind.BWC,
        RecordKind.DASHCAM,
        RecordKind.CALL_911,
        RecordKind.CAD,
        RecordKind.REPORT,
    }


# --- build_input from ORM objects (transient, no DB) ----------------------------------------


def _case(*people: tuple[str, PersonRole]) -> Case:
    return Case(
        slug="x",
        title="x",
        state="TX",
        incident_date=date(2026, 11, 2),
        incident_time_approx=time(21, 40),
        location_text="5th St & Congress Ave",
        people=[CasePerson(name=n, role=r) for n, r in people],
    )


def test_build_input_prefers_subjects_and_drops_others():
    c = _case(
        ("Ofc. Doe", PersonRole.OFFICER),
        ("Jane Roe", PersonRole.VICTIM),
        ("John Example", PersonRole.SUBJECT),
    )
    d = build_input(
        c,
        Agency(state="TX", name="APD"),
        list(DEFAULT_KINDS),
        Settings(reply_to="r@example.invalid"),
        TODAY,
    )
    assert [p.name for p in d.people] == ["John Example"]


def test_build_input_falls_back_to_officers():
    c = _case(("Ofc. Doe", PersonRole.OFFICER), ("Jane Roe", PersonRole.VICTIM))
    d = build_input(
        c,
        Agency(state="TX", name="APD"),
        list(DEFAULT_KINDS),
        Settings(reply_to="r@example.invalid"),
        TODAY,
    )
    assert [p.name for p in d.people] == ["Ofc. Doe"]
    assert validate(d).ok
