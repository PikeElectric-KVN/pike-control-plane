import re
from typing import Annotated, List
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ActingApp, acting_app_for_table, get_current_user, get_db
from app.core.errors import ForbiddenError
from app.db.routing import data_db_for_table, data_dbs_for_user
from app.models.record_comment import RecordComment
from app.models.user import User
from app.services.permission_service import PermissionService

router = APIRouter()

# `record_comments` is data-plane: comments live on the shard of the org whose
# table they hang off. `db` stays the control session for `tables`, `users` and
# the permission check; the comment rows themselves go through the helpers below.
#
# The two `/comments/{comment_id}` routes have no table in their path, so they
# search the shards of the orgs the caller belongs to. That set is exactly the
# set that can hold a comment the caller authored — and both routes are
# author-only, so a comment on a shard outside it was never editable anyway.


async def _find_own_comment(db: AsyncSession, comment_id: str, user_id: str):
    """Locate a comment by id across the caller's shards. Returns
    `(session, comment)`; the session is the one to mutate it on."""
    for session in await data_dbs_for_user(db, user_id):
        comment = (await session.execute(
            select(RecordComment).where(RecordComment.id == comment_id)
        )).scalar_one_or_none()
        if comment is not None:
            return session, comment
    return None, None


async def _require_record_permission(
    db: AsyncSession, user_id: str, table_id: str, action: str, app_id: str,
    record_id: str | None = None,
) -> None:
    """Require the record '{action}' permission in the acting app — comments
    expose record content and commenter PII, so they get the same gate as the
    records themselves.

    `app_id` comes from `acting_app_for_table`: the app the caller is working
    in, which for an org-shared table is often not the table's owner."""
    perm = PermissionService(db)
    if not await perm.check_permission(user_id, app_id, "record", action, table_id):
        raise ForbiddenError(f"You do not have '{action}' permission on records in this table")
    # A row the role's row filter hides has no comments as far as this caller
    # is concerned — same 404 the record itself gives, so existence isn't leaked.
    if record_id:
        rls = await perm.build_rls_where(user_id, app_id, table_id)
        if rls:
            from app.core.errors import NotFoundError
            from app.services.record_service import RecordService

            if not await RecordService(db).is_row_visible(table_id, record_id, rls):
                raise NotFoundError(f"Record {record_id} not found")


# The composer writes mentions as `@[Display Name](user-id)`, so the id travels
# with the text and the server never has to guess who "@Kiran" meant.
_MENTION_RE = re.compile(r"@\[[^\]]*\]\(([0-9a-fA-F-]{36})\)")


async def _parse_mentions(db: AsyncSession, content: str) -> list[str]:
    """Extract mentioned user ids from the content, keeping only ids that are
    real users. Parsed server-side rather than trusted from the client so the
    stored list always matches what the comment actually says."""
    ids = list(dict.fromkeys(_MENTION_RE.findall(content)))
    if not ids:
        return []
    rows = (await db.execute(select(User.id).where(User.id.in_(ids)))).scalars().all()
    valid = set(rows)
    return [i for i in ids if i in valid]


class CommentCreate(BaseModel):
    content: str
    # Replying to a reply is folded onto its parent by the handler — one level,
    # like Jira, so a thread can never become an unreadable staircase.
    parent_id: str | None = None


class CommentUpdate(BaseModel):
    content: str


class CommentResponse(BaseModel):
    id: str
    table_id: str
    record_id: str
    user_id: str | None
    user_name: str | None
    content: str
    parent_id: str | None
    mentions: list[str]
    edited_at: datetime | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


async def _enrich_comment(comment: RecordComment, db: AsyncSession) -> CommentResponse:
    user_name: str | None = None
    if comment.user_id:
        result = await db.execute(select(User).where(User.id == comment.user_id))
        user = result.scalar_one_or_none()
        if user:
            user_name = user.full_name or user.email
    return CommentResponse(
        id=comment.id,
        table_id=comment.table_id,
        record_id=comment.record_id,
        user_id=comment.user_id,
        user_name=user_name,
        content=comment.content,
        parent_id=comment.parent_id,
        mentions=list(comment.mentions or []),
        edited_at=comment.edited_at,
        created_at=comment.created_at,
        updated_at=comment.updated_at,
    )


@router.get(
    "/tables/{table_id}/records/{record_id}/comments",
    response_model=List[CommentResponse],
    tags=["comments"],
)
async def list_comments(
    table_id: str,
    record_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> List[CommentResponse]:
    await _require_record_permission(db, current_user.id, table_id, "view", acting.acting, record_id)
    result = await (await data_db_for_table(db, table_id)).execute(
        select(RecordComment)
        .where(RecordComment.table_id == table_id, RecordComment.record_id == record_id)
        .order_by(RecordComment.created_at)
    )
    comments = result.scalars().all()
    return [await _enrich_comment(c, db) for c in comments]


@router.post(
    "/tables/{table_id}/records/{record_id}/comments",
    response_model=CommentResponse,
    status_code=201,
    tags=["comments"],
)
async def create_comment(
    table_id: str,
    record_id: str,
    data: CommentCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> CommentResponse:
    await _require_record_permission(db, current_user.id, table_id, "edit", acting.acting, record_id)
    data_session = await data_db_for_table(db, table_id)

    parent_id = data.parent_id
    if parent_id:
        parent = (await data_session.execute(
            select(RecordComment).where(RecordComment.id == parent_id)
        )).scalar_one_or_none()
        if parent is None or parent.record_id != record_id or parent.table_id != table_id:
            raise HTTPException(status_code=404, detail="Parent comment not found")
        # Replying to a reply attaches to the top-level comment instead, which
        # keeps the thread exactly one level deep.
        parent_id = parent.parent_id or parent.id

    comment = RecordComment(
        table_id=table_id,
        record_id=record_id,
        user_id=current_user.id,
        content=data.content,
        parent_id=parent_id,
        mentions=await _parse_mentions(db, data.content),
    )
    data_session.add(comment)
    # Flush, not commit: `get_db` commits the data plane and then the control
    # plane at the end of the request. Committing here would invert that order.
    await data_session.flush()
    await data_session.refresh(comment)
    return await _enrich_comment(comment, db)


@router.patch("/comments/{comment_id}", response_model=CommentResponse, tags=["comments"])
async def update_comment(
    comment_id: str,
    data: CommentUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    x_pike_app_id: Annotated[str | None, Header(alias="X-Pike-App-Id")] = None,
) -> CommentResponse:
    """Edit your own comment. Author-only, matching the delete rule — an app
    admin can remove a comment through the record, but nobody gets to put words
    in someone else's mouth."""
    data_session, comment = await _find_own_comment(db, comment_id, current_user.id)
    if comment is None:
        raise HTTPException(status_code=404, detail="Comment not found")
    if comment.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Cannot edit another user's comment")
    acting = await acting_app_for_table(comment.table_id, current_user, db, x_pike_app_id)
    await _require_record_permission(db, current_user.id, comment.table_id, "edit", acting.acting)
    comment.content = data.content
    comment.mentions = await _parse_mentions(db, data.content)
    comment.edited_at = datetime.utcnow()
    await data_session.flush()
    await data_session.refresh(comment)
    return await _enrich_comment(comment, db)


@router.delete("/comments/{comment_id}", status_code=204, tags=["comments"])
async def delete_comment(
    comment_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    data_session, comment = await _find_own_comment(db, comment_id, current_user.id)
    if comment is None:
        raise HTTPException(status_code=404, detail="Comment not found")
    if comment.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Cannot delete another user's comment")
    await data_session.delete(comment)
    await data_session.flush()
