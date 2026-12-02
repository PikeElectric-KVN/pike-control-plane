import time
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError, NotFoundError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.runtime import Runtime
from app.models.user import User
from app.schemas.tool import (
    ToolCreate,
    ToolResponse,
    ToolTestJobResponse,
    ToolTestRequest,
    ToolTestResponse,
    ToolUpdate,
)
from app.services.permission_service import PermissionService
from app.services.tool_service import ToolService, run_tool_code
from app.services.tool_test_service import ToolTestService

router = APIRouter()


async def _tool_app_id(tool_id: str, db: AsyncSession) -> str:
    row = (await db.execute(text("SELECT app_id FROM tools WHERE id = :id"), {"id": tool_id})).fetchone()
    return row[0] if row else ""


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


async def _reject_if_system_tool(tool_id: str, db: AsyncSession) -> None:
    """System tools are read-only via the public API."""
    row = (await db.execute(
        text("SELECT is_system FROM tools WHERE id = :id"), {"id": tool_id}
    )).fetchone()
    if row and row[0]:
        raise ForbiddenError(
            "This is a system tool. Its code and configuration are managed "
            "by the platform and cannot be modified or test-run from the UI."
        )


@router.get("/apps/{app_id}/tools", response_model=PaginatedResponse[ToolResponse], tags=["tools"])
async def list_tools(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[ToolResponse]:
    await _require(PermissionService(db), current_user.id, app_id, "tool", "view")
    service = ToolService(db)
    tools, total = await service.list_tools_by_app(app_id=app_id, offset=offset, limit=limit)
    return PaginatedResponse(
        items=[ToolResponse.model_validate(t) for t in tools],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/apps/{app_id}/tools", response_model=ToolResponse, status_code=201, tags=["tools"])
async def create_tool(
    app_id: str,
    data: ToolCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> ToolResponse:
    await _require(PermissionService(db), current_user.id, app_id, "tool", "edit")
    service = ToolService(db)
    tool = await service.create_tool(app_id=app_id, data=data, actor_id=current_user.id)
    return ToolResponse.model_validate(tool)


@router.get("/tools/{tool_id}", response_model=ToolResponse, tags=["tools"])
async def get_tool(
    tool_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ToolResponse:
    service = ToolService(db)
    tool = await service.get_tool(tool_id)
    # System tools are platform metadata — readable by any authenticated user.
    if not tool.is_system:
        await _require(PermissionService(db), current_user.id, tool.app_id, "tool", "view")
    return ToolResponse.model_validate(tool)


@router.patch("/tools/{tool_id}", response_model=ToolResponse, tags=["tools"])
async def update_tool(
    tool_id: str,
    data: ToolUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ToolResponse:
    await _reject_if_system_tool(tool_id, db)
    app_id = await _tool_app_id(tool_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "tool", "edit")
    service = ToolService(db)
    tool = await service.update_tool(tool_id, data, actor_id=current_user.id)
    return ToolResponse.model_validate(tool)


@router.delete("/tools/{tool_id}", status_code=204, tags=["tools"])
async def delete_tool(
    tool_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    await _reject_if_system_tool(tool_id, db)
    app_id = await _tool_app_id(tool_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "tool", "delete")
    service = ToolService(db)
    await service.delete_tool(tool_id, actor_id=current_user.id)


@router.post("/tools/{tool_id}/test", response_model=ToolTestResponse, tags=["tools"])
async def test_tool(
    tool_id: str,
    data: ToolTestRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ToolTestResponse:
    """Execute a tool's Python code.

    - Runtime = Auto (no `runtime_id` in the request): runs synchronously
      in-process on the backend.
    - Runtime = a named runtime: queues the job for that runtime to claim and
      execute on its own process; caller must poll GET /tool-tests/{job_id}
      until status is terminal.
    """
    await _reject_if_system_tool(tool_id, db)
    app_id = await _tool_app_id(tool_id, db)
    # Tools can only be tested by users who can edit them (running arbitrary code).
    await _require(PermissionService(db), current_user.id, app_id, "tool", "edit")
    service = ToolService(db)
    tool = await service.get_tool(tool_id)
    code_to_run = data.code if data.code is not None else (tool.code or "")

    if data.runtime_id:
        # Verify runtime is online (hard fail offline so user gets a clear message)
        runtime = (
            await db.execute(select(Runtime).where(Runtime.id == data.runtime_id))
        ).scalar_one_or_none()
        if not runtime:
            return ToolTestResponse(mode="queued", status="failed", error="Selected runtime no longer exists.")
        if runtime.status != "online":
            return ToolTestResponse(
                mode="queued",
                status="failed",
                error=f"Runtime '{runtime.name}' is offline. Start the runtime worker, or set Run on to Auto.",
            )

        test_service = ToolTestService(db)
        job = await test_service.enqueue(
            app_id=app_id,
            tool_id=tool_id,
            runtime_id=data.runtime_id,
            code=code_to_run,
            input_data=data.input,
            requested_by=current_user.id,
        )
        return ToolTestResponse(mode="queued", job_id=job.id, status="pending")

    # Auto runtime → run synchronously in-process
    started = time.perf_counter()
    try:
        outcome = await run_tool_code(code_to_run, data.input, app_id=app_id)
        return ToolTestResponse(
            mode="in_process",
            status="done",
            result=outcome["result"],
            logs=outcome["logs"],
            duration_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:
        return ToolTestResponse(
            mode="in_process",
            status="failed",
            error=str(exc),
            duration_ms=int((time.perf_counter() - started) * 1000),
        )


@router.get("/tool-tests/{job_id}", response_model=ToolTestJobResponse, tags=["tools"])
async def get_tool_test(
    job_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ToolTestJobResponse:
    """Poll a queued tool test job. Permissions match the parent tool."""
    test_service = ToolTestService(db)
    job = await test_service.get(job_id)
    if not job:
        raise NotFoundError(f"Tool test job {job_id} not found")
    await _require(PermissionService(db), current_user.id, job.app_id, "tool", "edit")
    # Unwrap the `value` envelope from the queue row so frontend sees the same
    # shape as the synchronous in-process path
    result_value = job.result.get("value") if isinstance(job.result, dict) else job.result
    return ToolTestJobResponse(
        id=job.id,
        tool_id=job.tool_id,
        runtime_id=job.runtime_id,
        status=job.status,
        result=result_value,
        logs=job.logs or "",
        error=job.error,
        duration_ms=job.duration_ms or 0,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
    )
