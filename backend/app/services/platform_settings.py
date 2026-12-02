"""Install-wide settings (Admin → Promotions), and the one that matters most:

**publish_via_promotion_only** — in a higher environment (QA, UAT, Prod) apps
and data models get new versions ONLY through promotion. Manual publish,
revert, and importing app or data-model bundles by hand are refused, so the
version numbers here always mean exactly what they meant in the environment
they came from. Promotion itself stamps versions with `publish_at`, which this
does not block. Builders can still edit and test drafts; they just can't turn
them into a version here.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException
from app.models.platform_setting import PlatformSetting

PUBLISH_VIA_PROMOTION_ONLY = "publish_via_promotion_only"

DEFAULTS: dict[str, Any] = {PUBLISH_VIA_PROMOTION_ONLY: False}


async def get_setting(db: AsyncSession, key: str) -> Any:
    row = await db.get(PlatformSetting, key)
    return row.value if row is not None else DEFAULTS.get(key)


async def set_setting(db: AsyncSession, key: str, value: Any, actor_id: str | None) -> None:
    if key not in DEFAULTS:
        raise PikeException(code="UNKNOWN_SETTING", message=f"Unknown setting '{key}'.", status_code=422)
    row = await db.get(PlatformSetting, key)
    if row is None:
        db.add(PlatformSetting(key=key, value=value, updated_by=actor_id))
    else:
        row.value, row.updated_by, row.updated_at = value, actor_id, datetime.utcnow()
    await db.flush()


async def all_settings(db: AsyncSession) -> dict[str, Any]:
    return {k: await get_setting(db, k) for k in DEFAULTS}


async def publish_via_promotion_only(db: AsyncSession) -> bool:
    return bool(await get_setting(db, PUBLISH_VIA_PROMOTION_ONLY))


async def assert_manual_publishing_allowed(db: AsyncSession, what: str) -> None:
    if await publish_via_promotion_only(db):
        raise PikeException(
            code="PUBLISH_VIA_PROMOTION_ONLY",
            message=(
                f"You can't {what} in this environment: new versions arrive only by promotion "
                "from the environment below, so version numbers match everywhere. Make the change "
                "there and promote it (a super admin can turn this off under Admin → Promotions)."
            ),
            status_code=409,
        )
