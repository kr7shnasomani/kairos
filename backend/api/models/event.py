"""
Pydantic models — Events (Layer 8: Operational Event Subscription)
"""

import json
import re
import unicodedata
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, field_validator, model_validator


def _gen_event_id() -> str:
    return str(uuid.uuid4())


# Free text lands in JSONB, the Redis stream and the brief prompt; only the 30 MB proxy cap bounded it.
FreeText = Annotated[str, Field(max_length=4000)]
OptionalFreeText = Annotated[str | None, Field(max_length=4000)]


# An id from a source system. Bounded: it goes into a Redis key, a graph node and the brief.
EventRef = Annotated[str, Field(min_length=1, max_length=200)]


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _in_range(value: datetime | None) -> datetime | None:
    """A time without a zone is UTC by contract. A handover in the year 9999 was accepted, and its brief failed for good."""
    if value is None:
        return None
    value = value.replace(tzinfo=UTC) if value.tzinfo is None else value
    if not datetime(2000, 1, 1, tzinfo=UTC) <= value <= datetime(2100, 1, 1, tzinfo=UTC):
        raise ValueError("must be between the years 2000 and 2100")
    return value


PlannedTime = Annotated[datetime, AfterValidator(_in_range)]

_MOST_EXTRA, _MOST_TEXT = 8000, 4000
_EMPTY_TEXT = frozenset({"description", "findings", "failure_code", "alarm_description", "tag_out_reason", "work_area"})
_LONG_TEXT = _EMPTY_TEXT - {"failure_code"} | {"close_notes"}
_TIMES = frozenset({"occurred_at", "received_at", "planned_start", "expected_return_date", "handover_time"})


def _cut(text: str, most: int) -> str:
    return text if len(text) <= most else f"{text[:most - 80]} … (cut here, {len(text)} letters in the source system)"


# What a system writes when there is no date: nothing, the first year it knows, or the last.
_NO_DATE_RE = re.compile(r"|(?:0001|1899|1900)-?(?:01|12)-?(?:0[01]|3[01])(?:\D.*)?")
_OPEN_END_RE = re.compile(r"(?:9999|2999|2199)-?12-?31(?:\D.*)?")


def _as_time(value: Any) -> Any:
    """SAP's own ways to write a time: "20261231", "20261231140000", and zeros for none. "31.12.2026" reads one way only,
    "31/12/2026" does not in every country, so that one is refused."""
    text = str(value).strip() if isinstance(value, str | int) and not isinstance(value, bool) else ""
    if text and not text.strip("0-:. T"):
        return None
    if ms := re.fullmatch(r"/Date\((-?\d{1,15})(?:[+-]\d{4})?\)/", text):
        return int(ms[1]) / 1000
    if re.fullmatch(r"(?:19|20)\d{6}(?:\d{6})?", text):
        return "-".join((text[:4], text[4:6], text[6:8])) + (f"T{text[8:10]}:{text[10:12]}:{text[12:]}" if len(text) > 8 else "T00:00:00")
    if m := re.fullmatch(r"((?:19|20)\d\d)(\d\d)(\d\d)T(\d\d)(\d\d)(\d\d)?(.*)", text):
        text = f"{m[1]}-{m[2]}-{m[3]}T{m[4]}:{m[5]}:{m[6] or '00'}{m[7]}"
    elif m := re.fullmatch(r"(\d{1,2})\.(\d{1,2})\.((?:19|20)\d\d)(?:[ T](\d\d:\d\d(?::\d\d)?.*))?", text):
        text = f"{m[3]}-{int(m[2]):02}-{int(m[1]):02}T{m[4] or '00:00:00'}"
    if m := re.fullmatch(r"(\d{4}-\d\d-\d\d)[ T]24:00(?::00)?(.*)", text):  # midnight at the end of that day
        try:
            return f"{date.fromisoformat(m[1]) + timedelta(days=1)}T00:00:00{m[2]}"
        except ValueError:
            return value
    return re.sub(r"\s+(?=[+-]\d\d:?\d\d$)", "", text) if isinstance(value, str) else value


