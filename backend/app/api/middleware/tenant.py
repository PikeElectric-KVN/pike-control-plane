from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response


class TenantMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        # Extract org_id from path or X-Org-Id header
        org_id = request.headers.get("X-Org-Id")

        if not org_id:
            # Try to extract from path like /api/v1/orgs/{org_id}/...
            path_parts = request.url.path.strip("/").split("/")
            try:
                orgs_index = path_parts.index("orgs")
                if orgs_index + 1 < len(path_parts):
                    org_id = path_parts[orgs_index + 1]
            except ValueError:
                pass

        request.state.org_id = org_id
        return await call_next(request)
