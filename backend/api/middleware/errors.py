"""Answer 500 for an error no route handled, and stop it there.

Starlette's own catch-all answers and then raises the error again, so uvicorn closes the connection. On
Lambda the adapter sends the next visitor's request down that same connection, and it failed too. It
also ran outside CORS, so the browser saw "Failed to fetch" instead of the 500.
"""

import structlog
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = structlog.get_logger(__name__)


class ErrorMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started = False

        async def tracked(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, tracked)
        except Exception as exc:
            if started:
                raise  # too late for a 500: closing the connection is what tells the caller
            log.error("unhandled_exception", exc=str(exc), path=scope["path"], exc_info=True)
            await JSONResponse({"detail": "Internal server error. Check logs for details."}, status_code=500)(scope, receive, send)