def _kept(extra: dict[str, Any]) -> dict[str, Any]:
    """What the sender sent, within a bound. The longest texts are cut and say so: a short "do not enter" beside a long list is kept."""
    said = {str(k)[:100]: v for k, v in list(extra.items())[:200]}
    size = {k: len(json.dumps(v, default=str)) for k, v in said.items()}
    each = _MOST_EXTRA
    while sum(min(n, each + 100) + len(k) for k, n in size.items()) > _MOST_EXTRA and each > 20:
        each = each * 3 // 4
    return {k: v if size[k] <= each + 100 else _cut(v if isinstance(v, str) else json.dumps(v, default=str, ensure_ascii=False), each + 80) for k, v in said.items()}


class BaseEvent(BaseModel):
    # Many systems number their work orders and send null for an empty text.
    model_config = ConfigDict(coerce_numbers_to_str=True)

    event_id: EventRef = Field(default_factory=_gen_event_id)
    source_system: str = Field(..., description="SAP_PM, Maximo, DCS, PTW_system, manual")
    site_id: str
    occurred_at: datetime = Field(default_factory=_utc_now)
    received_at: datetime = Field(default_factory=_utc_now)
    extra: dict[str, Any] = Field(default_factory=dict, description="What the source system sent that Kairos has no field for")

    @model_validator(mode="before")
    @classmethod
    def _keep_what_has_no_field(cls, data: Any) -> Any:
        """A permit's own isolation points and its end date were dropped, and the sender was told "accepted". Kept under
        `extra`, never beside the fields: a sender could otherwise set what only Kairos sets on an event."""
        if not isinstance(data, dict):
            return data
        known = {k: v for k, v in data.items() if k in cls.model_fields and not (k == "extra" and not isinstance(v, dict))}
        extra = {**known.get("extra", {}), **{str(k): v for k, v in data.items() if k not in known and v is not None}}
        for k, v in list(known.items()):
            if k in _TIMES:
                said = v.strip() if isinstance(v, str) else None
                if said is not None and not cls.model_fields[k].is_required() and (_NO_DATE_RE.fullmatch(said) or k not in ("occurred_at", "received_at") and _OPEN_END_RE.fullmatch(said)):
                    if said:
                        extra[k] = said
                    del known[k]
                    continue
                known[k] = v = _as_time(v)
            if k == "event_type" and v != cls.model_fields[k].default:  # the sender's own word for it: the address says what it is
                extra["event_type"] = known.pop(k)
            elif v is None and k in _EMPTY_TEXT | {"result"}:
                known[k] = ""
            elif k == "asset_ids" and isinstance(v, str):
                known[k] = [tag for part in re.split(r"[,;\n]", v) if (tag := part.strip())]
            elif k in _LONG_TEXT | {"result"} and isinstance(v, bool | list | dict):
                known[k] = _cut("; ".join(map(str, v)) if isinstance(v, list) else str(v), _MOST_TEXT)
            elif v is None and k in ("severity", "acknowledged_by", "alarm_tag"):
                known[k] = "not given"
            elif v is None and not cls.model_fields[k].is_required():
                del known[k]
            elif k in _LONG_TEXT and isinstance(v, str):
                known[k] = _cut(v, _MOST_TEXT)
        return {**known, "extra": _kept(extra)}

    @field_validator("occurred_at", "received_at")
    @classmethod
    def _assume_utc(cls, value: datetime) -> datetime:
        # A naive timestamp was stored as-is in the Event node while Postgres read it as UTC, so the
        # RCA timeline showed one work order at two different times. Naive input is UTC by contract.
        value = value.replace(tzinfo=UTC) if value.tzinfo is None else value
        # A wild clock value overflowed the correlation window after the event was stored, so every
        # retry failed again; a far-future one sat at the top of every timeline.
        if not datetime(2000, 1, 1, tzinfo=UTC) <= value <= _utc_now() + timedelta(days=1):
            raise ValueError("must be between the year 2000 and one day from now")
        return value

    @model_validator(mode="after")
    def _undated_event_happened_on_arrival(self):
        # The same instant, so `_store_event` can tell "no time was sent" from a real one.
        if "occurred_at" not in self.model_fields_set:
            self.occurred_at = self.received_at
        return self


class WorkOrderEvent(BaseEvent):
    work_order_id: EventRef
    asset_id: EventRef
    failure_code: Annotated[str, Field(max_length=200)] = ""
    description: FreeText
    assigned_technician_id: str | None = None
    priority: str = Field(default="normal", description="critical, high, normal, low")
    planned_start: PlannedTime | None = None
    close_notes: OptionalFreeText = None  # CMMS work order closeout notes — used by attribution worker
    event_type: Literal["work_order_created"] = "work_order_created"


