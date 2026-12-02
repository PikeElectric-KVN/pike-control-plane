"""Shared tables between orgs — routes. See docs/shared-tables.md.

Provider (owners/admins of the org that shares, or a super admin):
  GET|POST /orgs/{org_id}/shares, GET /orgs/{org_id}/shares/tables
  PATCH|DELETE /shares/{share_id}
  POST /share-subscriptions/{id}/approve | reject | revoke

Subscriber (owners/admins of the receiving org, or a super admin):
  GET  /orgs/{org_id}/share-catalog
  GET|POST /orgs/{org_id}/share-subscriptions
  POST /share-subscriptions/{id}/resync
  DELETE /share-subscriptions/{id}
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_org_member
from app.models.org import OrgMembership
from app.models.table import Table
from app.models.user import User
from app.services.share_service import ShareService

router = APIRouter(tags=["shares"])

DB = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]
OrgMember = Annotated[OrgMembership, Depends(require_org_member)]


# ── Provider ──────────────────────────────────────────────────────────────────


@router.get("/orgs/{org_id}/shares")
async def list_shares(org_id: str, db: DB, user: CurrentUser, _: OrgMember) -> list[dict]:
    svc = ShareService(db)
    await svc.assert_org_admin(user, org_id, "manage shared tables")
    return await svc.list_provider_shares(org_id)


@router.get("/orgs/{org_id}/shares/tables")
async def shareable_tables(org_id: str, db: DB, user: CurrentUser, _: OrgMember) -> list[dict[str, Any]]:
    """This org's own tables and the columns each could share."""
    svc = ShareService(db)
    await svc.assert_org_admin(user, org_id, "manage shared tables")
    tables = (await db.execute(
        select(Table).where(Table.org_id == org_id, Table.share_subscription_id.is_(None)).order_by(Table.name)
    )).scalars().all()
    out = []
    for t in tables:
        fields = await svc.shareable_fields(t.id)
        out.append({
            "id": t.id, "name": t.name, "display_name": t.display_name,
            "fields": [{"id": f.id, "name": f.name, "label": f.label, "field_type": f.field_type} for f in fields],
        })
    return out


class ShareCreate(BaseModel):
    table_id: str
    name: str = Field("", max_length=255)
    description: str | None = Field(None, max_length=4000)
    field_ids: list[str]
    row_filter: dict | None = None
    listed: bool = True


@router.post("/orgs/{org_id}/shares", status_code=201)
async def publish_share(org_id: str, body: ShareCreate, db: DB, user: CurrentUser, _: OrgMember) -> dict:
    svc = ShareService(db)
    share = await svc.publish(
        user, org_id, table_id=body.table_id, name=body.name, description=body.description,
        field_ids=body.field_ids, row_filter=body.row_filter, listed=body.listed,
    )
    return await svc.share_dict(share, with_subs=True)


class ShareUpdate(BaseModel):
    name: str | None = Field(None, max_length=255)
    description: str | None = Field(None, max_length=4000)
    field_ids: list[str] | None = None
    default_row_filter: dict | None = None
    listed: bool | None = None


@router.patch("/shares/{share_id}")
async def update_share(share_id: str, body: ShareUpdate, db: DB, user: CurrentUser) -> dict:
    svc = ShareService(db)
    share = await svc.update_share(user, share_id, body.model_dump(exclude_unset=True))
    return await svc.share_dict(share, with_subs=True)


@router.delete("/shares/{share_id}")
async def retire_share(share_id: str, db: DB, user: CurrentUser) -> dict:
    """Retire: every subscriber's copy is emptied and the offer is withdrawn."""
    svc = ShareService(db)
    share = await svc.retire_share(user, share_id)
    return await svc.share_dict(share, with_subs=True)


class ApproveBody(BaseModel):
    row_filter: dict | None = None
    use_default_filter: bool = True


@router.post("/share-subscriptions/{sub_id}/approve")
async def approve_subscription(sub_id: str, body: ApproveBody, db: DB, user: CurrentUser) -> dict:
    svc = ShareService(db)
    return await svc.sub_dict(await svc.approve(user, sub_id, body.row_filter, body.use_default_filter))


class NoteBody(BaseModel):
    note: str | None = Field(None, max_length=4000)


@router.post("/share-subscriptions/{sub_id}/reject")
async def reject_subscription(sub_id: str, body: NoteBody, db: DB, user: CurrentUser) -> dict:
    svc = ShareService(db)
    return await svc.sub_dict(await svc.reject(user, sub_id, body.note or ""))


@router.post("/share-subscriptions/{sub_id}/revoke")
async def revoke_subscription(sub_id: str, body: NoteBody, db: DB, user: CurrentUser) -> dict:
    svc = ShareService(db)
    return await svc.sub_dict(await svc.revoke(user, sub_id, body.note))


# ── Subscriber ────────────────────────────────────────────────────────────────


@router.get("/orgs/{org_id}/share-catalog")
async def share_catalog(org_id: str, db: DB, user: CurrentUser, _: OrgMember) -> list[dict]:
    svc = ShareService(db)
    await svc.assert_org_admin(user, org_id, "browse shared tables")
    return await svc.catalog(org_id)


@router.get("/orgs/{org_id}/share-subscriptions")
async def list_subscriptions(org_id: str, db: DB, user: CurrentUser, _: OrgMember) -> list[dict]:
    svc = ShareService(db)
    await svc.assert_org_admin(user, org_id, "manage shared tables")
    return await svc.list_subscriptions(org_id)


class SubscribeBody(BaseModel):
    share_id: str
    note: str | None = Field(None, max_length=4000)


@router.post("/orgs/{org_id}/share-subscriptions", status_code=201)
async def request_subscription(org_id: str, body: SubscribeBody, db: DB, user: CurrentUser, _: OrgMember) -> dict:
    svc = ShareService(db)
    return await svc.sub_dict(await svc.request(user, org_id, body.share_id, body.note))


@router.post("/share-subscriptions/{sub_id}/resync")
async def resync_subscription(sub_id: str, db: DB, user: CurrentUser) -> dict:
    svc = ShareService(db)
    return await svc.sub_dict(await svc.resync(user, sub_id))


@router.delete("/share-subscriptions/{sub_id}")
async def unsubscribe(sub_id: str, db: DB, user: CurrentUser) -> dict:
    svc = ShareService(db)
    return await svc.sub_dict(await svc.unsubscribe(user, sub_id))


@router.get("/shares/{share_id}")
async def get_share(share_id: str, db: DB, user: CurrentUser) -> dict:
    svc = ShareService(db)
    share = await svc.get_share(share_id)
    if await svc.is_org_admin(user, share.provider_org_id):
        return await svc.share_dict(share, with_subs=True)
    if share.status == "active" and share.listed:
        return await svc.share_dict(share)
    from app.core.errors import NotFoundError
    raise NotFoundError("Share not found")

