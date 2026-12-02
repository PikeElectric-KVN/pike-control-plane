"""Knowledge Base CRUD + retrieval.

`search()` is the single retrieval path, reused by both the dev playground route
and the `ai_builder.search_knowledge_base` system tool. It always hard-filters
by `app_id` for tenant isolation.

Two planes, two sessions. `knowledge_bases` is configuration and stays in the
control database; `kb_documents` and `kb_chunks` grow with what the app ingests
and live on the org's shard (migration d002). Every statement naming those two
models goes through `self._data(app_id)` — `self.db` cannot answer for them and
raises `UndefinedTable` if asked.
"""
from __future__ import annotations

import json

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import NotFoundError, PikeException
from app.core.logger import get_logger
from app.models.app import App
from app.models.kb_chunk import KbChunk
from app.models.kb_document import KbDocument
from app.models.knowledge_base import KnowledgeBase
from app.schemas.knowledge_base import KnowledgeBaseCreate
from app.services.embedding_service import EmbeddingService

logger = get_logger(__name__)


class KnowledgeBaseService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def _data(self, app_id: str) -> AsyncSession:
        """The org's data session, for `kb_documents` / `kb_chunks`.

        Memoized on `self.db` by `data_db_for_app`, so every call here returns
        the same session and one transaction covers the whole request.
        """
        from app.db.routing import data_db_for_app

        return await data_db_for_app(self.db, app_id)

    async def create(self, app_id: str, data: KnowledgeBaseCreate, actor_id: str | None) -> KnowledgeBase:
        app = await self.db.get(App, app_id)
        if not app:
            raise NotFoundError("App not found")
        kb = KnowledgeBase(
            app_id=app_id, org_id=app.org_id, name=data.name, description=data.description,
            created_by_user_id=actor_id,
        )
        self.db.add(kb)
        await self.db.flush()
        return kb

    async def list_for_app(self, app_id: str) -> list[dict]:
        kbs = (await self.db.execute(
            select(KnowledgeBase).where(KnowledgeBase.app_id == app_id).order_by(KnowledgeBase.created_at)
        )).scalars().all()
        # document counts per KB
        counts = dict((await (await self._data(app_id)).execute(
            select(KbDocument.knowledge_base_id, func.count())
            .where(KbDocument.app_id == app_id)
            .group_by(KbDocument.knowledge_base_id)
        )).all())
        out = []
        for kb in kbs:
            d = {c.name: getattr(kb, c.name) for c in KnowledgeBase.__table__.columns}
            d["document_count"] = int(counts.get(kb.id, 0))
            out.append(d)
        return out

    async def get(self, app_id: str, kb_id: str) -> KnowledgeBase:
        kb = await self.db.get(KnowledgeBase, kb_id)
        if not kb or kb.app_id != app_id:
            raise NotFoundError("Knowledge base not found")
        return kb

    async def delete(self, app_id: str, kb_id: str) -> None:
        kb = await self.get(app_id, kb_id)
        # Capture the docs' byte stores before the cascade wipes the pointers.
        # set(): prechunked docs can share an attachment — clean each once.
        attachment_ids = set((await (await self._data(app_id)).execute(
            select(KbDocument.source_attachment_id).where(
                KbDocument.knowledge_base_id == kb_id,
                KbDocument.source_attachment_id.is_not(None),
            )
        )).scalars().all())
        if kb.purpose == "templates":
            # Same 409 the per-document delete enforces — deleting the whole
            # bank must not destroy templates that workflow steps still use.
            for attachment_id in attachment_ids:
                await self._require_template_unused(app_id, attachment_id)
        # The cascade into documents and chunks is gone — they are on the
        # org's shard (migration d002) and Postgres cannot reach them from
        # here. Scheduled, not deleted inline: the sweep runs after the control
        # transaction commits, so a failure leaks rows on the shard instead of
        # destroying the documents of a KB whose delete then rolled back.
        from app.services.data_plane_sweeper import DataPlaneSweeper

        await DataPlaneSweeper(self.db).schedule_kb(kb.org_id, kb_id)
        await self.db.delete(kb)
        await self.db.flush()
        for attachment_id in attachment_ids:
            # The documents are still on the shard at this point — the sweep
            # has not run yet — so the shared-attachment check below has to be
            # told to ignore the ones that are already condemned.
            await self._cleanup_owned_attachment(app_id, attachment_id, excluding_kb_id=kb_id)

    async def list_documents(self, app_id: str, kb_id: str) -> list[KbDocument]:
        await self.get(app_id, kb_id)
        return list((await (await self._data(app_id)).execute(
            select(KbDocument).where(KbDocument.knowledge_base_id == kb_id).order_by(KbDocument.created_at.desc())
        )).scalars().all())

    async def delete_document(self, app_id: str, kb_id: str, doc_id: str) -> None:
        kb = await self.get(app_id, kb_id)
        data = await self._data(app_id)
        doc = await data.get(KbDocument, doc_id)
        if not doc or doc.knowledge_base_id != kb_id:
            raise NotFoundError("Document not found")
        attachment_id = doc.source_attachment_id
        if kb.purpose == "templates" and attachment_id:
            await self._require_template_unused(app_id, attachment_id)
        # Deleted inline rather than swept: this row IS the request, there is
        # no control-plane cascade being replaced, and `_cleanup_owned_attachment`
        # below needs the deletion to be visible. `kb_chunks.document_id` still
        # cascades — both ends are on the shard.
        await data.delete(doc)
        await data.flush()
        await self._cleanup_owned_attachment(app_id, attachment_id)

    async def _require_template_unused(self, app_id: str, attachment_id: str) -> None:
        """409 when a generate_document step still references this template —
        deleting it would make those workflows fail at run time."""
        rows = (await self.db.execute(
            text(
                "SELECT DISTINCT w.name FROM workflow_steps s "
                "JOIN workflows w ON w.id = s.workflow_id "
                "WHERE w.app_id = :app_id AND s.action_type = 'generate_document' "
                "AND CAST(s.action_config AS TEXT) LIKE :pat"
            ),
            {"app_id": app_id, "pat": f"%{attachment_id}%"},
        )).scalars().all()
        if rows:
            names = ", ".join(sorted(rows))
            raise PikeException(
                code="TEMPLATE_IN_USE",
                message=f"This template is used by workflow(s): {names}. "
                        "Update those steps before deleting it.",
                status_code=409,
            )

    async def _cleanup_owned_attachment(
        self, app_id: str, attachment_id: str | None, *, excluding_kb_id: str | None = None,
    ) -> None:
        """Delete a doc's source attachment (row + queued blob delete) when the
        doc owned it. Unlinked attachments (table_id/record_id both NULL) exist
        purely as the doc's byte store — KB uploads and template-bank uploads
        create them that way. Linked attachments belong to a record cell (the
        prechunked path links, never copies) and must survive the doc."""
        if not attachment_id:
            return
        # Through the repo, not `self.db.get`: `attachments` is on the app's
        # shard. `get_for_app` is exactly this app-ownership check, routed.
        from app.repositories.attachment_repo import AttachmentRepository

        row = await AttachmentRepository(self.db).get_for_app(attachment_id, app_id)
        if not row or row.table_id or row.record_id:
            return
        # Prechunked docs can share one unlinked attachment. A surviving
        # reference means another document still owns these bytes — leave them
        # alone. `delete_document` flushes its doc first so it is already gone;
        # `delete` cannot, because its documents are swept after commit, so it
        # names the KB to discount instead.
        stmt = (
            select(KbDocument.id)
            .where(KbDocument.source_attachment_id == attachment_id)
            .limit(1)
        )
        if excluding_kb_id is not None:
            stmt = stmt.where(KbDocument.knowledge_base_id != excluding_kb_id)
        still_used = (await (await self._data(app_id)).execute(stmt)).first()
        if still_used:
            return
        from app.services.attachment_service import AttachmentService

        # DB-only now (outbox insert + row delete) — a failure here is a real
        # DB error and must roll back the whole delete, not half-succeed.
        await AttachmentService(self.db).delete(app_id, attachment_id)

    async def search(self, app_id: str, query: str, kb_ids: list[str] | None = None, top_k: int = 5) -> list[dict]:
        """Cosine ANN search over chunk embeddings, hard-scoped to `app_id`.
        `kb_ids` (optional) narrows within the app. Returns dicts with content,
        score, source_title, document_id, knowledge_base_id."""
        qvec = await EmbeddingService(self.db).embed_query(app_id, query)
        if not qvec:
            return []
        # pgvector asyncpg codec encodes a Python float list into the vector type.
        params: dict = {"app": app_id, "qvec": [float(x) for x in qvec], "k": top_k}
        kb_filter = ""
        if kb_ids:
            params["kbs"] = kb_ids
            kb_filter = "AND c.knowledge_base_id = ANY(:kbs)"
        # Both sides of this join are Tier B, so the whole statement routes to
        # the shard as one — no stitching needed.
        rows = (await (await self._data(app_id)).execute(
            text(
                "SELECT c.content, d.title AS source_title, d.id AS document_id, "
                "c.knowledge_base_id, c.metadata_json, c.chunk_index, "
                "1 - (c.embedding <=> :qvec) AS score "
                "FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id "
                f"WHERE c.app_id = :app {kb_filter} "
                "ORDER BY c.embedding <=> :qvec LIMIT :k"
            ),
            params,
        )).all()
        return [
            {
                "content": r.content, "score": float(r.score),
                "source_title": r.source_title, "document_id": r.document_id,
                "knowledge_base_id": r.knowledge_base_id,
                "chunk_index": int(r.chunk_index or 0),
                "metadata": _coerce_json(r.metadata_json),
            }
            for r in rows
        ]

    async def get_document_chunks(self, app_id: str, kb_id: str, doc_id: str) -> tuple[KbDocument, list[dict]]:
        """A document's chunks in order, for export. Never selects `embedding`
        (large, and the asyncpg codec isn't guaranteed on this session)."""
        await self.get(app_id, kb_id)
        data = await self._data(app_id)
        doc = await data.get(KbDocument, doc_id)
        if not doc or doc.knowledge_base_id != kb_id:
            raise NotFoundError("Document not found")
        rows = (await data.execute(
            select(KbChunk.chunk_index, KbChunk.content, KbChunk.embed_text, KbChunk.metadata_json)
            .where(KbChunk.document_id == doc_id)
            .order_by(KbChunk.chunk_index)
        )).all()
        return doc, [
            {
                "chunk_index": r.chunk_index, "content": r.content,
                "embed_text": r.embed_text, "metadata": _coerce_json(r.metadata_json),
            }
            for r in rows
        ]


def _coerce_json(value) -> dict | None:
    """The raw text() search query bypasses ORM result processors, so asyncpg
    may hand the JSON column back as a str. Normalize to dict|None."""
    if value is None or isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, dict) else None
    except (TypeError, ValueError):
        return None
