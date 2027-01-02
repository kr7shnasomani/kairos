"""
Brief Assembly Engine — Layer 8: Contextual brief construction from the knowledge graph.
Phase 1: raw retrieved facts. Phase 2 (not wired): LLM synthesis.
"""

import asyncio
import re
import uuid
from collections.abc import Callable, Collection
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import structlog
from elasticsearch import AsyncElasticsearch
from neo4j import AsyncDriver
from qdrant_client import AsyncQdrantClient

from api.cloud import Cloud
from api.config import Settings
from api.dsql import every_row
from api.models.brief import Brief, SourceCitation
from api.models.event import AlarmEvent, PTWEvent, ShiftHandoverEvent, WorkOrderEvent
from api.services import tenant
from api.services.asset_register import carriers, own_names, shared_names
from api.services.brief_facts import (
    Isolation,
    Job,
    Story,
    alarm_repeats,
    also_sent,
    at,
    clip,
    count,
    day,
    device_lines,
    disagreements,
    drawn_parts,
    drawn_position,
    extras,
    failed_inspections,
    flagged_points,
    isolation_lines,
    jobs,
    known_code,
    list_heading,
    needs_a_look,
    note_lines,
    other_parts,
    part_name,
    part_words,
    permit_lines,
    permit_type,
    point_tags,
    point_words,
    raised_deviation_open,
    read_position,
    same_kind,
    sent_status,
    similar_permits,
    strays,
    urgency,
    when,
    without_figures,
    written_notes,
)
from api.services.brief_recheck import is_recheck
from api.services.compliance import CLAUSE_APPLIES
from api.services.corpus import UNVERIFIED_AUTHORITY, document_rows, partition_test_artifacts, real_assets
from api.services.event_bus import EventBusService
from api.services.field_notes import approved_hits, note_rows
from api.services.graph import GraphService
from api.services.identity import display_names
from api.services.llm import LLMService
from api.services.metrics import briefs_delivered
from api.services.push import alert_brief
from api.services.tags import mentions, names_in, other_prints, spelled, unit_beside
from api.services.topology import TopologyVerificationService, trusted_topology
from api.services.vector_store import VectorStoreService

log = structlog.get_logger(__name__)


def _boundary_words(boundaries: Any) -> str:
    """What the drawing's boundaries say about themselves, in capitals. "Discharge of P-9A/B" is about P-9B too."""
    said = " ".join(f"{str(b.get('boundary_id') or '').upper().removeprefix('ISO-')} {b.get('description') or ''}" for b in (boundaries if isinstance(boundaries, list) else []) if isinstance(b, dict)).upper()
    return f"{said} {spelled(said)}"


_BLEEDS_RE = re.compile(r"bleed|\bvents?\b|drain", re.IGNORECASE)


def _names_one(said: str, names: Collection[str]) -> bool:
    """A name needs a digit: a tank that a plant calls "A" is in every sentence."""
    return any(mentions(said, n) for n in names if any(c.isdigit() for c in n))


def _first(names: list[str], most: int = 6) -> str:
    """The first of a long list, and how many are left out: nobody looks for what was cut without a word."""
    return ", ".join(names[:most]) + (f" and {len(names) - most} more" if len(names) > most else "")


