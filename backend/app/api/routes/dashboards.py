import json
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.report import (
    CustomPageGenerateRequest,
    DashboardCreate,
    DashboardReorderRequest,
    DashboardResponse,
    DashboardUpdate,
)
from app.core.errors import PikeException
from app.core.logger import get_logger
from app.services import ai_checkpoint_service
from app.services.custom_page_service import CustomPageService, parse_sections
from app.services.permission_service import PermissionService
from app.services.report_service import ReportService

router = APIRouter()
logger = get_logger(__name__)


async def _require(
    perm: PermissionService, user_id: str, app_id: str, resource: str, action: str,
    resource_id: str | None = None,
) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action, resource_id):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


def _carry_chat_history(new_content: dict, prev_content: dict | None) -> None:
    """Preserve the chat transcript across an AI generate/refine.

    Rebuilding custom_content from the model output drops every non-section key
    (html/css/js), so copy the prior `chat_history` onto the new content. The
    client then appends the new turns and persists the authoritative version."""
    if isinstance(prev_content, dict) and prev_content.get("chat_history"):
        new_content["chat_history"] = prev_content["chat_history"]


@router.get(
    "/apps/{app_id}/dashboards", response_model=PaginatedResponse[DashboardResponse], tags=["dashboards"]
)
async def list_dashboards(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[DashboardResponse]:
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "dashboard", "view")
    service = ReportService(db)
    dashboards, _ = await service.list_dashboards_by_app(app_id=app_id, offset=offset, limit=limit)
    # Filter by per-page permission — specific resource_id deny grants override the wildcard
    visible = [
        d for d in dashboards
        if await perm.check_permission(current_user.id, app_id, "dashboard", "view", d.id)
    ]
    return PaginatedResponse(
        items=[DashboardResponse.model_validate(d) for d in visible],
        total=len(visible),
        offset=offset,
        limit=limit,
    )


@router.post(
    "/apps/{app_id}/dashboards", response_model=DashboardResponse, status_code=201, tags=["dashboards"]
)
async def create_dashboard(
    app_id: str,
    data: DashboardCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> DashboardResponse:
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "create")
    service = ReportService(db)
    dashboard = await service.create_dashboard(app_id=app_id, data=data, actor_id=current_user.id)
    return DashboardResponse.model_validate(dashboard)


@router.get(
    "/apps/{app_id}/dashboards/{dashboard_id}", response_model=DashboardResponse, tags=["dashboards"]
)
async def get_dashboard(
    app_id: str,
    dashboard_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> DashboardResponse:
    # Per-page, matching the list above: a page hidden from this role must not
    # open by direct link either.
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "view", dashboard_id)
    dashboard = await ReportService(db).get_dashboard(dashboard_id)
    if dashboard.app_id != app_id:
        raise ForbiddenError("Dashboard does not belong to this app")
    return DashboardResponse.model_validate(dashboard)


@router.patch(
    "/apps/{app_id}/dashboards/{dashboard_id}", response_model=DashboardResponse, tags=["dashboards"]
)
async def update_dashboard(
    app_id: str,
    dashboard_id: str,
    data: DashboardUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> DashboardResponse:
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "edit")
    service = ReportService(db)
    dashboard = await service.get_dashboard(dashboard_id)
    if dashboard.app_id != app_id:
        raise ForbiddenError("Dashboard does not belong to this app")
    updated = await service.update_dashboard(dashboard_id, data, actor_id=current_user.id)
    return DashboardResponse.model_validate(updated)


@router.delete("/apps/{app_id}/dashboards/{dashboard_id}", status_code=204, tags=["dashboards"])
async def delete_dashboard(
    app_id: str,
    dashboard_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> None:
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "delete")
    service = ReportService(db)
    dashboard = await service.get_dashboard(dashboard_id)
    if dashboard.app_id != app_id:
        raise ForbiddenError("Dashboard does not belong to this app")
    await service.delete_dashboard(dashboard_id, actor_id=current_user.id)


@router.put("/apps/{app_id}/dashboards/reorder", status_code=204, tags=["dashboards"])
async def reorder_dashboards(
    app_id: str,
    data: DashboardReorderRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> None:
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "edit")
    service = ReportService(db)
    await service.reorder_dashboards(app_id=app_id, ordered_ids=data.ordered_ids)


