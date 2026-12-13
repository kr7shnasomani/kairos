"""
P&ID topology verification (Layer 3 extraction → Layer 7 canonical gate).

The architecture makes one requirement non-negotiable regardless of model accuracy: every
engineering drawing topology extraction must undergo *element-by-element* engineer verification
before it enters the canonical graph. Safety-critical topology — isolation boundaries and
instrumentation loops — cannot be treated as canonical until a qualified engineer has confirmed
each element.

No new storage. The ingestion pipeline (`workflows/document_pipeline.py`) already writes, per
element: a `Concept` node, an unverified `CONTAINS_TOPOLOGY_ELEMENT` edge, and a `quarantine_items`
row. Verification therefore *reuses* the quarantine review lifecycle and *promotes the existing
edge* — it does not create a parallel state machine.
"""

import asyncio
from datetime import UTC, datetime
from typing import Any

import structlog

from api.services import tenant

log = structlog.get_logger(__name__)

# Element groups whose extraction the architecture names as safety-critical. Until every element
# in these groups is confirmed, the drawing's topology is not canonical.
SAFETY_CRITICAL_GROUPS = frozenset({"isolation_boundaries", "instrumentation_loops"})

# The vision model was unavailable and a stand-in topology was stored. It is not engineering data
# for that drawing: it never counts as verified, never feeds coverage, and cannot be verified.
FIXTURE_SOURCE = "demo_fixture"


class TopologyGraphUnavailable(Exception):
    """The graph could not take an engineer's decision; `applied` lists the elements already saved."""

    def __init__(self, element_id: str, applied: list[str]):
        super().__init__(element_id)
        self.element_id = element_id
        self.applied = list(applied)


def is_fixture(manifest_context: dict | None) -> bool:
    """True when a topology manifest's `session_context` marks a fixture, not an extraction."""
    return (manifest_context or {}).get("topology_source") == FIXTURE_SOURCE


async def fixture_document_ids(supabase) -> set[str] | None:
    """Documents whose stored topology is a fixture. Their elements may carry `verified` edges in
    the graph (the demo loader once confirmed them), so every reader of verified topology (the
    Copilot's topology evidence, permit briefs, RCA evidence) drops elements from these documents.

    Returns None when the lookup fails. Callers must then fail closed (`fixture_exclusions`): an
    empty set here would have let a stand-in drawing's isolation points into a permit brief."""
    try:
        rows = await asyncio.to_thread(
            lambda: supabase.table("quarantine_items")
            .select("content")
            .like("content", "PID_TOPOLOGY_MANIFEST:*")
            .eq("session_context->>topology_source", FIXTURE_SOURCE)
            .execute()
        )
    except Exception as exc:  # noqa: BLE001 - callers fail closed on None, a brief or answer still renders
        log.warning("topology.fixture_lookup_failed", error=str(exc))
        return None
    return {r["content"].split(":", 1)[1] for r in (rows.data or []) if ":" in (r.get("content") or "")}


async def trusted_topology(supabase, asset_tag: str, rows: list[dict]) -> list[dict] | None:
    """The verified elements that may speak for `asset_tag`, each with its drawing's `site_id`.

    The graph finds a drawing by the tags printed on it, and anyone who can upload a drawing chooses
    those. A public demo drawing that names a real tag, verified in the demo, would otherwise supply
    the isolation points of the real equipment; two sites may also use one tag. So the drawing must
    belong to the asset's own plant and site, still be current, and not be a stand-in fixture.
    Returns None when a lookup fails: callers fail closed.
    """
    if not rows:
        return []
    fixtures = await fixture_document_ids(supabase)
    if fixtures is None:
        return None
    ids = sorted({r["document_id"] for r in rows if r.get("document_id")} - fixtures)
    if not ids:
        return []
    try:
        docs, assets = await asyncio.gather(
            asyncio.to_thread(
                lambda: supabase.table("documents").select("document_id, status, access_tags").in_("document_id", ids).execute()
            ),
            asyncio.to_thread(
                lambda: supabase.table("assets").select("site_id").eq("asset_id", asset_tag).limit(1).execute()
            ),
        )
    except Exception as exc:  # noqa: BLE001 - callers fail closed on None
        log.warning("topology.drawing_lookup_failed", asset_tag=asset_tag, error=str(exc))
        return None
    asset_site = assets.data[0].get("site_id") if assets.data else None
    sites = {}
    for d in docs.data or []:
        site = (d.get("access_tags") or {}).get("site_id")
        if d.get("status") == "superseded" or tenant.is_demo_document(d) != tenant.is_demo_id(asset_tag):
            continue
        # A drawing filed by an account with no site of its own carries none, so only a known mismatch counts.
        if not tenant.is_demo_id(asset_tag) and site and asset_site and site != asset_site:
            continue
        sites[d["document_id"]] = site
    return [{**r, "site_id": sites[r["document_id"]]} for r in rows if r.get("document_id") in sites]


