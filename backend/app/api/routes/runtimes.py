"""Runtime management routes.

Two sets of endpoints:
  /orgs/{orgId}/runtimes  — admin CRUD (JWT auth, org admin only)
  /runtime/*              — runtime-process API (API key auth)
"""
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_org_member
from app.core.errors import ForbiddenError, NotFoundError
from app.models.runtime import Runtime
from app.models.user import User
from app.models.org import OrgMembership
from app.schemas.runtime import (
    JobFailRequest,
    RuntimeCreate,
    RuntimeCreatedResponse,
    RuntimeQueueItem,
    RuntimeQueueResponse,
    RuntimeResponse,
    RuntimeUpdate,
    ToolTestResultRequest,
)
from app.services.runtime_service import RuntimeService

router = APIRouter()

# ── Runtime key auth dependency ──────────────────────────────────────────────

from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from app.core.errors import UnauthorizedError

_http_bearer = HTTPBearer(auto_error=False)


async def get_current_runtime(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_http_bearer)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> Runtime:
    if not credentials:
        raise UnauthorizedError("Missing Authorization header")
    service = RuntimeService(db)
    runtime = await service.authenticate(credentials.credentials)
    if not runtime:
        raise UnauthorizedError("Invalid runtime key")
    return runtime


# ── Admin CRUD ───────────────────────────────────────────────────────────────

def _require_org_admin(membership: OrgMembership) -> None:
    if membership.role not in ("admin", "owner"):
        raise ForbiddenError("Org admin required")