@router.post(
    "/apps/{app_id}/dashboards/{dashboard_id}/generate",
    response_model=DashboardResponse,
    tags=["dashboards"],
)
async def generate_custom_page(
    app_id: str,
    dashboard_id: str,
    data: CustomPageGenerateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> DashboardResponse:
    """AI-generate (or refine) a custom page's HTML/CSS/JS and persist it.

    `app_id` is the URL-scoped app — the immutable scope the generator inspects
    and the page is saved under. Authoring is gated on `dashboard:edit`, the
    same privileged-builder boundary as user-authored tool code.
    """
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "edit")
    service = ReportService(db)
    dashboard = await service.get_dashboard(dashboard_id)
    if dashboard.app_id != app_id:
        raise ForbiddenError("Dashboard does not belong to this app")

    current = dashboard.custom_content if data.refine else None
    attachments = [a.model_dump() for a in data.attachments]
    content = await CustomPageService(db).generate(
        app_id=app_id, actor_id=current_user.id, prompt=data.prompt, current_content=current,
        attachments=attachments, target_id=dashboard_id,
    )
    content["ai_prompt"] = data.prompt
    # Snapshot what this build is about to overwrite, so the restore list has an
    # entry even when nobody thought to press "checkpoint" first. After
    # generation, not before: a build that fails overwrote nothing.
    await ai_checkpoint_service.record_auto(
        db, app_id=app_id, user_id=current_user.id, resource_type="dashboard",
        resource_id=dashboard_id, prompt=data.prompt, content=dashboard.custom_content,
    )
    # Rebuilding custom_content drops every non-section key — carry the chat
    # transcript forward so generate/refine never wipes the history. The client
    # appends the new turns and saves the authoritative version afterward.
    _carry_chat_history(content, dashboard.custom_content)
    updated = await service.update_dashboard(
        dashboard_id,
        DashboardUpdate(page_kind="custom", custom_content=content),
        actor_id=current_user.id,
    )
    return DashboardResponse.model_validate(updated)


@router.post("/apps/{app_id}/dashboards/{dashboard_id}/generate-stream", tags=["dashboards"])
async def generate_custom_page_stream(
    app_id: str,
    dashboard_id: str,
    data: CustomPageGenerateRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> StreamingResponse:
    """Streaming variant of /generate — emits the page as the model writes it so
    the builder fills in live. NDJSON lines: {type:"delta",text} ... then
    {type:"done",content} or {type:"error",message}. Persists on completion.
    Permission + scope checks run BEFORE streaming so they surface as HTTP errors.
    """
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "edit")
    service = ReportService(db)
    dashboard = await service.get_dashboard(dashboard_id)
    if dashboard.app_id != app_id:
        raise ForbiddenError("Dashboard does not belong to this app")
    current = dashboard.custom_content if data.refine else None
    attachments = [a.model_dump() for a in data.attachments]

    cp_service = CustomPageService(db)

    async def gen():
        buf: list[str] = []
        try:
            if data.plan_only:
                async for delta in cp_service.stream_plan(
                    app_id=app_id, actor_id=current_user.id, prompt=data.prompt,
                    current_content=current, attachments=attachments, max_tokens=data.max_tokens,
                ):
                    buf.append(delta)
                    yield json.dumps({"type": "delta", "text": delta}) + "\n"
                yield json.dumps({"type": "done", "plan": "".join(buf)}) + "\n"
                return
            async for delta in cp_service.stream_generate(
                app_id=app_id, actor_id=current_user.id, prompt=data.prompt, current_content=current,
                attachments=attachments, max_tokens=data.max_tokens, target_id=dashboard_id,
            ):
                buf.append(delta)
                yield json.dumps({"type": "delta", "text": delta}) + "\n"
            # Refine emits edit blocks → apply them onto the current page (with a
            # full-rewrite fallback). First build emits full sections → parse directly.
            if current:
                content = await cp_service.finalize_refine(
                    app_id=app_id, actor_id=current_user.id, prompt=data.prompt,
                    current_content=current, attachments=attachments, text="".join(buf),
                    target_id=dashboard_id,
                )
            else:
                content = parse_sections("".join(buf))
            content["ai_prompt"] = data.prompt
            # See the buffered /generate route — same pre-overwrite snapshot.
            await ai_checkpoint_service.record_auto(
                db, app_id=app_id, user_id=current_user.id, resource_type="dashboard",
                resource_id=dashboard_id, prompt=data.prompt,
                content=dashboard.custom_content,
            )
            _carry_chat_history(content, dashboard.custom_content)
            await service.update_dashboard(
                dashboard_id,
                DashboardUpdate(page_kind="custom", custom_content=content),
                actor_id=current_user.id,
            )
            await db.commit()
            yield json.dumps({"type": "done", "content": content}) + "\n"
        except PikeException as exc:
            yield json.dumps({"type": "error", "message": exc.message}) + "\n"
        except Exception as exc:  # noqa: BLE001
            logger.warning("custom_page: stream failed", error=str(exc), app_id=app_id)
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"

    return StreamingResponse(gen(), media_type="application/x-ndjson")


@router.post(
    "/apps/{app_id}/dashboards/{dashboard_id}/publish",
    response_model=DashboardResponse,
    tags=["dashboards"],
)
async def publish_dashboard(
    app_id: str,
    dashboard_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> DashboardResponse:
    await _require(PermissionService(db), current_user.id, app_id, "dashboard", "edit")
    service = ReportService(db)
    dashboard = await service.get_dashboard(dashboard_id)
    if dashboard.app_id != app_id:
        raise ForbiddenError("Dashboard does not belong to this app")
    published = await service.publish_dashboard(dashboard_id)
    return DashboardResponse.model_validate(published)
