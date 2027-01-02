"""Service-free: a brief lookup that fails says so; it never reads as "none found".

A PTW brief dropped its quarantine warning when the quarantine read failed, and a tag-out brief
announced "0 downstream dependencies found" when its permit, MoC and topology reads failed.
"""

import asyncio

from api.models.event import PTWEvent, ShiftHandoverEvent, WorkOrderEvent
from api.services import brief_engine as be
from api.services import tenant
from tests.fakes import Tables


def _engine(monkeypatch, **overrides):
    engine = object.__new__(be.BriefEngine)

    class Graph:
        async def drawings_showing(self, _labels):
            return []

        async def get_asset_knowledge_at(self, _asset_id, *a, **k):
            return []

    engine.graph, engine.db = Graph(), Tables()

    async def empty(*_a, **_k):
        return []

    async def keep(_sb, sources, **_k):
        return sources

    monkeypatch.setattr(be, "_resolve_source_documents", keep)
    for name in ("_ptw_regulatory_requirements", "_get_quarantine", "_asset_pid_topology", "_get_active_ptw_for_asset",
                 "_get_open_moc", "_get_asset_compliance_obligations", "_get_open_work_orders", "_get_active_alarms", "_get_recent_permits",
                 "_get_open_conflicts", "_vector_search", "_es_procedures", "_events_of", "_site_events", "_get_site_notes"):
        monkeypatch.setattr(engine, name, overrides.get(name, empty))

    async def none_elsewhere(*_a, **_k):
        return [], 0

    monkeypatch.setattr(engine, "_similar_failures", none_elsewhere)
    return engine


async def _fails(*_a, **_k):
    raise RuntimeError("database unavailable")


def _ptw():
    return PTWEvent(source_system="PTW_system", site_id="SITE_001", ptw_id="PTW-1", work_area="Pump bay",
                    asset_ids=["P-101", "V-247"], ptw_type="isolation", issuing_engineer_id="u-1")


def test_a_ptw_brief_says_the_quarantine_check_did_not_run(monkeypatch):
    brief = asyncio.run(_engine(monkeypatch, _get_quarantine=_fails).assemble_ptw_brief(_ptw()))
    assert any("Could not check quarantine items" in w for w in brief.warnings)
    assert brief.priority == "critical" and brief.requires_countersignature


def test_a_ptw_brief_with_every_check_done_carries_no_such_warning(monkeypatch):
    brief = asyncio.run(_engine(monkeypatch).assemble_ptw_brief(_ptw()))
    assert not any("Could not check" in w for w in brief.warnings)


def test_a_tag_out_brief_never_counts_dependencies_it_could_not_read(monkeypatch):
    engine = _engine(monkeypatch, _asset_pid_topology=_fails, _get_active_ptw_for_asset=_fails, _get_open_moc=_fails)
    brief = asyncio.run(engine.assemble_tag_out_brief(
        {"asset_id": "P-101", "event_id": "E-1", "site_id": "SITE_001", "tag_out_reason": "seal leak", "performed_by": "R. Iyer"}))
    assert brief.headline == "P-101 is being tagged out: dependency check incomplete"
    assert "0 downstream" not in brief.headline + " ".join(brief.action_items)
    assert "P&ID isolation topology, recent permits, open MoC items" in brief.warnings[0]


def test_a_showcase_handover_brief_carries_the_showcase_asset(monkeypatch):
    def handover(site):
        return ShiftHandoverEvent(source_system="DCS", site_id=site, outgoing_shift_lead_id="DEMO-P-01",
                                  incoming_shift_lead_id="DEMO-P-02", handover_time="2026-12-11T06:00:00Z")

    engine = _engine(monkeypatch)
    # NULL means real: without the placeholder asset a showcase handover counted as real data.
    assert asyncio.run(engine.assemble_shift_handover_brief(handover("SITE_DEMO"))).asset_id == tenant.DEMO_GENERAL_ASSET
    assert asyncio.run(engine.assemble_shift_handover_brief(handover("SITE_001"))).asset_id is None


def test_the_demo_role_addresses_briefs_only_to_itself_or_a_showcase_person():
    import pytest
    from fastapi import HTTPException

    demo = {"user_id": "u-demo", "role": "demo"}
    tenant.guard_recipient(demo, "u-demo")
    tenant.guard_recipient(demo, "DEMO-P-02")
    tenant.guard_recipient(demo, None)  # no technician: the brief goes to the site queue
    tenant.guard_recipient({"user_id": "u-eng", "role": "engineer"}, "3f2504e0-4f89-11d3-9a0c-0305e82c3301")
    with pytest.raises(HTTPException):
        tenant.guard_recipient(demo, "3f2504e0-4f89-11d3-9a0c-0305e82c3301")


def test_every_event_route_that_names_a_recipient_guards_it():
    import inspect

    from api.routers import events

    src = inspect.getsource(events)
    for field in ("assigned_technician_id", "issuing_engineer_id", "incoming_shift_lead_id"):
        assert f"await same_site_recipient(db, current_user, payload.{field}, payload.site_id)" in src, field