@router.get("/orgs/{org_id}/runtimes", response_model=list[RuntimeResponse], tags=["runtimes"])
async def list_runtimes(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> list[RuntimeResponse]:
    _require_org_admin(membership)
    service = RuntimeService(db)
    runtimes = await service.list_for_org(org_id)
    return [RuntimeResponse.model_validate(r) for r in runtimes]


@router.post("/orgs/{org_id}/runtimes", response_model=RuntimeCreatedResponse, status_code=201, tags=["runtimes"])
async def create_runtime(
    org_id: str,
    body: RuntimeCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> RuntimeCreatedResponse:
    _require_org_admin(membership)
    service = RuntimeService(db)
    runtime, plain_key = await service.create(org_id=org_id, name=body.name)
    resp = RuntimeCreatedResponse.model_validate(runtime)
    resp.key = plain_key
    return resp


@router.patch("/orgs/{org_id}/runtimes/{runtime_id}", response_model=RuntimeResponse, tags=["runtimes"])
async def update_runtime(
    org_id: str,
    runtime_id: str,
    body: RuntimeUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> RuntimeResponse:
    _require_org_admin(membership)
    service = RuntimeService(db)
    runtime = await service.update(runtime_id, name=body.name, is_default=body.is_default)
    if not runtime or runtime.org_id != org_id:
        raise NotFoundError("Runtime not found")
    return RuntimeResponse.model_validate(runtime)


@router.delete("/orgs/{org_id}/runtimes/{runtime_id}", status_code=204, tags=["runtimes"])
async def delete_runtime(
    org_id: str,
    runtime_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> None:
    _require_org_admin(membership)
    service = RuntimeService(db)
    runtime = await service.get(runtime_id)
    if not runtime or runtime.org_id != org_id:
        raise NotFoundError("Runtime not found")
    if runtime.is_default:
        raise HTTPException(status_code=409, detail="Cannot delete the default runtime")
    await service.delete(runtime_id)


@router.post("/orgs/{org_id}/runtimes/{runtime_id}/rotate-key", response_model=RuntimeCreatedResponse, tags=["runtimes"])
async def rotate_key(
    org_id: str,
    runtime_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> RuntimeCreatedResponse:
    _require_org_admin(membership)
    service = RuntimeService(db)
    runtime = await service.get(runtime_id)
    if not runtime or runtime.org_id != org_id:
        raise NotFoundError("Runtime not found")
    plain_key = await service.rotate_key(runtime_id)
    resp = RuntimeCreatedResponse.model_validate(runtime)
    resp.key = plain_key
    return resp


# ── Runtime-process API (authenticated via API key) ──────────────────────────

# ── Windows install: one command from Org → Runtimes ─────────────────────────


@router.get("/runtime/install.ps1", tags=["runtime-process"])
async def runtime_install_script(request: Request) -> PlainTextResponse:
    """The PowerShell installer, with this backend's address filled in.

    Public: it holds no secret. The runtime key is passed by the person running
    it and only used to download the package and talk to this backend."""
    from app.services.runtime_package import install_script, public_api_url

    scheme = request.headers.get("x-forwarded-proto") or request.url.scheme
    host = request.headers.get("x-forwarded-host") or request.headers.get("host")
    return PlainTextResponse(
        install_script(public_api_url(scheme, host)), media_type="text/plain; charset=utf-8",
        headers={"Cache-Control": "no-store"},
    )


@router.get("/runtime/package.zip", tags=["runtime-process"])
async def runtime_package(runtime: Annotated[Runtime, Depends(get_current_runtime)]) -> Response:
    """The runtime package (main.py, the shared executor, run.cmd, requirements).
    Requires a runtime key, so only a registered runtime downloads it."""
    from app.services.runtime_package import package_zip

    return Response(
        content=package_zip(), media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="pike-runtime.zip"', "Cache-Control": "no-store"},
    )


@router.post("/runtime/heartbeat", status_code=204, tags=["runtime-process"])
async def runtime_heartbeat(
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    service = RuntimeService(db)
    await service.heartbeat(runtime.id)


@router.post("/runtime/offline", status_code=204, tags=["runtime-process"])
async def runtime_offline(
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    service = RuntimeService(db)
    await service.mark_offline(runtime.id)


@router.get("/runtime/queue", response_model=RuntimeQueueResponse, tags=["runtime-process"])
async def runtime_claim_jobs(
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = 10,
) -> RuntimeQueueResponse:
    service = RuntimeService(db)
    jobs = await service.claim_jobs(runtime.id, limit=min(limit, 50))
    items = [
        RuntimeQueueItem(
            id=j["id"],
            table_id=j["table_id"],
            trigger_type=j["trigger_type"],
            record=j["record"] if isinstance(j["record"], dict) else {},
            before_record=j["before_record"] if isinstance(j.get("before_record"), dict) else None,
            attempt=j["attempt"],
        )
        for j in jobs
    ]
    return RuntimeQueueResponse(items=items)


@router.post("/runtime/jobs/{job_id}/execute", tags=["runtime-process"])
async def runtime_execute_job(
    job_id: str,
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Execute a claimed job server-side using the workflow engine.

    The runtime calls this instead of running the engine locally, so it needs
    no DATABASE_URL and no backend code — only PIKE_API_URL and PIKE_RUNTIME_KEY.
    """
    service = RuntimeService(db)
    return await service.execute_job(job_id, runtime_id=runtime.id)


@router.post("/runtime/jobs/{job_id}/complete", status_code=204, tags=["runtime-process"])
async def runtime_job_complete(
    job_id: str,
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    service = RuntimeService(db)
    await service.complete_job(job_id, runtime_id=runtime.id)


@router.post("/runtime/jobs/{job_id}/fail", status_code=204, tags=["runtime-process"])
async def runtime_job_fail(
    job_id: str,
    body: JobFailRequest,
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> None:
    service = RuntimeService(db)
    await service.fail_job(job_id, error=body.error, attempt=body.attempt, runtime_id=runtime.id)


# ── Tool-test queue (parallel to /runtime/queue but for ad-hoc tool tests) ────

@router.get("/runtime/tool-tests", tags=["runtime-process"])
async def runtime_claim_tool_tests(
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
    limit: int = 10,
) -> dict:
    """Claim pending tool test jobs assigned to this runtime."""
    from app.services.tool_test_service import ToolTestService
    service = ToolTestService(db)
    jobs = await service.claim_jobs(runtime.id, limit=min(limit, 50))
    return {"items": jobs}


@router.post("/runtime/tool-tests/{job_id}/result", tags=["runtime-process"])
async def runtime_submit_tool_test_result(
    job_id: str,
    body: ToolTestResultRequest,
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Persist the result of a tool-exec job the runtime ran in its own process.
    For workflow jobs this also resumes the suspended run."""
    from app.services.tool_test_service import ToolTestService
    service = ToolTestService(db)
    return await service.submit_result(
        job_id,
        runtime_id=runtime.id,
        status=body.status,
        result=body.result,
        logs=body.logs,
        error=body.error,
        duration_ms=body.duration_ms,
    )


@router.post("/runtime/tool-tests/{job_id}/execute", tags=["runtime-process"])
async def runtime_execute_tool_test(
    job_id: str,
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
) -> dict:
    """Deprecated: execute a claimed tool test server-side. Retained for older
    runtime workers; current workers run the code locally and POST /result."""
    from app.services.tool_test_service import ToolTestService
    service = ToolTestService(db)
    return await service.execute_claimed(job_id, runtime_id=runtime.id)


@router.get("/runtime/apps/{app_id}/query-table", tags=["runtime-process"])
async def runtime_query_table(
    app_id: str,
    runtime: Annotated[Runtime, Depends(get_current_runtime)],
    db: Annotated[AsyncSession, Depends(get_db)],
    table: str,
    filter_col: str | None = None,
    filter_val: str | None = None,
    limit: int = 100,
    offset: int = 0,
    sort_col: str | None = None,
    sort_dir: str = "asc",
) -> dict:
    """Backend-side `query_table` for offloaded workflow Python steps.

    Lets a runtime's `query_table` / `get_record` helpers read app data over the
    API instead of a direct DB connection — so DB-backed steps work the same on
    a remote runtime as in-process. System-scoped (bypasses row-level security),
    matching the in-process workflow helper.
    """
    from sqlalchemy import text as _text
    from app.workflow.actions.python_action import _query_table_async

    # Confine the runtime to apps in its own org.
    row = (await db.execute(_text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})).fetchone()
    if not row:
        raise NotFoundError(f"App {app_id} not found")
    if runtime.org_id and row[0] != runtime.org_id:
        raise ForbiddenError("Runtime cannot access apps outside its organization.")

    rows = await _query_table_async(
        table, app_id,
        filter_col=filter_col, filter_val=filter_val,
        limit=min(limit, 1000), offset=offset, sort_col=sort_col, sort_dir=sort_dir,
    )
    return {"items": rows}
