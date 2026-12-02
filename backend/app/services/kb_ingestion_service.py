"""Knowledge Base ingestion — extract text, chunk, embed, store.

MVP runs synchronously inside the request. The kb_documents.status column
(pending/processing/ready/failed) means a background worker can be dropped in
later without changing the data model. Chunk embeddings are written via raw SQL
with a `::vector` cast so the write path doesn't depend on the asyncpg codec.
"""
from __future__ import annotations

import bisect
import io
import json
import re
import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import PikeException, ValidationError
from app.core.logger import get_logger
from app.models.kb_document import KbDocument
from app.models.knowledge_base import KnowledgeBase
from app.repositories.attachment_repo import AttachmentRepository
from app.services.attachment_parser import parse_spreadsheet
from app.services.docx_template import DOCX_MIME
from app.services.embedding_service import EmbeddingService

logger = get_logger(__name__)

MAX_TEXT_CHARS = 2_000_000   # ~2 MB extracted text
MAX_CHUNKS = 800


@dataclass
class PreChunk:
    """One caller-supplied chunk: display text, optional structural metadata
    (e.g. docling's chunk.meta dict), and the optional contextualized string
    that should be embedded instead of `text`."""

    text: str
    metadata: dict | None = None
    embed_text: str | None = None


# Tables must survive chunking whole — a split table is noise for both the
# embedding and the reading agent, and preserving them is why extraction pays
# for DI's markdown output. HTML <table> blocks come from DI; runs of two or
# more |-prefixed lines are GFM pipe tables.
_HTML_TABLE_RE = re.compile(r"<table\b.*?</table>", re.DOTALL | re.IGNORECASE)
_PIPE_TABLE_RE = re.compile(r"(?:^[ \t]*\|[^\n]*(?:\n|$)){2,}", re.MULTILINE)
# A chunk may grow to this multiple of chunk_size to keep a table whole;
# bigger tables split on row boundaries instead.
_TABLE_SWALLOW_FACTOR = 3


def _table_regions(body: str) -> list[tuple[int, int]]:
    """Sorted, merged `[start, end)` spans of the table blocks in `body`."""
    spans = [m.span() for m in _HTML_TABLE_RE.finditer(body)]
    spans += [m.span() for m in _PIPE_TABLE_RE.finditer(body)]
    if not spans:
        return []
    spans.sort()
    merged = [spans[0]]
    for r0, r1 in spans[1:]:
        if r0 <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], r1))
        else:
            merged.append((r0, r1))
    return merged


# Contextual embeddings for auto-chunked docs: the embedded string gets the
# document title and a markdown-heading breadcrumb prepended, so a chunk whose
# section identity lives only in a heading still matches section-level queries.
# The prefix applies ONLY to the embed input — `content` (what agents read),
# chunk boundaries, and page metadata are computed from the body untouched.
_HEADING_RE = re.compile(r"^(#{1,6}) (.+)$", re.MULTILINE)
_CRUMB_MAX = 300          # total breadcrumb budget
_CRUMB_SEGMENT_MAX = 120  # DI sometimes mislabels body sentences as headings
_TITLE_MAX = 150


def _heading_breadcrumbs(body: str) -> tuple[list[int], list[str]]:
    """Parallel sorted `(offsets, breadcrumbs)` for the ATX headings in `body`,
    ready for bisect lookup by chunk-start offset. A level-L heading pops stack
    entries at level ≥ L, so each breadcrumb reads "H1 > H2 > H3". Headings
    inside `_table_regions` spans are ignored (a line-initial `#` in an HTML
    table cell would poison every breadcrumb until the next real heading).
    Setext (underlined) headings are not recognized — DI emits ATX only."""
    regions = _table_regions(body)
    region_starts = [r[0] for r in regions]
    offsets: list[int] = []
    crumbs: list[str] = []
    stack: list[tuple[int, str]] = []
    for m in _HEADING_RE.finditer(body):
        i = bisect.bisect_right(region_starts, m.start()) - 1
        if i >= 0 and m.start() < regions[i][1]:
            continue
        heading = m.group(2).strip()[:_CRUMB_SEGMENT_MAX]
        if not heading:
            continue
        level = len(m.group(1))
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, heading))
        parts = [t for _, t in stack]
        crumb = " > ".join(parts)
        while len(crumb) > _CRUMB_MAX:
            # Keep the deepest (most specific) segments; terminates because a
            # single "… > segment" is well under _CRUMB_MAX.
            parts.pop(0)
            crumb = "… > " + " > ".join(parts)
        offsets.append(m.start())
        crumbs.append(crumb)
    return offsets, crumbs