class BriefEngine:
    def __init__(
        self,
        driver: AsyncDriver,
        qdrant: AsyncQdrantClient,
        es: AsyncElasticsearch,
        db: Cloud,
        settings: Settings,
    ):
        self.graph = GraphService(driver)
        self.vector = VectorStoreService(qdrant, settings)
        self.es = es
        self.db = db
        self.settings = settings
        self.llm = LLMService(settings)

    # -------------------------------------------------------------------------
    # Work order brief
    # -------------------------------------------------------------------------

    async def assemble_work_order_brief(self, event: WorkOrderEvent) -> Brief:
        graph_task = self.graph.get_asset_knowledge_at(event.asset_id)
        vector_task = self._vector_search(f"failure {event.failure_code}", event.asset_id)
        procedures_task = self._es_procedures(event.asset_id)
        story_task = self._story(event.asset_id, event.occurred_at, code=event.failure_code, skip=event.work_order_id)

        *results, story = await asyncio.gather(
            graph_task, vector_task, procedures_task, story_task, return_exceptions=True,
        )
        (graph_edges, vector_hits, procedures), unchecked = _settle(
            results, ["knowledge records", "related records", "procedures"]
        )
        unchecked += story.unchecked
        conflicts, quarantine_items = story.conflicts or [], story.notes or []
        observations, repeats = written_notes(quarantine_items), same_kind(story.jobs or [], event.failure_code)

        sources = await _resolve_source_documents(
            self.db, _sources_from_graph(graph_edges) + _sources_from_vector(vector_hits)
        )
        warnings = _conflict_warnings(conflicts)
        action_items = [
            p.get("title") or p.get("document_id", "Review procedure")
            for p in procedures[:3]
        ]

        failure_code = known_code(event.failure_code)
        fc_known = bool(failure_code)
        doc_ids = _distinct_docs(graph_edges)
        rel_summary = _summarize_relationships(graph_edges)

        # Operator-facing headline: lead with the most actionable signal, not raw
        # edge internals. Authority/verification are surfaced by the source badges.
        if conflicts:
            headline = (
                f"{event.asset_id}: {count(len(conflicts), 'open knowledge conflict')} to resolve before work"
                + (f", failure code {failure_code}" if fc_known else "")
            )
        elif observations:
            headline = (
                f"{event.asset_id}: {count(len(observations), 'unverified field observation')} on file, "
                "review before work"
            )
        elif repeats:
            headline = f"{event.asset_id}: {count(len(repeats), 'earlier failure')} like {failure_code}, the last on {day(repeats[0].opened)}"
        elif graph_edges:
            headline = (
                f"{event.asset_id}: {count(len(graph_edges), 'knowledge record')} on file"
                + (f" across {count(len(doc_ids), 'source document')}" if doc_ids else "")
                + (f", work order failure code {failure_code}" if fc_known else "")
            )
        elif {"knowledge records", "failure history"} & set(unchecked):
            headline = f"{event.asset_id}: work order {event.work_order_id}, records not fully checked"
        else:
            headline = (
                f"{event.asset_id}: no prior knowledge on file"
                + (f", first occurrence of failure code {failure_code}" if fc_known else " for this work order")
            )

        lead = f"Work order {event.work_order_id} on {event.asset_id}"
        if fc_known:
            lead += f", failure code {failure_code}"
        asked = [f"The job: “{clip(event.description, 1000)}”"] if event.description.strip() else []
        if event.priority and urgency(event.priority) != "normal":
            asked.append(f"Priority in the source system: {clip(event.priority, 40)}")
        body_lines = [lead + ".", *asked, *also_sent({"extra": event.extra}), *story.lines(failure_code)]
        if graph_edges:
            summary = f"\n{count(len(graph_edges), 'knowledge record')} on file"
            if rel_summary:
                summary += f": {rel_summary}"
            summary += ". Authority and verification status are shown per source below."
            body_lines.append(summary)
            if doc_ids:
                body_lines.append(
                    "Source documents: " + ", ".join(doc_ids[:5]) + (" …" if len(doc_ids) > 5 else "")
                )
        if vector_hits:
            body_lines.append(f"\nSimilar failure patterns from {count(len(vector_hits[:3]), 'related record')}:")
            for h in vector_hits[:3]:
                p = h.get("payload", {})
                excerpt = (p.get("text") or p.get("content") or "").strip()
                if excerpt:
                    excerpt = excerpt[:140] + ("…" if len(excerpt) > 140 else "")
                    body_lines.append(f"  • {excerpt} [{p.get('document_id', '?')}]")
                else:
                    body_lines.append(f"  • {p.get('document_id', '?')}")
        if procedures:
            body_lines.append(f"\nApplicable procedures ({len(procedures)} on file):")
            for p in procedures[:3]:
                body_lines.append(f"  • {p.get('title') or p.get('document_id', '?')}")
        # Enrich with correlated events from the same compound event window
        correlated = await self._get_correlated_events(str(event.event_id))
        for c in correlated:
            et = c.get("event_type", "")
            p = c.get("payload") or {}
            if et == "alarm_acknowledged":
                body_lines.append(
                    f"\n[DCS ALARM correlated] Tag: {p.get('alarm_tag', '?')}, {p.get('alarm_description', '')}"
                )
            elif et == "ptw_generated":
                body_lines.append(
                    f"\nPermit {p.get('ptw_id', '?')}, {permit_type(p.get('ptw_type'))}, was issued at {when(c.get('occurred_at', '?'))}"
                )
            elif et in ("shift_handover", "work_order_created"):
                body_lines.append(f"\nCorrelated {et.replace('_', ' ')} at {when(c.get('occurred_at', '?'))}")

        confidence = _calc_confidence(graph_edges, vector_hits)

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event.event_id,
            trigger_event_type=event.event_type,
            asset_id=event.asset_id,
            work_order_id=event.work_order_id,
            recipient_user_id=event.assigned_technician_id or f"site-{event.site_id}",
            priority="high" if urgency(event.priority) in ("critical", "high") else "normal",  # critical would skip the hourly limit
            headline=headline,
            body="\n".join(body_lines),
            action_items=action_items,
            warnings=_unchecked_warning(unchecked) + warnings,
            quarantine_flags=_flags(quarantine_items),
            sources=sources,
            confidence=confidence,
        )

    # -------------------------------------------------------------------------
    # PTW brief
    # -------------------------------------------------------------------------

    async def assemble_ptw_brief(self, event: PTWEvent) -> Brief:
        results = await asyncio.gather(
            self._isolation_points(event), self._site_events(event.site_id, "ptw_generated"), return_exceptions=True,
        )
        (isolation, site_permits), unchecked = _settle(results, ["isolation points on the drawing", "earlier permits"])
        isolation = isolation or None  # the look-up failed: said below, and never worded as "none on the drawing"
        earlier = similar_permits(
            site_permits, ptw_id=event.ptw_id, asset_ids=event.asset_ids, work_area=event.work_area,
            ptw_type=event.ptw_type, before=event.occurred_at,
        )
        # The devices the drawing adds are checked like the ones the permit names: they carry the isolation.
        devices = list(dict.fromkeys([*event.asset_ids, *(p["asset_id"] for p in (isolation.points if isolation else []) if p.get("asset_id"))]))
        covered = {a for row in earlier for a in (row.get("payload") or {}).get("asset_ids") or []}

        # One failed asset fails the whole lookup: a partial list would read as "none on the others".
        results = await asyncio.gather(
            self._isolation_topology(event.asset_ids),
            self._ptw_regulatory_requirements(event.asset_ids),
            asyncio.gather(*[self._get_quarantine(a) for a in devices]),
            asyncio.gather(*[self._get_open_conflicts(a) for a in devices]),
            self._events_of([*devices, *(covered - set(devices))], datetime.now(UTC)),
            return_exceptions=True,
        )
        (topology, regulations, noted, disputed, events), more = _settle(
            results, ["isolation boundary records", "regulatory requirements", "quarantine items", "open conflicts", "device history"]
        )
        unchecked += more
        quarantine_items, conflicts = [q for found in noted for q in found], [c for found in disputed for c in found]

        sources, by_name = await self._cited(isolation, topology)
        missing = isolation.missing if isolation else []
        # One warning for all: on an ordinary permit one for each valve hid the rest.
        warnings = [f"{' and '.join(filter(None, [', '.join(missing[:-1]), missing[-1]]))} {'are isolation points' if len(missing) > 1 else 'is an isolation point'} "
                    f"on the verified drawing and {'are' if len(missing) > 1 else 'is'} not on this permit"] if missing else []
        warnings += isolation.doubts if isolation else []
        warnings += failed_inspections(devices, events)
        if quarantine_items:
            warnings.append(f"{count(len(quarantine_items), 'quarantine item')} in the isolation boundary. Review before work")
        warnings += _conflict_warnings(conflicts)
        if regulations:
            warnings += [r.get("requirement_text", "") for r in regulations[:2]]

        body_lines = [
            f"Permit {event.ptw_id}, {permit_type(event.ptw_type)} in {event.work_area}",
            f"Isolation boundary: {', '.join(event.asset_ids)}",
            *also_sent({"extra": event.extra}),
        ]
        if isolation:
            body_lines += isolation_lines(isolation)
        if "device history" not in unchecked:
            body_lines += device_lines(devices, events, [p["tag"] for p in (isolation.points if isolation else []) if not p.get("asset_id")])
        body_lines += Story(jobs=None, conflicts=conflicts, changes=None, notes=quarantine_items).lines()
        if not {"earlier permits", "device history"} & set(unchecked):
            body_lines += permit_lines(earlier, events, datetime.now(UTC))
        if topology:
            body_lines.append(
                f"\n{count(len(topology), 'knowledge record')} on file for the boundary assets "
                f"({_summarize_relationships(topology)}). Each source document is listed below."
            )
        if regulations:
            body_lines.append(f"\nRegulatory requirements ({len(regulations)}):")
            for r in regulations[:3]:
                body_lines.append(f"  • [{r.get('clause_id', '?')}] {r.get('requirement_text', '')}")
            if len(regulations) > 3:  # the count above is the total, so say where the rest went
                body_lines.append(f"  and {len(regulations) - 3} more in the compliance register")

        # A NULL asset means real, so a showcase permit with no assets hangs off the showcase placeholder.
        fallback = tenant.DEMO_GENERAL_ASSET if tenant.is_demo_site(event.site_id) else None
        primary_asset = event.asset_ids[0] if event.asset_ids else fallback
        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event.event_id,
            trigger_event_type=event.event_type,
            asset_id=primary_asset,
            ptw_id=event.ptw_id,
            recipient_user_id=event.issuing_engineer_id,
            priority="critical",
            headline=_ptw_headline(event.ptw_id, event.ptw_type, len(event.asset_ids)),
            body=by_name("\n".join(body_lines)),
            action_items=[
                *_isolation_actions(isolation, event.asset_ids),
                "Confirm no active quarantine deviations in boundary",
                "Sign and countersign before work commences",
            ],
            warnings=_unchecked_warning(unchecked) + [by_name(w) for w in warnings],
            quarantine_flags=_flags(quarantine_items),
            sources=sources,
            confidence=_calc_confidence(topology, []),
            requires_countersignature=True,
        )

    # -------------------------------------------------------------------------
    # Shift handover brief
    # -------------------------------------------------------------------------

    async def assemble_shift_handover_brief(self, event: ShiftHandoverEvent) -> Brief:
        open_wo_task = self._get_open_work_orders(event.site_id)
        active_alarms_task = self._get_active_alarms(event.site_id)
        permits_task = self._get_recent_permits(event.site_id)
        conflicts_task = self._get_open_conflicts(None, plant_site=event.site_id)  # plant-wide
        notes_task = self._get_site_notes(event.site_id)

        results = await asyncio.gather(
            open_wo_task, active_alarms_task, permits_task, conflicts_task, notes_task, self._get_tagged_out(event.site_id),
            self._site_events(event.site_id, "inspection_complete", timedelta(days=1)), self._get_plant_state(event.site_id), return_exceptions=True
        )
        (open_wos, alarms, permits, conflicts, notes, tagged_out, inspected, plant_state), unchecked = _settle(
            results, ["open work orders", "active alarms", "permits", "open conflicts", "field notes", "tag-outs", "inspections", "plant state"]
        )
        failed = [r for r in inspected if needs_a_look((r.get("payload") or {}).get("result"))]

        # The count below is the full figure; the warnings list is capped so a plant with hundreds of
        # open conflicts still produces a readable brief.
        warnings = _conflict_warnings(conflicts)

        # Shift leads are auth user ids; a person's name is what a handover reads by.
        leads = (event.outgoing_shift_lead_id, event.incoming_shift_lead_id)
        names = await display_names(self.db, leads)
        outgoing, incoming = (names.get(u, u) for u in leads)
        body_lines = [
            f"Shift handover at {when(event.handover_time)}",
            f"Outgoing: {outgoing} → Incoming: {incoming}",
            *([f"Plant state: {plant_state[0]}"] if plant_state else []),
            *also_sent({"extra": event.extra}),
        ]
        if tagged_out:
            body_lines.append(f"\n{list_heading('Equipment tagged out in the last 7 days', len(tagged_out), 5)}")
            body_lines.append("  Kairos does not read when it is put back. Check each one before it is started.")
            for row in tagged_out[:5]:
                body_lines.append(f"  • {row.get('asset_id')}: {clip((row.get('payload') or {}).get('tag_out_reason') or 'no reason given', 160)}, {when(row.get('occurred_at', '?'))}")
        if failed:
            body_lines.append(f"\n{list_heading('Inspections of the last 24 hours that need a look', len(failed), 5)}")
            for row in failed[:5]:
                body = row.get("payload") or {}
                body_lines.append(f"  • {row.get('asset_id')}: {body.get('inspection_type') or 'inspection'}, “{clip(body.get('result') or 'no result given', 40)}”" + (f", {clip(body['findings'], 160)}" if body.get("findings") else ""))
        if open_wos:
            body_lines.append(f"\n{list_heading('Open work orders', len(open_wos), 5)}")
            for wo in open_wos[:5]:
                desc = (wo.get("payload") or {}).get("description") or "no description"
                body_lines.append(f"  • {wo.get('asset_id') or 'Unassigned'}: {desc}{sent_status(wo.get('payload') or {})}")
        if alarms:
            body_lines.append(f"\n{list_heading('Active alarms', len(alarms), 5)}")
            # The plant reports an alarm acknowledged, never cleared, so the reader is told what "active" rests on.
            body_lines.append(f"  Acknowledged in the last {_ALARM_DAYS} days, with no work order closed on the asset since.")
            for a in alarms[:5]:
                p = a.get("payload") or {}
                detail = p.get("alarm_description") or p.get("alarm_tag") or "alarm acknowledged"
                body_lines.append(f"  • {a.get('asset_id') or 'Unassigned'}: {detail}, {when(a.get('occurred_at', '?'))}")
        if permits:
            body_lines.append(f"\n{list_heading('Permits issued in the last 24 hours', len(permits), 5)}")
            body_lines.append("  Kairos does not read when a permit is closed. Check each one before you take over.")
            for p in permits[:5]:
                permit = p.get("payload") or {}
                where = ", ".join(permit.get("asset_ids") or []) or permit.get("work_area") or "area not given"
                body_lines.append(f"  • {permit.get('ptw_id')}, {permit_type(permit.get('ptw_type'))}: {where}{sent_status(permit)}")
        if conflicts:
            body_lines.append(f"\nOpen knowledge conflicts ({len(conflicts)}), review required")
        body_lines += note_lines(notes)

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event.event_id,
            trigger_event_type=event.event_type,
            recipient_user_id=event.incoming_shift_lead_id,
            # A handover has no equipment. NULL means real, so a showcase-site handover carries the
            # showcase placeholder asset and stays out of real lists and statistics.
            asset_id=tenant.DEMO_GENERAL_ASSET if tenant.is_demo_site(event.site_id) else None,
            priority="high",
            headline=(
                f"Shift handover: {count(len(open_wos), 'open work order')}, {count(len(alarms), 'active alarm')}, "
                f"{count(len(conflicts), 'open conflict')}"
            ),
            body="\n".join(body_lines),
            action_items=["Review open work orders", "Acknowledge active alarms", "Resolve open knowledge conflicts"],
            warnings=_unchecked_warning(unchecked) + warnings,
            quarantine_flags=_flags(notes),
            sources=[],
            confidence=0.9,
        )

    # -------------------------------------------------------------------------
    # Recurring failure brief
    # -------------------------------------------------------------------------

    async def assemble_recurring_failure_brief(self, event_dict: dict[str, Any]) -> Brief:
        asset_id = event_dict["asset_id"]
        failure_code = event_dict.get("failure_code", "UNKNOWN")
        recurrence_count = event_dict.get("recurrence_count", 1)
        failure_family = event_dict.get("failure_family", failure_code)
        event_id = event_dict.get("event_id")

        graph_task = self.graph.get_asset_knowledge_at(asset_id)
        vector_task = self._vector_search(f"failure {failure_code} {failure_family}", asset_id)
        timeline_task = self._get_failure_timeline(asset_id, event_dict.get("occurred_at"), failure_code)
        story_task = self._story(asset_id, _moment(event_dict), code=failure_code, skip=event_dict.get("work_order_id"))

        *results, story = await asyncio.gather(
            graph_task, vector_task, timeline_task, story_task,
            return_exceptions=True,
        )
        (graph_edges, vector_hits, timeline), unchecked = _settle(
            results, ["knowledge records", "related records", "failure timeline"]
        )
        unchecked += story.unchecked

        sources = await _resolve_source_documents(
            self.db, _sources_from_graph(graph_edges) + _sources_from_vector(vector_hits)
        )

        total_occurrences = max(len(timeline), recurrence_count + 1)
        headline = (
            f"{asset_id} failed with {failure_code} {count(total_occurrences, 'time')} in 90 days, "
            f"a recurring {failure_family} failure pattern"
        )

        body_lines = [
            f"Failure code: {failure_code} | Family: {failure_family} | Total occurrences (90 days): {total_occurrences}",
        ]

        if timeline:
            body_lines.append(f"\n{list_heading('Failure timeline, 90 days', len(timeline), min(len(timeline), 6), 'work order')}")
            for i, job in enumerate(timeline[:6]):
                # Newest first, so the gap is to the failure listed above.
                gap = f", {count((timeline[i - 1].opened - job.opened).days, 'day')} before the one above" if i else ""
                body_lines.append(f"  [{i + 1}] {when(job.opened)}, {job.code}{gap}")
            if len(timeline) >= 3:
                body_lines.append("\n⚠ Three or more failures in 90 days. Check for accelerating degradation")

        body_lines += story.lines(failure_code)
        if vector_hits:
            body_lines.append(
                f"\n{count(min(3, len(vector_hits)), 'related record')} about this equipment {'is' if len(vector_hits) == 1 else 'are'} listed in the sources."
            )

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event_id,
            trigger_event_type="recurring_failure_detected",
            asset_id=asset_id,
            work_order_id=event_dict.get("work_order_id"),
            recipient_user_id=event_dict.get("assigned_technician_id") or f"site-{event_dict.get('site_id', 'unknown')}",
            priority="high",
            headline=headline,
            body="\n".join(body_lines),
            action_items=[
                f"Investigate root cause of recurring {failure_family} failure ({total_occurrences}× in 90 days)",
                "Review the failure interval trend and check for accelerating degradation",
                "Raise reliability review if interval between failures is decreasing",
            ],
            warnings=_unchecked_warning(unchecked) + [f"Recurring {failure_family} failure: the pattern suggests a systematic issue"]
            + _conflict_warnings(story.conflicts or []),
            quarantine_flags=_flags(story.notes),
            sources=sources,
            confidence=_calc_confidence(graph_edges, vector_hits),
        )

    # -------------------------------------------------------------------------
    # Tag-out brief
    # -------------------------------------------------------------------------

    async def assemble_tag_out_brief(self, event_dict: dict[str, Any]) -> Brief:
        asset_id = event_dict["asset_id"]
        tag_out_reason = event_dict.get("tag_out_reason", "")
        performed_by = event_dict.get("performed_by", "unknown")
        event_id = event_dict.get("event_id")

        points_task = self._isolation_points(SimpleNamespace(asset_ids=[asset_id], site_id=event_dict.get("site_id")))
        ptw_task = self._get_active_ptw_for_asset(asset_id)
        compliance_task = self._get_asset_compliance_obligations(asset_id)
        graph_task = self.graph.get_asset_knowledge_at(asset_id)
        story_task = self._story(asset_id, _moment(event_dict))

        *results, story = await asyncio.gather(
            points_task, ptw_task, compliance_task, graph_task, story_task,
            return_exceptions=True,
        )
        (isolation, ptw_items, compliance_reqs, graph_edges), unchecked = _settle(
            results, ["P&ID isolation topology", "recent permits", "compliance obligations", "knowledge records"]
        )
        isolation = isolation or None
        unchecked += story.unchecked
        flagged: list[str] = []
        try:
            flagged = await asyncio.to_thread(flagged_points, self.db, [p["tag"] for p in isolation.points] if isolation else [], event_dict.get("site_id"))
        except Exception as exc:
            log.warning("brief_engine.flags_unread", error=str(exc))
            unchecked.append("deviation flags")
        moc_items = story.changes or []
        sources, by_name = await self._cited(isolation, graph_edges)

        # What else is drawn on the sheet depends on nothing here, so it is not counted.
        dependency_check_failed = bool({"P&ID isolation topology", "recent permits", "open MoC items"} & set(unchecked))
        headline = f"{asset_id} is being tagged out: " + (
            "dependency check incomplete" if dependency_check_failed
            else f"{count(len(ptw_items), 'permit')} in the last 24 hours and {count(len(moc_items), 'open change')}"
        )

        body_lines = [
            f"Tag-out raised by {performed_by}. Reason: {tag_out_reason}",
            *([f"Expected back: {when(event_dict['expected_return_date'])}"] if event_dict.get("expected_return_date") else []),
            *also_sent(event_dict),
        ]
        if isolation:
            body_lines += isolation_lines(isolation)
        if ptw_items:
            body_lines.append(f"\n{list_heading('Permits issued in the last 24 hours', len(ptw_items), 5)}")
            for p in ptw_items[:5]:
                body_lines.append(f"  • {(p.get('payload') or {}).get('ptw_id', '?')} at {when(p.get('occurred_at', '?'))}{sent_status(p.get('payload') or {})}")
        if "recent permits" not in unchecked:
            body_lines.append(f"{'  ' if ptw_items else chr(10)}Kairos does not read when a permit is closed. Check whether an older one is still open.")
        body_lines += story.lines()
        if compliance_reqs:
            body_lines.append(f"\nCompliance obligations on tag-out ({count(len(compliance_reqs), 'regulation')}):")
            for r in compliance_reqs[:3]:
                body_lines.append(f"  • [{r.get('clause_id', '?')}] {clip(r.get('requirement_text', ''))}")

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event_id,
            trigger_event_type="equipment_tag_out",
            asset_id=asset_id,
            recipient_user_id=event_dict.get("assigned_technician_id") or f"site-{event_dict.get('site_id', 'unknown')}",
            priority="high",
            headline=headline,
            body=by_name("\n".join(body_lines)),
            action_items=[
                *_isolation_actions(isolation, [asset_id]),
                "Confirm that no open permit conflicts with this tag-out",
                "Update CMMS with expected return date before work commences",
            ],
            warnings=_unchecked_warning(unchecked) + [f"{tag} has an open deviation flag. Do not rely on it before an engineer has looked at it" for tag in flagged]
            + [by_name(doubt) for doubt in (isolation.doubts if isolation else [])] + (["Open MoC items exist for this asset"] if moc_items else [])
            + _conflict_warnings(story.conflicts or []),
            quarantine_flags=_flags(story.notes),
            sources=sources,
            confidence=0.85,
        )

    # -------------------------------------------------------------------------
    # Inspection brief
    # -------------------------------------------------------------------------

    async def assemble_inspection_brief(self, event_dict: dict[str, Any]) -> Brief:
        asset_id = event_dict["asset_id"]
        inspection_type = event_dict.get("inspection_type", "")
        result = event_dict.get("result", "")
        failed = result.strip().lower() in ("failed", "fail")
        findings = event_dict.get("findings", "")
        performed_by = event_dict.get("performed_by", "unknown")
        event_id = event_dict.get("event_id")

        since = _moment(event_dict)
        last_inspection_task = self._get_last_inspection(asset_id, event_id, since)
        compliance_task = self._get_asset_compliance_obligations(asset_id)
        graph_task = self.graph.get_asset_knowledge_at(asset_id)

        *results, story = await asyncio.gather(
            last_inspection_task, compliance_task, graph_task, self._story(asset_id, since),
            return_exceptions=True,
        )
        (last_inspections, compliance_reqs, graph_edges), unchecked = _settle(
            results, ["previous inspections", "compliance obligations", "knowledge records"]
        )
        unchecked += story.unchecked
        recent = [j for j in story.jobs or [] if j.opened >= since - timedelta(days=90)]
        sources = await _resolve_source_documents(self.db, _sources_from_graph(graph_edges))

        headline = (
            f"Inspection {inspection_type} failed on {asset_id}: "
            + (f"{count(len(recent), 'work order')} in the 90 days before" if story.jobs is not None else "failure history not checked")
        ) if failed else (
            f"Inspection {inspection_type} on {asset_id}: " + ("findings to review" if not needs_a_look(result) else f"the result says “{clip(result, 40)}”" if result.strip() else "no result given")
        )

        body_lines = [
            f"Inspector: {performed_by} | Type: {inspection_type} | Result: {result.upper() or 'NOT GIVEN'}",
            *also_sent(event_dict),
        ]
        if findings:
            body_lines.append(f"Findings: {findings}")
        body_lines += story.lines()
        if last_inspections:
            prev = last_inspections[0]
            body_lines.append(
                f"\nPrevious inspection: {when(prev.get('occurred_at', '?'))}, "
                f"result: {(prev.get('payload') or {}).get('result', '?')}"
            )
        if compliance_reqs:
            body_lines.append(f"\nRelated compliance obligations ({len(compliance_reqs)}):")
            for r in compliance_reqs[:2]:
                body_lines.append(f"  • [{r.get('clause_id', '?')}] {clip(r.get('requirement_text', ''))}")

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event_id,
            trigger_event_type="inspection_complete",
            asset_id=asset_id,
            recipient_user_id=event_dict.get("assigned_technician_id") or f"site-{event_dict.get('site_id', 'unknown')}",
            priority="high",
            headline=headline,
            body="\n".join(body_lines),
            action_items=[
                f"Review inspection findings for {asset_id}",
                "Raise corrective work order if defects confirmed",
                "Check compliance obligations: the inspection interval may be affected",
            ],
            warnings=_unchecked_warning(unchecked) + ([f"Inspection result: {result.upper() or 'NOT GIVEN'}"] if needs_a_look(result) else [])
            + _conflict_warnings(story.conflicts or []),
            quarantine_flags=_flags(story.notes),
            sources=sources,
            confidence=0.8,
        )

    # -------------------------------------------------------------------------
    # Alarm brief
    # -------------------------------------------------------------------------

    async def assemble_alarm_brief(self, event_dict: dict[str, Any]) -> Brief:
        event = AlarmEvent(**event_dict)
        asset_id, said = event.asset_id, event.alarm_description or event.alarm_tag

        *results, story = await asyncio.gather(
            self.graph.get_asset_knowledge_at(asset_id),
            self._vector_search(said, asset_id),
            self._es_procedures(asset_id),
            self._events_of([asset_id], event.occurred_at, kinds=("alarm_acknowledged",)),
            self._story(asset_id, event.occurred_at),
            return_exceptions=True,
        )
        (graph_edges, vector_hits, procedures, alarms), unchecked = _settle(
            results, ["knowledge records", "related records", "procedures", "earlier alarms"]
        )
        unchecked += story.unchecked
        repeats = alarm_repeats(alarms, alarm_id=event.alarm_id, tag=event.alarm_tag, before=event.occurred_at)
        recent = [r for r in repeats if at(r) >= event.occurred_at - timedelta(days=90)]
        unfinished = [j for j in story.jobs or [] if not j.closed]
        sources = await _resolve_source_documents(
            self.db, _sources_from_graph(graph_edges) + _sources_from_vector(vector_hits)
        )

        body_lines = [f"Alarm {event.alarm_tag}, {event.severity}, acknowledged {when(event.occurred_at)}: {said}.", *also_sent(event_dict)]
        if recent:
            body_lines.append(f"The same alarm came {count(len(recent), 'time')} in the 90 days before, the last on {day(at(recent[0]))}.")
        elif "earlier alarms" not in unchecked:
            body_lines.append("The same alarm did not come in the 90 days before.")
        body_lines += story.lines()
        if vector_hits:
            body_lines.append(f"\nRelated passages from {count(len(vector_hits[:3]), 'document')}:")
            for h in vector_hits[:3]:
                p = h.get("payload", {})
                body_lines.append(f"  • {clip(p.get('text') or p.get('content') or '', 140)} [{p.get('document_id', '?')}]")

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event.event_id,
            trigger_event_type=event.event_type,
            asset_id=asset_id,
            recipient_user_id=event_dict.get("assigned_technician_id") or f"site-{event.site_id}",
            # Never critical: that skips the hourly limit, and a chattering instrument is what the limit is for.
            # A word nobody expected ("emergency", "1") counts as urgent.
            priority="high" if (rank := urgency(event.severity or "not given")) == "critical" else rank,
            headline=f"{asset_id}: {clip(said, 90)}" + (f", {len(recent) + 1} times in 90 days" if recent else ""),
            body="\n".join(body_lines),
            action_items=[
                *([f"Check {count(len(unfinished), 'work order')} on this equipment without closing notes"] if unfinished else []),
                *(p.get("title") or p.get("document_id", "Review procedure") for p in procedures[:3]),
                "Raise a work order if the cause is not cleared",
            ],
            warnings=_unchecked_warning(unchecked) + _conflict_warnings(story.conflicts or []),
            quarantine_flags=_flags(story.notes),
            sources=sources,
            confidence=_calc_confidence(graph_edges, vector_hits),
        )

    # -------------------------------------------------------------------------
    # Delivery — save to DSQL, publish to briefs Redis stream
    # -------------------------------------------------------------------------

    async def deliver(self, brief: Brief, redis) -> str:
        """
        Saves brief to DSQL and publishes to Redis briefs stream.
        Cool-down: if a brief of the same kind (`trigger_event_type`) for the same (recipient,
        asset) was delivered within the last 4 hours, skips delivery and returns the existing
        brief_id. Kind matters: the "failed twice" and failed-inspection briefs are not repeats of
        the work-order brief that preceded them, and must not be swallowed by it. Neither is a more urgent
        brief of the same kind: a critical alarm after a minor one goes through, and so does another urgent
        alarm on the same equipment. The hourly limit on the inbox is what holds a flood back.
        PTW briefs (priority='critical') always bypass cool-down.

        Idempotent per trigger: the brief id is derived from the triggering event and the brief's
        kind, so a retried assembly (Celery retry, or a sender re-posting a PTW whose first attempt
        failed after the insert) stores one brief and only publishes it again.
        """
        if brief.trigger_event_id:
            brief.brief_id = str(uuid.uuid5(_BRIEF_ID_NAMESPACE, f"{brief.trigger_event_id}:{brief.trigger_event_type}"))
            stored = await asyncio.to_thread(
                lambda: self.db.table("briefs").select("brief_id").eq("brief_id", brief.brief_id).limit(1).execute()
            )
            if stored.data:
                log.info("brief_engine.already_stored", brief_id=brief.brief_id)
                await self._match_hold(brief.model_dump())
                return await self._publish(brief, redis)

        if brief.asset_id and brief.priority != "critical":
            cooldown_floor = (datetime.now(UTC) - timedelta(hours=4)).isoformat()
            existing = await asyncio.to_thread(
                lambda: self.db.table("briefs")
                .select("brief_id, priority, body, headline, work_order_id")
                .eq("recipient_user_id", brief.recipient_user_id)
                .eq("asset_id", brief.asset_id)
                .eq("trigger_event_type", brief.trigger_event_type)
                .gte("created_at", cooldown_floor)
                .execute()
            )
            rank = _URGENCY.get(brief.priority, 1)
            repeats = [b for b in existing.data or [] if _URGENCY.get(b.get("priority"), 1) >= rank]
            if brief.trigger_event_type == "alarm_acknowledged" and rank >= _URGENCY["high"]:
                repeats = [b for b in repeats if _alarm_of(b.get("body")) == _alarm_of(brief.body)]
            # Another job, and another test or result, is news: a failed leak test was lost behind a failed vibration test.
            if brief.trigger_event_type in ("work_order_created", "inspection_complete"):
                repeats = [b for b in repeats if (b.get("work_order_id"), b.get("headline") if brief.trigger_event_type == "inspection_complete" else None)
                           == (brief.work_order_id, brief.headline if brief.trigger_event_type == "inspection_complete" else None)]
            if repeats:
                prior_id = repeats[0]["brief_id"]
                log.info(
                    "brief_engine.cooldown_suppressed",
                    asset_id=brief.asset_id,
                    recipient=brief.recipient_user_id,
                    prior_brief_id=prior_id,
                )
                return prior_id

        delivered_at = datetime.now(UTC).isoformat()

        row = {
            "brief_id": brief.brief_id,
            "trigger_event_id": brief.trigger_event_id,
            "trigger_event_type": brief.trigger_event_type,
            "asset_id": brief.asset_id,
            "work_order_id": brief.work_order_id,
            "ptw_id": brief.ptw_id,
            "recipient_user_id": brief.recipient_user_id,
            "priority": brief.priority,
            "headline": brief.headline,
            "body": brief.body,
            "action_items": [ai for ai in brief.action_items],
            "warnings": brief.warnings,
            "quarantine_flags": brief.quarantine_flags,
            "sources": [s.model_dump() for s in brief.sources],
            "confidence": brief.confidence,
            "requires_countersignature": brief.requires_countersignature,
            "delivered_at": delivered_at,
        }
        # A brief assembled while a deviation flag is open is held like the ones the flag froze, or the
        # operator would get guidance for equipment that no longer matches its drawings.
        if await asyncio.to_thread(raised_deviation_open, self.db, row):
            row["delivery_frozen"] = True
            log.info("brief_engine.held_by_deviation_flag", asset_id=brief.asset_id, brief_id=brief.brief_id)
        await asyncio.to_thread(
            lambda: self.db.table("briefs").insert(row).execute()
        )
        await self._match_hold(row)
        return await self._publish(brief, redis)

    async def _match_hold(self, brief: dict[str, Any]) -> None:
        """Hold or release a stored brief to match the deviation flags on its assets. One raised or resolved while the
        brief was being written could not reach it. Ends on a look that changes nothing: any later change reaches it."""
        def changed() -> bool:
            held = raised_deviation_open(self.db, brief)
            return bool(self.db.table("briefs").update({"delivery_frozen": held})
                        .eq("brief_id", brief["brief_id"]).eq("delivery_frozen", not held).execute().data)

        while brief["asset_id"] and await asyncio.to_thread(changed):
            pass

    async def _publish(self, brief: Brief, redis) -> str:
        # Phase gate (Layer 12). Proactive *push* is the Phase 3 capability — before that the
        # brief is still assembled and readable in the inbox, it is simply not pushed at the
        # operator. Persisting it and skipping the publish is the difference between
        # "not yet trusted to interrupt you" and "not built".
        if self.settings.KAIROS_PHASE < 3:
            log.info(
                "brief_engine.proactive_suppressed_by_phase",
                brief_id=brief.brief_id,
                phase=self.settings.KAIROS_PHASE,
            )
            return brief.brief_id

        bus = EventBusService(redis, self.settings)
        await bus.publish(self.settings.REDIS_STREAM_BRIEFS, {
            "brief_id": brief.brief_id,
            "recipient_user_id": brief.recipient_user_id,
            "priority": brief.priority,
            "trigger_event_id": brief.trigger_event_id,
            "trigger_event_type": brief.trigger_event_type,
            "headline": brief.headline,
        })

        await alert_brief(redis, self.settings, self.db, brief)

        briefs_delivered.add(1, {
            "priority": brief.priority,
            "trigger_event_type": brief.trigger_event_type,
        })
        log.info(
            "brief_engine.delivered",
            brief_id=brief.brief_id,
            recipient=brief.recipient_user_id,
            priority=brief.priority,
            trigger=brief.trigger_event_type,
        )
        return brief.brief_id

    # -------------------------------------------------------------------------
    # Private helpers
    # -------------------------------------------------------------------------

    async def _story(self, asset_id: str, until: datetime, *, code: str | None = None, skip: str | None = None) -> Story:
        """The background every brief about one asset carries, whatever started it. Never raises: each part that
        could not be read is named in `unchecked`. `code` is the failure to look for elsewhere, `skip` the work order
        the brief is about."""
        async def nothing_asked() -> None:
            return None

        parts = ["failure history", "open conflicts", "open MoC items", "quarantine items", "similar failures"]
        results = await asyncio.gather(
            self._events_of([asset_id], until), self._get_open_conflicts(asset_id), self._get_open_moc(asset_id),
            self._get_quarantine(asset_id), self._similar_failures(asset_id, code, until) if known_code(code) else nothing_asked(),
            return_exceptions=True,
        )
        values, unchecked = _settle(results, parts)
        events, conflicts, changes, notes, similar = (None if part in unchecked else v for part, v in zip(parts, values, strict=True))
        return Story(
            jobs=None if events is None else jobs(events, skip), conflicts=conflicts, changes=changes, notes=notes,
            similar=similar, unchecked=unchecked,
        )

    async def _events_of(self, asset_ids: list[str], until: datetime, kinds: tuple[str, ...] = ("work_order_created", "inspection_complete")) -> list[dict[str, Any]]:
        """Every event of these kinds on these assets up to `until`."""
        if not asset_ids:
            return []
        return await asyncio.to_thread(every_row, (
            self.db.table("operational_events").select("event_id, event_type, asset_id, payload, occurred_at")
            .in_("asset_id", asset_ids).in_("event_type", list(kinds)).lte("occurred_at", until.isoformat()).order("event_id")
        ))

    async def _similar_failures(self, asset_id: str, code: str, until: datetime) -> tuple[list[Job], int]:
        """The same kind of failure on other equipment of the class in three years: the work orders on this asset's
        own site, and how many there were on other sites."""
        own = await asyncio.to_thread(
            lambda: self.db.table("assets").select("equipment_class, site_id").eq("asset_id", asset_id).limit(1).execute()
        )
        if not own.data or not own.data[0].get("equipment_class"):
            raise LookupError(f"{asset_id} has no equipment class to compare with")  # not checked, which is not "none"
        query = real_assets(tenant.same_group(
            self.db.table("assets").select("asset_id, site_id").eq("equipment_class", own.data[0]["equipment_class"]).neq("asset_id", asset_id),
            asset_id), "asset_id")
        sites = {r["asset_id"]: r.get("site_id") for r in await asyncio.to_thread(every_row, query.order("asset_id"))}
        since = until - timedelta(days=3 * 365)
        found = [j for j in same_kind(jobs(await self._events_of(sorted(sites), until, kinds=("work_order_created",))), code) if j.opened >= since]
        here = [j for j in found if sites[j.asset_id] == own.data[0].get("site_id")]
        return here, len(found) - len(here)

    async def _get_failure_timeline(self, asset_id: str, occurred_at: str | None, code: str) -> list[Job]:
        """The asset's failures of this kind in the 90 days up to this one, each job once, newest first."""
        until = datetime.fromisoformat(occurred_at.replace("Z", "+00:00")) if occurred_at else datetime.now(UTC)
        cutoff = (until - timedelta(days=90)).isoformat()
        rows = await asyncio.to_thread(lambda: every_row(
            self.db.table("operational_events")
            .select("event_id, event_type, asset_id, occurred_at, payload")
            .eq("asset_id", asset_id)
            .eq("event_type", "work_order_created")
            .gte("occurred_at", cutoff)
            .lte("occurred_at", until.isoformat())
            .order("event_id")
        ))
        return same_kind(jobs(rows), code)

    async def _get_correlated_events(self, event_id: str) -> list[dict[str, Any]]:
        """Fetches other events sharing the same compound_event_id."""
        try:
            row = await asyncio.to_thread(
                lambda: self.db.table("operational_events")
                .select("compound_event_id")
                .eq("event_id", event_id)
                .execute()
            )
            compound_id = row.data[0].get("compound_event_id") if row.data else None
            if not compound_id:
                return []
            corr = await asyncio.to_thread(
                lambda: self.db.table("operational_events")
                .select("event_type, payload, occurred_at")
                .eq("compound_event_id", compound_id)
                .neq("event_id", event_id)
                .execute()
            )
            return corr.data or []
        except Exception as e:
            log.warning("brief_engine.correlated_events_failed", error=str(e))
            return []

    async def _vector_search(self, query: str, asset_id: str) -> list[dict[str, Any]]:
        vector = await self.llm.embed(query, task="retrieval.query")
        # `kairos_documents`: ingestion never writes the knowledge collection (see the same
        # note in `routers/search.py`), so searching it returned nothing for every brief.
        # A brief about a showcase asset also searches the showcase collection.
        vector_svc = (
            VectorStoreService(self.vector.client, self.settings, include_demo=True)
            if tenant.is_demo_id(asset_id)
            else self.vector
        )
        hits = await vector_svc.search(
            self.settings.QDRANT_COLLECTION_DOCUMENTS,
            vector,
            asset_id=asset_id,
            limit=5,
        )
        return await approved_hits(self.db, hits)

    async def _get_quarantine(self, asset_id: str) -> list[dict[str, Any]]:
        result = await asyncio.to_thread(
            lambda: self.db.table("quarantine_items")
            .select(_NOTE_COLUMNS)
            .eq("asset_id", asset_id)
            .eq("review_status", "pending")
            .execute()
        )
        # A complaint about an earlier brief says nothing about the equipment.
        return [r for r in result.data or [] if not is_recheck(r)]

    async def _get_site_notes(self, site_id: str) -> list[dict[str, Any]]:
        """What people on this site reported and nobody has reviewed yet. A note carries equipment and no site, so
        one without equipment is in no plant's handover."""
        rows = await asyncio.to_thread(every_row, (
            self.db.table("quarantine_items").select(_NOTE_COLUMNS)
            .eq("review_status", "pending").neq("submitted_by", tenant.PIPELINE_SUBMITTER).order("item_id")
        ))
        rows = [r for r in rows if not is_recheck(r)]
        named = sorted({r["asset_id"] for r in rows if r.get("asset_id")})
        if not named:
            return []
        assets = await asyncio.to_thread(every_row, (
            self.db.table("assets").select("asset_id").in_("asset_id", named).eq("site_id", site_id).order("asset_id")
        ))
        here = {a["asset_id"] for a in assets}
        return written_notes([r for r in rows if r.get("asset_id") in here])

    async def _get_open_conflicts(self, asset_id: str | None, plant_site: str | None = None) -> list[dict[str, Any]]:
        """The same rows as the conflict list: what documents disagree about, and of a handover's own plant only."""
        query = (self.db.table("knowledge_conflicts").select("conflict_id, asset_id, parameter, track, severity").in_("status", ["open", "pending_moc"])
                 .not_.in_("parameter", sorted(GraphService.NON_ASSERTING_RELATIONSHIPS)))
        if asset_id:
            query = query.eq("asset_id", asset_id)
        elif tenant.is_demo_site(plant_site):  # the two showcase sites are two plants
            here = {r["asset_id"] for r in await asyncio.to_thread(every_row, self.db.table("assets").select("asset_id").eq("site_id", plant_site).order("asset_id"))}
            rows = await asyncio.to_thread(every_row, query.like("asset_id", f"{tenant.DEMO_PREFIX}*").order("conflict_id"))
            return [r for r in rows if r["asset_id"] in here]
        else:
            query = tenant.pin_records(real_assets(query, "asset_id"), None, plant_site, "knowledge_conflicts", guests=False)
        return await asyncio.to_thread(every_row, query.order("conflict_id"))

    async def _es_procedures(self, asset_id: str) -> list[dict[str, Any]]:
        docs_index = self.settings.ELASTICSEARCH_INDEX_DOCUMENTS
        resp = await self.es.search(
            index=f"{docs_index},{tenant.demo_store(docs_index)}" if tenant.is_demo_id(asset_id) else tenant.store_for(docs_index, tenant.asset_group(asset_id)),
            ignore_unavailable=True,
            body={
                "query": {"bool": {
                    "must": [
                        {"term": {"asset_id": asset_id}},
                        {"term": {"document_type": "procedure"}},
                    ],
                    # A brief that cites a superseded procedure is worse than one that cites
                    # none — the technician has no way to tell it was replaced.
                    "must_not": [{"term": {"status": "superseded"}}],
                }},
                "_source": ["document_id", "title", "authority_level"],
                "size": 5,
            },
        )
        return [h["_source"] for h in resp["hits"]["hits"]]

    async def _cited(self, isolation: Isolation | None, edges: list[dict[str, Any]]) -> tuple[list[SourceCitation], Callable[[str], str]]:
        """The drawings and papers a brief was read from, and what writes a drawing's file name for its id."""
        cited = ((True, isolation.drawings), (False, isolation.shown_on)) if isolation else ()
        drawings = {d for _, found in cited for d in found}
        sources = await _resolve_source_documents(self.db, [_drawing_source(d, used) for used, found in cited for d in found] + _sources_from_graph(edges), keep=drawings)
        return sources, _drawing_names(sources, drawings)

    async def _isolation_points(self, event: PTWEvent | SimpleNamespace) -> Isolation:
        """The isolation points of the equipment of a permit or a tag-out (`asset_ids`, `site_id`), from drawings an engineer verified element by element.

        A verified boundary whose name or description names the equipment gives its own points. A boundary that only
        uses the equipment as one of its points isolates something else. Without a boundary, the verified valves of
        the drawing are listed as just that: nothing on record says which of them isolate this equipment. What names
        the equipment and could not be read, or is not verified, is a doubt: the list never looks complete when it is not.
        """
        if not event.asset_ids:
            return Isolation()
        every = await asyncio.to_thread(own_names, self.db, event.asset_ids)
        shared = await asyncio.to_thread(shared_names, self.db, every)
        # A tag that two machines of the plant carry names neither for sure.
        names = {a: {n.upper() for n in own if n not in shared[a]} for a, own in every.items()}
        twins = {a: {n.upper() for n in found} for a, found in shared.items()}

        # A drawing may name the equipment only in the words of a boundary ("Nitrogen line into V-247"), which the graph does
        # not hold. shortcut: reads the boundaries of every drawing, some kilobytes each; index the words past some thousand drawings.
        written = await asyncio.to_thread(lambda: every_row(
            self.db.table("quarantine_items").select("content, boundaries:session_context->topology->isolation_boundaries")
            .like("content", "PID_TOPOLOGY_MANIFEST:*").order("item_id")))
        words_on = {r["content"].split(":", 1)[1]: _boundary_words(r["boundaries"]) for r in written}
        described_on = {a: [d for d, said in words_on.items() if _names_one(said, own)] for a, own in names.items()}

        async def drawings_of(asset: str) -> list[dict[str, Any]]:
            """Every drawing that shows it, also one on which nothing is verified yet: it may hold the other side. And
            one that only may show it: the brief names that one, and a flag on its valves holds the permit."""
            rows = await trusted_topology(self.db, asset, [
                *(await self.graph.drawings_showing(names[asset]) if names[asset] else ()), *({"document_id": d, "described": True} for d in described_on[asset]),
                *(r | {"sure": False} for r in (await self.graph.drawings_showing(twins[asset]) if twins[asset] else ())),
                *({"document_id": d, "sure": False, "label": ", ".join(sorted(twins[asset]))} for d, said in words_on.items() if _names_one(said, twins[asset])),
            ])
            if rows is None:
                raise RuntimeError("drawing lookup unavailable")
            return [r | {"asset": asset} for r in rows]

        found, showing = await asyncio.gather(
            asyncio.gather(*[self._asset_pid_topology(a, described_on[a], names[a]) for a in event.asset_ids]),
            asyncio.gather(*[drawings_of(a) for a in event.asset_ids]),
        )
        elements = {(e["document_id"], e["element_id"]): e for rows in found for e in rows}
        drawings = sorted({d for d, _ in elements} | {r["document_id"] for rows in showing for r in rows})
        if not drawings:
            return Isolation()
        manifests = await asyncio.to_thread(lambda: self.db.table("quarantine_items").select("content, session_context")
                                            .in_("content", [f"PID_TOPOLOGY_MANIFEST:{d}" for d in drawings]).execute())
        # The graph holds an element's name and its verification; its position and its service are in the drawing's record.
        records = {m["content"].split(":", 1)[1]: (m.get("session_context") or {}).get("topology") or {} for m in manifests.data or []}
        drawn = {
            (d, GraphService.topology_node_id(d, str(e.get("id")))): e | {"group": group, "document_id": d}
            for d, topology in records.items() for group in ("isolation_valves", "isolation_boundaries") for e in drawn_parts(topology, group) if isinstance(e, dict)
        }
        # Words that name it count only in a boundary that an engineer verified.
        proven: dict[str, str] = {}
        for (document, node), element in elements.items():
            if element["type"] == "isolation_boundaries":
                detail = drawn.get((document, node)) or drawn.get((document, GraphService.topology_node_id(document, node)))
                proven[document] = f"{proven.get(document, '')} {_boundary_words([detail])}"
        showing = [[r | {"sure": False, "status": "unverified", "label": "the words of a boundary"}
                    if r.get("described") and not _names_one(proven.get(r["document_id"], ""), names[r["asset"]]) else r for r in rows] for rows in showing]
        sure = {r["document_id"] for rows in showing for r in rows if r.get("sure", True)}
        elements = {k: e for k, e in elements.items() if k[0] in sure}
        on_permit = {n for known in (names, twins) for own in known.values() for n in own}
        seen: list[dict[str, Any]] = []  # every verified valve, also one drawn twice
        boundaries, verified, doubts = [], set(), []
        for (document, node), element in elements.items():
            key = (document, node) if (document, node) in drawn else (document, GraphService.topology_node_id(document, node))
            detail = drawn.get(key) or {}
            verified.add(key)
            if element["type"] == "isolation_valves":
                detail = read_position(detail)
                if "drawn_as" in detail:
                    doubts.append(f"{element['element']} on {document} is drawn as {detail['drawn_as']}. Check which is right")
                seen.append({k: detail.get(k) for k in ("type", "normally_open", "service")} | {"tag": str(element["element"]), "document_id": document, "detail": detail})
            elif element["type"] == "isolation_boundaries" and detail:
                boundaries.append(detail)
            elif element["type"] == "isolation_boundaries":
                doubts.append(f"The record of {element['element'] or 'a boundary'} on {document} is missing. Check its isolation points by hand")
        valves: dict[tuple[str, str], dict[str, Any]] = {}  # two drawings can show one valve, each in its own way
        for v in seen:
            first = valves.setdefault((v["document_id"], v["tag"].upper()), v)
            if first["normally_open"] != v["normally_open"]:
                valves[v["document_id"], v["tag"].upper()] = first | {"normally_open": None}  # drawn twice, in two positions

        def described(b: dict[str, Any]) -> set[str]:
            """The permit's equipment that the boundary's own words name. Its points are what isolates, not what is isolated."""
            said, own_points = _boundary_words([b]), {t.upper() for t in b["tags"]}
            return {a for a, own in names.items() if not own & own_points and _names_one(said, own)}

        def about_it(v: dict[str, Any]) -> bool:
            """Its own drain valve and any bleed first: of a long list only twelve are shown."""
            said = " ".join(str(s) for s in v["detail"].values())
            return _names_one(said.upper(), on_permit) or bool(_BLEEDS_RE.search(said))

        known = {t for _, t in valves}
        for b in boundaries:
            b["tags"], b["whole"] = point_tags(b.get("primary_isolations"), known)
        ours = [b for b in boundaries if b["tags"] and described(b)]
        listed = {(b["document_id"], t.upper()): t for b in ours for t in b["tags"]}
        alone = {d for d, t in listed if (d, t) not in valves}
        reviewed = dict(zip(alone, await asyncio.gather(*[TopologyVerificationService(self.db).element_statuses(d) for d in alone]), strict=True))
        rejected = {(d, str(e.get("tag")).upper()) for (d, _), e in drawn.items() if d in reviewed and (reviewed[d].get(str(e.get("id"))) or {}).get("verification_status") == "disputed"}
        points = {k: valves.get(k) or {"tag": t, "type": "an engineer rejected this valve" if k in rejected else "this valve is not verified on its own", "document_id": k[0]} for k, t in listed.items()}
        if not ours:
            points = {k: v for k, v in sorted(valves.items(), key=lambda kv: (not about_it(kv[1]), kv[0][1], kv[0][0]))}
        registered = await self._registered([p["tag"] for p in points.values()], event)
        points = {k: p | {"asset_id": registered.get(k[1])} for k, p in points.items()}
        once = {k[1]: p for k, p in reversed(points.items())}  # one line for each valve, however many drawings show it

        doubts += [f"An engineer rejected {listed[k]} on {k[0]}, and a verified boundary still names it. Check the isolation on the drawing" for k in listed if k in rejected and k not in valves]

        covered = {a for b in ours for a in described(b)}
        if covered:  # the valves of its boundary are on the permit as its isolation
            covered |= {a for a, own in names.items() if own & set(once) or a in registered.values()}
        # "Isolates PU-1 from the outlet of HE-2" may hold HE-2 safe, or only PU-1: nobody but the drawing can say.
        words = [(b, spelled(str(b.get("description") or "").upper())) for b in ours]
        machines = await self._registered([w for _, said in words for w in re.findall(r"[\w-]+", said) if any(c.isdigit() for c in w)], event)
        for b, said in words:
            # The same rule as for a label: "Isolates P-101 of unit 20" may be about the other P-101.
            if other := [a for a in described(b) if (at := [m.span() for n in names[a] if any(c.isdigit() for c in n) for m in re.finditer(rf"(?<![\w-]){re.escape(n)}(?!\w|-\d)", said)])
                         and all(unit_beside(said, *span) or re.search(r"(?<![A-Z\d-])\d{1,3}[\s/_-]$", said[:span[0]]) for span in at)]:
                doubts.append(f"{b.get('boundary_id') or 'A boundary'} on {b['document_id']} names {', '.join(other)} together with a unit, “{clip(without_figures(str(b['description'])), 80)}”. Check that it is this one and not another unit's")
            points_here = known | {t.upper() for t in b["tags"]}
            if also := sorted({n for n, _ in names_in(said, machines) if machines[n] not in event.asset_ids and n not in points_here}):
                doubts.append(f"{b.get('boundary_id') or 'A boundary'} on {b['document_id']} also names {_first(also)}. Check on the drawing which of them its points isolate")
        doubts += [f"Not every isolation point of {b.get('boundary_id') or 'a boundary'} on {b['document_id']} could be read. Take them from the drawing by hand"
                   for b in boundaries if not b["whole"] and described(b)]
        # A bleed, a second isolation, a valve read as equipment: the reader of a drawing puts it wherever it likes.
        # Quoted, not read: "VV 51026", "VV51026" and a long dash were each left out without a word while only tags were looked for.
        # Every part of the drawing goes through here, and what the brief does not print about it elsewhere is told.
        used = {t.upper() for b in boundaries for t in b["tags"]}
        unused = {k: v for k, v in sorted(valves.items(), key=lambda kv: (not about_it(kv[1]), kv[0])) if ours and k[1] not in used}
        told: list[tuple[str, tuple[list[str], list[str]]]] = []
        beside: list[str] = []
        for b in boundaries:
            printed = {"description", "tags", "whole"} | ({"primary_isolations", "requires_double_block_bleed"} if b in ours else {"primary_isolations"} if b["whole"] else set())
            told.append((f"{b.get('boundary_id') or 'A boundary'} on {b['document_id']}", extras(b, printed, [*b["tags"], *on_permit])))
            # A point can say more than the valve it names: "second valve at the pump".
            told += [(f"{part_name(p)} in {b.get('boundary_id') or 'a boundary'} on {b['document_id']}", extras(
                drawn_position(p), (), [part_name(p), *on_permit], lines=[point_words(once.get(part_name(p).upper()) or valves.get((b["document_id"], part_name(p).upper())) or {"tag": ""})]))
                     for p in drawn_parts(b, "primary_isolations") if isinstance(p, dict)]
        for v in seen:
            tag = v["tag"].upper()
            line = once.get(tag) or unused.get((v["document_id"], tag))
            if not line:
                beside.append(f"{point_words(v)}, on {v['document_id']}")
            told.append((f"{v['tag']} on {v['document_id']}", extras(drawn_position(v["detail"]), (), [v["tag"], *on_permit], lines=[point_words(line or v)])))
        for d, topology in records.items():
            here = {v["tag"].upper() for v in seen if v["document_id"] == d} | on_permit
            closing, rest = ([clip(said, 60) for said in dict.fromkeys(found) if said.split(" (")[0].upper() not in here] for found in strays(topology))
            if closing:
                doubts.append(f"{d} shows {_first(closing)} as equipment or in a control loop, and it may be an isolation point. Check it on the drawing")
            if rest:
                beside.append(f"{d} also shows {_first(rest, 12)}")
            for part, _ in other_parts(topology):
                if isinstance(part, dict):
                    told.append((f"{clip(part_name(part), 40)} on {d}", extras(
                        part, {"name"} if not part.get("tag") else (), [part_name(part), *here], machine=True,
                        lines=[] if part_name(part).upper() in here else [clip(part_words(part), 60)])))
            told.append((d, extras({k: v for k, v in topology.items() if not isinstance(v, dict | list)}, {"drawing_id", "title", "topology_source"}, here, machine=True)))
        for where, (closing, rest) in told:
            doubts += [f"{where} also has {said}. Check on the drawing what it is for" for said in closing]
            if rest:
                beside.append(f"{where}: {', '.join(rest)}")
        # What is said about the permit's own equipment first.
        doubts, beside = list(dict.fromkeys(doubts)), sorted(dict.fromkeys(beside), key=lambda said: not _names_one(said.upper(), on_permit))
        unsure = {"disputed": "which an engineer rejected, and it may be {}", "unverified": "which is not verified, and it may be {}"}
        doubts += list(dict.fromkeys(
            f"{r['document_id']} shows “{clip(str(r['label']), 40)}”, {unsure.get(r.get('status'), 'which may be {}').format(r['asset'])}. Check on the drawing whether its valves isolate it"
            for rows in showing for r in rows if r["document_id"] not in sure))
        doubts += [f"{n} is also the tag of {_first(others)} at this plant. Check which machine is meant, on the permit and on each drawing"
                   for a, found in shared.items() for n, others in found.items() if any(c.isdigit() for c in n)]
        recorded = set(records)
        for d in drawings:
            # Of a drawing that only may show the equipment, the line above says all there is to say about its parts.
            waiting = [] if d not in sure else [clip(str(e.get("tag") or e.get("boundary_id") or e.get("id")), 40) for key, e in drawn.items() if key[0] == d and key not in verified]
            if d not in recorded:
                doubts.append(f"The record of drawing {d} is missing. Check its isolation points by hand")
            elif d in sure and not any(key[0] == d for key in drawn):
                doubts.append(f"Drawing {d} shows this equipment, and no isolation valve or boundary was read from it. Check it by hand")
            elif waiting:
                doubts.append(f"Isolation points may be missing here, because {d} has parts that are not verified: "
                              f"{_first(waiting)}. Check them on the drawing")
        doubts, beside = ([without_figures(said) for said in found] for found in (doubts, beside))  # a name of a part can carry a figure too
        return Isolation(
            points=list(reversed(once.values())),
            boundaries=[{
                "name": without_figures(", ".join(str(part) for part in (b.get("boundary_id"), b.get("description") and f"“{without_figures(str(b['description']))}”") if part)) or "boundary without a name",
                "points": [points[b["document_id"], t.upper()] for t in b["tags"]],
                "double_block": bool(b.get("requires_double_block_bleed")),
            } for b in ours],
            uncovered=[a for a in event.asset_ids if a not in covered],
            others=[without_figures(f"{b.get('boundary_id') or 'Boundary without a name'} on {b['document_id']}, "
                    + (f"“{without_figures(str(b['description']))}”" if b.get("description") else "which does not say what it isolates")
                    + (f", with {', '.join(b['tags'])}" if b["tags"] else ""))
                    for b in boundaries if not described(b)]
                    + [f"{point_words(v)}, on {d}, a valve that no verified boundary uses" for (d, _), v in unused.items()],
            beside=beside,
            doubts=disagreements([v for v in seen if v["tag"].upper() in once]) + doubts,
            drawings=sorted({d for d, _ in points}),
            shown_on=sorted(set(drawings) - {d for d, _ in points}),
            missing=[p["tag"] for t, p in reversed(once.items()) if ours and t not in on_permit and p["asset_id"] not in event.asset_ids],
        )

    async def _registered(self, tags: list[str], event: PTWEvent) -> dict[str, str]:
        """Tag printed on a drawing (in capitals) -> the asset it is registered as, on the site of the permit's own
        equipment. Two plants both have an XV-204, and the other plant's valve has another history. A confirmed alias
        goes first."""
        written: dict[str, str] = {}  # each way the register may spell it -> as the drawing prints it: "XV 203" is XV-203
        for spell in (lambda t: (t, t.upper()), other_prints):
            for tag in tags:
                for t in spell(tag):
                    written.setdefault(t, tag.upper())
        if not written:
            return {}
        known = await asyncio.to_thread(carriers, self.db, [*written, *event.asset_ids])
        sites = {a: site for found in known.values() for a, site in found.items()}
        # The register's site, not the one the sender wrote: "site_001" would drop every valve and its failed inspection.
        ours = {sites[a] for a in event.asset_ids if sites.get(a)} or {event.site_id}
        found: dict[str, set[str]] = {}
        for spelling, tag in written.items():
            here = {a for a, site in known[spelling].items() if (not site or site in ours) and tenant.asset_group(a) == tenant.asset_group(event.asset_ids[0])}
            if here and tag not in found:  # the spelling on the drawing goes first
                found[tag] = here
        # On two machines of the plant the tag says nothing, unless the permit names one of them.
        return {tag: next(iter(mine if len(mine := here & set(event.asset_ids)) == 1 else here)) for tag, here in found.items()
                if len(here) == 1 or len(here & set(event.asset_ids)) == 1}

    async def _isolation_topology(self, asset_ids: list[str]) -> list[dict[str, Any]]:
        """Graph edges for all assets in the PTW isolation boundary."""
        results = await asyncio.gather(*[self.graph.get_asset_knowledge_at(aid) for aid in asset_ids])
        return [edge for edges in results for edge in edges]

    async def _ptw_regulatory_requirements(self, asset_ids: list[str]) -> list[dict[str, Any]]:
        """Regulations that apply to the equipment inside the isolation boundary.

        This returned the first 5 OISD clauses regardless of what was being isolated, so a valve
        permit listed pump-overhaul and pressure-vessel rules as its regulatory warnings.
        """
        cypher = f"""
        MATCH (a:Asset) WHERE a.asset_id IN $asset_ids
        MATCH (reg:Concept {{type: 'Regulation'}})
        WHERE {CLAUSE_APPLIES}
        RETURN DISTINCT reg.clause_id AS clause_id, reg.requirement_text AS requirement_text
        ORDER BY clause_id
        LIMIT 5
        """
        async with self.graph.driver.session(database=self.graph.database) as session:
            result = await session.run(cypher, asset_ids=asset_ids)
            return [dict(r) async for r in result]

    async def _site_events(self, site_id: str, event_type: str, since: timedelta | None = None) -> list[dict[str, Any]]:
        """A site's events of one type, newest first.
        shortcut: the latest 1000, group in SQL if a site ever has more than that open."""
        query = (
            self.db.table("operational_events").select("event_id, asset_id, payload, occurred_at")
            .eq("event_type", event_type).eq("site_id", site_id)
        )
        if since:
            query = query.gte("occurred_at", (datetime.now(UTC) - since).isoformat())
        result = await asyncio.to_thread(lambda: query.order("occurred_at", desc=True).limit(1000).execute())
        return result.data or []

    async def _get_open_work_orders(self, site_id: str) -> list[dict[str, Any]]:
        """Work orders with no closeout, the urgent ones first. A work order is reported when it opens and
        again when it closes, and only the second report carries close notes."""
        orders: dict[str, dict[str, Any]] = {}
        closed: set[str] = set()
        for row in await self._site_events(site_id, "work_order_created"):
            payload = row.get("payload") or {}
            number = payload.get("work_order_id") or row["event_id"]
            latest = orders.setdefault(number, row)  # newest first: an older closing report does not close a reopened job
            if at(row) == at(latest) and (payload.get("close_notes") or "").strip():
                closed.add(number)
        rank = {"critical": 0, "high": 1}
        return sorted(
            (row for number, row in orders.items() if number not in closed),
            key=lambda row: rank.get(urgency((row.get("payload") or {}).get("priority")), 2),
        )

    async def _asset_pid_topology(self, asset_id: str, documents: Collection[str] = (), names: Collection[str] | None = None) -> list[dict[str, Any]]:
        """Engineer-verified P&ID elements on the drawings containing this asset, and on `documents`.

        Delegates to `GraphService.get_verified_topology_for_asset` so briefs and synthesis read
        topology through one query. This method previously matched
        `(:Asset)-[{relationship_type:'pid_topology'}]->()` — a relationship type nothing writes,
        in a direction that does not exist — so it returned `[]` for every asset and every PTW and
        tag-out brief silently shipped with no isolation devices. It read as "this asset has no
        topology" when the real meaning was "this query cannot match anything".
        """
        if names is None:
            names = (await asyncio.to_thread(own_names, self.db, [asset_id]))[asset_id]
        if not names and not documents:
            return []  # every name it has is another machine's too
        first, *rest = sorted(names, key=lambda n: n != asset_id.upper()) or [""]
        rows = await self.graph.get_verified_topology_for_asset(first, aliases=rest, documents=documents)
        # A fixture, another plant's drawing or a replaced one never goes into an isolation brief.
        rows = await trusted_topology(self.db, asset_id, rows)
        if rows is None:
            # Unknown which drawings may be trusted: list no isolation devices rather than wrong ones,
            # and say the check did not run rather than "no topology".
            raise RuntimeError("drawing lookup unavailable")
        # Keep the {element, type} shape the brief body and `_sources_from_graph` expect.
        return [
            {
                "element": r.get("label") or r.get("element_id"),
                "type": r.get("element_type"),
                "element_id": r.get("element_id"),
                "document_id": r.get("document_id"),
                "verification_status": r.get("verification_status"),
            }
            for r in rows
        ]

    async def _get_active_ptw_for_asset(self, asset_id: str) -> list[dict[str, Any]]:
        """The permits that name this asset, issued in the last 24 hours, each once and the newest first. Nothing reports
        a permit closed, so an older one is not called active."""
        result = await asyncio.to_thread(
            lambda: self.db.table("operational_events")
            .select("event_id, payload, occurred_at")
            .eq("event_type", "ptw_generated")
            .contains("payload", {"asset_ids": [asset_id]})
            .gte("occurred_at", (datetime.now(UTC) - timedelta(hours=24)).isoformat())
            .order("occurred_at", desc=True)
            .execute()
        )
        newest: dict[str, dict[str, Any]] = {}
        for row in result.data or []:
            newest.setdefault((row.get("payload") or {}).get("ptw_id") or row["event_id"], row)
        return list(newest.values())

    async def _get_open_moc(self, asset_id: str) -> list[dict[str, Any]]:
        """DSQL query for open MoC items for this asset: drafts and the ones waiting for approval."""
        result = await asyncio.to_thread(
            lambda: self.db.table("moc_items")
            .select("moc_id, description, status, created_at")
            .eq("asset_id", asset_id)
            .in_("status", ["draft", "pending_approval"])
            .order("created_at", desc=True)
            .execute()
        )
        return result.data or []

    async def _get_asset_compliance_obligations(self, asset_id: str) -> list[dict[str, Any]]:
        """Neo4j query for regulations applicable to this asset's equipment class."""
        cypher = f"""
        MATCH (a:Asset {{asset_id: $asset_id}})
        MATCH (reg:Concept {{type: 'Regulation'}})
        WHERE {CLAUSE_APPLIES}
        RETURN reg.clause_id AS clause_id, reg.requirement_text AS requirement_text
        LIMIT 5
        """
        async with self.graph.driver.session(database=self.graph.database) as session:
            result = await session.run(cypher, asset_id=asset_id)
            return [dict(r) async for r in result]

    async def _get_last_inspection(self, asset_id: str, event_id: str | None, before: datetime) -> list[dict[str, Any]]:
        """The inspections before this one, newest first."""
        result = await asyncio.to_thread(
            lambda: self.db.table("operational_events")
            .select("event_id, occurred_at, payload")
            .eq("asset_id", asset_id)
            .eq("event_type", "inspection_complete")
            .neq("event_id", event_id or "")
            .lte("occurred_at", before.isoformat())
            .order("occurred_at", desc=True)
            .limit(3)
            .execute()
        )
        return result.data or []

    async def _get_active_alarms(self, site_id: str) -> list[dict[str, Any]]:
        """Alarms acknowledged lately whose asset has had no work order closed since. Nothing reports an
        alarm cleared, so a finished job on the asset is the only stored sign that it was dealt with.
        An alarm that keeps coming back is one alarm, at its latest time."""
        recent = timedelta(days=_ALARM_DAYS)
        alarms, orders = await asyncio.gather(
            self._site_events(site_id, "alarm_acknowledged", recent), self._site_events(site_id, "work_order_created", recent)
        )
        fixed_at: dict[str, datetime] = {}
        for row in orders:  # newest first, so the first closeout seen is the latest
            if ((row.get("payload") or {}).get("close_notes") or "").strip():
                fixed_at.setdefault(row["asset_id"], at(row))
        active: dict[tuple, dict[str, Any]] = {}
        for row in alarms:
            fixed = fixed_at.get(row["asset_id"])
            if fixed is None or fixed < at(row):
                payload = row.get("payload") or {}
                active.setdefault((row["asset_id"], payload.get("alarm_tag") or payload.get("alarm_id")), row)
        return list(active.values())

    async def _get_recent_permits(self, site_id: str) -> list[dict[str, Any]]:
        """Permits issued in the last day, each once. No event says a permit was closed, and none carries an end time."""
        permits: dict[str, dict[str, Any]] = {}
        for row in await self._site_events(site_id, "ptw_generated", timedelta(days=1)):
            permits.setdefault((row.get("payload") or {}).get("ptw_id") or row["event_id"], row)
        return list(permits.values())


    async def _get_tagged_out(self, site_id: str) -> list[dict[str, Any]]:
        """Equipment tagged out in the last seven days, each once."""
        latest: dict[str, dict[str, Any]] = {}
        for row in await self._site_events(site_id, "equipment_tag_out", timedelta(days=7)):
            latest.setdefault(row.get("asset_id") or row["event_id"], row)
        return list(latest.values())

    async def _get_plant_state(self, site_id: str) -> list[str]:
        """The state somebody set for the plant, when it is not the ordinary one."""
        rows = (await asyncio.to_thread(lambda: self.db.table("plant_operating_states").select("state, expires_at").eq("site_id", site_id)
                                        .order("set_at", desc=True).limit(1).execute())).data or []
        return [r["state"] for r in rows if r["state"] != "normal" and not (r.get("expires_at") and _moment({"occurred_at": r["expires_at"]}) < datetime.now(UTC))]


