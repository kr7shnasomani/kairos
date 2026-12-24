"""What the API answers to bad input, and the headers its errors carry.

Service-free: fakes only. No stack, no secrets, no network.
"""

import asyncio
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from api.config import Settings


def test_search_rejects_a_bad_as_of_with_422():
    from api.routers.search import search

    with pytest.raises(HTTPException) as exc:
        asyncio.run(search(
            settings=Settings(), current_user={}, driver=None, qdrant=None, es=None, db=None,
            q="pump", asset_id=None, authority_min=5, include_quarantine=False, as_of="garbage", limit=10,
        ))
    assert exc.value.status_code == 422


def test_cors_is_the_outermost_middleware_so_401_403_429_carry_cors_headers():
    """Starlette inserts each added middleware at index 0, so the one added last is outermost. When CORS
    sat innermost, the OPA and rate-limit responses had no CORS headers and the browser only saw
    "Failed to fetch"."""
    from starlette.middleware.cors import CORSMiddleware

    from api.main import app

    names = [m.cls.__name__ for m in app.user_middleware]
    # OpenTelemetry's instrument_app may wrap the stack; CORS must still sit outside everything we add.
    assert names.index("CORSMiddleware") < min(i for i, n in enumerate(names) if n != "CORSMiddleware" and "OpenTelemetry" not in n)


def test_a_malformed_id_is_a_404_not_a_500():
    """`GET /briefs/governor` matched `/{brief_id}`, Postgres raised 22P02 on the non-uuid id, and the
    shared DSQL handler answered 500. A malformed id names no record: 404, for every by-id route."""
    from postgrest.exceptions import APIError

    from api.main import app

    handler = app.exception_handlers[APIError]
    request = SimpleNamespace(url="https://api/briefs/governor")
    resp = asyncio.run(handler(request, APIError({"code": "22P02", "message": "invalid input syntax for type uuid"})))
    assert resp.status_code == 404
