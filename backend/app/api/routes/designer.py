from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_user,
    get_db,
    is_super_admin,
    require_app_config_access,
    require_app_member,
    require_org_member,
    require_org_table_app,
)
from app.core.errors import ForbiddenError, NotFoundError, ValidationError
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.table import Table
from app.models.user import User
from app.schemas.relationship import RelationshipCreate, RelationshipResponse, RelationshipUpdate
from app.services.designer_service import DesignerService
from app.services.permission_service import PermissionService

router = APIRouter()


class DesignerLayout(BaseModel):
    relationships: list[dict[str, Any]] = []
    node_positions: dict[str, Any] = {}   # {table_id: {x, y}}
    viewport: dict[str, Any] = {}         # {x, y, zoom}


async def _rel_org_id(relationship_id: str, db: AsyncSession, user: User) -> str:
    """The org a relationship lives in — its tables', since tables are org assets.

    An id that matches nothing is a 404 only for a super admin, who could see
    it if it existed. Everyone else gets the 403 a real id they may not touch
    would get, so an id that is not yours does not tell you whether it is
    anyone's.
    """
    row = (await db.execute(
        text(
            "SELECT t.org_id FROM table_relationships r "
            "JOIN tables t ON t.id = r.from_table_id WHERE r.id = :id"
        ),
        {"id": relationship_id},
    )).fetchone()
    if not row:
        if is_super_admin(user):
            raise NotFoundError(f"Relationship {relationship_id} not found")
        raise ForbiddenError("You do not have 'edit' permission on this relationship")
    return row[0]


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


@router.get("/apps/{app_id}/designer", tags=["designer"])
async def get_designer(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> dict[str, Any]:
    await _require(PermissionService(db), current_user.id, app_id, "table", "view")
    service = DesignerService(db)
    return await service.get_designer_layout(app_id)


@router.put("/apps/{app_id}/designer", tags=["designer"])
async def save_designer(
    app_id: str,
    layout: DesignerLayout,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> dict[str, Any]:
    await _require(PermissionService(db), current_user.id, app_id, "table", "edit")
    service = DesignerService(db)
    # `exclude_unset` is what makes the merge in `save_designer_layout` reachable:
    # a plain `model_dump()` emits every field, defaults included, so a save
    # carrying only the viewport would arrive with `node_positions: {}` and wipe
    # the stored positions. Omitted here means "leave it alone"; an explicit `{}`
    # in the body still clears.
    return await service.save_designer_layout(app_id, layout.model_dump(exclude_unset=True))


@router.post(
    "/apps/{app_id}/relationships",
    response_model=RelationshipResponse,
    status_code=201,
    tags=["designer"],
)
async def create_relationship(
    app_id: str,
    data: RelationshipCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> RelationshipResponse:
    await _require(PermissionService(db), current_user.id, app_id, "table", "edit")
    service = DesignerService(db)
    rel = await service.create_relationship(app_id=app_id, data=data)
    return RelationshipResponse.model_validate(rel)


@router.patch("/relationships/{relationship_id}", response_model=RelationshipResponse, tags=["designer"])
async def update_relationship(
    relationship_id: str,
    data: RelationshipUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RelationshipResponse:
    # A relationship belongs to the org's data model, not to the app that drew
    # it, so table:edit (with config access) in ANY app of the org is enough —
    # the same rule the org designer that lists it applies.
    org_id = await _rel_org_id(relationship_id, db, current_user)
    await require_org_table_app(db, current_user, org_id, "edit")
    service = DesignerService(db)
    rel = await service.update_relationship(relationship_id, data)
    return RelationshipResponse.model_validate(rel)


@router.delete("/relationships/{relationship_id}", status_code=204, tags=["designer"])
async def delete_relationship(
    relationship_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    org_id = await _rel_org_id(relationship_id, db, current_user)
    await require_org_table_app(db, current_user, org_id, "edit")
    service = DesignerService(db)
    await service.delete_relationship(relationship_id)


# ── Org level: the DB Designer lives on the org, as its tables do ──────────────


@router.get("/orgs/{org_id}/designer", tags=["designer"])
async def get_org_designer(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict[str, Any]:
    await require_org_table_app(db, current_user, org_id, "view")
    return await DesignerService(db).get_org_designer_layout(org_id)


@router.put("/orgs/{org_id}/designer", tags=["designer"])
async def save_org_designer(
    org_id: str,
    layout: DesignerLayout,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict[str, Any]:
    await require_org_table_app(db, current_user, org_id, "edit")
    # exclude_unset: see save_designer — an omitted key leaves the stored one alone.
    return await DesignerService(db).save_org_designer_layout(
        org_id, layout.model_dump(exclude_unset=True),
    )


@router.post(
    "/orgs/{org_id}/relationships",
    response_model=RelationshipResponse,
    status_code=201,
    tags=["designer"],
)
async def create_org_relationship(
    org_id: str,
    data: RelationshipCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> RelationshipResponse:
    """Draw a relationship between two of the org's tables.

    Stamped with the app whose role allowed it — `app_id` is still required on
    the row — but listed by every app's designer and builder alike.
    """
    app_id = await require_org_table_app(db, current_user, org_id, "edit")
    # The app route never checked this; with an org in the path it can. Both
    # ends must be this org's tables, or the FK would reach across tenants.
    for table_id in (data.from_table_id, data.to_table_id):
        owner = (await db.execute(
            select(Table.org_id).where(Table.id == table_id)
        )).scalar_one_or_none()
        if owner != org_id:
            raise ValidationError(f"Table {table_id} is not in this org")
    rel = await DesignerService(db).create_relationship(app_id=app_id, data=data)
    return RelationshipResponse.model_validate(rel)
