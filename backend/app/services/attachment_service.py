"""Upload/serve/delete blob-backed attachments.

Bytes live in blob storage (Azure); the DB keeps an `attachments` metadata row
and the record cell holds `pikeblob:{id}`. Display uses a short-lived SAS URL
(browser → Azure directly) with an authenticated proxy-stream fallback.
"""
from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

from fastapi import UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.errors import NotFoundError, PikeException
from app.db.routing import data_db_for_app
from app.models.attachment import Attachment
from app.repositories.attachment_repo import AttachmentRepository
from app.services.blob_cleanup_service import enqueue_blob_deletion
from app.services.storage.factory import get_storage_backend
from app.services.storage.refs import make_blob_ref

# Generous cap (matches the frontend SVG limit); per-type limits enforced client-side.
MAX_ATTACHMENT_BYTES = 50 * 1024 * 1024
_ALLOWED_PREFIXES = ("image/",)
# Exact matches only for non-image types. Deliberately NOT a "text/" prefix —
# that would admit text/html, an XSS surface on the authenticated proxy that
# serves bytes inline — and no application/octet-stream.
_ALLOWED_EXACT = {
    "application/pdf",
    "image/svg+xml",
    "text/plain",
    "text/csv",
    "text/markdown",
    "text/tab-separated-values",
    "application/json",
    "application/msword",
    "application/vnd.ms-excel",
    "application/vnd.ms-powerpoint",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def _sanitize_filename(name: str) -> str:
    name = (name or "file").replace("\\", "/").split("/")[-1]
    name = re.sub(r"[^A-Za-z0-9._-]", "_", name).strip("._") or "file"
    return name[:200]


@dataclass
class ResolvedUrl:
    url: str
    filename: str
    content_type: str
    expires_in: int


class AttachmentService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = AttachmentRepository(db)

    def _proxy_url(self, app_id: str, attachment_id: str) -> str:
        return f"{settings.BACKEND_URL}/api/v1/apps/{app_id}/files/{attachment_id}/content"

    async def upload(self, app_id: str, user_id: str | None, file: UploadFile, *, is_svg: bool = False) -> Attachment:
        backend = await get_storage_backend(self.db, app_id)
        if backend is None:
            raise PikeException(
                code="BLOB_NOT_CONFIGURED",
                message="Azure Blob storage is not configured for this app.",
                status_code=409,
            )
        data = await file.read()
        if len(data) > MAX_ATTACHMENT_BYTES:
            raise PikeException(code="FILE_TOO_LARGE", message="File exceeds the size limit.", status_code=413)
        if not data:
            raise PikeException(code="EMPTY_FILE", message="Empty file.", status_code=400)

        content_type = (file.content_type or "application/octet-stream").split(";")[0].strip()
        if is_svg:
            content_type = "image/svg+xml"
        if content_type not in _ALLOWED_EXACT and not content_type.startswith(_ALLOWED_PREFIXES):
            raise PikeException(
                code="UNSUPPORTED_TYPE",
                message=f"Unsupported attachment type: {content_type}",
                status_code=415,
            )

        attachment_id = str(uuid.uuid4())
        filename = _sanitize_filename(file.filename or ("image.svg" if is_svg else "file"))
        blob_key = f"apps/{app_id}/{attachment_id}/{filename}"
        await backend.upload(blob_key, data, content_type)

        return await self.repo.create(
            id=attachment_id,
            app_id=app_id,
            blob_key=blob_key,
            filename=filename,
            content_type=content_type,
            size=len(data),
            is_svg=is_svg or content_type == "image/svg+xml",
            created_by=user_id,
        )

    async def _get_or_404(self, app_id: str, attachment_id: str) -> Attachment:
        # Accessible if the current app stored the file OR links its (shared)
        # table. The blob itself lives in the STORING app's container, so byte
        # ops below resolve the backend from `row.app_id`, not the caller's app.
        row = await self.repo.get_accessible(attachment_id, app_id)
        if not row:
            raise NotFoundError("Attachment not found")
        return row

    async def get_url(self, app_id: str, attachment_id: str, *, ttl: int | None = None) -> ResolvedUrl:
        row = await self._get_or_404(app_id, attachment_id)
        ttl = ttl or settings.ATTACHMENT_SAS_TTL_SECONDS
        # Blob lives in the storing app's container — sign against that app.
        backend = await get_storage_backend(self.db, row.app_id)
        signed = None
        if backend is not None:
            signed = backend.signed_url(
                row.blob_key, ttl_seconds=ttl,
                content_type=row.content_type, filename=row.filename,
            )
        if signed:
            return ResolvedUrl(url=signed, filename=row.filename, content_type=row.content_type, expires_in=ttl)
        # Proxy fallback (no expiry; auth enforced on the content endpoint). The
        # proxy URL uses the CALLER's app so the caller's access is re-checked.
        return ResolvedUrl(
            url=self._proxy_url(app_id, attachment_id),
            filename=row.filename, content_type=row.content_type, expires_in=0,
        )

    async def get_content(self, app_id: str, attachment_id: str) -> tuple[bytes, str, str]:
        row = await self._get_or_404(app_id, attachment_id)
        backend = await get_storage_backend(self.db, row.app_id)
        if backend is None:
            raise PikeException(code="BLOB_NOT_CONFIGURED", message="Blob storage unavailable.", status_code=409)
        data = await backend.download(row.blob_key)
        return data, row.content_type, row.filename

    async def delete(self, app_id: str, attachment_id: str) -> None:
        row = await self._get_or_404(app_id, attachment_id)
        # Never touch Azure here — the row delete is uncommitted, so the blob
        # is queued in the same transaction and swept after commit. An enqueue
        # failure must propagate so row + queue entry roll back together. That
        # only holds if both land on the SAME session, hence the storing app's
        # shard for the queue row and `control_db` for the integration lookup.
        data_session = await data_db_for_app(self.db, row.app_id)
        await enqueue_blob_deletion(
            data_session, app_id=row.app_id, blob_key=row.blob_key, control_db=self.db
        )
        await self.repo.delete(row)