# -------------------------------------------------------------------------
# Module-level helpers
# -------------------------------------------------------------------------

# Friendly labels for the relationship types that appear on KNOWLEDGE_EDGEs, so
# brief bodies read as operator language instead of graph internals.
# Fixed namespace for brief ids derived from their trigger (see `deliver`). Never change it: a
# retry after a change would no longer find the brief it already stored.
_BRIEF_ID_NAMESPACE = uuid.UUID("6f1c2e4a-9d3b-4c7e-8a51-2b0d7e9f4c13")

_REL_FRIENDLY = {
    "DOCUMENTED_BY": "document link",
    "HAS_MAX_PRESSURE": "pressure limit",
    "HAS_FAILURE_MODE": "failure mode",
    "INSPECTION_RECORD": "inspection record",
    "CONTAINS_TOPOLOGY_ELEMENT": "drawing element",
    "GOVERNED_BY": "governing procedure",
    "HAS_PARAMETER": "process parameter",
}


def _humanize_rel(rel: str | None) -> str:
    if not rel:
        return "record"
    return _REL_FRIENDLY.get(rel, rel.replace("_", " ").lower())


def _alarm_of(body: str | None) -> str:
    """The tag and the severity that an alarm brief opens with: "Alarm P-101-PAH, critical". The words after them can
    hold a live reading, which is another each time."""
    return (body or "").partition(", acknowledged ")[0]


