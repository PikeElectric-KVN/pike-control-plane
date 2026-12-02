from datetime import datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, text, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, is_super_admin, require_org_member
from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.core.strings import escape_like
from app.models.app import App
from app.models.org import OrgMembership
from app.models.table import Table
from app.models.user import User
from app.repositories.org_repo import OrgMembershipRepository, OrgRepository
from app.schemas.org import OrgCreate, OrgResponse, OrgUpdate
from app.schemas.user import UserResponse
from app.schemas.table import OrgTableResponse
from app.services.org_service import OrgService

router = APIRouter()


@router.get("/orgs", response_model=PaginatedResponse[OrgResponse], tags=["orgs"])
async def list_orgs(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[OrgResponse]:
    service = OrgService(db)
    orgs, total = await service.list_orgs(user_id=current_user.id, is_super_admin=is_super_admin(current_user), offset=offset, limit=limit)
    return PaginatedResponse(
        items=[OrgResponse.model_validate(o) for o in orgs],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/orgs", response_model=OrgResponse, status_code=201, tags=["orgs"])
async def create_org(
    data: OrgCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> OrgResponse:
    # Fail closed: only super admins may create orgs. An empty
    # SUPER_ADMIN_EMAILS list means "nobody extra", not "everybody".
    if not is_super_admin(current_user):
        raise ForbiddenError("Only super admins can create organizations")
    service = OrgService(db)
    org = await service.create_org(data, creator_user_id=current_user.id, creator_is_super_admin=is_super_admin(current_user))
    await emit_event(
        db=db, org_id=org.id, event_category=EventCategory.ADMIN,
        event_type=EventType.ORG_CREATED, actor_id=current_user.id,
        resource_type="org", resource_id=org.id,
        after={"name": org.name, "slug": org.slug},
    )
    return OrgResponse.model_validate(org)


@router.get("/orgs/{org_id}", response_model=OrgResponse, tags=["orgs"])
async def get_org(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> OrgResponse:
    service = OrgService(db)
    org = await service.get_org(org_id)
    return OrgResponse.model_validate(org)


@router.patch("/orgs/{org_id}", response_model=OrgResponse, tags=["orgs"])
async def update_org(
    org_id: str,
    data: OrgUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> OrgResponse:
    await _require_org_admin(membership)
    service = OrgService(db)
    before_org = await service.get_org(org_id)
    before = {"name": before_org.name, "members_can_create_apps": before_org.members_can_create_apps}
    org = await service.update_org(org_id, data)
    await emit_event(
        db=db, org_id=org_id, event_category=EventCategory.ADMIN,
        event_type=EventType.ORG_UPDATED, actor_id=current_user.id,
        resource_type="org", resource_id=org_id,
        before=before,
        after={"name": org.name, "members_can_create_apps": org.members_can_create_apps},
    )
    return OrgResponse.model_validate(org)


@router.delete("/orgs/{org_id}", status_code=204, tags=["orgs"])
async def delete_org(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> None:
    await _require_org_admin(membership)
    service = OrgService(db)
    org = await service.get_org(org_id)
    await emit_event(
        db=db, org_id=org_id, event_category=EventCategory.ADMIN,
        event_type=EventType.ORG_DELETED, actor_id=current_user.id,
        resource_type="org", resource_id=org_id,
        before={"name": org.name, "slug": org.slug},
    )
    # Audit events, attachments and record comments for this org live on its
    # shard, past the reach of the orgs/apps cascades. Scheduled while the
    # apps/tables rows still exist to enumerate; runs after this commits.
    from app.services.data_plane_sweeper import DataPlaneSweeper
    await DataPlaneSweeper(db).schedule_org(org_id)

    repo = OrgRepository(db)
    org_row = await repo.get_by_id(org_id)
    await repo.delete(org_row)


@router.get("/orgs/{org_id}/my-role", tags=["orgs"])
async def get_my_org_role(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict:
    return {"role": membership.role, "is_admin": membership.role in ("owner", "admin")}


class OrgMemberResponse(BaseModel):
    id: str
    user_id: str
    email: str
    full_name: str
    role: str


class OrgRoleUpdate(BaseModel):
    role: str  # "owner" | "admin"


class OrgMemberAdd(BaseModel):
    user_id: str
    role: str = "owner"


async def _require_org_admin(membership: OrgMembership) -> None:
    if membership.role not in ("owner", "admin"):
        raise ForbiddenError("Only org admins can manage members")


def _require_real_org_member(membership: OrgMembership) -> None:
    """Reject the virtual 'member' role require_org_member grants to app-only
    invitees. Org-wide reads (all tables, metrics, member PII search) are for
    real org members; super admins pass because their virtual role is 'admin'."""
    if membership.id == "virtual" and membership.role not in ("owner", "admin"):
        raise ForbiddenError("This endpoint requires organization membership")


@router.post("/orgs/{org_id}/members", response_model=OrgMemberResponse, status_code=201, tags=["orgs"])
async def add_org_member(
    org_id: str,
    data: OrgMemberAdd,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> OrgMemberResponse:
    await _require_org_admin(membership)
    if data.role not in ("owner", "admin", "member"):
        raise HTTPException(status_code=422, detail="role must be owner, admin, or member")
    if data.role == "owner" and membership.role != "owner" and not is_super_admin(current_user):
        raise ForbiddenError("Only owners can add another owner")
    repo = OrgMembershipRepository(db)
    existing = await repo.get_by_org_and_user(org_id, data.user_id)
    if existing:
        raise HTTPException(status_code=409, detail="User is already a member of this org")
    user = (await db.execute(select(User).where(User.id == data.user_id))).scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=404, detail="User not found")
    new_membership = await repo.create(org_id=org_id, user_id=data.user_id, role=data.role)
    membership_id, membership_user_id, membership_role = new_membership.id, new_membership.user_id, new_membership.role
    await emit_event(
        db=db, org_id=org_id, event_category=EventCategory.ADMIN,
        event_type=EventType.ORG_MEMBER_ADDED, actor_id=current_user.id,
        resource_type="org_membership", resource_id=membership_id,
        after={"user_id": data.user_id, "email": user.email, "role": data.role},
    )
    return OrgMemberResponse(id=membership_id, user_id=membership_user_id, email=user.email, full_name=user.full_name, role=membership_role)


@router.get("/orgs/{org_id}/members", response_model=list[OrgMemberResponse], tags=["orgs"])
async def list_org_members(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> list[OrgMemberResponse]:
    await _require_org_admin(membership)
    rows = (await db.execute(
        select(OrgMembership, User)
        .join(User, OrgMembership.user_id == User.id)
        .where(OrgMembership.org_id == org_id)
        .order_by(OrgMembership.created_at)
    )).all()
    return [
        OrgMemberResponse(id=m.id, user_id=m.user_id, email=u.email, full_name=u.full_name, role=m.role)
        for m, u in rows
    ]


@router.patch("/orgs/{org_id}/members/{user_id}", response_model=OrgMemberResponse, tags=["orgs"])
async def update_org_member_role(
    org_id: str,
    user_id: str,
    data: OrgRoleUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> OrgMemberResponse:
    await _require_org_admin(membership)
    if data.role not in ("owner", "admin", "member"):
        raise HTTPException(status_code=422, detail="role must be owner, admin, or member")
    # Mirror add_org_member's owner gate: only owners (or super admins) may
    # grant the owner role — otherwise an admin could promote themselves.
    if data.role == "owner" and membership.role != "owner" and not is_super_admin(current_user):
        raise ForbiddenError("Only owners can grant the owner role")
    repo = OrgMembershipRepository(db)
    target = await repo.get_by_org_and_user(org_id, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Member not found")
    # ...and only owners may change an existing owner's role (no admin-led coups).
    if target.role == "owner" and membership.role != "owner" and not is_super_admin(current_user):
        raise ForbiddenError("Only owners can change an owner's role")
    # Prevent demoting the last owner
    if target.role == "owner" and data.role != "owner":
        owner_count = (await db.execute(
            text("SELECT COUNT(*) FROM org_memberships WHERE org_id = :org_id AND role = 'owner'"),
            {"org_id": org_id},
        )).scalar_one()
        if owner_count <= 1:
            raise HTTPException(status_code=400, detail="Cannot remove the last owner")
    old_role = target.role
    updated = await repo.update(target, role=data.role)
    updated_id, updated_user_id, updated_role = updated.id, updated.user_id, updated.role
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
    await emit_event(
        db=db, org_id=org_id, event_category=EventCategory.ADMIN,
        event_type=EventType.ORG_MEMBER_ROLE_UPDATED, actor_id=current_user.id,
        resource_type="org_membership", resource_id=updated_id,
        before={"user_id": user_id, "email": user.email, "role": old_role},
        after={"user_id": user_id, "email": user.email, "role": data.role},
    )
    return OrgMemberResponse(id=updated_id, user_id=updated_user_id, email=user.email, full_name=user.full_name, role=updated_role)


@router.delete("/orgs/{org_id}/members/{user_id}", status_code=204, tags=["orgs"])
async def remove_org_member(
    org_id: str,
    user_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> None:
    await _require_org_admin(membership)
    repo = OrgMembershipRepository(db)
    target = await repo.get_by_org_and_user(org_id, user_id)
    if not target:
        raise HTTPException(status_code=404, detail="Member not found")
    # Prevent removing the last owner
    if target.role == "owner":
        owner_count = (await db.execute(
            text("SELECT COUNT(*) FROM org_memberships WHERE org_id = :org_id AND role = 'owner'"),
            {"org_id": org_id},
        )).scalar_one()
        if owner_count <= 1:
            raise HTTPException(status_code=400, detail="Cannot remove the last owner")
    target_id, target_role = target.id, target.role
    user = (await db.execute(select(User).where(User.id == user_id))).scalar_one()
    await emit_event(
        db=db, org_id=org_id, event_category=EventCategory.ADMIN,
        event_type=EventType.MEMBER_REMOVED, actor_id=current_user.id,
        resource_type="org_membership", resource_id=target_id,
        before={"user_id": user_id, "email": user.email, "role": target_role},
    )
    await repo.delete(target)


def _org_people(org_id: str):
    """User ids of everyone in an org: org members plus members of any of its
    apps. Same set user auto-fill resolves (RecordService._load_org_member_profiles),
    so a user the server can fill is a user the UI can show and pick."""
    from sqlalchemy import union
    from app.models.app_membership import AppMembership

    return union(
        select(OrgMembership.user_id).where(OrgMembership.org_id == org_id),
        select(AppMembership.user_id)
        .join(App, App.id == AppMembership.app_id)
        .where(App.org_id == org_id),
    )


def _shares_an_app_with(org_id: str, user_id: str):
    from app.models.app_membership import AppMembership

    my_apps = select(AppMembership.app_id).where(AppMembership.user_id == user_id)
    return (
        select(AppMembership.user_id)
        .join(App, App.id == AppMembership.app_id)
        .where(App.org_id == org_id, AppMembership.app_id.in_(my_apps))
    )


@router.get("/orgs/{org_id}/members/search", response_model=list[UserResponse], tags=["orgs"])
async def search_org_members(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
    q: str = "",
) -> list[User]:
    """Search users who are members of this org.

    Real org members search the whole org (feeds user-field pickers and the
    add-member dialog). App-only invitees (virtual 'member' role) only see
    users who share an app with them in this org — they should not be able to
    enumerate the entire org's member PII.
    """
    stmt = select(User).where(User.id.in_(_org_people(org_id)))
    if membership.id == "virtual" and membership.role not in ("owner", "admin"):
        stmt = stmt.where(User.id.in_(_shares_an_app_with(org_id, current_user.id)))
    if q:
        like = f"%{escape_like(q)}%"
        stmt = stmt.where(or_(User.email.ilike(like, escape="\\"), User.full_name.ilike(like, escape="\\")))
    stmt = stmt.order_by(User.full_name).limit(20)
    return list((await db.execute(stmt)).scalars().all())


@router.get("/orgs/{org_id}/members/{user_id}/profile", response_model=UserResponse, tags=["orgs"])
async def get_org_member_profile(
    org_id: str,
    user_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> User:
    """Get the profile of someone in this org — an org member, or a member of
    any of its apps (app-only invitees are people in the org too: they own
    records, appear in user fields, and auto-fill copies their name/email).
    App-only callers see only people they share an app with, or themselves."""
    from app.core.errors import NotFoundError
    stmt = select(User).where(User.id == user_id, User.id.in_(_org_people(org_id)))
    if _.id == "virtual" and _.role not in ("owner", "admin") and user_id != current_user.id:
        stmt = stmt.where(User.id.in_(_shares_an_app_with(org_id, current_user.id)))
    user = (await db.execute(stmt)).scalar_one_or_none()
    if not user:
        raise NotFoundError("User not found in this org")
    return user


@router.get("/orgs/{org_id}/metrics", response_model=dict[str, Any], tags=["orgs"])
async def get_org_metrics(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict[str, Any]:
    _require_real_org_member(membership)
    now = datetime.utcnow()
    cutoff_30d = now - timedelta(days=30)
    cutoff_14d = now - timedelta(days=14)
    p = {"org_id": org_id}

    async def q(sql: str, params: dict | None = None) -> list:
        """Run a query; return empty list on any error so one bad query can't kill the endpoint."""
        try:
            result = await db.execute(text(sql), params or p)
            return result.fetchall()
        except Exception:
            return []

    async def scalar(sql: str, params: dict | None = None) -> int:
        rows = await q(sql, params)
        return rows[0][0] if rows else 0

    # `audit_events` and `workflow_runs` are data-plane — they live on this
    # org's shard, not here. Everything else on this page (apps, tables, forms,
    # workflows, memberships) is configuration and stays on `db`.
    from app.db.routing import data_db
    data_session = await data_db(db, org_id)

    async def dq(sql: str, params: dict | None = None) -> list:
        """`q`, against the shard. The savepoint is what makes swallowing the
        error safe: without it a failed statement would leave the shard's
        transaction aborted and take the request's commit down with it."""
        try:
            async with data_session.begin_nested():
                result = await data_session.execute(text(sql), params or p)
                return result.fetchall()
        except Exception:
            return []

    async def dscalar(sql: str, params: dict | None = None) -> int:
        rows = await dq(sql, params)
        return rows[0][0] if rows else 0

    # ── Apps ──────────────────────────────────────────────────────────────────
    apps_rows = await q("SELECT status, COUNT(*) FROM apps WHERE org_id = :org_id GROUP BY status")
    apps_by_status: dict[str, int] = {r[0]: r[1] for r in apps_rows}
    total_apps = sum(apps_by_status.values())

    # ── Tables ────────────────────────────────────────────────────────────────
    # Direct on `tables.org_id` — a table hangs off the org, not off an app, so
    # the old join through `apps` would now miss nothing but cost more.
    total_tables = await scalar(
        'SELECT COUNT(*) FROM "tables" WHERE org_id = :org_id'
    )

    # ── Schema objects (join through apps) ───────────────────────────────────
    total_forms = await scalar(
        "SELECT COUNT(*) FROM forms f JOIN apps a ON f.app_id = a.id WHERE a.org_id = :org_id"
    )
    total_reports = await scalar(
        "SELECT COUNT(*) FROM reports r JOIN apps a ON r.app_id = a.id WHERE a.org_id = :org_id"
    )
    total_dashboards = await scalar(
        "SELECT COUNT(*) FROM dashboards d JOIN apps a ON d.app_id = a.id WHERE a.org_id = :org_id"
    )

    wf_rows = await q(
        "SELECT is_active, COUNT(*) FROM workflows w JOIN apps a ON w.app_id = a.id "
        "WHERE a.org_id = :org_id GROUP BY w.is_active"
    )
    active_workflows = next((r[1] for r in wf_rows if r[0]), 0)
    inactive_workflows = next((r[1] for r in wf_rows if not r[0]), 0)
    total_workflows = active_workflows + inactive_workflows

    # ── Members ───────────────────────────────────────────────────────────────
    total_members = await scalar(
        "SELECT COUNT(*) FROM org_memberships WHERE org_id = :org_id"
    )

    # ── Audit events (last 30d) ───────────────────────────────────────────────
    audit_events_30d = await dscalar(
        "SELECT COUNT(*) FROM audit_events WHERE org_id = :org_id AND created_at >= :cutoff",
        {**p, "cutoff": cutoff_30d},
    )
    audit_cat_rows = await dq(
        "SELECT event_category, COUNT(*) FROM audit_events "
        "WHERE org_id = :org_id AND created_at >= :cutoff GROUP BY event_category",
        {**p, "cutoff": cutoff_30d},
    )
    audit_by_category = {r[0]: r[1] for r in audit_cat_rows}

    # ── Activity by day (last 14d) ────────────────────────────────────────────
    act_rows = await dq(
        "SELECT date(created_at), COUNT(*) FROM audit_events "
        "WHERE org_id = :org_id AND created_at >= :cutoff "
        "GROUP BY date(created_at) ORDER BY date(created_at)",
        {**p, "cutoff": cutoff_14d},
    )
    act_map = {str(r[0]): r[1] for r in act_rows}
    activity_by_day = [
        {"day": (now - timedelta(days=13 - i)).strftime("%Y-%m-%d"),
         "count": act_map.get((now - timedelta(days=13 - i)).strftime("%Y-%m-%d"), 0)}
        for i in range(14)
    ]

    # ── Workflow runs (last 30d) ───────────────────────────────────────────────
    # The three-table join this was spanned both planes. It is now the org's
    # workflow ids from the control database, then the aggregate on the shard.
    # No `IN ()` guard is needed: an org with no workflows has no runs, and the
    # loop below simply produces an empty dict.
    wf_id_rows = await q(
        "SELECT w.id FROM workflows w JOIN apps a ON w.app_id = a.id WHERE a.org_id = :org_id"
    )
    workflow_ids = [r[0] for r in wf_id_rows]
    run_rows = await dq(
        "SELECT status, COUNT(*) FROM workflow_runs "
        "WHERE workflow_id = ANY(:wf_ids) AND triggered_at >= :cutoff "
        "GROUP BY status",
        {**p, "cutoff": cutoff_30d, "wf_ids": workflow_ids},
    ) if workflow_ids else []
    workflow_runs_by_status = {r[0]: r[1] for r in run_rows}

    # ── Recent audit events ───────────────────────────────────────────────────
    recent_rows = await dq(
        "SELECT event_type, event_category, resource_type, resource_id, actor_id, created_at "
        "FROM audit_events WHERE org_id = :org_id ORDER BY created_at DESC LIMIT 10"
    )
    recent_activity = [
        {
            "event_type": r[0],
            "event_category": r[1],
            "resource_type": r[2],
            "resource_id": r[3],
            "actor_id": r[4],
            "created_at": str(r[5]),
        }
        for r in recent_rows
    ]

    # ── Apps created per day (last 14d) ───────────────────────────────────────
    apps_trend_rows = await q(
        "SELECT date(created_at), COUNT(*) FROM apps "
        "WHERE org_id = :org_id AND created_at >= :cutoff "
        "GROUP BY date(created_at) ORDER BY date(created_at)",
        {**p, "cutoff": cutoff_14d},
    )
    apps_trend_map = {str(r[0]): r[1] for r in apps_trend_rows}
    apps_trend = [
        {"day": (now - timedelta(days=13 - i)).strftime("%Y-%m-%d"),
         "count": apps_trend_map.get((now - timedelta(days=13 - i)).strftime("%Y-%m-%d"), 0)}
        for i in range(14)
    ]

    return {
        "total_apps": total_apps,
        "apps_by_status": [{"status": k, "count": v} for k, v in apps_by_status.items()],
        "total_tables": total_tables,
        "total_forms": total_forms,
        "total_reports": total_reports,
        "total_dashboards": total_dashboards,
        "total_workflows": total_workflows,
        "active_workflows": active_workflows,
        "inactive_workflows": inactive_workflows,
        "total_members": total_members,
        "audit_events_30d": audit_events_30d,
        "audit_by_category": [{"category": k, "count": v} for k, v in audit_by_category.items()],
        "workflow_runs_by_status": [{"status": k, "count": v} for k, v in workflow_runs_by_status.items()],
        "activity_by_day": activity_by_day,
        "apps_trend": apps_trend,
        "recent_activity": recent_activity,
    }


@router.get("/orgs/{org_id}/tables", response_model=list[OrgTableResponse], tags=["orgs"])
async def list_org_tables(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> list[OrgTableResponse]:
    _require_real_org_member(membership)
    rows = await db.execute(
        select(Table).where(Table.org_id == org_id).order_by(Table.name)
    )
    return [OrgTableResponse(id=t.id, name=t.name) for t in rows.scalars().all()]