class PTWEvent(BaseEvent):
    ptw_id: EventRef
    work_area: FreeText
    asset_ids: list[EventRef] = Field(..., max_length=200, description="All assets within the isolation boundary")
    ptw_type: str = Field(..., description="isolation, hot_work, confined_space, high_pressure_line")
    issuing_engineer_id: str
    event_type: Literal["ptw_generated"] = "ptw_generated"

    @field_validator("ptw_id")
    @classmethod
    def _one_spelling(cls, value: str) -> str:
        # "ptw-ab12 " counted as another permit, so the brief of PTW-AB12 could still be signed after a change.
        plain = "".join("-" if unicodedata.category(c) == "Pd" or c in "\u2212\u2043\u02d7\u2500" else c for c in "".join(c if unicodedata.category(c) == "No" else unicodedata.normalize("NFKC", c) for c in value) if unicodedata.category(c) != "Cf")
        if not (number := re.sub(r"\s*-\s*", "-", " ".join(plain.split())).upper()):
            raise ValueError("ptw_id is empty")
        return number


class ShiftHandoverEvent(BaseEvent):
    outgoing_shift_lead_id: EventRef
    incoming_shift_lead_id: EventRef
    handover_time: PlannedTime
    event_type: Literal["shift_handover"] = "shift_handover"


class AlarmEvent(BaseEvent):
    alarm_id: EventRef
    asset_id: EventRef
    alarm_tag: str
    alarm_description: FreeText
    severity: str = Field(..., description="critical, high, medium, low")
    acknowledged_by: str
    event_type: Literal["alarm_acknowledged"] = "alarm_acknowledged"


class EventAck(BaseModel):
    # Identity, role, time and signature are all server-side facts (token + clock). The fields stay
    # on the model so older clients still parse, but the handler ignores them: trusting them let
    # any role write an acknowledgement under someone else's name.
    user_id: str | None = None
    role: str | None = None
    acknowledged_at: datetime = Field(default_factory=_utc_now)
    signature: str | None = None
    notes: OptionalFreeText = None


class DeviationFlagEvent(BaseModel):
    asset_id: EventRef
    description: FreeText
    affected_topology_path: OptionalFreeText = None
    flag_id: uuid.UUID | None = Field(None, description="Made by the sender. The same flag sent again is filed once")
    flagged_at: datetime | None = Field(None, description="When it was made, if it waited on the phone (ISO 8601)")

    @field_validator("description")
    @classmethod
    def _not_a_drawing_record(cls, value: str) -> str:
        # The text becomes the review item's whole `content`, and a drawing's stored topology is found by
        # this prefix: a note that began with it was read as that drawing, valves and all.
        if value.startswith("PID_TOPOLOGY_MANIFEST:"):
            raise ValueError("The description cannot start with PID_TOPOLOGY_MANIFEST:")
        return value


class DeviationFlagResolveRequest(BaseModel):
    resolution: str = Field(..., description="'promoted' or 'disputed'")
    moc_warranted: bool = Field(False, description="ignored on a dismissal")
    notes: OptionalFreeText = None


class PlantStateEvent(BaseModel):
    site_id: str
    # Checked here, not only by the table's CHECK constraint: a bad value was a failed insert and a 500.
    state: Literal["normal", "turnaround", "shutdown", "emergency"]
    expires_at: PlannedTime | None = None


class TagOutEvent(BaseEvent):
    asset_id: EventRef
    tag_out_reason: FreeText
    performed_by: str | None = None  # source-system claim only; the audit actor is the token's user
    expected_return_date: PlannedTime | None = None
    event_type: Literal["equipment_tag_out"] = "equipment_tag_out"


class InspectionCompleteEvent(BaseEvent):
    asset_id: EventRef
    inspection_type: EventRef
    result: str = Field(..., description="passed, failed, conditional")
    performed_by: str | None = None  # source-system claim only; the audit actor is the token's user
    findings: FreeText = ""
    document_id: str | None = None
    # A reporter may lower this (below 0.7 routes the finding to quarantine) but cannot raise the
    # evidence edge above INSPECTION_EVIDENCE_CONFIDENCE (routers/events.py).
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    event_type: Literal["inspection_complete"] = "inspection_complete"