_URGENCY = {"low": 0, "normal": 1, "high": 2, "critical": 3}

# What a brief needs of a field note.
_NOTE_COLUMNS = "item_id, asset_id, content, input_type, submitted_by, submitted_at, review_status, session_context"

# How far back an acknowledged alarm still counts as active when no finished job says otherwise.
_ALARM_DAYS = 7


def _flags(items: list[dict[str, Any]] | None) -> list[str]:
    """The unreviewed notes a brief quotes. The page counts them, so a row it does not quote is left out."""
    return [n["item_id"] for n in written_notes(items or [])]


def _moment(event: dict[str, Any]) -> datetime:
    """When the event happened; now when it does not say."""
    return at(event) if event.get("occurred_at") else datetime.now(UTC)


def _drawing_source(document_id: str, used: bool = True) -> SourceCitation:
    return SourceCitation(
        document_id=document_id, document_type="pid_drawing", title=document_id, authority_level=UNVERIFIED_AUTHORITY,
        relevant_excerpt="The isolation points in this brief are read from this drawing. An engineer verified them, except where the brief says otherwise." if used
        else "This drawing shows the equipment too. None of the isolation points listed in this brief is read from it.",
    )


def _distinct_docs(edges: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for e in edges:
        doc = e.get("edge", {}).get("document_id")
        if doc and doc not in seen:
            seen.append(doc)
    return seen


def _conflict_warnings(conflicts: list[Any], cap: int = 10) -> list[str]:
    """One readable line per conflicting parameter and asset, deduplicated. The raw keys were listed
    verbatim ("max_operating_pressure" three times), which also broke the page's React keys."""
    lines: list[str] = []
    for c in conflicts:
        if not isinstance(c, dict) or not c.get("parameter"):
            continue
        line = f"Conflicting values for {str(c['parameter']).replace('_', ' ')}" + (f" on {c['asset_id']}" if c.get("asset_id") else "")
        if line not in lines:
            lines.append(line)
    return lines[:cap]


def _settle(results: list[Any], sections: list[str]) -> tuple[list[Any], list[str]]:
    """Each lookup's rows, with `[]` for one that failed, and the names of those that failed. A
    failed lookup must not read as "none found": a PTW brief once dropped its quarantine warning
    when the quarantine read failed."""
    values: list[Any] = []
    unchecked: list[str] = []
    for result, section in zip(results, sections, strict=True):
        if isinstance(result, BaseException):
            log.warning("brief.lookup_failed", section=section, error=str(result))
            values.append([])
            unchecked.append(section)
        else:
            values.append(result)
    return values, unchecked


def _unchecked_warning(unchecked: list[str]) -> list[str]:
    if not unchecked:
        return []
    return [f"Could not check {', '.join(unchecked)}. Verify by hand before acting on this brief"]


def _ptw_headline(ptw_id: str, ptw_type: str | None, asset_count: int) -> str:
    return f"Permit {ptw_id}, {permit_type(ptw_type)}: {count(asset_count, 'asset')} in the isolation boundary"


def _summarize_relationships(edges: list[dict[str, Any]]) -> str:
    counts: dict[str, int] = {}
    for e in edges:
        label = _humanize_rel(e.get("edge", {}).get("relationship_type"))
        counts[label] = counts.get(label, 0) + 1
    parts = [f"{n}× {label}" for label, n in sorted(counts.items(), key=lambda kv: -kv[1])]
    return ", ".join(parts[:4])


def _sources_from_graph(edges: list[dict[str, Any]]) -> list[SourceCitation]:
    sources = []
    for e in edges:
        edge = e.get("edge", {})
        doc_id = edge.get("document_id")
        if not doc_id:
            continue
        # The body was humanised long ago; this source list was not, and it is what an
        # operator actually reads under the prose. It used to emit the raw graph relationship
        # type ("DOCUMENTED_BY") as the excerpt and "unknown" as the type — internals leaking
        # into a point-of-action brief. `_humanize_rel` already existed for the body text.
        rel = _humanize_rel(edge.get("relationship_type"))
        state = edge.get("verification_status")
        sources.append(SourceCitation(
            document_id=doc_id,
            document_type=edge.get("document_type") or "linked record",
            title=doc_id,  # replaced with the real document title by `_resolve_source_documents`
            authority_level=edge.get("authority_level", 5),
            relevant_excerpt=(
                f"Linked to this asset as {rel}."
                if state == "verified"
                else f"Linked to this asset as {rel}. A reviewer disputed this, check it before you rely on it."
                if state == "disputed"
                else f"Linked to this asset as {rel}, link not yet engineer-verified."
            ),
            # `is_quarantine` means "this came from the quarantine layer", NOT "this edge is
            # unverified". Conflating them badged every vault document as quarantine, because
            # every edge starts `unverified` by design — a warning that fires on all sources
            # discriminates nothing, and it mislabelled an authority-4 permit as an unverified
            # field observation. Edge verification is disclosed in the excerpt instead.
            is_quarantine=False,
        ))
    return sources


def distinct_sources(sources: list) -> list:
    """One citation per document, first one kept. Each boundary asset's edge to the same permit was
    its own citation, so a PTW brief listed `ptw_v247.pdf` four times. Takes models or stored dicts."""
    seen: set[str] = set()
    out = []
    for s in sources:
        doc_id = s.get("document_id") if isinstance(s, dict) else s.document_id
        if doc_id and doc_id in seen:
            continue
        if doc_id:
            seen.add(doc_id)
        out.append(s)
    return out


def _isolation_actions(isolation: Isolation | None, asset_ids: list[str]) -> list[str]:
    if not isolation or not isolation.boundaries:
        return ["Take the isolation points from the drawing by hand and verify each one"]
    return [
        *(f"{'Check the bleed, vent or drain at' if _BLEEDS_RE.search(point_words(p)) else 'Verify the isolation at'} {point_words(p)}" for p in isolation.points),
        *(f"{b['name']} asks for double block and bleed. Check both blocks and the bleed on the drawing" for b in isolation.boundaries if b["double_block"]),
        *([f"Take the isolation points of {', '.join(isolation.uncovered)} from the drawing by hand and verify each one"] if isolation.uncovered else []),
        # Always, because a description in words never proves that a list is complete.
        f"Check on the drawing that no isolation point of {', '.join(asset_ids)} is missing here",
    ]


def _drawing_names(sources: list[SourceCitation], drawings: Collection[str]) -> Callable[[str], str]:
    """Writes the file name of a drawing where a text has its id: nobody in the field can look up "DOC-47F45D5028E1".
    Two drawings with one file name keep their ids."""
    titles = {s.document_id: s.title for s in sources if s.document_id in drawings and s.title}
    names = {d: title for d, title in titles.items() if list(titles.values()).count(title) == 1}
    if not names:
        return str
    ids = re.compile(rf"(?<![\w-])(?:{'|'.join(re.escape(d) for d in sorted(names, key=len, reverse=True))})(?![\w-])")
    return lambda text: ids.sub(lambda m: names[m.group()], text)


async def _resolve_source_documents(db, sources: list[SourceCitation], keep: Collection[str] = ()) -> list[SourceCitation]:
    """Fill in real document titles and vault links, batched.

    A brief's source list showed `title: "DOC-CPLLSP2QYWUN"` with `vault_url: null` — an opaque
    id an operator cannot act on, and no way to open the underlying document from a
    point-of-action surface. The ids are all we have at graph-read time; the human-readable
    identity lives in DSQL `documents`.

    Best-effort: on any lookup failure the caller keeps the id-titled sources rather than losing
    the citation entirely, because a brief without provenance is worse than one with a terse id.
    The same rows drop test artifacts, so a brief never cites a test-suite file. Never one of `keep`, the drawings the
    brief was read from: "TEST_SEPARATOR_PID.png" went, and a flag on its valves held nothing.
    """
    sources = distinct_sources(sources)
    doc_ids = sorted({s.document_id for s in sources if s.document_id})
    if not doc_ids:
        return sources
    rows = await document_rows(db, doc_ids, "document_id, file_name, document_type, vault_url, authority_level")
    rows += await note_rows(db, doc_ids)
    artifacts = partition_test_artifacts(rows)
    if artifacts:
        sources = [s for s in sources if s.document_id in keep or s.document_id not in artifacts]
        log.info("brief_engine.test_artifacts_excluded", excluded=len(artifacts), remaining=len(sources))
    by_id = {r["document_id"]: r for r in rows}

    for s in sources:
        row = by_id.get(s.document_id)
        if not row:
            continue
        s.title = row.get("file_name") or s.title
        s.vault_url = row.get("vault_url") or s.vault_url
        if row.get("document_type"):
            s.document_type = row["document_type"]
        if row.get("authority_level"):
            s.authority_level = int(row["authority_level"])
    return sources


def _sources_from_vector(hits: list[dict[str, Any]]) -> list[SourceCitation]:
    sources = []
    for h in hits:
        p = h.get("payload", {})
        doc_id = p.get("document_id")
        if not doc_id:
            continue
        sources.append(SourceCitation(
            document_id=doc_id,
            document_type=p.get("document_type", "unknown"),
            title=p.get("title", doc_id),
            # Unverified until `_resolve_source_documents` reads the vault's level: the payload's copy is not trusted.
            authority_level=UNVERIFIED_AUTHORITY,
            # Was "Semantic similarity score: 0.412" — a retrieval debug value shown to an
            # operator as if it were an excerpt. Prefer real text; fall back to plain words.
            relevant_excerpt=(
                (p.get("text") or p.get("content") or "").strip()[:200]
                or "Matched this asset on semantic similarity."
            ),
            is_quarantine=p.get("is_quarantine", False),
        ))
    return sources


def _calc_confidence(graph_edges: list, vector_hits: list) -> float:
    if not graph_edges and not vector_hits:
        return 0.3
    verified = sum(
        1 for e in graph_edges
        if e.get("edge", {}).get("verification_status") == "verified"
    )
    if not graph_edges:
        return 0.6
    return min(0.5 + 0.1 * verified + 0.05 * min(len(vector_hits), 5), 0.95)
