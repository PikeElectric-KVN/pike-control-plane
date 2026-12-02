"""Document template bank — the app's 'templates' knowledge base.

Templates are .docx files consumed by the generate_document workflow action.
They live in a dedicated KB (purpose='templates', at most one per app via a
partial unique index) as ordinary kb_documents whose bytes sit in the generic
attachments store — the action references them by `pikeblob:{attachment_id}`,
exactly like a directly-uploaded template.

Template docs deliberately skip chunking/embedding (status='ready',
chunk_count=0): generate_document works without any AI configuration, and a
Jinja-placeholder Word file has no RAG value. `chunking='external'` makes a
stray reindex click a safe no-op (re-embed of zero chunks).
"""
from __future__ import annotations

import uuid

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, PikeException, ValidationError
from app.core.logger import get_logger
from app.models.app import App
from app.models.kb_document import KbDocument
from app.models.knowledge_base import KnowledgeBase
from app.repositories.attachment_repo import AttachmentRepository
from app.services.docx_template import DOCX_MIME, validate_docx_template
from app.services.kb_ingestion_service import MAX_TEXT_CHARS, _extract_text
from app.services.storage.refs import make_blob_ref

logger = get_logger(__name__)

PURPOSE_TEMPLATES = "templates"
TEMPLATES_KB_NAME = "Templates"
TEMPLATES_KB_DESCRIPTION = (
    "Document templates used by Generate Document workflow steps."
)


class DocumentTemplateService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_templates_kb(self, app_id: str) -> KnowledgeBase | None:
        return (await self.db.execute(
            select(KnowledgeBase).where(
                KnowledgeBase.app_id == app_id,
                KnowledgeBase.purpose == PURPOSE_TEMPLATES,
            )
        )).scalar_one_or_none()

    async def get_or_create_templates_kb(self, app_id: str, actor_id: str | None) -> KnowledgeBase:
        kb = await self.get_templates_kb(app_id)
        if kb:
            return kb
        app = await self.db.get(App, app_id)
        if not app:
            raise NotFoundError("App not found")
        kb = KnowledgeBase(
            app_id=app_id, org_id=app.org_id,
            name=TEMPLATES_KB_NAME, description=TEMPLATES_KB_DESCRIPTION,
            purpose=PURPOSE_TEMPLATES, created_by_user_id=actor_id,
        )
        self.db.add(kb)
        try:
            await self.db.flush()
        except IntegrityError:
            # Concurrent first-upload: the partial unique index (migration 172)
            # let exactly one creator win — roll back and adopt theirs.
            await self.db.rollback()
            kb = await self.get_templates_kb(app_id)
            if kb is None:
                raise
        return kb

    async def list_templates(self, app_id: str) -> list[dict]:
        """Usable templates only: must have retained bytes and be a .docx."""
        kb = await self.get_templates_kb(app_id)
        if not kb:
            return []
        from app.db.routing import data_db_for_app

        docs = (await (await data_db_for_app(self.db, app_id)).execute(
            select(KbDocument).where(
                KbDocument.knowledge_base_id == kb.id,
                KbDocument.source_attachment_id.is_not(None),
                or_(
                    KbDocument.source_filename.ilike("%.docx"),
                    KbDocument.mime_type == DOCX_MIME,
                ),
            ).order_by(KbDocument.created_at.desc())
        )).scalars().all()
        return [
            {
                "id": d.id,
                "title": d.title,
                "filename": d.source_filename,
                "ref": make_blob_ref(d.source_attachment_id),
                "attachment_id": d.source_attachment_id,
                "created_at": d.created_at,
            }
            for d in docs
        ]

    async def upload_template(
        self, app_id: str, *, filename: str, mime: str | None, raw_bytes: bytes, actor_id: str | None,
    ) -> KbDocument:
        # Call-time imports (matching kb_ingestion._persist_original) so test
        # fixtures that monkeypatch factory.get_storage_backend take effect.
        from app.services.attachment_service import _sanitize_filename
        from app.services.storage.factory import get_storage_backend

        try:
            validate_docx_template(raw_bytes, content_type=mime, filename=filename)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

        kb = await self.get_or_create_templates_kb(app_id, actor_id)

        # Strict persist — unlike kb_ingestion._persist_original's best-effort
        # archiving, a template whose bytes can't be fetched back is useless.
        backend = await get_storage_backend(self.db, app_id)
        if backend is None:
            raise PikeException(
                code="BLOB_NOT_CONFIGURED",
                message="Blob storage is not configured for this app — cannot store the template.",
                status_code=409,
            )
        safe_name = _sanitize_filename((filename or "template.docx").replace("\\", "_").replace("/", "_"))
        if not safe_name.lower().endswith(".docx"):
            safe_name = f"{safe_name}.docx"
        attachment_id = str(uuid.uuid4())
        blob_key = f"apps/{app_id}/{attachment_id}/{safe_name}"
        await backend.upload(blob_key, raw_bytes, DOCX_MIME)
        await AttachmentRepository(self.db).create(
            id=attachment_id,
            app_id=app_id,
            blob_key=blob_key,
            filename=safe_name,
            content_type=DOCX_MIME,
            size=len(raw_bytes),
            is_svg=False,
            created_by=actor_id,
        )

        raw_text = ""
        try:
            raw_text = _extract_text(safe_name, DOCX_MIME, raw_bytes)
        except Exception:  # noqa: BLE001 — text is a nice-to-have for templates
            logger.warning("template_text_extract_failed", app_id=app_id, filename=safe_name)

        doc = KbDocument(
            knowledge_base_id=kb.id,
            app_id=app_id,
            title=safe_name[:512],
            source_type="file",
            source_filename=safe_name,
            mime_type=DOCX_MIME,
            raw_text=raw_text[:MAX_TEXT_CHARS],
            status="ready",
            char_count=len(raw_text),
            chunk_count=0,
            chunking="external",
            source_attachment_id=attachment_id,
            created_by_user_id=actor_id,
        )
        # The template row goes to the shard with every other kb_document;
        # the attachment it points at is already there (Tier A), so the
        # `source_attachment_id` FK is satisfied within one database.
        from app.db.routing import data_db_for_app

        data = await data_db_for_app(self.db, app_id)
        data.add(doc)
        await data.flush()
        return doc
