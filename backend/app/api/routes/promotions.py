"""Promotions between environments — the user-facing routes.

Requester (org owners/admins, in the SOURCE environment):
  GET  /promotion-targets
  GET  /apps/{app_id}/promotions/preflight?target_env=
  POST /apps/{app_id}/promotions
  GET  /apps/{app_id}/promotions
  GET  /orgs/{org_id}/data-model/promotions/preflight?target_env=
  POST /orgs/{org_id}/data-model/promotions
  GET  /orgs/{org_id}/promotions?kind=
  POST /promotions/{request_id}/cancel

Super admin, SOURCE side — keys for the environment above:
  GET|POST /admin/peer-links, POST /admin/peer-links/{id}/rotate, DELETE /admin/peer-links/{id}

Super admin, TARGET side — the environment below, and decisions:
  GET|PUT|DELETE /admin/promotions/upstream, POST /admin/promotions/upstream/test
  GET  /admin/promotions/inbox, GET /admin/promotions/inbox/count
  POST /admin/promotions/requests/{rid}/plan|approve|reject
  GET  /admin/promotions/history, POST /admin/promotions/history/{id}/retry-report

The peer API the target calls lives in `routes/peer.py`. See docs/promotions.md.
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, BackgroundTasks, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, is_super_admin, require_app_member, require_org_member
from app.core.config import settings
from app.core.errors import ForbiddenError, NotFoundError

from app.models.app import App
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.user import User
from app.services.peer_link_service import PeerLinkService
from app.services.promotion_apply_service import PromotionApplyService, upstream_dict
from app.services.promotion_request_service import (
    KIND_APP, KIND_MODEL, PromotionRequestService, request_dict,
)

router = APIRouter(tags=["promotions"])

DB = Annotated[AsyncSession, Depends(get_db)]
CurrentUser = Annotated[User, Depends(get_current_user)]


def _require_super_admin(user: User) -> None:
    if not is_super_admin(user):
        raise ForbiddenError("Superadmin access required")


# ── Requester ─────────────────────────────────────────────────────────────────


@router.get("/promotion-targets")
async def list_promotion_targets(db: DB, current_user: CurrentUser) -> dict[str, Any]:
    return {
        "environment_name": settings.ENVIRONMENT_NAME or None,
        "targets": await PeerLinkService(db).active_targets(),
    }


async def _app_org(db: AsyncSession, app_id: str) -> str:
    org_id = (await db.execute(select(App.org_id).where(App.id == app_id))).scalar_one_or_none()
    if org_id is None:
        raise NotFoundError("App not found")
    return org_id


@router.get("/apps/{app_id}/promotions/preflight")
async def app_promotion_preflight(
    app_id: str, db: DB, current_user: CurrentUser,
    _: Annotated[AppMembership, Depends(require_app_member)],
    target_env: str | None = Query(None),
) -> dict:
    org_id = await _app_org(db, app_id)
    svc = PromotionRequestService(db)
    await svc.assert_can_request(current_user, org_id)
    return await svc.preflight(kind=KIND_APP, org_id=org_id, app_id=app_id, target_env=target_env)


class AppPromotionCreate(BaseModel):
    target_env: str
    version_number: int | None = None
    reference_table_ids: list[str] = Field(default_factory=list)
    note: str | None = Field(None, max_length=4000)
    publish_first: bool = False


@router.post("/apps/{app_id}/promotions", status_code=201)
async def create_app_promotion(
    app_id: str, body: AppPromotionCreate, db: DB, current_user: CurrentUser,
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> dict:
    org_id = await _app_org(db, app_id)
    req = await PromotionRequestService(db).create(
        current_user, kind=KIND_APP, org_id=org_id, app_id=app_id,
        target_env=body.target_env, reference_table_ids=body.reference_table_ids,
        note=body.note, version_number=body.version_number, publish_first=body.publish_first,
    )
    return request_dict(req)


@router.get("/apps/{app_id}/promotions")
async def list_app_promotions(
    app_id: str, db: DB, current_user: CurrentUser,
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> list[dict]:
    return [request_dict(r) for r in await PromotionRequestService(db).list_for_app(app_id)]


@router.get("/orgs/{org_id}/data-model/promotions/preflight")
async def model_promotion_preflight(
    org_id: str, db: DB, current_user: CurrentUser,
    _: Annotated[OrgMembership, Depends(require_org_member)],
    target_env: str | None = Query(None),
) -> dict:
    svc = PromotionRequestService(db)
    await svc.assert_can_request(current_user, org_id)
    return await svc.preflight(kind=KIND_MODEL, org_id=org_id, app_id=None, target_env=target_env)


class ModelPromotionCreate(BaseModel):
    target_env: str
    reference_table_ids: list[str] = Field(default_factory=list)
    note: str | None = Field(None, max_length=4000)


@router.post("/orgs/{org_id}/data-model/promotions", status_code=201)
async def create_model_promotion(
    org_id: str, body: ModelPromotionCreate, db: DB, current_user: CurrentUser,
    _: Annotated[OrgMembership, Depends(require_org_member)],
) -> dict:
    req = await PromotionRequestService(db).create(
        current_user, kind=KIND_MODEL, org_id=org_id, app_id=None,
        target_env=body.target_env, reference_table_ids=body.reference_table_ids, note=body.note,
    )
    return request_dict(req)


@router.get("/orgs/{org_id}/promotions")
async def list_org_promotions(
    org_id: str, db: DB, current_user: CurrentUser,
    _: Annotated[OrgMembership, Depends(require_org_member)],
    kind: str | None = Query(None),
) -> list[dict]:
    return [request_dict(r) for r in await PromotionRequestService(db).list_for_org(org_id, kind)]


@router.post("/promotions/{request_id}/cancel")
async def cancel_promotion(request_id: str, db: DB, current_user: CurrentUser) -> dict:
    return request_dict(await PromotionRequestService(db).cancel(current_user, request_id))


# ── Super admin, source side: keys for the environment above ─────────────────


def _link_dict(link) -> dict:
    return {
        "id": link.id, "target_env": link.target_env, "key_prefix": link.key_prefix,
        "last_used_at": link.last_used_at.isoformat() if link.last_used_at else None,
        "revoked_at": link.revoked_at.isoformat() if link.revoked_at else None,
        "created_at": link.created_at.isoformat() if link.created_at else None,
    }


class PeerLinkCreate(BaseModel):
    target_env: str = Field(..., min_length=1, max_length=64)


@router.get("/admin/peer-links")
async def list_peer_links(db: DB, current_user: CurrentUser) -> list[dict]:
    _require_super_admin(current_user)
    return [_link_dict(link) for link in await PeerLinkService(db).list()]


@router.post("/admin/peer-links", status_code=201)
async def create_peer_link(body: PeerLinkCreate, db: DB, current_user: CurrentUser) -> dict:
    """The key is in this response and nowhere else — only its hash is kept."""
    _require_super_admin(current_user)
    link, plain = await PeerLinkService(db).create(body.target_env, current_user.id)
    return {**_link_dict(link), "key": plain}


@router.post("/admin/peer-links/{link_id}/rotate")
async def rotate_peer_link(link_id: str, db: DB, current_user: CurrentUser) -> dict:
    _require_super_admin(current_user)
    link, plain = await PeerLinkService(db).rotate(link_id, current_user.id)
    return {**_link_dict(link), "key": plain}


@router.delete("/admin/peer-links/{link_id}", status_code=204)
async def revoke_peer_link(link_id: str, db: DB, current_user: CurrentUser) -> None:
    _require_super_admin(current_user)
    await PeerLinkService(db).revoke(link_id, current_user.id)


# ── Super admin, target side: the environment below, and decisions ───────────


class UpstreamSet(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    base_url: str = Field(..., min_length=1, max_length=500)
    key: str | None = Field(None, max_length=200)


@router.get("/admin/promotions/upstream")
async def get_upstream(db: DB, current_user: CurrentUser) -> dict:
    _require_super_admin(current_user)
    return {
        "environment_name": settings.ENVIRONMENT_NAME or None,
        "upstream": upstream_dict(await PromotionApplyService(db).get_upstream()),
    }


@router.put("/admin/promotions/upstream")
async def set_upstream(body: UpstreamSet, db: DB, current_user: CurrentUser) -> dict:
    """`key` may be omitted when editing, to keep the stored one."""
    _require_super_admin(current_user)
    up = await PromotionApplyService(db).set_upstream(
        name=body.name, base_url=body.base_url, key=body.key, actor=current_user,
    )
    return {"upstream": upstream_dict(up)}


@router.delete("/admin/promotions/upstream", status_code=204)
async def delete_upstream(db: DB, current_user: CurrentUser) -> None:
    _require_super_admin(current_user)
    await PromotionApplyService(db).delete_upstream(current_user)


@router.post("/admin/promotions/upstream/test")
async def test_upstream(db: DB, current_user: CurrentUser) -> dict:
    _require_super_admin(current_user)
    return await PromotionApplyService(db).test_upstream()


@router.get("/admin/promotions/inbox")
async def promotion_inbox(db: DB, current_user: CurrentUser) -> dict:
    _require_super_admin(current_user)
    return await PromotionApplyService(db).inbox()


@router.get("/admin/promotions/inbox/count")
async def promotion_inbox_count(db: DB, current_user: CurrentUser) -> dict:
    """For the Topbar badge. Cached for a minute; 0 for everyone else."""
    if not is_super_admin(current_user):
        return {"count": 0}
    return {"count": await PromotionApplyService(db).inbox_count()}


class PlanBody(BaseModel):
    target_org_id: str | None = None


@router.post("/admin/promotions/requests/{request_id}/plan")
async def plan_promotion(request_id: str, body: PlanBody, db: DB, current_user: CurrentUser) -> dict:
    _require_super_admin(current_user)
    return await PromotionApplyService(db).plan(request_id, body.target_org_id)


@router.post("/admin/promotions/requests/{request_id}/approve")
async def approve_promotion(
    request_id: str, body: PlanBody, db: DB, current_user: CurrentUser, background: BackgroundTasks,
) -> dict:
    from app.services.promotion_apply_service import reindex_promoted_knowledge

    _require_super_admin(current_user)
    log = await PromotionApplyService(db).approve(request_id, current_user, body.target_org_id)
    kb = ((log.get("result") or {}).get("knowledge_bases") or {})
    if log.get("status") == "applied" and log.get("target_app_id") and kb.get("pending"):
        # Documents that arrived without usable vectors (different model, or the
        # bundle had to drop them for size) are embedded with this
        # environment's own key, after the response.
        background.add_task(reindex_promoted_knowledge, log["target_app_id"])
    return log


class RejectBody(BaseModel):
    note: str = Field(..., max_length=4000)


@router.post("/admin/promotions/requests/{request_id}/reject")
async def reject_promotion(request_id: str, body: RejectBody, db: DB, current_user: CurrentUser) -> dict:
    _require_super_admin(current_user)
    return await PromotionApplyService(db).reject(request_id, current_user, body.note)


@router.get("/admin/promotions/history")
async def promotion_history(db: DB, current_user: CurrentUser) -> list[dict]:
    _require_super_admin(current_user)
    return await PromotionApplyService(db).history()


@router.post("/admin/promotions/history/{log_id}/retry-report")
async def retry_promotion_report(log_id: str, db: DB, current_user: CurrentUser) -> dict:
    _require_super_admin(current_user)
    return await PromotionApplyService(db).retry_report(log_id)


# ── Super admin: install-wide publishing switch ──────────────────────────────


class PromotionSettings(BaseModel):
    publish_via_promotion_only: bool


@router.get("/admin/promotions/settings")
async def get_promotion_settings(db: DB, current_user: CurrentUser) -> dict:
    from app.models.platform_setting import PlatformSetting
    from app.services.platform_settings import PUBLISH_VIA_PROMOTION_ONLY, all_settings

    _require_super_admin(current_user)
    row = await db.get(PlatformSetting, PUBLISH_VIA_PROMOTION_ONLY)
    updater = await db.get(User, row.updated_by) if row and row.updated_by else None
    return {
        **(await all_settings(db)),
        "updated_by": updater.email if updater else None,
        "updated_at": row.updated_at.isoformat() if row and row.updated_at else None,
    }


@router.put("/admin/promotions/settings")
async def set_promotion_settings(body: PromotionSettings, db: DB, current_user: CurrentUser) -> dict:
    """On in QA / UAT / Prod: apps and data models get new versions only by
    promotion (manual publish, revert and hand imports are refused)."""
    import structlog
    from app.services.platform_settings import PUBLISH_VIA_PROMOTION_ONLY, set_setting

    _require_super_admin(current_user)
    await set_setting(db, PUBLISH_VIA_PROMOTION_ONLY, body.publish_via_promotion_only, current_user.id)
    structlog.get_logger().info("platform_setting_changed", key=PUBLISH_VIA_PROMOTION_ONLY,
                                value=body.publish_via_promotion_only, actor=current_user.email)
    return await get_promotion_settings(db, current_user)

