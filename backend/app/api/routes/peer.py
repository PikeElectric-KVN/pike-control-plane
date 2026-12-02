"""Peer API — what the environment ABOVE this one may do here, with its key.

Authenticated by a `pk_pl_…` peer key (issued under Admin → Promotions →
Downstream keys) plus an `X-Pike-Environment` header naming the caller, which
must match the environment the key was issued for. No user JWT.

Scope is deliberately tiny: list and read the promotion requests addressed to
the caller's environment, download their frozen bundles, claim one, report
its outcome. Nothing else in this install is reachable with the key.
"""
from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.config import settings
from app.core.errors import NotFoundError, UnauthorizedError
from app.models.promotion import PeerLink
from app.services.peer_link_service import PeerLinkService
from app.services.promotion_request_service import PromotionRequestService

router = APIRouter(prefix="/peer", tags=["peer"])

_bearer = HTTPBearer(auto_error=False)


async def get_current_peer_link(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    db: Annotated[AsyncSession, Depends(get_db)],
    x_pike_environment: Annotated[str | None, Header(alias="X-Pike-Environment")] = None,
) -> PeerLink:
    if not credentials:
        raise UnauthorizedError("Missing peer key")
    link = await PeerLinkService(db).authenticate(credentials.credentials, x_pike_environment)
    if link is None:
        raise UnauthorizedError("Invalid peer key")
    return link


PeerAuth = Annotated[PeerLink, Depends(get_current_peer_link)]
DB = Annotated[AsyncSession, Depends(get_db)]


@router.get("/meta")
async def peer_meta(link: PeerAuth) -> dict[str, Any]:
    """Who this is, and who the key says the caller is — the target's
    'Test connection' checks both."""
    return {
        "environment_name": settings.ENVIRONMENT_NAME or None,
        "app_name": settings.APP_NAME,
        "link": {"target_env": link.target_env, "key_prefix": link.key_prefix},
    }


@router.get("/requests")
async def peer_list_requests(link: PeerAuth, db: DB, status: str | None = Query("pending")) -> list[dict]:
    return await PromotionRequestService(db).peer_list(link, status)


@router.get("/requests/{request_id}")
async def peer_get_request(request_id: str, link: PeerAuth, db: DB) -> dict:
    return await PromotionRequestService(db).peer_get(link, request_id)


@router.get("/requests/{request_id}/bundles/{kind}")
async def peer_download_bundle(request_id: str, kind: str, link: PeerAuth, db: DB) -> Response:
    if kind not in ("app", "model"):
        raise NotFoundError("Bundle not found")
    b = await PromotionRequestService(db).peer_bundle(link, request_id, kind)
    return Response(
        content=b.content, media_type="application/zip",
        headers={"X-Pike-Sha256": b.sha256, "Content-Length": str(b.size_bytes)},
    )


class ClaimBody(BaseModel):
    decided_by: str | None = None


@router.post("/requests/{request_id}/claim")
async def peer_claim(request_id: str, body: ClaimBody, link: PeerAuth, db: DB) -> dict:
    return await PromotionRequestService(db).peer_claim(link, request_id, (body.decided_by or "")[:255] or None)


class OutcomeBody(BaseModel):
    status: str
    decided_by: str | None = None
    note: str | None = None
    target_version: int | None = None
    result: dict | None = None


@router.post("/requests/{request_id}/outcome")
async def peer_outcome(request_id: str, body: OutcomeBody, link: PeerAuth, db: DB) -> dict:
    return await PromotionRequestService(db).peer_outcome(link, request_id, body.model_dump())