def mark_fixture_blast_radius(report: dict, fixtures: set[str] | None) -> dict:
    """A fixture drawing's elements read as unverified in its blast radius, whatever the edge says
    (the demo loader once confirmed them). When the lookup failed, every drawing's are (fail closed)."""
    if fixtures is not None and report.get("document_id") not in fixtures:
        return report
    for item in report.get("affected", []):
        edge = item.get("edge") or {}
        if edge.get("relationship_type") == "CONTAINS_TOPOLOGY_ELEMENT":
            item["edge"] = {**edge, "verification_status": "unverified"}
    return report


def fixture_exclusions(fixtures: set[str] | None, rows: list[dict]) -> set[str]:
    """Document ids to keep out of evidence. When the fixture lookup failed, every P&ID drawing in
    `rows` (they need a `document_type` column), since any of them could be a fixture."""
    if fixtures is not None:
        return fixtures
    return {r["document_id"] for r in rows if r.get("document_type") == "pid_drawing"}


def as_fixture(summary: dict[str, Any], statuses: dict[str, dict[str, Any]]) -> tuple[dict, dict]:
    """The summary and per-element states for a fixture: nothing verified, never canonical. A fixture
    once showed "Canonical, safety-critical topology confirmed, 11 of 11" on a real drawing."""
    unverified = {k: {**v, "verification_status": "unverified"} for k, v in statuses.items()}
    return {
        **summary,
        "verification_status": "unverified",
        "elements_verified": 0,
        "elements_disputed": 0,
        "safety_critical_verified": 0,
        "canonical_ready": False,
    }, unverified

# An engineer's decision → the quarantine lifecycle state it maps onto.
# "corrected" is a confirmation carrying an edit, so it promotes like "confirmed".
_DECISION_TO_REVIEW_STATUS = {
    "confirmed": "promoted",
    "corrected": "promoted",
    "rejected": "disputed",
}

# Quarantine review state → the verification status the graph and the UI speak.
_REVIEW_STATUS_TO_VERIFICATION = {
    "promoted": "verified",
    "disputed": "disputed",
}


def _verification_of(review_status: str | None) -> str:
    """Anything not explicitly promoted or disputed is still unverified — including 'archived'."""
    return _REVIEW_STATUS_TO_VERIFICATION.get(review_status or "", "unverified")


