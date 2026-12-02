from fastapi import Request
from fastapi.responses import JSONResponse

from app.core.config import settings
from app.core.logger import get_logger

logger = get_logger(__name__)


class PikeException(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        headers: dict[str, str] | None = None,
    ):
        self.code = code
        self.message = message
        self.status_code = status_code
        # Response headers the error itself implies — currently only
        # `Retry-After` on OrgMovingError. Kept on the base class so the
        # handler needs no isinstance ladder.
        self.headers = headers or {}
        super().__init__(message)


class NotFoundError(PikeException):
    def __init__(self, message: str = "Resource not found"):
        super().__init__(code="NOT_FOUND", message=message, status_code=404)


class UnauthorizedError(PikeException):
    def __init__(self, message: str = "Unauthorized"):
        super().__init__(code="UNAUTHORIZED", message=message, status_code=401)


class ForbiddenError(PikeException):
    def __init__(self, message: str = "Forbidden"):
        super().__init__(code="FORBIDDEN", message=message, status_code=403)


class ConflictError(PikeException):
    def __init__(self, message: str = "Conflict"):
        super().__init__(code="CONFLICT", message=message, status_code=409)


class OrgMovingError(PikeException):
    """The org's data is being moved to another shard — 503, try again shortly.

    Raised from `app.db.routing.shard_for_org`, so it covers every data-plane
    read and write on every route and every background worker, without any of
    them knowing a move exists. Control-plane access does not go through that
    function and is deliberately still allowed.

    503 and not 409: this is a transient, self-clearing condition and the
    correct client behaviour is to retry. `Retry-After` gives a client (and
    Azure Front Door, and the browser) a number rather than a guess.
    """

    def __init__(self, org_id: str, retry_after: int = 30):
        super().__init__(
            code="ORG_MOVING",
            message=(
                f"Org {org_id} is being moved to another database and is "
                f"temporarily unavailable. Retry in about {retry_after}s."
            ),
            status_code=503,
            headers={"Retry-After": str(retry_after)},
        )


class ValidationError(PikeException):
    def __init__(self, message: str = "Validation error", field_errors: dict[str, str] | None = None):
        super().__init__(code="VALIDATION_ERROR", message=message, status_code=422)
        self.field_errors = field_errors or {}


async def pike_exception_handler(request: Request, exc: PikeException) -> JSONResponse:
    body: dict = {"code": exc.code, "message": exc.message}
    if isinstance(exc, ValidationError) and exc.field_errors:
        body["field_errors"] = exc.field_errors

    # For 5xx — log the full traceback. These shouldn't happen during normal
    # operation; if they do, we need the trace to debug. 4xx are expected
    # business errors (validation, permissions, dedup) — log at INFO so the
    # log stream isn't drowned by client errors.
    log_kwargs = {
        "code": exc.code,
        "message": exc.message,
        "status_code": exc.status_code,
        "path": request.url.path,
        "method": request.method,
    }
    if exc.status_code == 503:
        # Expected and self-clearing (an org move), not a bug. A traceback per
        # rejected request would bury the move's own logs.
        logger.warning("pike_exception_503", **log_kwargs)
    elif exc.status_code >= 500:
        logger.exception("pike_exception_5xx", **log_kwargs)
    else:
        logger.info("pike_exception_4xx", **log_kwargs)

    return JSONResponse(
        status_code=exc.status_code,
        content={"error": body},
        headers=exc.headers or None,
    )


async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Catch-all for exceptions that aren't PikeException — i.e. genuine bugs
    (KeyError, asyncpg errors, etc.). Without this, FastAPI returns a bare
    "Internal Server Error" with no detail, so the UI can only show "500".

    We always log the full traceback server-side. The response carries the
    exception type + message as the reason (so the UI can surface it), gated by
    settings.EXPOSE_ERROR_DETAIL so it can be turned off for hardened deploys.
    """
    logger.exception(
        "unhandled_exception_5xx",
        error_type=type(exc).__name__,
        message=str(exc),
        path=request.url.path,
        method=request.method,
    )
    message = (
        f"{type(exc).__name__}: {exc}"
        if settings.EXPOSE_ERROR_DETAIL
        else "Internal Server Error"
    )
    return JSONResponse(
        status_code=500,
        content={"error": {"code": "INTERNAL_ERROR", "message": message}},
    )
