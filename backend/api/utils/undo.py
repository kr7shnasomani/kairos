"""Putting back a half-done change, when the store that just failed may still be away."""

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any

import structlog

log = structlog.get_logger(__name__)

# A store that failed a moment ago is often back in seconds. Tried once, the undo failed in the same outage.
WAITS_S = (0, 1, 3, 6)


async def undo(step: Callable[[], Awaitable[Any]], **about: Any) -> None:
    """Run `step` until it works, or give up and log it. Never raises: the caller raises what went wrong first."""
    for wait in WAITS_S:
        await asyncio.sleep(wait)
        try:
            await step()
            return
        except Exception as exc:  # noqa: BLE001
            log.error("undo.failed", error=str(exc), **about)
