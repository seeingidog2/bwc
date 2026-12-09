"""Domain enums. Stored as varchar + CHECK (not native PG enums) so migrations stay cheap."""

from enum import StrEnum


class RequestStatus(StrEnum):
    DRAFTED = "drafted"
    APPROVED = "approved"
    SUBMITTED = "submitted"
    ACKNOWLEDGED = "acknowledged"
    FEE_QUOTED = "fee_quoted"
    PAID = "paid"
    PARTIALLY_FULFILLED = "partially_fulfilled"
    APPEALED = "appealed"
    FULFILLED = "fulfilled"
    DENIED = "denied"
    WITHDRAWN = "withdrawn"
    CLOSED_ABANDONED = "closed_abandoned"


class ActorKind(StrEnum):
    HUMAN = "human"
    SYSTEM = "system"
    LLM = "llm"


class EventKind(StrEnum):
    STATUS_CHANGE = "status_change"
    BODY_EDIT = "body_edit"
    NOTE = "note"
    EMAIL_IN = "email_in"
    EMAIL_OUT = "email_out"
    FOLLOW_UP = "follow_up"
    FEE_UPDATE = "fee_update"
    RATE_LIMIT_OVERRIDE = "rate_limit_override"
    FIELD_UPDATE = "field_update"
    ITEM_UPDATE = "item_update"


class RecordKind(StrEnum):
    BWC = "bwc"
    DASHCAM = "dashcam"
    CALL_911 = "911"
    CAD = "cad"
    REPORT = "report"
    OTHER = "other"


class ItemStatus(StrEnum):
    PENDING = "pending"
    RECEIVED = "received"
    PARTIAL = "partial"
    DENIED = "denied"
    NO_RECORDS = "no_records"
    WITHDRAWN = "withdrawn"


class PortalType(StrEnum):
    GOVQA = "govqa"
    NEXTREQUEST = "nextrequest"
    JUSTFOIA = "justfoia"
    EMAIL_ONLY = "email_only"
    OTHER = "other"
    UNKNOWN = "unknown"


class AgencyType(StrEnum):
    SHERIFF = "sheriff"
    POLICE = "police"
    STATE = "state"
    OTHER = "other"


class CaseStatus(StrEnum):
    CANDIDATE = "candidate"
    REQUESTING = "requesting"
    WAITING = "waiting"
    IN_PRODUCTION = "in_production"
    PUBLISHED = "published"
    DROPPED = "dropped"


class DispositionStatus(StrEnum):
    """Criminal case status: drives Fla. Stat. 119.071(2)(c) active-investigation denials."""

    UNKNOWN = "unknown"
    ACTIVE_INVESTIGATION = "active_investigation"
    CHARGED_PENDING = "charged_pending"
    CLOSED = "closed"


class PersonRole(StrEnum):
    SUBJECT = "subject"
    OFFICER = "officer"
    WITNESS = "witness"
    VICTIM = "victim"
    OTHER = "other"


class FlagKind(StrEnum):
    PROFANITY = "profanity"
    PII_NAME = "pii_name"
    PII_ADDRESS = "pii_address"
    PII_PHONE = "pii_phone"
    PII_PLATE = "pii_plate"
    PII_OTHER = "pii_other"
    FACE = "face"


class FlagStatus(StrEnum):
    SUGGESTED = "suggested"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class CitationKind(StrEnum):
    TRANSCRIPT = "transcript"
    ASSET_TIME = "asset_time"
    REPORT_PAGE = "report_page"
    URL = "url"


class InboundStatus(StrEnum):
    NEW = "new"
    APPLIED = "applied"  # facts written to the request (auto or by a human)
    NEEDS_REVIEW = "needs_review"
    IGNORED = "ignored"
    ERROR = "error"


# --- production hand-off (M6): values of the Remotion case-file schema (../style-guide) ---


class ScreenRole(StrEnum):
    """On-screen role of a person, as the overlay components know them."""

    DEPUTY = "deputy"
    OFFICER = "officer"
    SERGEANT = "sergeant"
    DISPATCHER = "dispatcher"
    CALLER = "caller"
    SUSPECT = "suspect"
    PASSENGER = "passenger"
    WITNESS = "witness"
    VICTIM = "victim"
    BYSTANDER = "bystander"
    NARRATOR = "narrator"


class SourceKind(StrEnum):
    BWC = "bwc"
    DASHCAM = "dashcam"
    CALL_911 = "911"
    CAD = "cad"
    REPORT = "report"
    AERIAL = "aerial"
    CCTV = "cctv"


class Act(StrEnum):
    CALL = "call"
    CONTACT = "contact"
    ESCALATION = "escalation"
    ARREST = "arrest"
    COURT = "court"


class ShotKind(StrEnum):
    FOOTAGE = "footage"
    CARD = "card"


class Layout(StrEnum):
    SINGLE = "single"
    SPLIT = "split"
    PIP = "pip"
    GRID = "grid"


class CardKind(StrEnum):
    ADVISORY = "advisory"
    CASEFILE = "casefile"
    OUTCOME = "outcome"


class RedactionKind(StrEnum):
    FACE = "face"
    PLATE = "plate"
    SCREEN = "screen"
    DOCUMENT = "document"
    OTHER = "other"


class RedactionStatus(StrEnum):
    """A track is a suggestion until a human decides. pending blocks the export."""

    PENDING = "pending"
    BLUR = "blur"
    KEEP = "keep"  # real, but stays visible (an on-duty officer, an agency vehicle)
    FALSE = "false"  # not a face / not a plate


class RedactionSource(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"
