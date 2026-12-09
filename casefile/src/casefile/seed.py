"""Idempotent agency seeding from seeds/*.yaml. Never overwrites fields you've filled in."""

from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from casefile.enums import AgencyType, PortalType
from casefile.models import Agency

SEED_DIR = Path(__file__).resolve().parents[2] / "seeds"
TODO = "TODO"


def load_agencies(session: Session, path: Path) -> tuple[int, int]:
    doc: dict[str, Any] = yaml.safe_load(path.read_text())
    state = doc["state"]
    created = skipped = 0
    for a in doc["agencies"]:
        existing = session.execute(
            select(Agency).where(Agency.state == state, Agency.name == a["name"])
        ).scalar_one_or_none()
        if existing:
            skipped += 1
            continue
        session.add(
            Agency(
                state=state,
                name=a["name"],
                county=a.get("county"),
                agency_type=AgencyType(a.get("agency_type", "other")),
                portal_type=PortalType(a.get("portal_type", "unknown")),
                portal_url=a.get("portal_url") or TODO,
                records_email=a.get("records_email"),
                fee_notes=a.get("fee_notes"),
            )
        )
        created += 1
    session.flush()
    return created, skipped