class TopologyVerificationService:
    def __init__(self, supabase, graph=None):
        self.supabase = supabase
        self.graph = graph

    async def _element_rows(self, document_id: str) -> list[dict[str, Any]]:
        """
        Every per-element quarantine row for a drawing, excluding the topology manifest.

        The manifest is filtered **in Python, not in the query**. Element rows carry no
        `element_type` key at all, so a `.neq("session_context->>element_type", ...)` filter
        compares against SQL NULL — which yields NULL rather than TRUE and silently drops every
        element row. That returned an empty element map for drawings that plainly had elements.
        """
        result = await asyncio.to_thread(
            lambda: self.supabase.table("quarantine_items")
            .select("item_id, review_status, reviewer_id, reviewed_at, session_context")
            .eq("session_context->>source_document_id", document_id)
            .execute()
        )
        return [
            row
            for row in (result.data or [])
            if (row.get("session_context") or {}).get("element_type") != "topology_manifest"
        ]

    async def element_statuses(self, document_id: str) -> dict[str, dict[str, Any]]:
        """
        Per-element verification state, keyed by element id.

        This replaces a hardcoded `"verification_status": "unverified"` literal that made every
        element on every drawing render identically regardless of what a reviewer had actually done.
        """
        statuses: dict[str, dict[str, Any]] = {}
        for row in await self._element_rows(document_id):
            ctx = row.get("session_context") or {}
            element_id = ctx.get("id")
            if not element_id:
                continue
            statuses[str(element_id)] = {
                "item_id": str(row["item_id"]),
                "element_group": ctx.get("element_group", ""),
                "verification_status": _verification_of(row.get("review_status")),
                "reviewed_by": row.get("reviewer_id"),
                "reviewed_at": row.get("reviewed_at"),
            }
        return statuses

    @staticmethod
    def summarize(statuses: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """
        Roll per-element state up to the drawing.

        `verified` requires *every* element to be resolved and none disputed. A drawing with a
        single disputed element is not canonical, which is the entire point of the gate.
        """
        total = len(statuses)
        verified = sum(1 for s in statuses.values() if s["verification_status"] == "verified")
        disputed = sum(1 for s in statuses.values() if s["verification_status"] == "disputed")

        safety_total = sum(1 for s in statuses.values() if s["element_group"] in SAFETY_CRITICAL_GROUPS)
        safety_verified = sum(
            1
            for s in statuses.values()
            if s["element_group"] in SAFETY_CRITICAL_GROUPS and s["verification_status"] == "verified"
        )

        if total == 0:
            document_status = "unverified"
        elif verified == total:
            document_status = "verified"
        elif verified > 0 or disputed > 0:
            document_status = "partially_verified"
        else:
            document_status = "unverified"

        return {
            "verification_status": document_status,
            "elements_total": total,
            "elements_verified": verified,
            "elements_disputed": disputed,
            "safety_critical_total": safety_total,
            "safety_critical_verified": safety_verified,
            # The canonical gate: safety-critical topology confirmed element by element.
            "canonical_ready": safety_total > 0 and safety_verified == safety_total and disputed == 0,
        }

    async def verify_elements(
        self,
        document_id: str,
        decisions: list[dict[str, Any]],
        reviewer_id: str,
    ) -> dict[str, Any]:
        """
        Apply a batch of engineer decisions, then promote each confirmed element's existing graph
        edge. Returns the refreshed summary.

        Unknown element ids are reported rather than silently ignored — a reviewer confirming an
        element that is not in the drawing means the client and the graph disagree.
        """
        known = await self.element_statuses(document_id)
        now = datetime.now(UTC).isoformat()
        applied: list[str] = []
        unknown: list[str] = []

        for decision in decisions:
            element_id = str(decision.get("element_id", ""))
            verdict = str(decision.get("decision", ""))
            if element_id not in known:
                unknown.append(element_id)
                continue
            review_status = _DECISION_TO_REVIEW_STATUS.get(verdict)
            if review_status is None:
                unknown.append(element_id)
                continue

            update: dict[str, Any] = {
                "review_status": review_status,
                "reviewer_id": reviewer_id,
                "reviewed_at": now,
            }
            item_id = known[element_id]["item_id"]

            # The graph edge first: permit briefs read isolation devices from it. Recorded first, a
            # rejection that failed to reach the graph left the edge `verified`, so a disputed
            # device stayed in permit briefs while the review said otherwise. A failure now stops
            # the batch with this decision unrecorded, and repeating it is safe.
            if self.graph is not None:
                try:
                    await self.graph.set_topology_element_verification(
                        document_id=document_id,
                        element_id=element_id,
                        verification_status=_verification_of(review_status),
                        verified_by=reviewer_id,
                    )
                except Exception as exc:
                    log.warning(
                        "topology.edge_update_failed",
                        document_id=document_id,
                        element_id=element_id,
                        applied=applied,
                        error=str(exc),
                    )
                    raise TopologyGraphUnavailable(element_id, applied) from exc
            await asyncio.to_thread(
                lambda u=update, i=item_id: self.supabase.table("quarantine_items")
                .update(u)
                .eq("item_id", i)
                .execute()
            )
            applied.append(element_id)

        statuses = await self.element_statuses(document_id)
        summary = self.summarize(statuses)
        log.info(
            "topology.elements_verified",
            document_id=document_id,
            applied=len(applied),
            unknown=len(unknown),
            document_status=summary["verification_status"],
            canonical_ready=summary["canonical_ready"],
        )
        return {**summary, "applied": applied, "unknown_elements": unknown}
