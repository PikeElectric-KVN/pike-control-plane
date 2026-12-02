import uuid
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class AuditContextMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        trace_id = str(uuid.uuid4())
        actor_ip = request.client.host if request.client else None

        request.state.trace_id = trace_id
        request.state.actor_ip = actor_ip

        response = await call_next(request)
        response.headers["X-Trace-Id"] = trace_id
        return response
