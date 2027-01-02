"""Repeat failures: one mapping of failure codes on both sides, and the vectors a brief searches.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio

from api.config import Settings


def test_brief_vector_search_uses_the_documents_collection():
    from api.services.brief_engine import BriefEngine

    calls = []

    class _Vector:
        async def search(self, collection, vector, **kw):
            calls.append(collection)
            return [{"payload": {}}]

    class _Llm:
        async def embed(self, *_a, **_k):
            return [0.0]

    engine = BriefEngine.__new__(BriefEngine)
    engine.settings, engine.vector, engine.llm, engine.db = Settings(), _Vector(), _Llm(), None

    hits = asyncio.run(engine._vector_search("failure SEAL-FAIL", "EQ-1"))

    assert hits and calls == [engine.settings.QDRANT_COLLECTION_DOCUMENTS]


def _rows(*codes):
    return [{"payload": {"failure_code": c}} for c in codes]


def test_recurrence_counts_an_unknown_code_against_itself():
    """`CORROSION` twice in 90 days never recurred: the current side mapped to `CORROSION`, the
    prior side to the `"?"` sentinel."""
    from api.routers.events import _count_recurrences
    from api.utils.failure_families import failure_family

    assert _count_recurrences(_rows("CORROSION"), failure_family("CORROSION")) == 1


def test_recurrence_folds_case_and_whitespace_on_both_sides():
    from api.routers.events import _count_recurrences
    from api.utils.failure_families import failure_family

    assert _count_recurrences(_rows("corrosion", " Corrosion "), failure_family("CORROSION")) == 2
    assert _count_recurrences(_rows("seal-fail"), failure_family("LEAK-MECH")) == 1  # same family


def test_recurrence_ignores_other_families_and_blank_codes():
    from api.routers.events import _count_recurrences
    from api.utils.failure_families import failure_family

    assert _count_recurrences(_rows("BEARING-FAIL", "CORROSION"), failure_family("SEAL-FAIL")) == 0
    # Two work orders that both omit a code are not a recurrence of anything.
    assert _count_recurrences([{"payload": {}}, {"payload": None}, *_rows("")], failure_family("")) == 0
    assert _count_recurrences(_rows("", None), failure_family(None)) == 0


def test_a_code_that_names_no_fault_is_no_failure_that_came_back():
    """Two orders with "N/A" gave "failed with N/A 2 times in 90 days, the pattern suggests a systematic issue"."""
    from api.utils.failure_families import failure_family, known_code

    for code in ("UNKNOWN", "N/A", "n.a.", "None", "OTHER", "Others", "PM01", "-", "000", "Not specified", "TBD", "preventive"):
        assert not failure_family(code) and not known_code(code), code
    for code in ("1017", "0017", "SEAL-FAIL", "PMP-LEAK", "NOISE", "CM-BRG"):
        assert failure_family(code) and known_code(code) == code, code
