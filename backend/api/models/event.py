"""
Pydantic models — Events (Layer 8: Operational Event Subscription)
"""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


def _gen_event_id() -> str:
    return str(uuid.uuid4())


# Free text lands in JSONB, the Redis stream and the brief prompt; only the 30 MB proxy cap bounded it.
FreeText = Annotated[str, Field(max_length=4000)]
OptionalFreeText = Annotated[str | None, Field(max_length=4000)]


# An id from a source system. Bounded: it goes into a Redis key, a graph node and the brief.
EventRef = Annotated[str, Field(min_length=1, max_length=200)]


def _utc_now() -> datetime:
    return datetime.now(UTC)


class BaseEvent(BaseModel):
    event_id: EventRef = Field(default_factory=_gen_event_id)
    source_system: str = Field(..., description="SAP_PM, Maximo, DCS, PTW_system, manual")
    site_id: str
    occurred_at: datetime = Field(default_factory=_utc_now)
    received_at: datetime = Field(default_factory=_utc_now)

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
    failure_code: Annotated[str, Field(max_length=200)]
    description: FreeText
    assigned_technician_id: str | None = None
    priority: str = Field(default="normal", description="critical, high, normal, low")
    planned_start: datetime | None = None
    close_notes: OptionalFreeText = None  # CMMS work order closeout notes — used by attribution worker
    event_type: Literal["work_order_created"] = "work_order_created"


class PTWEvent(BaseEvent):
    ptw_id: EventRef
    work_area: FreeText
    asset_ids: list[EventRef] = Field(..., max_length=200, description="All assets within the isolation boundary")
    ptw_type: str = Field(..., description="isolation, hot_work, confined_space, high_pressure_line")
    issuing_engineer_id: str
    event_type: Literal["ptw_generated"] = "ptw_generated"


class ShiftHandoverEvent(BaseEvent):
    outgoing_shift_lead_id: EventRef
    incoming_shift_lead_id: EventRef
    handover_time: datetime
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
    expires_at: datetime | None = None


class TagOutEvent(BaseEvent):
    asset_id: EventRef
    tag_out_reason: FreeText
    performed_by: str | None = None  # source-system claim only; the audit actor is the token's user
    expected_return_date: datetime | None = None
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
