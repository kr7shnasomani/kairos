"""
Pydantic models — Asset (Layer 1: MDM Backbone)
"""

import re
import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Any

from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, WrapValidator


class Asset(BaseModel):
    asset_id: str = Field(..., description="Canonical asset ID from EAM/ERP golden record")
    tag_number: str
    name: str
    equipment_class: str
    criticality: str = Field(..., description="safety_critical, critical, non_critical")
    site_id: str
    facility_id: str
    parent_asset_id: str | None = None
    status: str = Field(default="active", description="active, decommissioned, under_review")
    eam_source: str = Field(..., description="SAP_PM, Maximo, Infor_EAM, manual")
    identity_confirmed_by: str | None = None
    identity_confirmed_at: datetime | None = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


# A tag is used in URLs and graph keys: a "/" or "#" in one broke every link to the asset.
ASSET_TAG_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$"


def _readable(value: str) -> str:
    value = " ".join(value.split())
    if not any(c.isalnum() for c in value) or any(unicodedata.category(c) in ("Cc", "Cs") for c in value):
        raise ValueError("has no letter or digit, or has a character that cannot be stored")
    return value


_NO_TAG_RE = re.compile(r"[\W_]*|\W*(?:n\W?a|tb[acd]|none|nil|null|nan|unknown|not (?:given|known|assigned|applicable|available))\W*", re.IGNORECASE)


def _given(value: Any) -> Any:
    """An empty cell, "N/A" and "TBD" are no id: the first such row became a machine, and every later one "was there already"."""
    return None if isinstance(value, str) and _NO_TAG_RE.fullmatch(value) else value


def _named(value: str) -> str:
    if _NO_TAG_RE.fullmatch(value):
        raise ValueError("is no tag. Give the one that is on the machine")
    return value


# A tag as the plant writes it ("P-101 A/B", "=1LAB10+AP001"). The id is made from it (`asset_register.safe_id`).
PlantTag = Annotated[str, Field(min_length=1, max_length=200), AfterValidator(_readable)]
OptionalTag = Annotated[PlantTag | None, BeforeValidator(_given)]
OwnTag = Annotated[PlantTag, AfterValidator(_named)]
AssetName = Annotated[str, Field(min_length=1, max_length=500)]


class AssetCreate(BaseModel):
    asset_id: OptionalTag = Field(None, description="Canonical ID from EAM. Made from the tag when it is not given")
    tag_number: OwnTag
    name: AssetName
    equipment_class: AssetName
    criticality: str = Field(..., pattern="^(safety_critical|critical|non_critical)$")
    site_id: str
    facility_id: str
    parent_asset_id: OptionalTag = None
    eam_source: str = "manual"
    confirmed_by_user_id: str = Field(..., min_length=1, description="Human authority confirming this identity — required, no AI-inferred identities")


class AssetImportRow(BaseModel):
    """One row of an EAM golden-record import.

    Deliberately has no `confirmed_by_user_id`, unlike `AssetCreate`. On a bulk import the
    confirming authority is the person uploading the record, taken from the verified token —
    asking them to repeat their own id on all 5,000 rows invites a caller to put someone
    else's id there. Layer 1's per-asset human bootstrap is for assets *missing* from the
    golden record; the golden record itself is a deterministic import.
    """

    model_config = ConfigDict(extra="allow", coerce_numbers_to_str=True)  # so a column that Kairos does not use is named in the reply

    asset_id: OptionalTag = Field(None, description="Canonical ID from EAM, auto-generated if absent")
    tag_number: OwnTag
    name: AssetName
    equipment_class: AssetName
    criticality: str = Field(..., pattern="^(safety_critical|critical|non_critical)$")
    site_id: str = Field(..., min_length=1)
    facility_id: str = Field(..., min_length=1)
    parent_asset_id: OptionalTag = None
    eam_source: str = Field(default="manual", description="SAP_PM, Maximo, Infor_EAM, manual")


class UnreadableRow(BaseModel):
    """A row that is not an asset, with the reason. Checked row by row: one odd row refused a list of 5,000."""

    asset_id: str | None = None
    error: str


def _row_or_reason(value: Any, check: Any) -> Any:
    try:
        return check(value)
    except ValidationError as exc:
        given = value if isinstance(value, dict) else {}
        name = given.get("asset_id") or given.get("tag_number")
        return UnreadableRow(
            asset_id=str(name)[:200] if name else None,
            error=". ".join(f"{'.'.join(map(str, e['loc'])) or 'the row'}: {e['msg']}" for e in exc.errors()[:3]),
        )


class AssetBulkImport(BaseModel):
    """Layer 1 golden-record bootstrap: the bulk half of the MDM import.

    `max_length` is a guard, not a target — an import larger than this should be split, so a
    single failed request never costs a caller a whole plant's worth of work.
    """

    assets: list[Annotated[AssetImportRow, WrapValidator(_row_or_reason)]] = Field(..., min_length=1, max_length=5000)
