"""Knowledge Base management — per-app RAG document collections.

CRUD over knowledge bases + their documents (paste text / upload file),
plus a dev retrieval playground. All routes are app-scoped and permission-gated
on the `knowledge_base` resource type.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.config import settings
from app.core.errors import ForbiddenError, NotFoundError, ValidationError
from app.models.app_membership import AppMembership
from app.db.routing import data_db_for_app
from app.models.kb_document import KbDocument
from app.models.user import User
from app.schemas.attachment import AttachmentUrlResponse
from app.schemas.knowledge_base import (
    AddTextRequest,
    KbDocumentResponse,
    KbSearchRequest,
    KbSearchResult,
    KnowledgeBaseCreate,
    KnowledgeBaseResponse,
)
from app.services.attachment_service import AttachmentService
from app.services.document_template_service import PURPOSE_TEMPLATES, DocumentTemplateService
from app.services.kb_ingestion_service import KbIngestionService
from app.services.knowledge_base_service import KnowledgeBaseService
from app.services.permission_service import PermissionService

router = APIRouter()

_MAX_UPLOAD = 50 * 1024 * 1024  # 50 MB


async def _require(perm: PermissionService, user_id: str, app_id: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, "knowledge_base", action):
        raise ForbiddenError(f"You do not have '{action}' permission on 'knowledge_base'")


@router.get("/apps/{app_id}/knowledge-bases", response_model=list[KnowledgeBaseResponse], tags=["knowledge-bases"])
async def list_knowledge_bases(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
):
    await _require(PermissionService(db), current_user.id, app_id, "view")
    rows = await KnowledgeBaseService(db).list_for_app(app_id)
    return [KnowledgeBaseResponse(**r) for r in rows]


@router.post("/apps/{app_id}/knowledge-bases", response_model=KnowledgeBaseResponse, status_code=201, tags=["knowledge-bases"])
async def create_knowledge_base(
    app_id: str,
    data: KnowledgeBaseCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "create")
    kb = await KnowledgeBaseService(db).create(app_id, data, current_user.id)
    return KnowledgeBaseResponse(**{c.name: getattr(kb, c.name) for c in kb.__table__.columns}, document_count=0)


@router.get("/apps/{app_id}/knowledge-bases/{kb_id}", response_model=KnowledgeBaseResponse, tags=["knowledge-bases"])
async def get_knowledge_base(
    app_id: str,
    kb_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
):
    await _require(PermissionService(db), current_user.id, app_id, "view")
    svc = KnowledgeBaseService(db)
    kb = await svc.get(app_id, kb_id)
    docs = await svc.list_documents(app_id, kb_id)
    return KnowledgeBaseResponse(**{c.name: getattr(kb, c.name) for c in kb.__table__.columns}, document_count=len(docs))


@router.delete("/apps/{app_id}/knowledge-bases/{kb_id}", status_code=204, tags=["knowledge-bases"])
async def delete_knowledge_base(
    app_id: str,
    kb_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "delete")
    await KnowledgeBaseService(db).delete(app_id, kb_id)


@router.get("/apps/{app_id}/knowledge-bases/{kb_id}/documents", response_model=list[KbDocumentResponse], tags=["knowledge-bases"])
async def list_documents(
    app_id: str,
    kb_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
):
    await _require(PermissionService(db), current_user.id, app_id, "view")
    docs = await KnowledgeBaseService(db).list_documents(app_id, kb_id)
    return [KbDocumentResponse.model_validate(d) for d in docs]


@router.post("/apps/{app_id}/knowledge-bases/{kb_id}/documents/text", response_model=KbDocumentResponse, status_code=201, tags=["knowledge-bases"])
async def add_text_document(
    app_id: str,
    kb_id: str,
    data: AddTextRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    doc = await KbIngestionService(db).add_text_document(
        app_id=app_id, kb_id=kb_id, title=data.title, body=data.body, actor_id=current_user.id,
    )
    return KbDocumentResponse.model_validate(doc)


@router.post("/apps/{app_id}/knowledge-bases/{kb_id}/documents/file", response_model=KbDocumentResponse, status_code=201, tags=["knowledge-bases"])
async def add_file_document(
    app_id: str,
    kb_id: str,
    file: UploadFile,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    raw = await file.read()
    kb = await KnowledgeBaseService(db).get(app_id, kb_id)
    if kb.purpose == PURPOSE_TEMPLATES:
        # Template bank: docx-validated (15MB cap inside the validator), stored
        # ready with zero chunks — never chunked/embedded. Keeps the KB detail
        # page's upload consistent with POST /apps/{app_id}/document-templates.
        doc = await DocumentTemplateService(db).upload_template(
            app_id, filename=file.filename or "template.docx",
            mime=file.content_type, raw_bytes=raw, actor_id=current_user.id,
        )
        return KbDocumentResponse.model_validate(doc)
    if len(raw) > _MAX_UPLOAD:
        raise ValidationError("File too large (max 50 MB).")
    doc = await KbIngestionService(db).add_file_document(
        app_id=app_id, kb_id=kb_id, filename=file.filename or "upload",
        mime=file.content_type, raw_bytes=raw, actor_id=current_user.id,
    )
    return KbDocumentResponse.model_validate(doc)


@router.delete("/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}", status_code=204, tags=["knowledge-bases"])
async def delete_document(
    app_id: str,
    kb_id: str,
    doc_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    await KnowledgeBaseService(db).delete_document(app_id, kb_id, doc_id)


@router.post("/apps/{app_id}/knowledge-bases/{kb_id}/reindex-pending", tags=["knowledge-bases"])
async def reindex_pending_documents(
    app_id: str,
    kb_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> dict:
    """Embed every document in this KB that isn't searchable yet (pending or
    failed) — e.g. after an import or a promotion — with this app's own
    embeddings settings."""
    from app.services.kb_ingestion_service import KbIngestionService
    return await KbIngestionService(db).reindex_pending(app_id=app_id, kb_id=kb_id)


@router.post("/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/reindex", response_model=KbDocumentResponse, tags=["knowledge-bases"])
async def reindex_document(
    app_id: str,
    kb_id: str,
    doc_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    doc = await KbIngestionService(db).reindex(app_id=app_id, document_id=doc_id, kb_id=kb_id)
    return KbDocumentResponse.model_validate(doc)


@router.get("/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/chunks/export", tags=["knowledge-bases"])
async def export_document_chunks(
    app_id: str,
    kb_id: str,
    doc_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
) -> Response:
    """Download every chunk of a document (text + docling metadata) as JSON."""
    await _require(PermissionService(db), current_user.id, app_id, "view")
    doc, chunks = await KnowledgeBaseService(db).get_document_chunks(app_id, kb_id, doc_id)
    payload = {
        "document_id": doc.id,
        "knowledge_base_id": doc.knowledge_base_id,
        "title": doc.title,
        "source_filename": doc.source_filename,
        "chunking": doc.chunking,
        "chunk_count": len(chunks),
        "exported_at": datetime.utcnow().isoformat() + "Z",
        "chunks": chunks,
    }
    return Response(
        content=json.dumps(payload, indent=2, default=str),
        media_type="application/json",
        headers={"Content-Disposition": f'attachment; filename="kb-doc-{doc.id[:8]}-chunks.json"'},
    )


@router.get("/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/file/url", response_model=AttachmentUrlResponse, tags=["knowledge-bases"])
async def get_document_file_url(
    app_id: str,
    kb_id: str,
    doc_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
) -> AttachmentUrlResponse:
    """Short-lived display URL for a KB document's original file, so the UI
    can preview it exactly like a table attachment (FilePreviewModal).

    KB-scoped like the /file endpoint: knowledge_base:view governs, record RLS
    deliberately does NOT (the attachments /files/{id}/url route would enforce
    table+row security on workflow-linked originals). The proxy fallback
    therefore points at the KB-scoped /file endpoint, not the record one.
    """
    await _require(PermissionService(db), current_user.id, app_id, "view")
    await KnowledgeBaseService(db).get(app_id, kb_id)
    # `kb_documents` lives on the org's shard (migration d002).
    doc = await (await data_db_for_app(db, app_id)).get(KbDocument, doc_id)
    if not doc or doc.knowledge_base_id != kb_id:
        raise NotFoundError("Document not found")
    if not doc.source_attachment_id:
        raise NotFoundError("No original file is stored for this document")
    resolved = await AttachmentService(db).get_url(app_id, doc.source_attachment_id)
    url = resolved.url
    if resolved.expires_in == 0:
        # No SAS capability → swap the record-gated proxy for the KB-scoped one.
        url = f"{settings.BACKEND_URL}/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/file"
    return AttachmentUrlResponse(
        url=url, filename=resolved.filename,
        content_type=resolved.content_type, expires_in=resolved.expires_in,
    )


@router.get("/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/file", tags=["knowledge-bases"])
async def download_document_file(
    app_id: str,
    kb_id: str,
    doc_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
) -> Response:
    """Download the original uploaded file behind a KB document.

    KB-scoped on purpose: record-level RLS is NOT applied here (the extracted
    text is already visible to anyone who can view the KB), only app membership
    + knowledge_base:view. 404 when no original was persisted.
    """
    await _require(PermissionService(db), current_user.id, app_id, "view")
    svc = KnowledgeBaseService(db)
    await svc.get(app_id, kb_id)
    # `kb_documents` lives on the org's shard (migration d002).
    doc = await (await data_db_for_app(db, app_id)).get(KbDocument, doc_id)
    if not doc or doc.knowledge_base_id != kb_id:
        raise NotFoundError("Document not found")
    if not doc.source_attachment_id:
        raise NotFoundError("No original file is stored for this document")
    # Attachment row gone → NotFoundError; blob backend gone → 409
    # BLOB_NOT_CONFIGURED. Both already typed inside get_content.
    data, content_type, filename = await AttachmentService(db).get_content(app_id, doc.source_attachment_id)
    return Response(
        content=data,
        media_type=content_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/apps/{app_id}/knowledge-bases/{kb_id}/search", response_model=list[KbSearchResult], tags=["knowledge-bases"])
async def search_knowledge_base(
    app_id: str,
    kb_id: str,
    data: KbSearchRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
):
    """Retrieval playground — same path the agent tool uses, scoped to one KB."""
    await _require(PermissionService(db), current_user.id, app_id, "run")
    results = await KnowledgeBaseService(db).search(app_id, data.query, kb_ids=[kb_id], top_k=data.top_k)
    return [KbSearchResult(**r) for r in results]
