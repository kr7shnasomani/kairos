"""
Pydantic models — Document (Layer 2: Immutable Vault, Layer 3: Extraction)
"""

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, Field, StringConstraints, computed_field

from api.models.asset import ASSET_TAG_PATTERN


class SynthesizeRequest(BaseModel):
    # Bounded: one request can fan out to several paid provider calls.
    query: str = Field(..., max_length=2000)
    # Accepted and IGNORED. The server retrieves its own evidence and derives the safety category
    # itself, because a gate that reads authority, confidence and category from the request body can
    # be cleared by whoever writes the request. Kept in the schema so existing
    # clients, which still send both, keep working.
    context: list[dict[str, Any]] = Field(
        default_factory=list, max_length=50, description="Ignored. Evidence is retrieved server-side."
    )
    query_category: str | None = Field(None, max_length=64, description="Ignored. The category is derived server-side.")
    as_of: str | None = Field(None, max_length=64, description="ISO8601 time-travel point for retrieval")


class SynthesizeResponse(BaseModel):
    answer: str | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    confidence: float | None = None
    refused: bool = False
    refusal_reason: str | None = None
    safety_critical: bool = False
    sources_used: list[int] = Field(default_factory=list)
    uncertainty: str | None = None
    model: str | None = None
    message: str | None = None
    # True when every synthesis provider returned HTTP 429. Without this the caller cannot tell an
    # exhausted quota from a model that had nothing to say — they look identical (answer=None), and
    # a benchmark scores the difference as poor answer quality. `LLMService` has always set this on
    # its result dict; the response model simply dropped it on the way out.
    rate_limited: bool = False
    # Open engineering-track conflicts awaiting MoC resolution that touch an asset cited in this
    # answer. ARCHITECTURE.md Layer 7 / Flow C: "every query touching that fact displays an
    # explicit warning banner identifying the pending MoC by number" — the graph is not updated
    # until the MoC is signed, so an answer drawn from that asset must say the value is contested.
    pending_moc: list[dict[str, Any]] = Field(default_factory=list)
    # Values an approved change replaced that a source of this answer still gives; null when nobody could check.
    old_values: list[dict[str, Any]] | None = Field(default_factory=list)


class AnswerFeedbackRequest(BaseModel):
    """Phase-2 single-tap rating on a synthesized answer (Layer 12 trust loop)."""

    # Bounded: each lands whole in a permanent audit row, and the demo account may post it.
    query: str = Field(..., max_length=2000)
    rating: str = Field(..., pattern="^(accurate|missing_context|incorrect)$")
    note: str | None = Field(None, max_length=2000)
    sources_used: list[int] = Field(default_factory=list, max_length=50)
    model: str | None = Field(None, max_length=128)


class RCAPackRequest(BaseModel):
    # Bounded and non-empty: an empty or unknown asset used to run a full paid investigation on nothing.
    asset_id: Annotated[str, StringConstraints(strip_whitespace=True, pattern=ASSET_TAG_PATTERN)]
    incident_date: datetime
    failure_code: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
    include_quarantine: bool = False


class RCAPackResponse(BaseModel):
    asset_id: str
    incident_date: str
    failure_code: str
    timeline: list[dict[str, Any]] = Field(default_factory=list)
    hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    # Hypotheses the check against their cited text did not support, with the reason: shown, not hidden.
    dropped_hypotheses: list[dict[str, Any]] = Field(default_factory=list)
    # The agent's lookups in order: tool, args, why, and what it found.
    investigation: list[dict[str, Any]] = Field(default_factory=list)
    supporting_documents: list[dict[str, Any]] = Field(default_factory=list)
    # Sensor readings before the failure against a normal period; `status` says when there are none or they are simulated.
    operating_conditions: dict[str, Any] | None = None
    confidence: float | None = None
    refused: bool = False
    synthesis_available: bool = False
    # Same Layer-7 disclosure as SearchResponse/SynthesizeResponse — an RCA hypothesis built on an
    # asset whose parameters are under MoC dispute must say so.
    pending_moc: list[dict[str, Any]] = Field(default_factory=list)


class VaultDocument(BaseModel):
    document_id: str
    sha256_hash: str
    file_name: str
    file_size_bytes: int
    mime_type: str
    document_type: str
    authority_level: int = Field(..., ge=1, le=5)
    source_system: str
    vault_url: str | None = Field(None, description="Where the file is kept; `GET /documents/{document_id}/artifact-url` makes a link that opens it")
    ingested_at: datetime
    ingested_by: str
    ingested_by_name: str | None = Field(None, description="Display name (or email) of the uploader, when resolvable")
    status: str = Field(..., description="active, superseded, archived, disputed")
    version_chain: str | None = Field(None, description="document_id this supersedes (new version → old version pointer)")
    superseded_by: str | None = Field(None, description="document_id of the version that replaced this one, on a superseded document")
    asset_links: list[str] = Field(default_factory=list, description="Linked canonical asset IDs")
    attached_to: str | None = Field(None, description="document_id of the email this file came attached to")
    attachments: list[dict[str, Any]] = Field(default_factory=list, description="On an email: each attachment's `name`, its `document_id` in the vault, and in `skipped` why it was not read")
    # Layer 2 IAM-derived permission tags, stamped at ingestion. Declared as a
    # `list[str]` before it was ever populated, which could not carry the structured tags the
    # spec describes: {site_id, required_action, classification, ingested_by, derived_from}.
    access_tags: dict[str, Any] = Field(default_factory=dict)
    # The same test `tenant.guard_document` applies to a demo write, so the page offers the demo
    # account only the actions the API will take.
    showcase: bool = False
    field_note: dict[str, Any] | None = Field(
        None, description="On an approved field note (`PROMOTED-` id, no stored file): its text, when it was recorded, who approved it and when",
    )

    @computed_field
    @property
    def extraction_path(self) -> str:
        """Whether this document's text was read off an image or parsed from digital structure.
        A PDF is read natively when it has a text layer and through OCR when it is a scan, and the
        path taken is not stored, so it is "pdf" rather than a guess that every PDF was native."""
        if self.mime_type.startswith("image/"):
            return "ocr"
        return "pdf" if self.mime_type == "application/pdf" else "native"

    @computed_field
    @property
    def handwriting_suspect(self) -> bool:
        """
        Layer 3: image-path documents are where handwriting lives — field inspection forms and
        shift logs. Derived here rather than in the frontend so the rule has one definition, and
        surfaced as a *flag* rather than a confidence penalty: lowering the score would push these
        under the 0.7 quarantine threshold and quietly drop real facts out of the canonical graph.

        Engineering drawings are excluded. A P&ID is an image and goes through the vision path,
        but it carries no handwriting — flagging it would put a "handwriting suspect" caution on
        every drawing in the vault and teach reviewers to ignore the badge.
        """
        return self.mime_type.startswith("image/") and self.document_type != "pid_drawing"