def _crumb_for_offset(offsets: list[int], crumbs: list[str], pos: int) -> str | None:
    """The breadcrumb in effect at `pos`: the last heading at offset ≤ pos (a
    chunk starting exactly at a heading gets that heading), None before the
    first heading."""
    i = bisect.bisect_right(offsets, pos) - 1
    return crumbs[i] if i >= 0 else None


def _compose_embed_input(title: str | None, crumb: str | None, content: str) -> str | None:
    """The contextualized string to embed for a chunk, or None when nothing
    would be added — callers then embed `content` verbatim and leave
    kb_chunks.embed_text NULL (the column's "NULL = content embedded as-is"
    contract that _reembed_existing relies on). The "Untitled" sentinel
    (pasted text) is skipped: a constant meaningless prefix on every chunk
    only homogenizes embeddings."""
    title = (title or "").strip()
    if title == "Untitled":
        title = ""
    title = title[:_TITLE_MAX]
    prefix = " — ".join(p for p in (title, crumb) if p)
    if not prefix:
        return None
    return f"{prefix}\n\n{content}"


def _chunk_spans(body: str, size: int, overlap: int) -> list[tuple[str, int, int]]:
    """Character sliding window with overlap, preferring paragraph/sentence
    boundaries near the window end so chunks don't split mid-sentence, and
    keeping table blocks whole: a table the window can't hold is pushed to the
    next chunk, a chunk may grow to _TABLE_SWALLOW_FACTOR × size to contain
    one, and only tables beyond that split — on row boundaries. Returns
    `(piece, start, end)` with offsets into `body` (piece is the stripped
    window) so callers can map chunks to page positions."""
    if not (body or "").strip():
        return []
    size = max(size, 200)
    overlap = max(min(overlap, size // 2), 0)
    regions = _table_regions(body)
    region_starts = [r[0] for r in regions]

    def _region_at(pos: int) -> tuple[int, int] | None:
        """The table region `pos` falls strictly inside, if any."""
        i = bisect.bisect_right(region_starts, pos) - 1
        if i >= 0 and regions[i][0] < pos < regions[i][1]:
            return regions[i]
        return None

    spans: list[tuple[str, int, int]] = []
    start, n = 0, len(body)
    while start < n:
        end = min(start + size, n)
        if end < n:
            region = _region_at(end)
            if region and region[0] > start:
                end = region[0]                      # table doesn't fit — next chunk
            elif region and region[1] - start <= size * _TABLE_SWALLOW_FACTOR:
                end = min(region[1], n)              # grow to keep the table whole
            elif region:                             # oversized table: split on rows
                window = body[start:end]
                for sep in ("</tr>", "\n", " "):
                    idx = window.rfind(sep)
                    if idx > size * 0.5:
                        end = start + idx + len(sep)
                        break
            else:
                window = body[start:end]
                for sep in ("\n\n", "\n", ". ", " "):
                    idx = window.rfind(sep)
                    if idx > size * 0.5:
                        cand = start + idx + len(sep)
                        if _region_at(cand) is None:  # never cut into a table
                            end = cand
                            break
        piece = body[start:end].strip()
        if piece:
            spans.append((piece, start, end))
        if end >= n:
            break
        next_start = end - overlap
        # A chunk squeezed short by a pushed-out table must still advance past
        # its own end, or the loop crawls a character at a time emitting slivers.
        if next_start <= start:
            next_start = end
        # Overlap must not reach back into a table: the next chunk would open
        # with a dangling fragment (and duplicate rows the previous chunk holds).
        if _region_at(next_start):
            next_start = end
        start = next_start
    return spans[:MAX_CHUNKS]


def _extract_text(filename: str, mime: str | None, raw_bytes: bytes) -> str:
    name = (filename or "").lower()
    mime = (mime or "").lower()
    if name.endswith((".csv", ".xlsx", ".xls")) or "spreadsheet" in mime or mime == "text/csv":
        return parse_spreadsheet(filename, mime or "text/csv", raw_bytes)
    if name.endswith(".pdf") or mime == "application/pdf":
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(raw_bytes))
        return "\n\n".join((page.extract_text() or "") for page in reader.pages)
    if name.endswith(".docx") or mime == DOCX_MIME:
        # Without this branch a .docx (a zip) would fall through to the utf-8
        # decode below and ingest as replacement-char garbage.
        from docx import Document
        docx_doc = Document(io.BytesIO(raw_bytes))
        parts = [p.text for p in docx_doc.paragraphs if p.text.strip()]
        for table in docx_doc.tables:
            for row in table.rows:
                cells = [c.text.strip() for c in row.cells if c.text.strip()]
                if cells:
                    parts.append(" | ".join(cells))
        return "\n\n".join(parts)
    # text / markdown / unknown → decode as utf-8
    return raw_bytes.decode("utf-8", errors="replace")


class KbIngestionService:
    """Ingestion spans both planes and commits its own work.

    `knowledge_bases` is control-side configuration; `kb_documents` and
    `kb_chunks` are on the org's shard (migration d002). This service is one of
    the few that commits outside `get_db`, so it has to enforce the same
    ordering `get_db` does — data plane first, then control — which is what
    `_commit` and `_rollback` are for. Committing only `self.db` would leave
    every chunk it just wrote uncommitted on the shard, and the document would
    read as `ready` with nothing indexed.
    """

    def __init__(self, db: AsyncSession):
        self.db = db

    async def _data(self, app_id: str) -> AsyncSession:
        """The org's data session, for `kb_documents` / `kb_chunks`."""
        from app.db.routing import data_db_for_app

        return await data_db_for_app(self.db, app_id)

    async def _commit(self) -> None:
        """Data plane, then control — the order `get_db` uses.

        A no-op on the data side in a single-database deployment, where
        `data_db` hands back the control session itself and there is nothing
        registered to commit separately.
        """
        from app.db.routing import commit_data_sessions

        await commit_data_sessions(self.db)
        await self.db.commit()

    async def _rollback(self) -> None:
        from app.db.routing import rollback_data_sessions

        await rollback_data_sessions(self.db)
        await self.db.rollback()

    async def _get_kb(self, kb_id: str, app_id: str) -> KnowledgeBase:
        kb = await self.db.get(KnowledgeBase, kb_id)
        if not kb or kb.app_id != app_id:
            raise PikeException(code="KB_NOT_FOUND", message="Knowledge base not found.", status_code=404)
        return kb

    async def add_text_document(self, *, app_id: str, kb_id: str, title: str, body: str, actor_id: str | None) -> KbDocument:
        kb = await self._get_kb(kb_id, app_id)
        doc = await self._create_doc(kb, title=title or "Untitled", source_type="text",
                                     filename=None, mime=None, raw_text=body, actor_id=actor_id)
        await self._process(kb, doc)
        return doc

    async def add_file_document(self, *, app_id: str, kb_id: str, filename: str, mime: str | None, raw_bytes: bytes, actor_id: str | None) -> KbDocument:
        kb = await self._get_kb(kb_id, app_id)
        try:
            # Call-time import so tests can monkeypatch the source module (a
            # module-level `from … import` would pin a direct reference).
            from app.services.document_intelligence import try_extract
            body = await try_extract(self.db, app_id, filename, mime, raw_bytes)
            if body is None:
                body = _extract_text(filename, mime, raw_bytes)
        except Exception as exc:  # noqa: BLE001
            raise ValidationError(f"Could not extract text from '{filename}': {exc}") from exc
        attachment_id = await self._persist_original(app_id, filename, mime, raw_bytes, actor_id)
        doc = await self._create_doc(kb, title=filename, source_type="file",
                                     filename=filename, mime=mime, raw_text=body, actor_id=actor_id,
                                     source_attachment_id=attachment_id)
        await self._process(kb, doc)
        return doc

    async def add_prechunked_document(
        self,
        *,
        app_id: str,
        kb_id: str,
        title: str,
        chunks: list[dict | PreChunk],
        raw_text: str | None = None,
        source_type: str = "file",
        filename: str | None = None,
        mime: str | None = None,
        source_attachment_id: str | None = None,
        actor_id: str | None = None,
    ) -> KbDocument:
        """Ingest a document whose chunks were produced by the caller (e.g. a
        workflow script running docling). The backend embeds and stores them
        verbatim — no re-chunking, ever (reindex re-embeds in place)."""
        kb = await self._get_kb(kb_id, app_id)

        normalized: list[PreChunk] = []
        for c in chunks or []:
            if isinstance(c, dict):
                c = PreChunk(
                    text=str(c.get("text") or ""),
                    metadata=c.get("metadata") if isinstance(c.get("metadata"), dict) else None,
                    embed_text=str(c["embed_text"]) if c.get("embed_text") else None,
                )
            if c.text.strip():
                normalized.append(c)
        if not normalized:
            raise ValidationError("add_prechunked_document requires at least one non-empty chunk.")
        if len(normalized) > MAX_CHUNKS:
            logger.warning("kb_prechunked_truncated", kb_id=kb_id, supplied=len(normalized), kept=MAX_CHUNKS)
            normalized = normalized[:MAX_CHUNKS]
        total_chars = sum(len(c.text) for c in normalized)
        if total_chars > MAX_TEXT_CHARS:
            raise ValidationError(f"Chunks total {total_chars} chars (max {MAX_TEXT_CHARS}).")

        if source_attachment_id:
            # get_accessible (not get_for_app): a record on a shared table may
            # carry an attachment stored under the owner app — the same
            # reachability rule the KB download endpoint applies via get_content.
            # Link only, never copy: docs whose record stores the file inline
            # (no attachment row) simply get no original-file link.
            att = await AttachmentRepository(self.db).get_accessible(source_attachment_id, app_id)
            if not att:
                logger.warning("kb_prechunked_stale_attachment", kb_id=kb_id, attachment_id=source_attachment_id)
                source_attachment_id = None

        doc = await self._create_doc(kb, title=title or "Untitled", source_type=source_type,
                                     filename=filename, mime=mime, raw_text=raw_text, actor_id=actor_id,
                                     chunking="external", source_attachment_id=source_attachment_id)
        if not raw_text:
            doc.char_count = total_chars
        await self._process_prechunked(kb, doc, normalized)
        return doc

    async def reindex(self, *, app_id: str, document_id: str, kb_id: str | None = None) -> KbDocument:
        data = await self._data(app_id)
        doc = await data.get(KbDocument, document_id)
        if not doc or doc.app_id != app_id:
            raise PikeException(code="KB_DOC_NOT_FOUND", message="Document not found.", status_code=404)
        # The KB in the URL is checked too, as every sibling document route does
        # (`delete_document`, `get_document_chunks`, `download_document_file`).
        # Optional only so existing internal callers that already hold the doc
        # need not re-derive it; the route always passes it.
        if kb_id is not None and doc.knowledge_base_id != kb_id:
            raise PikeException(code="KB_DOC_NOT_FOUND", message="Document not found.", status_code=404)
        kb = await self._get_kb(doc.knowledge_base_id, app_id)
        if doc.chunking == "external":
            # Externally-chunked docs must never be re-chunked from raw_text —
            # that would destroy the docling chunks + metadata. Re-embed in place.
            await self._reembed_existing(kb, doc)
            return doc
        await data.execute(text("DELETE FROM kb_chunks WHERE document_id = :d"), {"d": doc.id})
        await self._process(kb, doc)
        return doc

    async def reindex_pending(self, *, app_id: str, kb_id: str | None = None, limit: int = 1000) -> dict:
        """Embed every document that isn't searchable yet — `pending` (e.g. it
        arrived by import or promotion without usable vectors) or `failed`.

        Uses this app's own embeddings configuration, so a document promoted
        from another environment is embedded with THIS environment's Foundry
        key. One document failing (marked `failed` with its error) doesn't stop
        the rest."""
        data = await self._data(app_id)
        q = select(KbDocument.id, KbDocument.knowledge_base_id).where(
            KbDocument.app_id == app_id,
            KbDocument.status.in_(("pending", "failed")),
            KbDocument.raw_text.is_not(None),
        )
        if kb_id:
            q = q.where(KbDocument.knowledge_base_id == kb_id)
        rows = (await data.execute(q.order_by(KbDocument.created_at).limit(limit))).all()
        done, failed, errors = 0, 0, []
        for doc_id, doc_kb in rows:
            try:
                await self.reindex(app_id=app_id, document_id=doc_id, kb_id=doc_kb)
                done += 1
            except Exception as exc:  # noqa: BLE001 — recorded on the document; keep going
                failed += 1
                errors.append(getattr(exc, "message", None) or str(exc))
                await self._rollback()
        return {"reindexed": done, "failed": failed, "errors": list(dict.fromkeys(errors))[:5]}

    async def _create_doc(self, kb, *, title, source_type, filename, mime, raw_text, actor_id,
                          chunking="auto", source_attachment_id=None) -> KbDocument:
        body = (raw_text or "")[:MAX_TEXT_CHARS]
        doc = KbDocument(
            knowledge_base_id=kb.id, app_id=kb.app_id, title=title[:512],
            source_type=source_type, source_filename=filename, mime_type=mime,
            raw_text=body, status="processing", char_count=len(body),
            chunking=chunking, source_attachment_id=source_attachment_id,
            created_by_user_id=actor_id,
        )
        data = await self._data(kb.app_id)
        data.add(doc)
        await data.flush()
        # Committed, not just flushed: `_process` runs next, and `_mark_failed`
        # opens with a rollback so it can write the failure in a clean
        # transaction. With only a flush that rollback discards this insert, the
        # re-fetch finds nothing, and a document that fails its first ingestion
        # is destroyed rather than kept as `failed` — leaving the user an error
        # toast, no row, and nothing to press Reindex on. The row is `processing`
        # at this point, which is exactly what a crash mid-ingestion should leave
        # behind.
        await self._commit()
        return doc

    async def _persist_original(self, app_id: str, filename: str, mime: str | None,
                                raw_bytes: bytes, actor_id: str | None) -> str | None:
        """Archive the uploaded file as an unlinked attachment so the original
        can be downloaded later. Deliberately bypasses AttachmentService.upload:
        even with its allowlist now covering common document types, KB archival
        must accept ANY type (unknown/binary MIMEs included). Best-effort:
        any failure logs a warning and ingestion proceeds without the link."""
        from app.services.attachment_service import _sanitize_filename
        from app.services.storage.factory import get_storage_backend

        try:
            backend = await get_storage_backend(self.db, app_id)
            if backend is None:
                return None
            attachment_id = str(uuid.uuid4())
            safe_name = _sanitize_filename(filename)
            blob_key = f"apps/{app_id}/{attachment_id}/{safe_name}"
            content_type = (mime or "application/octet-stream").split(";")[0].strip()
            await backend.upload(blob_key, raw_bytes, content_type)
            row = await AttachmentRepository(self.db).create(
                id=attachment_id, app_id=app_id, blob_key=blob_key,
                filename=safe_name, content_type=content_type,
                size=len(raw_bytes), is_svg=False, created_by=actor_id,
            )
            return row.id
        except Exception as exc:  # noqa: BLE001
            logger.warning("kb_persist_original_failed", app_id=app_id, filename=filename, error=str(exc))
            return None

    async def _process(self, kb: KnowledgeBase, doc: KbDocument) -> None:
        """Strip DI page markers → chunk → embed → insert chunks (with page
        metadata when the text carries page markers). Each chunk is embedded as
        `title — heading breadcrumb\\n\\ncontent` (embed_text) while `content`
        stays clean. On failure mark the doc failed and commit so the UI shows
        the error, then re-raise."""
        try:
            # Call-time import for the same monkeypatch reason as add_file_document.
            from app.services.document_intelligence import strip_page_markers
            # raw_text keeps the DI markers (faithful extraction + page positions
            # survive reindex); chunks get the cleaned text. Stripping only ever
            # removes page markers, so body != raw_text means the text is paged
            # even when it's a single page (no PageBreak → empty page_starts).
            body, page_starts = strip_page_markers(doc.raw_text or "")
            has_pages = bool(page_starts) or body != (doc.raw_text or "")
            spans = _chunk_spans(body, kb.chunk_size, kb.chunk_overlap)
            if spans and spans[-1][2] < len(body.rstrip()):
                logger.warning(
                    "kb_chunks_truncated", document_id=doc.id, chunks=len(spans),
                    indexed_chars=spans[-1][2], total_chars=len(body),
                )
            if not spans:
                doc.status = "ready"
                doc.chunk_count = 0
                await self._commit()
                return
            h_offsets, h_crumbs = _heading_breadcrumbs(body)
            embed_inputs = [
                _compose_embed_input(doc.title, _crumb_for_offset(h_offsets, h_crumbs, start), piece)
                for piece, start, _ in spans
            ]
            vectors = await EmbeddingService(self.db).embed_texts(
                kb.app_id,
                [ei or piece for ei, (piece, _, _) in zip(embed_inputs, spans)],
                model=kb.embedding_model,
            )
            now = datetime.utcnow()
            data = await self._data(kb.app_id)
            for idx, ((content, start, end), embed_input, vec) in enumerate(zip(spans, embed_inputs, vectors)):
                meta = None
                if has_pages:
                    # Page at offset x = 1 + number of page starts at or before x.
                    p0 = bisect.bisect_right(page_starts, start) + 1
                    p1 = bisect.bisect_right(page_starts, max(start, end - 1)) + 1
                    meta = {"page_start": p0, "page_end": p1}
                await data.execute(
                    text(
                        "INSERT INTO kb_chunks (id, document_id, knowledge_base_id, app_id, "
                        "chunk_index, content, token_count, embedding, metadata_json, embed_text, "
                        "created_at, updated_at) "
                        "VALUES (:id, :doc, :kb, :app, :idx, :content, :tok, :emb, "
                        "CAST(:meta AS JSON), :embed_text, :now, :now)"
                    ),
                    {
                        "id": str(uuid.uuid4()), "doc": doc.id, "kb": kb.id, "app": kb.app_id,
                        "idx": idx, "content": content, "tok": len(embed_input or content) // 4,
                        # pgvector asyncpg codec encodes a Python float list into the vector type.
                        "emb": [float(x) for x in vec],
                        "meta": json.dumps(meta) if meta is not None else None,
                        "embed_text": embed_input,
                        "now": now,
                    },
                )
            doc.status = "ready"
            doc.chunk_count = len(spans)
            doc.error = None
            await self._commit()
        except Exception as exc:  # noqa: BLE001
            await self._mark_failed(doc, exc)

    async def _process_prechunked(self, kb: KnowledgeBase, doc: KbDocument, chunks: list[PreChunk]) -> None:
        """Embed + insert caller-supplied chunks. Same failure contract as
        `_process`. Raw SQL keeps the pgvector-codec write path; metadata goes
        through json.dumps + CAST so asyncpg binds it as the JSON column type."""
        try:
            vectors = await EmbeddingService(self.db).embed_texts(
                kb.app_id, [c.embed_text or c.text for c in chunks], model=kb.embedding_model,
            )
            now = datetime.utcnow()
            data = await self._data(kb.app_id)
            for idx, (chunk, vec) in enumerate(zip(chunks, vectors)):
                await data.execute(
                    text(
                        "INSERT INTO kb_chunks (id, document_id, knowledge_base_id, app_id, "
                        "chunk_index, content, token_count, embedding, metadata_json, embed_text, "
                        "created_at, updated_at) "
                        "VALUES (:id, :doc, :kb, :app, :idx, :content, :tok, :emb, "
                        "CAST(:meta AS JSON), :embed_text, :now, :now)"
                    ),
                    {
                        "id": str(uuid.uuid4()), "doc": doc.id, "kb": kb.id, "app": kb.app_id,
                        "idx": idx, "content": chunk.text, "tok": len(chunk.embed_text or chunk.text) // 4,
                        # pgvector asyncpg codec encodes a Python float list into the vector type.
                        "emb": [float(x) for x in vec],
                        "meta": json.dumps(chunk.metadata) if chunk.metadata is not None else None,
                        "embed_text": chunk.embed_text,
                        "now": now,
                    },
                )
            doc.status = "ready"
            doc.chunk_count = len(chunks)
            doc.error = None
            await self._commit()
        except Exception as exc:  # noqa: BLE001
            await self._mark_failed(doc, exc)

    async def _reembed_existing(self, kb: KnowledgeBase, doc: KbDocument) -> None:
        """Reindex path for externally-chunked docs: re-embed each stored chunk
        (preferring its contextualized embed_text) and UPDATE the vector in
        place — content, metadata and chunk ids all survive, and there is no
        window where the doc has zero chunks."""
        try:
            data = await self._data(kb.app_id)
            rows = (await data.execute(
                text("SELECT id, content, embed_text FROM kb_chunks "
                     "WHERE document_id = :d ORDER BY chunk_index"),
                {"d": doc.id},
            )).all()
            if rows:
                vectors = await EmbeddingService(self.db).embed_texts(
                    kb.app_id, [r.embed_text or r.content for r in rows], model=kb.embedding_model,
                )
                now = datetime.utcnow()
                for row, vec in zip(rows, vectors):
                    await data.execute(
                        text("UPDATE kb_chunks SET embedding = :emb, updated_at = :now WHERE id = :id"),
                        {"emb": [float(x) for x in vec], "now": now, "id": row.id},
                    )
            doc.status = "ready"
            doc.error = None
            await self._commit()
        except Exception as exc:  # noqa: BLE001
            await self._mark_failed(doc, exc)

    async def _mark_failed(self, doc: KbDocument, exc: Exception) -> None:
        # Both are read before the rollback: afterwards the instance is expired
        # and touching an attribute would re-issue a SELECT — from a plain
        # coroutine frame, which is a MissingGreenlet, not a query. Note this
        # covers `id` as well: `expire_on_commit=False` is set on every
        # sessionmaker, but it does not extend to rollback, and `_create_doc`
        # now commits, so by this point `doc` is persistent rather than pending
        # and the rollback expires it instead of expunging it.
        app_id = doc.app_id
        doc_id = doc.id
        await self._rollback()
        # Re-fetch + mark failed in a clean transaction so the row persists.
        fresh = await (await self._data(app_id)).get(KbDocument, doc_id)
        if fresh:
            fresh.status = "failed"
            fresh.error = str(exc)[:2000]
            await self._commit()
        logger.warning("kb_ingest_failed", document_id=doc_id, error=str(exc))
        if isinstance(exc, PikeException):
            raise exc
        raise PikeException(code="KB_INGEST_FAILED", message=f"Ingestion failed: {exc}", status_code=502) from exc