class _Briefs:
    """Just the `briefs` reads and inserts `deliver` makes."""

    def __init__(self):
        self.rows: list[dict] = []
        self._eq: tuple | None = None
        self._insert: dict | None = None

    def table(self, _name):
        self._eq, self._insert = None, None
        return self

    def select(self, *_a):
        return self

    def eq(self, key, value):
        self._eq = (key, value)
        return self

    def limit(self, _n):
        return self

    def insert(self, row):
        self._insert = row
        return self

    def execute(self):
        from types import SimpleNamespace

        if self._insert is not None:
            self.rows.append(self._insert)
            return SimpleNamespace(data=[self._insert])
        key, value = self._eq
        return SimpleNamespace(data=[r for r in self.rows if r.get(key) == value])


def test_a_retried_assembly_stores_one_brief(monkeypatch):
    """The brief task retries now; a retry after the insert must not store a second brief."""
    from types import SimpleNamespace

    from api.models.brief import Brief

    engine = object.__new__(be.BriefEngine)
    engine.db, engine.settings = _Briefs(), SimpleNamespace(KAIROS_PHASE=2)
    monkeypatch.setattr(be, "raised_deviation_open", lambda *_a: False)

    def brief(trigger):
        return Brief(brief_id="random", trigger_event_id=trigger, trigger_event_type="shift_handover",
                     recipient_user_id="u-1", priority="high", headline="h", body="b", confidence=0.8)

    first = asyncio.run(engine.deliver(brief("EVT-1"), redis=None))
    again = asyncio.run(engine.deliver(brief("EVT-1"), redis=None))
    other = asyncio.run(engine.deliver(brief("EVT-2"), redis=None))
    assert first == again != other
    assert [r["brief_id"] for r in engine.db.rows] == [first, other]


def test_the_brief_task_retries_with_backoff():
    from workers.brief_assembly import assemble_brief

    assert assemble_brief.autoretry_for == (Exception,) and assemble_brief.max_retries == 5
    assert assemble_brief.retry_backoff and assemble_brief.acks_late


def test_a_showcase_permit_with_no_assets_is_still_showcase(monkeypatch):
    """A NULL asset means real: a demo permit with no assets put its brief in real lists."""
    event = _ptw().model_copy(update={"site_id": "SITE_DEMO", "asset_ids": []})
    assert asyncio.run(_engine(monkeypatch).assemble_ptw_brief(event)).asset_id == tenant.DEMO_GENERAL_ASSET
    assert asyncio.run(_engine(monkeypatch).assemble_ptw_brief(_ptw())).asset_id == "P-101"


def test_a_brief_cites_each_document_once():
    """Every boundary asset's edge to one permit was its own citation: `ptw_v247.pdf` four times."""
    from api.models.brief import SourceCitation

    def cite(doc):
        return SourceCitation(document_id=doc, document_type="sop", title=doc, authority_level=4,
                              relevant_excerpt="x", is_quarantine=False)

    kept = be.distinct_sources([cite("D-1"), cite("D-2"), cite("D-1"), cite("D-1")])
    assert [s.document_id for s in kept] == ["D-1", "D-2"]
    stored = [{"document_id": "D-1"}, {"document_id": "D-1"}, {"title": "no id"}, {"title": "no id"}]
    assert be.distinct_sources(stored) == [{"document_id": "D-1"}, {"title": "no id"}, {"title": "no id"}]


def test_a_permit_brief_says_where_the_unlisted_regulations_are(monkeypatch):
    regs = [{"clause_id": f"C{i}", "requirement_text": f"r{i}"} for i in range(5)]

    async def five(*_a, **_k):
        return regs

    brief = asyncio.run(_engine(monkeypatch, _ptw_regulatory_requirements=five).assemble_ptw_brief(_ptw()))
    assert "and 2 more in the compliance register" in brief.body


class _Rows:
    """DSQL stand-in that applies `eq` and `in_`."""

    def __init__(self, rows):
        self.rows = rows

    def eq(self, column, value):
        return _Rows([r for r in self.rows if r[column] == value])

    def in_(self, column, values):
        return _Rows([r for r in self.rows if r[column] in values])

    def __getattr__(self, _name):
        return lambda *_a, **_k: self

    def execute(self):
        return type("R", (), {"data": self.rows})()


def test_a_tag_out_counts_a_change_that_waits_for_approval():
    engine = object.__new__(be.BriefEngine)
    engine.db = _Rows([{"asset_id": "P-1", "status": s} for s in ("draft", "pending_approval", "approved", "rejected")])
    assert [m["status"] for m in asyncio.run(engine._get_open_moc("P-1"))] == ["draft", "pending_approval"]


def test_a_work_order_brief_quotes_the_similar_record(monkeypatch):
    """The vector index stores the passage as `text`; the brief read `content` and printed a bare id."""
    async def similar(*_a):
        return [{"payload": {"document_id": "DOC-1", "text": "Seal face cracked after a dry start."}}]

    engine = _engine(monkeypatch, _vector_search=similar)
    event = WorkOrderEvent(source_system="SAP_PM", site_id="SITE_001", work_order_id="WO-1", asset_id="P-1",
                           failure_code="LEAK", description="d", assigned_technician_id="u")
    assert "Seal face cracked" in asyncio.run(engine.assemble_work_order_brief(event)).body
