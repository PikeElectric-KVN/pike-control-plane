from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError, NotFoundError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.app import DiffResponse, PublishRequest, VersionResponse
from app.services.diff_service import DiffService, compute_diff
from app.services.permission_service import PermissionService
from app.services.publishing_service import PublishingService
from app.services.revert_service import RevertService
from app.repositories.version_repo import AppVersionRepository

router = APIRouter()


async def _require_admin(user_id: str, app_id: str, db: AsyncSession) -> None:
    if not await PermissionService(db).is_app_admin(user_id, app_id):
        raise ForbiddenError("Only Admins can manage publishing")


@router.post("/apps/{app_id}/publish", response_model=VersionResponse, status_code=201, tags=["publishing"])
async def publish_app(
    app_id: str,
    data: PublishRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> VersionResponse:
    await _require_admin(current_user.id, app_id, db)
    service = PublishingService(db)
    version = await service.publish(app_id=app_id, actor_id=current_user.id, release_notes=data.release_notes)
    return VersionResponse.model_validate(version)


@router.get("/apps/{app_id}/versions", response_model=PaginatedResponse[VersionResponse], tags=["publishing"])
async def list_versions(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[VersionResponse]:
    await _require_admin(current_user.id, app_id, db)
    service = PublishingService(db)
    versions, total = await service.list_versions(app_id=app_id, offset=offset, limit=limit)
    return PaginatedResponse(
        items=[VersionResponse.model_validate(v) for v in versions],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/apps/{app_id}/versions/{version_number}", response_model=VersionResponse, tags=["publishing"])
async def get_version(
    app_id: str,
    version_number: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> VersionResponse:
    await _require_admin(current_user.id, app_id, db)
    service = PublishingService(db)
    version = await service.get_version(app_id=app_id, version_number=version_number)
    return VersionResponse.model_validate(version)


@router.post(
    "/apps/{app_id}/versions/{version_number}/revert",
    response_model=VersionResponse,
    status_code=201,
    tags=["publishing"],
)
async def revert_to_version(
    app_id: str,
    version_number: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> VersionResponse:
    await _require_admin(current_user.id, app_id, db)
    service = RevertService(db)
    version = await service.revert_to_version(
        app_id=app_id, version_number=version_number, actor_id=current_user.id
    )
    return VersionResponse.model_validate(version)


@router.get("/apps/{app_id}/diff", tags=["publishing"])
async def get_current_diff(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> dict:
    """Diff the current draft state against the latest published version."""
    await _require_admin(current_user.id, app_id, db)
    diff = await PublishingService(db).unpublished_changes(app_id)
    return {"added": diff["added"], "removed": diff["removed"], "modified": diff["modified"]}


@router.get("/apps/{app_id}/published/snapshot", tags=["publishing"])
async def get_published_snapshot(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> dict:
    """Return the current published version's snapshot, or 404 if never published.

    Pages the caller's role may not view are REMOVED here, not just hidden by
    the portal: the published app builds its menu, direct links and offline
    cache from this response, so a page that is in it is a page the member can
    open. Same per-page rule as `GET /apps/{id}/dashboards` (a role's
    page-specific deny beats its wildcard view). Admins get every page; the
    portal's navigation shell page always stays — it is the app's frame, not
    content."""
    version_repo = AppVersionRepository(db)
    latest_version_number = await version_repo.get_latest_version_number(app_id)
    if latest_version_number == 0:
        raise NotFoundError("App has not been published yet")
    version = await version_repo.get_by_app_and_number(app_id, latest_version_number)
    snapshot = dict(version.snapshot or {})
    snapshot["dashboards"] = await _pages_visible_to(db, current_user.id, app_id, snapshot.get("dashboards") or [])
    return {
        "version_number": version.version_number,
        "published_at": version.created_at.isoformat() if version.created_at else None,
        "snapshot": snapshot,
    }


async def _pages_visible_to(db: AsyncSession, user_id: str, app_id: str, pages: list) -> list:
    from app.models.app import App
    from app.services.permission_service import PermissionService

    perm = PermissionService(db)
    if await perm.is_app_admin(user_id, app_id):
        return list(pages)
    config = (await db.execute(select(App.config).where(App.id == app_id))).scalar_one_or_none() or {}
    shell_id = ((config.get("portal") or {}) if isinstance(config, dict) else {}).get("shell_page_id")
    visible = []
    for page in pages:
        pid = (page or {}).get("id")
        if pid and (pid == shell_id or await perm.check_permission(user_id, app_id, "dashboard", "view", pid)):
            visible.append(page)
    return visible


@router.get("/apps/{app_id}/versions/{version_number}/diff", response_model=DiffResponse, tags=["publishing"])
async def diff_versions(
    app_id: str,
    version_number: int,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    compare_to: int = Query(..., description="Version number to compare against"),
) -> DiffResponse:
    await _require_admin(current_user.id, app_id, db)
    service = DiffService(db)
    result = await service.get_diff(app_id=app_id, from_version=version_number, to_version=compare_to)
    return DiffResponse(**result)
