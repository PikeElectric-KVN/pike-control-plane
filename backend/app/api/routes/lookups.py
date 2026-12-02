from typing import Annotated

from fastapi import APIRouter, Depends, Header
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError, NotFoundError
from app.models.app_membership import AppMembership
from app.models.user import User
from pydantic import BaseModel

from app.schemas.lookup import LookupCreate, LookupOption, LookupResponse, LookupUpdate
from app.services.lookup_service import LookupService
from app.services.permission_service import PermissionService


class LookupPreviewRequest(BaseModel):
    sql_query: str
    value_field: str | None = None
    label_field: str | None = None

router = APIRouter()


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


async def _get_lookup_app_id(lookup_id: str, db: AsyncSession) -> str | None:
    row = (await db.execute(
        text("SELECT app_id FROM lookups WHERE id = :id"), {"id": lookup_id}
    )).fetchone()
    if not row:
        raise NotFoundError(f"Lookup {lookup_id} not found")
    return row[0]


async def _require_lookup(
    db: AsyncSession, user_id: str, lookup_id: str, action: str, acting_app_id: str | None = None,
) -> str | None:
    """Authorize `action` on a lookup list and return the app to act as.

    Lookup lists are org-wide (like tables): anyone who may view lookups in
    ANY app of the org may read one — so a link column on a shared table works
    from every app. Editing stays with the app that created it; once that app
    is gone, with whoever may manage lookups in some app of the org.
    """
    from app.models.app import App

    row = (await db.execute(
        text("SELECT app_id, org_id FROM lookups WHERE id = :id"), {"id": lookup_id}
    )).fetchone()
    if not row:
        raise NotFoundError(f"Lookup {lookup_id} not found")
    owner_app, org_id = row[0], row[1]
    if org_id is None and owner_app:
        org_id = (await db.execute(select(App.org_id).where(App.id == owner_app))).scalar_one_or_none()

    org_apps = [
        a for (a,) in (await db.execute(
            select(App.id).where(App.org_id == org_id).order_by(App.created_at)
        )).all()
    ] if org_id else []
    candidates: list[str] = []
    if acting_app_id and acting_app_id in org_apps:
        candidates.append(acting_app_id)
    if action == "view":
        if owner_app:
            candidates.append(owner_app)
        candidates += org_apps
    elif owner_app:
        candidates.append(owner_app)
    else:
        candidates += org_apps

    perm = PermissionService(db)
    for app_id in dict.fromkeys(candidates):
        if await perm.check_permission(user_id, app_id, "lookup", action):
            return app_id
    raise ForbiddenError(f"You do not have '{action}' permission on 'lookup'")


