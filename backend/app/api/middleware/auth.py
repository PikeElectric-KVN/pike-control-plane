from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.auth.jwt import verify_token
from app.core.errors import UnauthorizedError

# Routes that don't require authentication
PUBLIC_PATHS = {
    "/health",
    "/api/v1/auth/login",
    "/api/v1/auth/register",
    "/docs",
    "/openapi.json",
    "/redoc",
    "/api/v1/meta",
}


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        path = request.url.path

        # Allow public paths through without auth check
        if path in PUBLIC_PATHS or any(path.startswith(p) for p in ["/docs", "/redoc", "/openapi"]):
            return await call_next(request)

        # Check for invitation accept (public token endpoint)
        if "/invitations/" in path and path.endswith("/accept"):
            return await call_next(request)

        # Runtime-process routes authenticate via API key, not JWT — skip middleware check
        if path.startswith("/api/v1/runtime/"):
            return await call_next(request)
        # Environment-to-environment promotion calls carry a peer key, not a JWT.
        if path.startswith("/api/v1/peer/"):
            return await call_next(request)

        authorization = request.headers.get("Authorization")
        if not authorization or not authorization.startswith("Bearer "):
            # Let the route-level dependency handle missing auth
            return await call_next(request)

        try:
            token = authorization.split(" ", 1)[1]
            payload = verify_token(token)
            request.state.user_id = payload.get("sub")
        except UnauthorizedError as e:
            return JSONResponse(
                status_code=401,
                content={"error": {"code": "UNAUTHORIZED", "message": str(e)}},
            )

        return await call_next(request)
