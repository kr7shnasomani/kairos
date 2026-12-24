"""
Brief Assembly Engine — Layer 8: Contextual brief construction from the knowledge graph.
Phase 1: raw retrieved facts. Phase 2 (not wired): LLM synthesis.
"""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import structlog
from elasticsearch import AsyncElasticsearch
from neo4j import AsyncDriver
from qdrant_client import AsyncQdrantClient

from api.cloud import Cloud
from api.config import Settings
from api.models.brief import Brief, SourceCitation
from api.models.event import PTWEvent, ShiftHandoverEvent, WorkOrderEvent
from api.services import tenant
from api.services.brief_recheck import is_recheck
from api.services.corpus import UNVERIFIED_AUTHORITY, document_rows, partition_test_artifacts
from api.services.event_bus import EventBusService
from api.services.field_notes import approved_hits, note_rows
from api.services.graph import GraphService
from api.services.identity import display_names
from api.services.llm import LLMService
from api.services.metrics import briefs_delivered
from api.services.push import alert_brief
from api.services.topology import trusted_topology
from api.services.vector_store import VectorStoreService

log = structlog.get_logger(__name__)



def raised_deviation_open(db: Cloud, asset_id: str) -> bool:
    """Whether a person's deviation flag on `asset_id` is still waiting for an engineer. While one is,
    every brief for the asset is held: those already out when it was raised, and any assembled after."""
    rows = (
        db.table("quarantine_items").select("item_id")
        .eq("asset_id", asset_id).eq("input_type", "deviation_flag").eq("review_status", "pending")
        .neq("submitted_by", tenant.PIPELINE_SUBMITTER).limit(1).execute()
    )
    return bool(rows.data)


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
        quarantine_task = self._get_quarantine(event.asset_id)
        conflicts_task = self._get_open_conflicts(event.asset_id)
        procedures_task = self._es_procedures(event.asset_id)

        results = await asyncio.gather(
            graph_task, vector_task, quarantine_task, conflicts_task, procedures_task,
            return_exceptions=True,
        )
        (graph_edges, vector_hits, quarantine_items, conflicts, procedures), unchecked = _settle(
            results, ["knowledge records", "related records", "quarantine items", "open conflicts", "procedures"]
        )

        sources = await _resolve_source_documents(
            self.db, _sources_from_graph(graph_edges) + _sources_from_vector(vector_hits)
        )
        warnings = [c["parameter"] for c in conflicts if isinstance(c, dict) and "parameter" in c]
        quarantine_flags = [q["item_id"] for q in quarantine_items if isinstance(q, dict)]
        action_items = [
            p.get("title") or p.get("document_id", "Review procedure")
            for p in procedures[:3]
        ]

        failure_code = (event.failure_code or "").strip()
        fc_known = bool(failure_code) and failure_code.upper() != "UNKNOWN"
        doc_ids = _distinct_docs(graph_edges)
        rel_summary = _summarize_relationships(graph_edges)

        # Operator-facing headline: lead with the most actionable signal, not raw
        # edge internals. Authority/verification are surfaced by the source badges.
        if conflicts:
            headline = (
                f"{event.asset_id}: {_count(len(conflicts), 'open knowledge conflict')} to resolve before work"
                + (f", failure code {failure_code}" if fc_known else "")
            )
        elif quarantine_items:
            headline = (
                f"{event.asset_id}: {_count(len(quarantine_items), 'unverified field observation')} on file, "
                "review before work"
            )
        elif graph_edges:
            headline = (
                f"{event.asset_id}: {_count(len(graph_edges), 'knowledge record')} on file"
                + (f" across {_count(len(doc_ids), 'source document')}" if doc_ids else "")
                + (f", work order failure code {failure_code}" if fc_known else "")
            )
        else:
            headline = (
                f"{event.asset_id}: no prior knowledge on file"
                + (f", first occurrence of failure code {failure_code}" if fc_known else " for this work order")
            )

        lead = f"Work order {event.work_order_id} on {event.asset_id}"
        if fc_known:
            lead += f", failure code {failure_code}"
        body_lines = [lead + "."]
        if graph_edges:
            summary = f"\n{_count(len(graph_edges), 'knowledge record')} on file"
            if rel_summary:
                summary += f": {rel_summary}"
            summary += ". Authority and verification status are shown per source below."
            body_lines.append(summary)
            if doc_ids:
                body_lines.append(
                    "Source documents: " + ", ".join(doc_ids[:5]) + (" …" if len(doc_ids) > 5 else "")
                )
        if vector_hits:
            body_lines.append(f"\nSimilar failure patterns from {_count(len(vector_hits[:3]), 'related record')}:")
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
        if quarantine_items:
            body_lines.append(
                f"\n⚠ {_count(len(quarantine_items), 'unverified field observation')} linked to this asset, "
                "not yet reviewed by engineering."
            )
        if conflicts:
            params = ", ".join(sorted({c.get("parameter", "?") for c in conflicts if isinstance(c, dict)}))
            body_lines.append(f"\n⚠ Open knowledge conflicts on: {params}. Resolve via governance before acting.")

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
                    f"\n[PTW correlated] ID: {p.get('ptw_id', '?')} | Isolation: {p.get('isolation_points', [])}"
                )
            elif et in ("shift_handover", "work_order_created"):
                body_lines.append(f"\nCorrelated {et.replace('_', ' ')} at {_when(c.get('occurred_at', '?'))}")

        confidence = _calc_confidence(graph_edges, vector_hits)

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event.event_id,
            trigger_event_type=event.event_type,
            asset_id=event.asset_id,
            work_order_id=event.work_order_id,
            recipient_user_id=event.assigned_technician_id or f"site-{event.site_id}",
            priority="normal",
            headline=headline,
            body="\n".join(body_lines),
            action_items=action_items,
            warnings=_unchecked_warning(unchecked) + warnings,
            quarantine_flags=quarantine_flags,
            sources=sources,
            confidence=confidence,
        )

    # -------------------------------------------------------------------------
    # PTW brief
    # -------------------------------------------------------------------------

    async def assemble_ptw_brief(self, event: PTWEvent) -> Brief:
        topology_task = self._isolation_topology(event.asset_ids)
        reqs_task = self._ptw_regulatory_requirements(event.asset_ids)
        # One failed asset fails the whole lookup: a partial list would read as "none on the others".
        quarantine_task = asyncio.gather(*[self._get_quarantine(aid) for aid in event.asset_ids])

        results = await asyncio.gather(topology_task, reqs_task, quarantine_task, return_exceptions=True)
        (topology, regulations, per_asset_quarantine), unchecked = _settle(
            results, ["isolation boundary records", "regulatory requirements", "quarantine items"]
        )

        # Flatten quarantine flags across all assets in boundary
        quarantine_flags = [q["item_id"] for q_list in per_asset_quarantine for q in q_list]

        sources = await _resolve_source_documents(self.db, _sources_from_graph(topology))
        warnings = []
        if quarantine_flags:
            warnings.append(f"{_count(len(quarantine_flags), 'quarantine item')} in the isolation boundary. Review before work")
        if regulations:
            warnings += [r.get("requirement_text", "") for r in regulations[:2]]

        body_lines = [
            f"Permit {event.ptw_id}, {_permit_type(event.ptw_type)} in {event.work_area}",
            f"Isolation boundary: {', '.join(event.asset_ids)}",
        ]
        if topology:
            body_lines.append(
                f"\n{_count(len(topology), 'knowledge record')} on file for the boundary assets "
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
            body="\n".join(body_lines),
            action_items=[
                "Verify all isolation points per PTW checklist",
                "Confirm no active quarantine deviations in boundary",
                "Sign and countersign before work commences",
            ],
            warnings=_unchecked_warning(unchecked) + warnings,
            quarantine_flags=quarantine_flags,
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

        results = await asyncio.gather(
            open_wo_task, active_alarms_task, permits_task, conflicts_task, return_exceptions=True
        )
        (open_wos, alarms, permits, conflicts), unchecked = _settle(
            results, ["open work orders", "active alarms", "permits", "open conflicts"]
        )

        # The count below is the full figure; the warnings list is capped so a plant with hundreds of
        # open conflicts still produces a readable brief.
        warnings = _conflict_warnings(conflicts)

        # Shift leads are auth user ids; a person's name is what a handover reads by.
        leads = (event.outgoing_shift_lead_id, event.incoming_shift_lead_id)
        names = await display_names(self.db, leads)
        outgoing, incoming = (names.get(u, u) for u in leads)
        body_lines = [
            f"Shift handover at {_when(event.handover_time)}",
            f"Outgoing: {outgoing} → Incoming: {incoming}",
        ]
        if open_wos:
            body_lines.append(f"\n{_list_heading('Open work orders', len(open_wos), 5)}")
            for wo in open_wos[:5]:
                desc = (wo.get("payload") or {}).get("description") or "no description"
                body_lines.append(f"  • {wo.get('asset_id') or 'Unassigned'}: {desc}")
        if alarms:
            body_lines.append(f"\n{_list_heading('Active alarms', len(alarms), 5)}")
            # The plant reports an alarm acknowledged, never cleared, so the reader is told what "active" rests on.
            body_lines.append(f"  Acknowledged in the last {_ALARM_DAYS} days, with no work order closed on the asset since.")
            for a in alarms[:5]:
                p = a.get("payload") or {}
                detail = p.get("alarm_description") or p.get("alarm_tag") or "alarm acknowledged"
                body_lines.append(f"  • {a.get('asset_id') or 'Unassigned'}: {detail}, {_when(a.get('occurred_at', '?'))}")
        if permits:
            body_lines.append(f"\n{_list_heading('Permits issued in the last 24 hours', len(permits), 5)}")
            body_lines.append("  No system reports a permit closed. Check each one before you take over.")
            for p in permits[:5]:
                permit = p.get("payload") or {}
                where = ", ".join(permit.get("asset_ids") or []) or permit.get("work_area") or "area not given"
                body_lines.append(f"  • {permit.get('ptw_id')}, {_permit_type(permit.get('ptw_type'))}: {where}")
        if conflicts:
            body_lines.append(f"\nOpen knowledge conflicts ({len(conflicts)}), review required")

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
                f"Shift handover: {_count(len(open_wos), 'open work order')}, {_count(len(alarms), 'active alarm')}, "
                f"{_count(len(conflicts), 'open conflict')}"
            ),
            body="\n".join(body_lines),
            action_items=["Review open work orders", "Acknowledge active alarms", "Resolve open knowledge conflicts"],
            warnings=_unchecked_warning(unchecked) + warnings,
            quarantine_flags=[],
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
        timeline_task = self._get_failure_timeline(asset_id)
        quarantine_task = self._get_quarantine(asset_id)

        results = await asyncio.gather(
            graph_task, vector_task, timeline_task, quarantine_task,
            return_exceptions=True,
        )
        (graph_edges, vector_hits, timeline, quarantine_items), unchecked = _settle(
            results, ["knowledge records", "related records", "failure history", "quarantine items"]
        )

        sources = await _resolve_source_documents(
            self.db, _sources_from_graph(graph_edges) + _sources_from_vector(vector_hits)
        )
        quarantine_flags = [q["item_id"] for q in quarantine_items if isinstance(q, dict)]

        total_occurrences = recurrence_count + 1
        headline = (
            f"{asset_id} failed with {failure_code} {_count(total_occurrences, 'time')} in 90 days, "
            f"a recurring {failure_family} failure pattern"
        )

        body_lines = [
            f"Failure code: {failure_code} | Family: {failure_family} | Total occurrences (90 days): {total_occurrences}",
        ]

        if timeline:
            body_lines.append(f"\nFailure timeline, {_count(len(timeline), 'work order')} in 90 days:")
            prev_ts: str | None = None
            for i, row in enumerate(timeline[:6]):
                occurred = row.get("occurred_at", "?")
                fc = (row.get("payload") or {}).get("failure_code", "?")
                line = f"  [{i + 1}] {_when(occurred)}, {fc}"
                if prev_ts and occurred != "?":
                    try:
                        t1 = datetime.fromisoformat(occurred.replace("Z", "+00:00"))
                        t2 = datetime.fromisoformat(prev_ts.replace("Z", "+00:00"))
                        # The timeline is newest first, so the gap is to the failure listed above.
                        line += f", {_count(abs((t2 - t1).days), 'day')} before the one above"
                    except Exception:
                        pass
                body_lines.append(line)
                prev_ts = occurred if occurred != "?" else prev_ts
            if len(timeline) >= 3:
                body_lines.append("\n⚠ Three or more failures in 90 days. Check for accelerating degradation")

        if vector_hits:
            body_lines.append(
                f"\n{_count(min(3, len(vector_hits)), 'related record')} from the same equipment class are listed in the sources."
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
            warnings=_unchecked_warning(unchecked) + [f"Recurring {failure_family} failure: the pattern suggests a systematic issue"],
            quarantine_flags=quarantine_flags,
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

        topology_task = self._asset_pid_topology(asset_id)
        ptw_task = self._get_active_ptw_for_asset(asset_id)
        moc_task = self._get_open_moc(asset_id)
        compliance_task = self._get_asset_compliance_obligations(asset_id)
        graph_task = self.graph.get_asset_knowledge_at(asset_id)

        results = await asyncio.gather(
            topology_task, ptw_task, moc_task, compliance_task, graph_task,
            return_exceptions=True,
        )
        (topology, ptw_items, moc_items, compliance_reqs, graph_edges), unchecked = _settle(
            results, ["P&ID isolation topology", "active permits", "open MoC items", "compliance obligations", "knowledge records"]
        )
        sources = await _resolve_source_documents(self.db, _sources_from_graph(graph_edges))

        dep_count = len(topology) + len(ptw_items) + len(moc_items)
        dependency_check_failed = bool({"P&ID isolation topology", "active permits", "open MoC items"} & set(unchecked))
        headline = (
            f"{asset_id} is being tagged out: dependency check incomplete"
            if dependency_check_failed
            else f"{asset_id} is being tagged out: "
            f"{_count(dep_count, 'downstream dependency', 'downstream dependencies')} found"
        )

        body_lines = [
            f"Tag-out raised by {performed_by}. Reason: {tag_out_reason}",
        ]
        if topology:
            body_lines.append(f"\n{_list_heading('P&ID isolation topology', len(topology), 5, 'connected element')}")
            for t in topology[:5]:
                body_lines.append(f"  • {t.get('element', '?')} [{t.get('type', '?')}]")
        if ptw_items:
            body_lines.append(f"\n{_list_heading('Active PTW items referencing this asset', len(ptw_items), 3)}")
            for p in ptw_items[:3]:
                body_lines.append(f"  • PTW {(p.get('payload') or {}).get('ptw_id', '?')} at {_when(p.get('occurred_at', '?'))}")
        if moc_items:
            body_lines.append(f"\n{_list_heading('Open MoC items for this asset', len(moc_items), 3)}")
            for m in moc_items[:3]:
                body_lines.append(f"  • {m.get('moc_id', '?')}: {_clip(m.get('description', ''))}")
        if compliance_reqs:
            body_lines.append(f"\nCompliance obligations on tag-out ({_count(len(compliance_reqs), 'regulation')}):")
            for r in compliance_reqs[:3]:
                body_lines.append(f"  • [{r.get('clause_id', '?')}] {_clip(r.get('requirement_text', ''))}")

        return Brief(
            brief_id=str(uuid.uuid4()),
            trigger_event_id=event_id,
            trigger_event_type="equipment_tag_out",
            asset_id=asset_id,
            recipient_user_id=event_dict.get("assigned_technician_id") or f"site-{event_dict.get('site_id', 'unknown')}",
            priority="high",
            headline=headline,
            body="\n".join(body_lines),
            action_items=[
                "Identify the downstream elements from the P&ID by hand and verify they are safely isolated"
                if "P&ID isolation topology" in unchecked
                else f"Verify {_count(len(topology), 'downstream element')} {'is' if len(topology) == 1 else 'are'} safely isolated",
                "Confirm no active PTW items conflict with tag-out scope",
                "Update CMMS with expected return date before work commences",
            ],
            warnings=_unchecked_warning(unchecked) + (["Open MoC items exist for this asset"] if moc_items else []),
            quarantine_flags=[],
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
        findings = event_dict.get("findings", "")
        performed_by = event_dict.get("performed_by", "unknown")
        event_id = event_dict.get("event_id")

        timeline_task = self._get_failure_timeline(asset_id)
        last_inspection_task = self._get_last_inspection(asset_id)
        compliance_task = self._get_asset_compliance_obligations(asset_id)
        graph_task = self.graph.get_asset_knowledge_at(asset_id)

        results = await asyncio.gather(
            timeline_task, last_inspection_task, compliance_task, graph_task,
            return_exceptions=True,
        )
        (timeline, last_inspections, compliance_reqs, graph_edges), unchecked = _settle(
            results, ["failure history", "previous inspections", "compliance obligations", "knowledge records"]
        )
        sources = await _resolve_source_documents(self.db, _sources_from_graph(graph_edges))

        headline = (
            f"Inspection {inspection_type} failed on {asset_id}: "
            f"{_count(len(timeline), 'prior failure')} in 90 days"
        ) if result == "failed" else (
            f"Inspection {inspection_type} on {asset_id}: findings to review"
        )

        body_lines = [
            f"Inspector: {performed_by} | Type: {inspection_type} | Result: {result.upper()}",
        ]
        if findings:
            body_lines.append(f"Findings: {findings}")
        if timeline:
            body_lines.append(f"\n{_list_heading('Failure history in 90 days', len(timeline), 5, 'work order')}")
            for row in timeline[:5]:
                body_lines.append(f"  • {_when(row.get('occurred_at', '?'))}, {(row.get('payload') or {}).get('failure_code', '?')}")
        if last_inspections:
            prev = last_inspections[0]
            body_lines.append(
                f"\nPrevious inspection: {_when(prev.get('occurred_at', '?'))}, "
                f"result: {(prev.get('payload') or {}).get('result', '?')}"
            )
        if compliance_reqs:
            body_lines.append(f"\nRelated compliance obligations ({len(compliance_reqs)}):")
            for r in compliance_reqs[:2]:
                body_lines.append(f"  • [{r.get('clause_id', '?')}] {_clip(r.get('requirement_text', ''))}")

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
            warnings=_unchecked_warning(unchecked) + ([f"Inspection result: {result.upper()}"] if result == "failed" else []),
            quarantine_flags=[],
            sources=sources,
            confidence=0.8,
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
        the work-order brief that preceded them, and must not be swallowed by it.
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
                await self._match_hold(brief)
                return await self._publish(brief, redis)

        if brief.asset_id and brief.priority != "critical":
            cooldown_floor = (datetime.now(UTC) - timedelta(hours=4)).isoformat()
            existing = await asyncio.to_thread(
                lambda: self.db.table("briefs")
                .select("brief_id")
                .eq("recipient_user_id", brief.recipient_user_id)
                .eq("asset_id", brief.asset_id)
                .eq("trigger_event_type", brief.trigger_event_type)
                .gte("created_at", cooldown_floor)
                .limit(1)
                .execute()
            )
            if existing.data:
                prior_id = existing.data[0]["brief_id"]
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
        if brief.asset_id and await asyncio.to_thread(raised_deviation_open, self.db, brief.asset_id):
            row["delivery_frozen"] = True
            log.info("brief_engine.held_by_deviation_flag", asset_id=brief.asset_id, brief_id=brief.brief_id)
        await asyncio.to_thread(
            lambda: self.db.table("briefs").insert(row).execute()
        )
        await self._match_hold(brief)
        return await self._publish(brief, redis)

    async def _match_hold(self, brief: Brief) -> None:
        """Hold or release a stored brief to match its asset's deviation flags. One raised or resolved while the
        brief was being written could not reach it. Ends on a look that changes nothing: any later change reaches it."""
        def changed() -> bool:
            held = raised_deviation_open(self.db, brief.asset_id)
            return bool(self.db.table("briefs").update({"delivery_frozen": held})
                        .eq("brief_id", brief.brief_id).eq("delivery_frozen", not held).execute().data)

        while brief.asset_id and await asyncio.to_thread(changed):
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

    async def _get_failure_timeline(self, asset_id: str) -> list[dict[str, Any]]:
        """90-day work order history for an asset — used for recurrence interval analysis."""
        cutoff = (datetime.now(UTC) - timedelta(days=90)).isoformat()
        result = await asyncio.to_thread(
            lambda: self.db.table("operational_events")
            .select("occurred_at, payload")
            .eq("asset_id", asset_id)
            .eq("event_type", "work_order_created")
            .gte("occurred_at", cutoff)
            .order("occurred_at", desc=True)
            .limit(20)
            .execute()
        )
        return result.data or []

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
            .select("item_id, review_status, session_context")
            .eq("asset_id", asset_id)
            .eq("review_status", "pending")
            .execute()
        )
        # A complaint about an earlier brief says nothing about the equipment.
        return [r for r in result.data or [] if not is_recheck(r)]

    async def _get_open_conflicts(self, asset_id: str | None, plant_site: str | None = None) -> list[dict[str, Any]]:
        query = self.db.table("knowledge_conflicts").select("conflict_id, asset_id, parameter, track, severity").in_("status", ["open", "pending_moc"])
        if asset_id:
            query = query.eq("asset_id", asset_id)
        elif tenant.is_demo_site(plant_site):
            # Plant-wide (shift handover): a showcase handover counts showcase conflicts only, and a
            # real one never counts showcase rows. It used to count every conflict in the store.
            query = query.like("asset_id", f"{tenant.DEMO_PREFIX}*")
        else:
            query = query.or_(f"asset_id.is.null,asset_id.not.like.{tenant.DEMO_PREFIX}*")
        result = await asyncio.to_thread(lambda: query.execute())
        return result.data or []

    async def _es_procedures(self, asset_id: str) -> list[dict[str, Any]]:
        docs_index = self.settings.ELASTICSEARCH_INDEX_DOCUMENTS
        resp = await self.es.search(
            index=f"{docs_index},{tenant.demo_store(docs_index)}" if tenant.is_demo_id(asset_id) else docs_index,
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
        WHERE {_CLAUSE_APPLIES_TO_ASSET}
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
            orders.setdefault(number, row)
            if (payload.get("close_notes") or "").strip():
                closed.add(number)
        urgency = {"critical": 0, "high": 1}
        return sorted(
            (row for number, row in orders.items() if number not in closed),
            key=lambda row: urgency.get((row.get("payload") or {}).get("priority"), 2),
        )

    async def _asset_pid_topology(self, asset_id: str) -> list[dict[str, Any]]:
        """Engineer-verified P&ID elements on the drawing containing this asset.

        Delegates to `GraphService.get_verified_topology_for_asset` so briefs and synthesis read
        topology through one query. This method previously matched
        `(:Asset)-[{relationship_type:'pid_topology'}]->()` — a relationship type nothing writes,
        in a direction that does not exist — so it returned `[]` for every asset and every PTW and
        tag-out brief silently shipped with no isolation devices. It read as "this asset has no
        topology" when the real meaning was "this query cannot match anything".
        """
        aliases = await asyncio.to_thread(
            lambda: self.db.table("asset_alias_map").select("alias")
            .eq("canonical_asset_id", asset_id).eq("confirmed", True).execute()
        )
        rows = await self.graph.get_verified_topology_for_asset(asset_id, aliases=[r["alias"] for r in aliases.data or []])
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
        """DSQL query for active PTW events referencing this asset in their payload."""
        result = await asyncio.to_thread(
            lambda: self.db.table("operational_events")
            .select("event_id, payload, occurred_at")
            .eq("event_type", "ptw_generated")
            .contains("payload", {"asset_ids": [asset_id]})
            .order("occurred_at", desc=True)
            .limit(5)
            .execute()
        )
        return result.data or []

    async def _get_open_moc(self, asset_id: str) -> list[dict[str, Any]]:
        """DSQL query for open MoC items for this asset: drafts and the ones waiting for approval."""
        result = await asyncio.to_thread(
            lambda: self.db.table("moc_items")
            .select("moc_id, description, status, created_at")
            .eq("asset_id", asset_id)
            .in_("status", ["draft", "pending_approval"])
            .order("created_at", desc=True)
            .limit(5)
            .execute()
        )
        return result.data or []

    async def _get_asset_compliance_obligations(self, asset_id: str) -> list[dict[str, Any]]:
        """Neo4j query for regulations applicable to this asset's equipment class."""
        cypher = f"""
        MATCH (a:Asset {{asset_id: $asset_id}})
        MATCH (reg:Concept {{type: 'Regulation'}})
        WHERE {_CLAUSE_APPLIES_TO_ASSET}
        RETURN reg.clause_id AS clause_id, reg.requirement_text AS requirement_text
        LIMIT 5
        """
        async with self.graph.driver.session(database=self.graph.database) as session:
            result = await session.run(cypher, asset_id=asset_id)
            return [dict(r) async for r in result]

    async def _get_last_inspection(self, asset_id: str) -> list[dict[str, Any]]:
        """DSQL query for the most recent prior inspection event for this asset."""
        result = await asyncio.to_thread(
            lambda: self.db.table("operational_events")
            .select("event_id, occurred_at, payload")
            .eq("asset_id", asset_id)
            .eq("event_type", "inspection_complete")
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
                fixed_at.setdefault(row["asset_id"], _at(row))
        active: dict[tuple, dict[str, Any]] = {}
        for row in alarms:
            fixed = fixed_at.get(row["asset_id"])
            if fixed is None or fixed < _at(row):
                payload = row.get("payload") or {}
                active.setdefault((row["asset_id"], payload.get("alarm_tag") or payload.get("alarm_id")), row)
        return list(active.values())

    async def _get_recent_permits(self, site_id: str) -> list[dict[str, Any]]:
        """Permits issued in the last day, each once. No event says a permit was closed, and none carries an end time."""
        permits: dict[str, dict[str, Any]] = {}
        for row in await self._site_events(site_id, "ptw_generated", timedelta(days=1)):
            permits.setdefault((row.get("payload") or {}).get("ptw_id") or row["event_id"], row)
        return list(permits.values())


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


# Same applicability rule the compliance cockpit uses (routers/compliance.py): clauses name a coarse
# class ("valve") while assets carry a specific one ("valve_isolation"), so equality matched nothing
# and a tag-out brief listed no obligations. NULL = applies to every class.
_CLAUSE_APPLIES_TO_ASSET = """(reg.applies_to_equipment_class IS NULL
            OR a.equipment_class = reg.applies_to_equipment_class
            OR a.equipment_class CONTAINS reg.applies_to_equipment_class
            OR reg.applies_to_equipment_class CONTAINS a.equipment_class)"""


def _humanize_rel(rel: str | None) -> str:
    if not rel:
        return "record"
    return _REL_FRIENDLY.get(rel, rel.replace("_", " ").lower())


# How far back an acknowledged alarm still counts as active when no finished job says otherwise.
_ALARM_DAYS = 7


def _at(row: dict[str, Any]) -> datetime:
    return datetime.fromisoformat(row["occurred_at"].replace("Z", "+00:00"))


def _when(ts: Any) -> str:
    """'8 Oct 2026, 11:56 UTC' for an ISO string or datetime; anything unparseable is returned as is."""
    try:
        dt = ts if isinstance(ts, datetime) else datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return str(ts)
    zone = ""
    if dt.tzinfo is not None:  # without an offset no zone is claimed
        dt, zone = dt.astimezone(UTC), " UTC"
    return f"{dt.day} {dt:%b %Y, %H:%M}{zone}"


def _distinct_docs(edges: list[dict[str, Any]]) -> list[str]:
    seen: list[str] = []
    for e in edges:
        doc = e.get("edge", {}).get("document_id")
        if doc and doc not in seen:
            seen.append(doc)
    return seen


_PERMIT_WORK = {
    "isolation": "isolation work",
    "hot_work": "hot work",
    "confined_space": "confined-space entry",
    "high_pressure_line": "high-pressure line work",
}


def _permit_type(code: str | None) -> str:
    """The permit type as an operator says it: `high_pressure_line` -> "high-pressure line work"."""
    key = (code or "").replace("-", "_").lower()
    return _PERMIT_WORK.get(key) or (f"{key.replace('_', ' ')} work" if key else "work")


def _clip(text: str, limit: int = 80) -> str:
    """Shorten a clause for a brief line, marked as shortened: a bare cut read "includin"."""
    text = (text or "").strip()
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _list_heading(label: str, total: int, shown: int, noun: str | None = None) -> str:
    """`Open work orders, 10 (showing 5):`. A capped list said "(10):" and then listed five."""
    count = _count(total, noun) if noun else str(total)
    return f"{label}, {count}" + (f" (showing {shown})" if total > shown else "") + ":"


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


def _count(n: int, noun: str, plural: str | None = None) -> str:
    """`3 alarms`, `1 alarm`: a headline counts in words, never `alarm(s)`."""
    return f"{n} {noun if n == 1 else plural or noun + 's'}"


def _ptw_headline(ptw_id: str, ptw_type: str | None, asset_count: int) -> str:
    return f"Permit {ptw_id}, {_permit_type(ptw_type)}: {_count(asset_count, 'asset')} in the isolation boundary"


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


async def _resolve_source_documents(db, sources: list[SourceCitation]) -> list[SourceCitation]:
    """Fill in real document titles and vault links, batched.

    A brief's source list showed `title: "DOC-CPLLSP2QYWUN"` with `vault_url: null` — an opaque
    id an operator cannot act on, and no way to open the underlying document from a
    point-of-action surface. The ids are all we have at graph-read time; the human-readable
    identity lives in DSQL `documents`.

    Best-effort: on any lookup failure the caller keeps the id-titled sources rather than losing
    the citation entirely, because a brief without provenance is worse than one with a terse id.
    The same rows drop test artifacts, so a brief never cites a test-suite file.
    """
    sources = distinct_sources(sources)
    doc_ids = sorted({s.document_id for s in sources if s.document_id})
    if not doc_ids:
        return sources
    rows = await document_rows(db, doc_ids, "document_id, file_name, document_type, vault_url, authority_level")
    rows += await note_rows(db, doc_ids)
    artifacts = partition_test_artifacts(rows)
    if artifacts:
        sources = [s for s in sources if s.document_id not in artifacts]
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
