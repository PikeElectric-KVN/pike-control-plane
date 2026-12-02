"""Instance identity — which environment this install is.

Public (no auth): the login page and the environment badge read it before
anyone signs in, and it reveals nothing beyond the name the operator chose.
"""
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_db
from app.core.config import settings

router = APIRouter()


@router.get("/meta", tags=["meta"])
async def instance_meta(db: Annotated[AsyncSession, Depends(get_db)]) -> dict[str, Any]:
    from app.services.platform_settings import publish_via_promotion_only
    return {
        "environment_name": settings.ENVIRONMENT_NAME or None,
        "app_name": settings.APP_NAME,
        # New versions arrive only by promotion here — the UI hides Publish.
        "publish_via_promotion_only": await publish_via_promotion_only(db),
    }
