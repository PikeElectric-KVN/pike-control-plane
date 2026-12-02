from datetime import datetime
from typing import Annotated, Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.core.errors import ForbiddenError
from app.db.routing import prefer_replica
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.role import Role
from app.models.user import User
from app.schemas.audit import AuditEventResponse, AuditFilterParams
from app.services.audit_service import AuditService, as_naive_utc, retention_cutoff
from app.services.permission_service import PermissionService

router = APIRouter()

# The four read routes below declare this. Audit events are the first and, for
# now, only consumers of the read-replica layer: `audit_events` is the biggest
# table on a shard, it is append-only, and nothing in the product has ever
# needed an event to be readable the instant it was written. Every other
# data-plane route stays on the writer — record CRUD in particular, where a
# read-your-writes failure would look like a save that did not happen.
#
# `emit_event` writes audit rows through `data_db` on the WRITER, from whatever
# route caused the event. None of those routes declare this dependency, so the
# write path is untouched.
_READ_REPLICA = [Depends(prefer_replica)]


async def _assert_org_member(user_id: str, org_id: str, db: AsyncSession) -> None:
    """Raise 403 if user has no connection to the org (no org membership, no app membership, no app creation)."""
    # Direct org membership
    result = await db.execute(
        select(OrgMembership).where(OrgMembership.user_id == user_id, OrgMembership.org_id == org_id)
    )
    if result.scalar_one_or_none():
        return

    # App membership within this org
    from app.models.app import App
    result = await db.execute(
        select(AppMembership)
        .join(App, App.id == AppMembership.app_id)
        .where(AppMembership.user_id == user_id, App.org_id == org_id)
    )
    if result.scalar_one_or_none():
        return

    # Created an app in this org (pre-seeding fallback)
    result = await db.execute(
        select(App).where(App.org_id == org_id, App.created_by == user_id)
    )
    if result.scalar_one_or_none():
        return

    raise ForbiddenError("You are not a member of this organisation")


async def _assert_app_member(user_id: str, app_id: str, db: AsyncSession) -> None:
    """Raise 403 if user has no connection to the app."""
    result = await db.execute(
        select(AppMembership).where(AppMembership.user_id == user_id, AppMembership.app_id == app_id)
    )
    if result.scalar_one_or_none():
        return

    # App creator fallback (pre-seeding)
    from app.models.app import App
    result = await db.execute(
        select(App).where(App.id == app_id, App.created_by == user_id)
    )
    if result.scalar_one_or_none():
        return

    raise ForbiddenError("You are not a member of this application")


async def _assert_can_export(
    user_id: str,
    org_id: str | None,
    app_id: str | None,
    db: AsyncSession,
) -> None:
    """Export requires org admin/owner OR app Admin role with manage permission."""
    # Both branches below look for a *literal* membership row. Super admins and
    # org owners created through `org_service` deliberately have none, so without
    # this the highest-privilege identity in the system is refused an export of
    # the feed it can already read in full through `GET /audit/events`. The
    # sibling `_assert_org_member` in this file already handles implicit access.
    # Guarded by `org_id or app_id` so an unscoped export is still refused — the
    # final branch below is what makes "give me everything" an error, and a
    # super admin must not be the one identity that skips it.
    if (org_id or app_id) and await PermissionService(db).is_super_admin(user_id):
        return

    if app_id:
        perm = PermissionService(db)
        allowed = await perm.check_permission(user_id, app_id, "workflow", "manage")
        # "manage" on any resource type signals admin-level; check more directly via role
        result = await db.execute(
            select(Role.name).join(AppMembership, AppMembership.role_id == Role.id).where(
                AppMembership.user_id == user_id,
                AppMembership.app_id == app_id,
            )
        )
        role_name = result.scalar_one_or_none()
        if role_name not in ("Admin",) and not allowed:
            raise ForbiddenError("Exporting audit events requires Admin role on this app")
        return

    if org_id:
        result = await db.execute(
            select(OrgMembership.role).where(
                OrgMembership.user_id == user_id,
                OrgMembership.org_id == org_id,
            )
        )
        org_role = result.scalar_one_or_none()
        if org_role not in ("owner", "admin"):
            raise ForbiddenError("Exporting org-level audit events requires org admin or owner role")
        return

    raise ForbiddenError("Provide org_id or app_id to export audit events")


