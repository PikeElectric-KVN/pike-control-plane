"""Document template bank — .docx templates for generate_document steps.

Thin endpoints over the app's 'templates' knowledge base (auto-created on
first upload, never on GET). Permission gates differ from the KB routes on
purpose:

- list  → knowledge_base:view (Viewer+), so custom pages can always populate
  a template picker.
- upload → record:create + app membership (mirrors POST /apps/{app_id}/files),
  NOT knowledge_base:edit / config access — the explicit requirement is that
  portal Contributors can add templates from a custom page. Content risk is
  bounded: uploads are validated as safely-sized .docx here, and rendering
  happens in a sandboxed autoescaping Jinja environment.

Deleting a template stays a KB-admin operation via the existing KB document
delete route.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, UploadFile

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_member
from app.core.errors import ForbiddenError
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.document_template import DocumentTemplateResponse
from app.services.document_template_service import DocumentTemplateService
from app.services.permission_service import PermissionService
from app.services.storage.refs import make_blob_ref

router = APIRouter()


@router.get("/apps/{app_id}/document-templates", response_model=list[DocumentTemplateResponse], tags=["document-templates"])
async def list_document_templates(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
):
    if not await PermissionService(db).check_permission(current_user.id, app_id, "knowledge_base", "view"):
        raise ForbiddenError("You do not have 'view' permission on 'knowledge_base'")
    rows = await DocumentTemplateService(db).list_templates(app_id)
    return [DocumentTemplateResponse(**r) for r in rows]


@router.post("/apps/{app_id}/document-templates", response_model=DocumentTemplateResponse, status_code=201, tags=["document-templates"])
async def upload_document_template(
    app_id: str,
    file: UploadFile,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _m: Annotated[AppMembership, Depends(require_app_member)],
):
    if not await PermissionService(db).check_permission(current_user.id, app_id, "record", "create"):
        raise ForbiddenError("You do not have 'create' permission on records")
    raw = await file.read()
    doc = await DocumentTemplateService(db).upload_template(
        app_id, filename=file.filename or "template.docx",
        mime=file.content_type, raw_bytes=raw, actor_id=current_user.id,
    )
    return DocumentTemplateResponse(
        id=doc.id, title=doc.title, filename=doc.source_filename,
        ref=make_blob_ref(doc.source_attachment_id), attachment_id=doc.source_attachment_id,
        created_at=doc.created_at,
    )
