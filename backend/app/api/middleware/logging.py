import time
import uuid

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

from app.core.logger import get_logger

logger = get_logger(__name__)


class LoggingMiddleware(BaseHTTPMiddleware):
    """Logs every request. Specifically:
      • Any UNCAUGHT exception from a handler → `http_request_error` at ERROR
        level with full traceback (via `logger.exception`).
      • Any response with status >= 500 (incl. those produced by registered
        exception handlers like `pike_exception_handler` or by routes that
        raise `HTTPException(500)`) → `http_request_5xx` at ERROR level so
        every server-side failure shows up in the log stream, not just the
        ones that propagate as exceptions.
      • Any response with status in 4xx → `http_request_4xx` at WARNING
        level. Expected client errors are still useful at WARN for
        debugging permission / validation cascades.
      • 2xx/3xx → `http_request` at INFO.
    """
    async def dispatch(self, request: Request, call_next) -> Response:
        start_time = time.monotonic()
        trace_id = getattr(request.state, "trace_id", str(uuid.uuid4()))

        try:
            response = await call_next(request)
        except Exception as exc:
            # Starlette would otherwise convert this to a generic 500 without
            # surfacing the traceback through our logger — surface it here so
            # uvicorn shows the failing line in dev.
            duration_ms = (time.monotonic() - start_time) * 1000
            logger.exception(
                "http_request_error",
                method=request.method,
                path=request.url.path,
                duration_ms=round(duration_ms, 2),
                trace_id=trace_id,
                error=str(exc),
            )
            raise

        duration_ms = (time.monotonic() - start_time) * 1000
        status = response.status_code

        common = {
            "method": request.method,
            "path": request.url.path,
            "status_code": status,
            "duration_ms": round(duration_ms, 2),
            "trace_id": trace_id,
        }

        if status >= 500:
            # Includes server-side failures produced inside registered
            # exception handlers (no exception leaks out so the except branch
            # above never fires). Make sure the log stream still shows them.
            logger.error("http_request_5xx", **common)
        elif status >= 400:
            logger.warning("http_request_4xx", **common)
        else:
            logger.info("http_request", **common)

        return response


class CatchUnhandledMiddleware:
    """Turn an uncaught exception into a JSON error response INSIDE the CORS
    layer.

    Starlette sends unhandled exceptions to its outermost ServerErrorMiddleware,
    which sits outside CORSMiddleware — so the 500 went out without CORS
    headers, the browser refused to let the app read it, and the app reported
    "you're offline" for what was really a server error (e.g. a delete blocked
    by a foreign key). Registered before CORSMiddleware so it runs inside it.
    Pure ASGI (not BaseHTTPMiddleware) so streaming responses are untouched.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def _send(message):
            nonlocal started
            if message.get("type") == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception as exc:
            if started:
                raise
            import uuid as _uuid
            from starlette.responses import JSONResponse

            # Full detail goes to the logs under a short reference; the client
            # gets the reference, never the exception text (which can carry
            # SQL, paths or data).
            ref = _uuid.uuid4().hex[:8]
            logger.exception(
                "http_request_error",
                ref=ref,
                method=scope.get("method"),
                path=scope.get("path"),
                error_type=type(exc).__name__,
            )
            response = JSONResponse(
                status_code=500,
                content={"error": {
                    "code": "INTERNAL_ERROR",
                    "message": f"Something went wrong on the server (ref {ref}). Try again, or report this reference.",
                    "ref": ref,
                }},
            )
            await response(scope, receive, send)
