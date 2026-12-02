"""Blob-backed attachment endpoints.

Upload returns a `pikeblob:{id}` ref to store in a record cell; the browser
displays it via a short-lived SAS URL (GET .../url) or the authenticated proxy
stream (GET .../content). All scoped to `app_id`; gated on the `record`
resource so it mirrors who can read/write the data the files belong to.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Form, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_member
from app.core.errors import ForbiddenError
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.attachment import AttachmentResponse, AttachmentUrlResponse
from app.services.attachment_service import AttachmentService
from app.services.permission_service import PermissionService
from app.services.storage.refs import make_blob_ref

router = APIRouter()


async def _require(db: AsyncSession, user_id: str, app_id: str, action: str) -> None:
    if not await PermissionService(db).check_permission(user_id, app_id, "record", action):
        raise ForbiddenError(f"You do not have '{action}' permission on records")


async def _require_for_attachment(
    db: AsyncSession, user_id: str, app_id: str, attachment_id: str, action: str
) -> None:
    """Authorize access to a specific attachment's bytes.

    An attachment is linked (via `table_id`) to the table whose record cell
    references it, so we enforce `record:{action}` on THAT table, always against
    the CURRENT (caller's) app — never the owner. For a shared table linked into
    the caller's app this is exactly the consumer's own permission on the table;
    for an owned table it's the owner's. Legacy/unlinked attachments (table_id
    NULL) fall back to the app-wide check so they keep working.

    Reachability (does this app own or link the attachment's table?) is enforced
    by `get_accessible`; this function enforces WHAT the caller may do with it.
    """
    svc = AttachmentService(db)
    row = await svc.repo.get_accessible(attachment_id, app_id)
    if row is None:
        # Not reachable from this app — treat as absent (no cross-app probing).
        await _require(db, user_id, app_id, action)
        return
    perm = PermissionService(db)
    if row.table_id:
        # Authorize against the current app + the specific (possibly shared)
        # table. A consumer's role on the linked table governs here.
        if not await perm.check_permission(user_id, app_id, "record", action, row.table_id):
            raise ForbiddenError(f"You do not have '{action}' permission on this attachment")
        # Per-ROW enforcement: if we know the owning record, the caller must also
        # be able to SEE that row under their role's row-level-security filter —
        # the same filter the records query applies. Skipped when record_id is
        # unknown (legacy link) or the role has no row filter on this table.
        if row.record_id:
            rls_where = await perm.build_rls_where(user_id, app_id, row.table_id)
            if rls_where:
                from app.services.record_service import RecordService

                if not await RecordService(db).is_row_visible(
                    row.table_id, row.record_id, rls_where
                ):
                    raise ForbiddenError("You do not have access to this attachment")
        return
    # Unlinked: app-level fallback.
    if not await perm.check_permission(user_id, app_id, "record", action):
        raise ForbiddenError(f"You do not have '{action}' permission on records")


@router.post("/apps/{app_id}/files", response_model=AttachmentResponse, status_code=201, tags=["attachments"])
async def upload_file(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
    file: UploadFile,
    is_svg: Annotated[bool, Form()] = False,
) -> AttachmentResponse:
    await _require(db, current_user.id, app_id, "create")
    svc = AttachmentService(db)
    row = await svc.upload(app_id, current_user.id, file, is_svg=is_svg)
    await db.commit()
    resolved = await svc.get_url(app_id, row.id)
    return AttachmentResponse(
        id=row.id, ref=make_blob_ref(row.id), filename=row.filename,
        content_type=row.content_type, size=row.size, is_svg=row.is_svg, url=resolved.url,
    )


@router.get("/apps/{app_id}/files/{attachment_id}/url", response_model=AttachmentUrlResponse, tags=["attachments"])
async def get_file_url(
    app_id: str,
    attachment_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
) -> AttachmentUrlResponse:
    await _require_for_attachment(db, current_user.id, app_id, attachment_id, "view")
    resolved = await AttachmentService(db).get_url(app_id, attachment_id)
    return AttachmentUrlResponse(
        url=resolved.url, filename=resolved.filename,
        content_type=resolved.content_type, expires_in=resolved.expires_in,
    )


@router.get("/apps/{app_id}/files/{attachment_id}/content", tags=["attachments"])
async def get_file_content(
    app_id: str,
    attachment_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
) -> Response:
    await _require_for_attachment(db, current_user.id, app_id, attachment_id, "view")
    data, content_type, filename = await AttachmentService(db).get_content(app_id, attachment_id)
    return Response(
        content=data,
        media_type=content_type,
        headers={
            "Content-Disposition": f'inline; filename="{filename}"',
            # Never let the browser sniff its way to text/html on this
            # authenticated, inline-served endpoint.
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.delete("/apps/{app_id}/files/{attachment_id}", status_code=204, tags=["attachments"])
async def delete_file(
    app_id: str,
    attachment_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
) -> None:
    await _require_for_attachment(db, current_user.id, app_id, attachment_id, "edit")
    await AttachmentService(db).delete(app_id, attachment_id)
    await db.commit()