class DocumentStatus(BaseModel):
    document_id: str
    pipeline_stage: str = Field(
        ...,
        description="queued, ocr_running, ner_running, graph_linking, vector_indexing, review_required, rejected, complete, failed"
    )
    progress_percent: int = Field(..., ge=0, le=100)
    ocr_confidence: float | None = None
    ner_entity_count: int | None = None
    graph_edges_created: int | None = None
    review_items_pending: int = 0
    error: str | None = None
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class ExtractedEntity(BaseModel):
    entity_type: str = Field(..., description="asset_tag, process_parameter, material, person, date, regulation, failure_mode")
    value: str
    normalized_value: str | None = None
    confidence: float = Field(..., ge=0.0, le=1.0)
    span_start: int | None = None
    span_end: int | None = None
    linked_asset_id: str | None = None
    requires_review: bool = False


class ExtractionResult(BaseModel):
    document_id: str
    extraction_model: str
    entities: list[ExtractedEntity] = Field(default_factory=list)
    graph_edges_created: int = 0
    vector_chunks_indexed: int = 0
    review_items: list[dict[str, Any]] = Field(default_factory=list)
    extracted_at: datetime = Field(default_factory=datetime.utcnow)
    # Layer 3: whether the text was read off an image or parsed from a digital document.
    # Handwriting only occurs on the image path, and the architecture asks for it to be
    # "flagged explicitly in the extraction output" — as a marker, not a confidence penalty.
    extraction_path: str = "unknown"
    handwriting_suspect: bool = False
    # Entity extraction stops at `NER_TEXT_BUDGET`; search indexes the whole text. Null when no text is indexed.
    characters_read: int | None = Field(None, description="Characters read for names and tags")
    characters_total: int | None = Field(None, description="Characters of text in the document")
    limits_unread: bool = Field(False, description="The model did not answer, so the limits were not read. Sending the same file again retries")
    not_read: str | None = Field(None, description="Parts of the file that were seen and not read, such as pictures beside the text, in words")


class SearchResult(BaseModel):
    document_id: str
    asset_id: str | None = None
    document_type: str
    title: str
    snippet: str
    authority_level: int
    status: str
    relevance_score: float
    retrieval_method: str = Field(..., description="exact, semantic, graph")
    is_quarantine: bool = False
    vault_url: str | None = None
    occurred_at: str | None = Field(None, description="The document's own date; null when it carries none")


class SearchResponse(BaseModel):
    query: str
    results: list[SearchResult]
    total: int
    synthesis: None = None
    retrieval_methods: list[str] = Field(default_factory=list)
    # Layer 7: assets cited here that sit under an unresolved engineering-track conflict. The
    # canonical graph is deliberately not updated while a MoC is open, so results drawn from
    # such an asset are reporting a value under formal dispute. Previously only synthesized
    # answers carried this, so the same asset was flagged on one surface and silent on another.
    pending_moc: list[dict[str, Any]] = Field(default_factory=list)


class PromoteQuarantineRequest(BaseModel):
    authority_level: int = Field(..., ge=1, le=5, description="1=Regulatory 2=Engineering 3=OEM 4=Procedure 5=Field")
    relationship_type: str = Field(..., description="Neo4j relationship type for the promoted edge, e.g. DOCUMENTED_BY")
    # Defaults to `field_observation`, not `procedure`: quarantine holds field inputs, and a promoted
    # one typed as a procedure satisfied every clause requiring a documented procedure.
    document_type: str = Field("field_observation", description="Type of document for the promoted edge: field_observation, inspection_report, procedure, …")
    notes: str | None = None
    rev: int | None = Field(None, description="`session_context.rev` of the item as it was shown. A newer one is refused with 409.")


class RejectMocRequest(BaseModel):
    """Why a change was refused. Kept in the audit log and shown on the MoC."""

    reason: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class SettleRecheckRequest(BaseModel):
    """A reviewer's answer on a brief reported as incorrect. No document named means the brief was right."""

    wrong_document_ids: list[Annotated[str, StringConstraints(max_length=128)]] = Field(default_factory=list, max_length=50)
    note: str | None = Field(None, max_length=2000)
    rev: int | None = Field(None, description="`session_context.rev` of the item as it was shown. A newer one is refused with 409.")


class AnswerInfoRequest(BaseModel):
    """The submitter's answer to a reviewer's question about their item."""

    answer: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class RequestQuarantineInfoRequest(BaseModel):
    """A durable, reviewer-authored follow-up request for a pending item."""

    note: str = Field(..., min_length=1, max_length=2000)
