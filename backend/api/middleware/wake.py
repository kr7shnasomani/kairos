"""Drop the store connections a Lambda copy slept through.

Lambda freezes a copy between requests, and after about two minutes the stores have closed its pooled
connections without it noticing. The first request then failed: a dead Neo4j connection took the server
out of the driver's routing table, and a query beside it found no server left. A copy answers one request
at a time, so nothing else is using the clients when they are replaced. Added on Lambda only (api/main.py).
"""

import asyncio
import time

from starlette.types import ASGIApp, Receive, Scope, Send

from api.dependencies import close_clients, take_store_clients

SLEPT_SECONDS = 30  # the Neo4j pool trusts a connection idle for less than this without checking it


class WakeMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app
        self._last = time.time()  # the wall clock: the process's own may stand still while it is frozen
        self._closing: asyncio.Task | None = None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if time.time() - self._last > SLEPT_SECONDS:
            self._closing = asyncio.create_task(close_clients(take_store_clients()))
        try:
            await self.app(scope, receive, send)
        finally:
            self._last = time.time()
