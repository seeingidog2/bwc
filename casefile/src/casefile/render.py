"""Per-state request templates with a validator that refuses to render on missing fields.

Each state has a StateSpec: its Jinja template, statute string, and Rules. A Rule with
severity "error" blocks rendering; "warning" is shown but does not block. Rules work on a
plain DraftInput (no DB), so they are unit-testable; build_input() maps DB rows to it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, time
from typing import Literal

from jinja2 import Environment, PackageLoader, StrictUndefined
from pydantic import BaseModel

from casefile.config import Settings
from casefile.enums import PersonRole, RecordKind
from casefile.models import Agency, Case

DEFAULT_KINDS = [RecordKind.BWC, RecordKind.DASHCAM, RecordKind.CALL_911, RecordKind.CAD,
                 RecordKind.REPORT]  # fmt: skip
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Requests are public records themselves (some portals publish them), so outbound text names
# only subjects (already public via booking logs), falling back to officers. Victims and
# witnesses stay in the DB and never go out: Marsy's Law lets Florida victims keep their
# identity confidential.
LETTER_ROLES = (PersonRole.SUBJECT, PersonRole.OFFICER)


class PersonIn(BaseModel):
    name: str
    role: PersonRole = PersonRole.OTHER


class DraftInput(BaseModel):
    state: str
    agency_name: str
    incident_date: date | None = None
    incident_time: time | None = None
    location: str | None = None
    incident_ref: str | None = None
    people: list[PersonIn] = []
    kinds: list[RecordKind] = list(DEFAULT_KINDS)
    reply_to: str | None = None
    requester_name: str | None = None
    fee_threshold: int = 25
    today: date


Severity = Literal["error", "warning"]


@dataclass(frozen=True)
class Rule:
    field: str
    message: str
    ok: Callable[[DraftInput], bool]
    applies: Callable[[DraftInput], bool] = lambda d: True
    severity: Severity = "error"


@dataclass(frozen=True)
class StateSpec:
    code: str
    template: str
    statute: Callable[[DraftInput], str]
    rules: list[Rule]


@dataclass
class ValidationResult:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.errors


class TemplateValidationError(ValueError):
    def __init__(self, result: ValidationResult):
        self.result = result
        super().__init__("; ".join(result.errors))


@dataclass(frozen=True)
class Rendered:
    body: str
    statute: str
    warnings: list[str]


def _has_bwc(d: DraftInput) -> bool:
    return RecordKind.BWC in d.kinds


def _looks_specific(loc: str | None) -> bool:
    """Street address or intersection, not just a city: has a digit or an '&'/'and'/'at'."""
    if not loc:
        return False
    return bool(re.search(r"\d", loc) or re.search(r"(&|\band\b|\bat\b|/)", loc, re.I))


COMMON_RULES = [
    Rule("kinds", "at least one record kind must be requested", lambda d: bool(d.kinds)),
    Rule("incident_date", "incident date is required to locate records",
         lambda d: d.incident_date is not None),
    Rule("reply_to", "reply-to email missing or invalid (set CASEFILE_REPLY_TO in .env)",
         lambda d: bool(d.reply_to and EMAIL_RE.match(d.reply_to))),
    Rule("incident_date", "incident date is in the future",
         lambda d: d.incident_date is None or d.incident_date <= d.today),
]  # fmt: skip

STATES: dict[str, StateSpec] = {
    # Fla. Stat. ch. 119: no required fields; anonymous requests and no stated purpose are OK.
    "FL": StateSpec(
        code="FL",
        template="fl.j2",
        statute=lambda d: "Fla. Stat. ch. 119",
        rules=[
            *COMMON_RULES,
            Rule(
                "location",
                "no location: the agency may struggle to find the records",
                lambda d: bool(d.location),
                severity="warning",
            ),
            Rule(
                "incident_time",
                "no approximate time: BWC searches are by time window",
                lambda d: d.incident_time is not None,
                _has_bwc,
                "warning",
            ),
        ],
    ),
    # Tex. Gov't Code ch. 552; BWC requests additionally need the four items of
    # Tex. Occ. Code s. 1701.661(a). Those rules apply only when BWC is requested.
    "TX": StateSpec(
        code="TX",
        template="tx.j2",
        statute=lambda d: (
            "Tex. Gov't Code ch. 552" + ("; Tex. Occ. Code § 1701.661" if _has_bwc(d) else "")
        ),
        rules=[
            *COMMON_RULES,
            Rule(
                "incident_time",
                "§1701.661(a) requires the approximate time of the recording",
                lambda d: d.incident_time is not None,
                _has_bwc,
            ),
            Rule(
                "location",
                "§1701.661(a) requires the specific location of the recording",
                lambda d: bool(d.location and d.location.strip()),
                _has_bwc,
            ),
            Rule(
                "location",
                "location looks vague (no street number or intersection); "
                "§1701.661(a) asks for a specific location",
                lambda d: _looks_specific(d.location),
                _has_bwc,
                "warning",
            ),
            Rule(
                "people",
                "§1701.661(a) requires the name of at least one person who is a "
                "subject of the recording; add a subject or officer with "
                "`casefile case add-person` (victims/witnesses are never named in requests)",
                lambda d: any(p.name.strip() and p.role in LETTER_ROLES for p in d.people),
                _has_bwc,
            ),
        ],
    ),
}


def supported_states() -> list[str]:
    return sorted(STATES)


def validate(d: DraftInput) -> ValidationResult:
    spec = STATES.get(d.state)
    if spec is None:
        return ValidationResult(errors=[f"no template for state {d.state!r}; "
                                        f"supported: {', '.join(supported_states())}"])  # fmt: skip
    res = ValidationResult()
    for r in spec.rules:
        if r.applies(d) and not r.ok(d):
            (res.errors if r.severity == "error" else res.warnings).append(
                f"{r.field}: {r.message}"
            )
    return res


def _longdate(d: date) -> str:
    return f"{d:%B} {d.day}, {d.year}"


def _clock(t: time) -> str:
    return f"{(t.hour % 12) or 12}:{t.minute:02d} {'AM' if t.hour < 12 else 'PM'}"


_env = Environment(
    loader=PackageLoader("casefile", "templates"),
    undefined=StrictUndefined,
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
    autoescape=False,  # plain-text letters, never rendered as HTML
)
_env.filters["longdate"] = _longdate
_env.filters["clock"] = _clock


def render(d: DraftInput) -> Rendered:
    """Validate then render. Raises TemplateValidationError if any error-level rule fails."""
    result = validate(d)
    if not result.ok:
        raise TemplateValidationError(result)
    spec = STATES[d.state]
    ctx = d.model_dump()
    ctx["kinds"] = [k.value for k in d.kinds]
    # Defense in depth: even if a caller passes victims/witnesses, they never reach the text.
    ctx["people"] = [
        {"name": p.name, "role": p.role.value} for p in d.people if p.role in LETTER_ROLES
    ]
    body = _env.get_template(spec.template).render(**ctx)
    body = re.sub(r"\n{3,}", "\n\n", body).strip() + "\n"
    return Rendered(body=body, statute=spec.statute(d), warnings=result.warnings)


def letter_people(case: Case) -> list[PersonIn]:
    by_role = {r: [PersonIn(name=p.name, role=r) for p in case.people if p.role == r]
               for r in LETTER_ROLES}  # fmt: skip
    return by_role[PersonRole.SUBJECT] or by_role[PersonRole.OFFICER]


def build_input(
    case: Case, agency: Agency, kinds: list[RecordKind], settings: Settings, today: date
) -> DraftInput:
    people = letter_people(case)
    return DraftInput(
        state=agency.state,
        agency_name=agency.name,
        incident_date=case.incident_date,
        incident_time=case.incident_time_approx,
        location=case.location_text,
        incident_ref=case.incident_ref,
        people=people,
        kinds=kinds,
        reply_to=settings.reply_to,
        requester_name=settings.requester_name,
        fee_threshold=settings.fee_estimate_threshold,
        today=today,
    )
