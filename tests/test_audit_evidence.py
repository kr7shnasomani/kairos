"""Service-free: the compliance audit pack lists each evidence document once."""

from api.routers.compliance import _dedupe_evidence


def test_a_document_linked_several_times_is_listed_once_with_its_strongest_link():
    evidence = [
        {"document_id": "DOC-SOP", "asset_id": "HE-301", "confidence": 0.8, "verification_status": "unverified"},
        {"document_id": "DOC-SOP", "asset_id": "HE-302", "confidence": 0.95, "verification_status": "verified"},
        {"document_id": "DOC-SOP", "asset_id": "HE-301", "confidence": 0.6, "verification_status": "unverified"},
        {"document_id": "DOC-INSP", "asset_id": "HE-301", "confidence": 0.9, "verification_status": "unverified"},
    ]

    deduped = _dedupe_evidence(evidence)

    assert [e["document_id"] for e in deduped] == ["DOC-SOP", "DOC-INSP"]
    sop = deduped[0]
    assert sop["verification_status"] == "verified"
    assert sop["confidence"] == 0.95
    assert sop["asset_ids"] == ["HE-301", "HE-302"]


def test_entries_without_a_document_id_are_dropped():
    assert _dedupe_evidence([{"asset_id": "HE-301"}, {"document_id": "", "asset_id": "HE-302"}]) == []


# =============================================================================
# Red team 2026-12-01 (compliance): honest readiness, complete gap register, validated input
# =============================================================================

import pytest  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api import dependencies as deps  # noqa: E402
from api.routers import compliance  # noqa: E402
from api.routers.compliance import clearance_block_reason  # noqa: E402


def test_a_clause_is_ready_only_when_every_applicable_asset_has_verified_evidence():
    # The old rule read confidence alone: 0 of 85 verified, 44 assets bare, still "Ready".
    assert clearance_block_reason(47, 3, 0, low_confidence=False) == "44 of 47 applicable assets have no evidence."
    assert clearance_block_reason(5, 5, 2, low_confidence=False) == "3 of 5 applicable assets have no verified evidence."
    assert clearance_block_reason(5, 5, 5, low_confidence=True) == "All evidence is below confidence 0.7."
    assert clearance_block_reason(0, 0, 0, low_confidence=False) == "No asset in scope for this clause."
    assert clearance_block_reason(5, 5, 5, low_confidence=False) is None


class _Result:
    def __init__(self, rows):
        self.rows = rows

    def __aiter__(self):
        self._it = iter(self.rows)
        return self

    async def __anext__(self):
        try:
            return next(self._it)
        except StopIteration:
            raise StopAsyncIteration from None

    async def single(self):
        return self.rows[0] if self.rows else None


class _Session:
    def __init__(self, calls, known=("OISD_117",)):
        self.calls, self.known = calls, known

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def run(self, cypher, **params):
        self.calls.append((cypher, params))
        if "RETURN count(c) AS n" in cypher:
            return _Result([{"n": 1 if params["framework"] in self.known else 0}])
        if "RETURN status, count(*) AS n" in cypher:
            return _Result([{"status": "gap", "n": 657}, {"status": "unverified_evidence", "n": 215}])
        if "excluded" in cypher or "count(a)" in cypher:
            return _Result([{"n": 0, "excluded": 0, "count": 0}])
        return _Result([{"authority_level": 2, "status": "gap", "asset_id": "P-1"}])


class _Driver:
    def __init__(self, calls):
        self.calls = calls

    def session(self, **_k):
        return _Session(self.calls)


def _gaps_client(calls, monkeypatch):
    async def no_excluded(*_a, **_k):
        return 0

    monkeypatch.setattr(compliance, "excluded_test_asset_count", no_excluded)
    app = FastAPI()
    app.include_router(compliance.router, prefix="/compliance")
    app.dependency_overrides[deps.get_current_user] = lambda: {"user_id": "u", "role": "admin"}
    app.dependency_overrides[deps.get_neo4j_driver] = lambda: _Driver(calls)
    return TestClient(app)


def test_gaps_filter_and_page_inside_the_query_and_report_the_true_total(monkeypatch):
    calls = []
    body = _gaps_client(calls, monkeypatch).get("/compliance/gaps?severity=major&offset=100&limit=50").json()

    page_cypher, page = next((c, p) for c, p in calls if "SKIP $offset" in c)
    assert page["min_authority"] == 2 and page["max_authority"] == 2 and page["offset"] == 100 and page["limit"] == 50
    assert page_cypher.index("$max_authority") < page_cypher.index("SKIP $offset")  # filter before the page
    # `total` is the whole result, not the length of this page.
    assert body["total"] == 872 and body["gap_total"] == 657 and body["unverified_total"] == 215


@pytest.mark.parametrize("qs", ["limit=-1", "limit=0", "offset=-5", "severity=bogus", "status=nope", "framework=NOPE"])
def test_bad_gap_queries_are_422_not_500_or_an_empty_200(qs, monkeypatch):
    assert _gaps_client([], monkeypatch).get(f"/compliance/gaps?{qs}").status_code == 422