@router.get("/audit/events", response_model=PaginatedResponse[AuditEventResponse], tags=["audit"], dependencies=_READ_REPLICA)
async def list_audit_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    org_id: Optional[str] = Query(None),
    app_id: Optional[str] = Query(None),
    actor_id: Optional[str] = Query(None),
    event_category: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    resource_type: Optional[str] = Query(None),
    resource_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[AuditEventResponse]:
    # ── Access control ────────────────────────────────────────────────────────
    if not org_id and not app_id:
        return PaginatedResponse(items=[], total=0, offset=offset, limit=limit)
    if org_id:
        await _assert_org_member(current_user.id, org_id, db)
    if app_id:
        await _assert_app_member(current_user.id, app_id, db)
        # Derive org_id from app if not provided
        if not org_id:
            from sqlalchemy import text
            row = await db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
            r = row.fetchone()
            if r:
                org_id = r[0]

    service = AuditService(db)
    params = AuditFilterParams(
        org_id=org_id,
        app_id=app_id,
        actor_id=actor_id,
        event_category=event_category,
        event_type=event_type,
        resource_type=resource_type,
        resource_id=resource_id,
        status=status,
        offset=offset,
        limit=limit,
    )
    events, total = await service.query_events(params, user_id=current_user.id)
    return PaginatedResponse(
        items=[AuditEventResponse.model_validate(e) for e in events],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/audit/events/export", response_class=PlainTextResponse, tags=["audit"], dependencies=_READ_REPLICA)
async def export_audit_events(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    org_id: Optional[str] = Query(None),
    app_id: Optional[str] = Query(None),
    event_category: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
) -> PlainTextResponse:
    # ── Access control ────────────────────────────────────────────────────────
    if org_id:
        await _assert_org_member(current_user.id, org_id, db)
    if app_id:
        await _assert_app_member(current_user.id, app_id, db)

    await _assert_can_export(current_user.id, org_id, app_id, db)

    service = AuditService(db)
    params = AuditFilterParams(
        org_id=org_id,
        app_id=app_id,
        event_category=event_category,
        event_type=event_type,
        status=status,
    )
    csv_content = await service.export_events_csv(params, user_id=current_user.id)
    return PlainTextResponse(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": "attachment; filename=audit_events.csv"},
    )


# ── App-level audit log (60-day FIFO window) ─────────────────────────────────

@router.get("/apps/{app_id}/audit", response_model=PaginatedResponse[AuditEventResponse], tags=["audit"], dependencies=_READ_REPLICA)
async def list_app_audit_events(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    event_category: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    resource_type: Optional[str] = Query(None),
    actor_id: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
    from_date: Optional[str] = Query(None, description="ISO date string, e.g. 2026-06-01"),
    to_date: Optional[str] = Query(None, description="ISO date string, e.g. 2026-07-13"),
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[AuditEventResponse]:
    await _assert_app_member(current_user.id, app_id, db)

    row = await db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
    r = row.fetchone()
    org_id: str = r[0] if r else ""

    # Parse optional date filters — clamp to the 60-day retention window. Naive
    # UTC throughout, to match the column; see `audit_service.retention_cutoff`.
    cutoff = retention_cutoff()
    parsed_from: datetime | None = None
    parsed_to: datetime | None = None
    if from_date:
        try:
            parsed_from = max(as_naive_utc(datetime.fromisoformat(from_date)), cutoff)
        except ValueError:
            parsed_from = cutoff
    if to_date:
        try:
            parsed_to = as_naive_utc(datetime.fromisoformat(to_date)).replace(
                hour=23, minute=59, second=59
            )
        except ValueError:
            parsed_to = None

    service = AuditService(db)
    # FIFO: purge events older than 60 days before querying
    await service.purge_old_events(app_id)

    events, total = await service.query_app_events(
        app_id=app_id,
        org_id=org_id,
        user_id=current_user.id,
        event_category=event_category,
        event_type=event_type,
        resource_type=resource_type,
        actor_id=actor_id,
        status=status,
        from_date=parsed_from,
        to_date=parsed_to,
        offset=offset,
        limit=limit,
    )
    return PaginatedResponse(
        items=[AuditEventResponse.model_validate(e) for e in events],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.get("/apps/{app_id}/audit/export", response_class=PlainTextResponse, tags=["audit"], dependencies=_READ_REPLICA)
async def export_app_audit_events(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    event_category: Optional[str] = Query(None),
    event_type: Optional[str] = Query(None),
    status: Optional[str] = Query(None),
) -> PlainTextResponse:
    await _assert_app_member(current_user.id, app_id, db)
    await _assert_can_export(current_user.id, None, app_id, db)

    row = await db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
    r = row.fetchone()
    org_id: str = r[0] if r else ""

    cutoff = retention_cutoff()

    service = AuditService(db)
    params = AuditFilterParams(
        app_id=app_id,
        org_id=org_id,
        event_category=event_category,
        event_type=event_type,
        status=status,
        from_date=cutoff,
        limit=10000,
    )
    csv_content = await service.export_events_csv(params, user_id=current_user.id)
    return PlainTextResponse(
        content=csv_content,
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename=audit_{app_id}.csv"},
    )
