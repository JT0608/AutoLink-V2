"""ASGI request correlation, including the entire SSE stream."""

import json
import logging
from contextvars import ContextVar
from time import perf_counter
from uuid import uuid4

from starlette.datastructures import MutableHeaders
from starlette.responses import JSONResponse

request_id = ContextVar("request_id", default=None)
log = logging.getLogger("autolink.http")
log.setLevel(logging.INFO)
if not log.hasHandlers():
    log.addHandler(logging.StreamHandler())


def quiet_urls():
    # Default HTTP client and server access logs include the raw URL.
    for name in ("httpx", "httpx2", "httpcore", "httpcore2", "uvicorn.access"):
        logging.getLogger(name).setLevel(logging.WARNING)


class RequestTrace:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        rid = uuid4().hex
        token = request_id.set(rid)
        start = perf_counter()
        status = None
        failed = False

        async def forward(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                headers = MutableHeaders(scope=message)
                headers["X-Request-ID"] = rid
                headers["Cache-Control"] = "no-store"
            await send(message)

        try:
            await self.app(scope, receive, forward)
        except Exception:  # noqa: BLE001 - redact all unexpected exceptions at HTTP boundary
            failed = True
            if status is not None:
                raise RuntimeError("response interrupted") from None
            await JSONResponse({"detail": "服务暂时不可用", "request_id": rid}, 500)(
                scope, receive, forward
            )
        finally:
            request_id.reset(token)
            route = getattr(scope.get("route"), "path", "other")
            log.info(
                json.dumps(
                    {
                        "request_id": rid,
                        "route": route,
                        "status": status,
                        "failed": failed or scope.get("stream_failed", False),
                        "ms": round((perf_counter() - start) * 1000, 2),
                    }
                )
            )
