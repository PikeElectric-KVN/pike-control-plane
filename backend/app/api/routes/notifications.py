"""In-app notifications.

`notifications` is data-plane: a notification lives on the shard of the org that
produced it. A user can belong to orgs on different shards, so every route here
fans out over `data_dbs_for_user` and merges — there is no single session that
can see a user's whole inbox. The fan-out is one session wide in a
single-database deployment, and bounded by shard count otherwise.
"""
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db
from app.db.routing import data_dbs_for_user
from app.models.notification import Notification
from app.models.user import User

router = APIRouter()


class NotificationResponse(BaseModel):
    id: str
    user_id: str
    app_id: str | None
    title: str
    message: str
    is_read: bool
    created_at: str

    model_config = {"from_attributes": True}

    @classmethod
    def from_orm(cls, n: Notification) -> "NotificationResponse":
        return cls(
            id=n.id,
            user_id=n.user_id,
            app_id=n.app_id,
            title=n.title,
            message=n.message,
            is_read=n.is_read,
            created_at=n.created_at.isoformat(),
        )


@router.get("/notifications", response_model=list[NotificationResponse], tags=["notifications"])
async def list_notifications(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    limit: int = Query(50, ge=1, le=200),
    unread_only: bool = Query(False),
) -> list[NotificationResponse]:
    """Return the current user's notifications, newest first."""
    stmt = (
        select(Notification)
        .where(Notification.user_id == current_user.id)
        .order_by(Notification.created_at.desc())
        # Each shard yields its own newest `limit`; the merge below trims to the
        # globally newest `limit`. Taking fewer per shard could drop a newer
        # notification that happens to sit behind older ones on another shard.
        .limit(limit)
    )
    if unread_only:
        stmt = stmt.where(Notification.is_read.is_(False))

    merged: list[Notification] = []
    for session in await data_dbs_for_user(db, current_user.id):
        merged.extend((await session.execute(stmt)).scalars().all())
    merged.sort(key=lambda n: n.created_at, reverse=True)
    return [NotificationResponse.from_orm(n) for n in merged[:limit]]


@router.get("/notifications/unread-count", tags=["notifications"])
async def unread_count(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Return the count of unread notifications for the current user."""
    from sqlalchemy import func
    stmt = select(func.count()).select_from(Notification).where(
        Notification.user_id == current_user.id,
        Notification.is_read.is_(False),
    )
    count = 0
    for session in await data_dbs_for_user(db, current_user.id):
        count += (await session.execute(stmt)).scalar_one()
    return {"count": count}


@router.post("/notifications/{notification_id}/read", tags=["notifications"])
async def mark_read(
    notification_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Mark a single notification as read."""
    # The id alone does not say which shard holds it, and the statement is a
    # no-op where it does not match — so it goes to all of them rather than
    # paying a lookup round-trip first.
    stmt = (
        update(Notification)
        .where(Notification.id == notification_id, Notification.user_id == current_user.id)
        .values(is_read=True)
    )
    for session in await data_dbs_for_user(db, current_user.id):
        await session.execute(stmt)
    return {"ok": True}


@router.post("/notifications/read-all", tags=["notifications"])
async def mark_all_read(
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """Mark all of the current user's notifications as read."""
    stmt = (
        update(Notification)
        .where(Notification.user_id == current_user.id, Notification.is_read.is_(False))
        .values(is_read=True)
    )
    for session in await data_dbs_for_user(db, current_user.id):
        await session.execute(stmt)
    return {"ok": True}


@router.delete("/notifications/{notification_id}", status_code=204, tags=["notifications"])
async def delete_notification(
    notification_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    """Delete a notification."""
    stmt = select(Notification).where(
        Notification.id == notification_id,
        Notification.user_id == current_user.id,
    )
    for session in await data_dbs_for_user(db, current_user.id):
        n = (await session.execute(stmt)).scalar_one_or_none()
        if n:
            await session.delete(n)
            return