@router.get("/apps/{app_id}/lookups", response_model=list[LookupResponse], tags=["lookups"])
async def list_lookups(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> list[LookupResponse]:
    await _require(PermissionService(db), current_user.id, app_id, "lookup", "view")
    service = LookupService(db)
    # Org-wide: every list in the org (like tables), tagged with the app it
    # was created in.
    lookups = await service.list_for_app(app_id)
    from app.models.app import App
    app_ids = {l.app_id for l in lookups if l.app_id}
    names = dict((await db.execute(
        select(App.id, App.name).where(App.id.in_(app_ids))
    )).all()) if app_ids else {}
    out = []
    for l in lookups:
        resp = LookupResponse.model_validate(l)
        resp.app_name = names.get(l.app_id)
        out.append(resp)
    return out


@router.post("/apps/{app_id}/lookups", response_model=LookupResponse, tags=["lookups"])
async def create_lookup(
    app_id: str,
    data: LookupCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> LookupResponse:
    await _require(PermissionService(db), current_user.id, app_id, "lookup", "create")
    service = LookupService(db)
    if data.lookup_type == "sql" and data.sql_query and data.sql_query.strip():
        await service.preview_sql(app_id=app_id, sql_query=data.sql_query)
    lookup = await service.create(app_id=app_id, data=data)
    await db.commit()
    await db.refresh(lookup)
    return LookupResponse.model_validate(lookup)


@router.get("/lookups/{lookup_id}", response_model=LookupResponse, tags=["lookups"])
async def get_lookup(
    lookup_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    x_pike_app_id: Annotated[str | None, Header(alias="X-Pike-App-Id")] = None,
) -> LookupResponse:
    await _require_lookup(db, current_user.id, lookup_id, "view", x_pike_app_id)
    service = LookupService(db)
    lookup = await service.get(lookup_id)
    if not lookup:
        raise NotFoundError(f"Lookup {lookup_id} not found")
    return LookupResponse.model_validate(lookup)


_SYSTEM_DESCRIPTIONS = {"__system:roles__"}


@router.patch("/lookups/{lookup_id}", response_model=LookupResponse, tags=["lookups"])
async def update_lookup(
    lookup_id: str,
    data: LookupUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> LookupResponse:
    app_id = await _require_lookup(db, current_user.id, lookup_id, "edit")
    service = LookupService(db)
    lookup = await service.get(lookup_id)
    if not lookup:
        raise NotFoundError(f"Lookup {lookup_id} not found")
    if lookup.description in _SYSTEM_DESCRIPTIONS:
        if data.options is not None or data.sql_query is not None:
            raise ForbiddenError(
                "The Roles lookup is system-managed. Add or remove roles from Roles & Permissions."
            )
    if data.sql_query is not None and data.sql_query.strip():
        await service.preview_sql(app_id=app_id, sql_query=data.sql_query)
    lookup = await service.update(lookup, data)
    await db.commit()
    await db.refresh(lookup)
    return LookupResponse.model_validate(lookup)


@router.delete("/lookups/{lookup_id}", status_code=204, tags=["lookups"])
async def delete_lookup(
    lookup_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    await _require_lookup(db, current_user.id, lookup_id, "delete")
    service = LookupService(db)
    lookup = await service.get(lookup_id)
    if not lookup:
        raise NotFoundError(f"Lookup {lookup_id} not found")
    if lookup.description in _SYSTEM_DESCRIPTIONS:
        raise ForbiddenError(
            "The Roles lookup is system-managed and cannot be deleted. Manage roles from Roles & Permissions."
        )
    await service.delete(lookup)
    await db.commit()


@router.get("/lookups/{lookup_id}/resolve", response_model=list[LookupOption], tags=["lookups"])
async def resolve_lookup(
    lookup_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    x_pike_app_id: Annotated[str | None, Header(alias="X-Pike-App-Id")] = None,
) -> list[LookupOption]:
    app_id = await _require_lookup(db, current_user.id, lookup_id, "view", x_pike_app_id)
    service = LookupService(db)
    lookup = await service.get(lookup_id)
    if not lookup:
        raise NotFoundError(f"Lookup {lookup_id} not found")
    # Options as this user may see them, in the app they're working in —
    # their row filters there apply.
    return await service.resolve(lookup, actor_id=current_user.id, app_id=app_id)


@router.post("/apps/{app_id}/lookups/preview", response_model=list[LookupOption], tags=["lookups"])
async def preview_lookup_sql(
    app_id: str,
    payload: LookupPreviewRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[LookupOption]:
    """Run a lookup's SQL query against the app's tables without persisting,
    so the builder's Test button can iterate on the SQL before saving.

    An authoring action, so it needs the right to author lookups — `view`
    (every Viewer) let anyone run SQL of their choosing here."""
    perm = PermissionService(db)
    if not (
        await perm.check_permission(current_user.id, app_id, "lookup", "create")
        or await perm.check_permission(current_user.id, app_id, "lookup", "edit")
    ):
        raise ForbiddenError("You do not have permission to author lookups")
    service = LookupService(db)
    return await service.preview_sql(
        app_id=app_id,
        sql_query=payload.sql_query,
        value_field=payload.value_field,
        label_field=payload.label_field,
        actor_id=current_user.id,
    )
