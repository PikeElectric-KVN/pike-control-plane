"""
Azure Document Intelligence opt-in for KB file extraction (TC-kb-021).

`try_extract` gating (flag off / missing integration / unsupported type → None,
i.e. local parsers) plus the `add_file_document` wiring: DI text is used when
the flag applies, local extraction otherwise, and a DI failure fails the upload
with the existing "Could not extract text" 422 — never a silent local fallback.
The Azure HTTP call itself is patched out; no network in tests.
"""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

# The QA test engine doesn't register the pgvector asyncpg codec the app engine
# has, but the chunk INSERT in _process binds embeddings as float lists and
# needs it — same best-effort listener as test_knowledge_bases.py.
import app.db.session as _app_session
from app.core.errors import PikeException, ValidationError
from app.models.app import App
from app.models.app_integration import AZURE_OPENAI
from app.models.knowledge_base import KnowledgeBase
from app.models.org import Org
from app.services.document_intelligence import strip_page_markers, try_extract
from app.services.embedding_service import EmbeddingService
from app.services.integration_service import IntegrationService
from app.services.kb_ingestion_service import KbIngestionService

from ..planes import data_for_app


@event.listens_for(_app_session.engine.sync_engine, "connect")
def _register_pgvector(dbapi_connection, _record):
    async def _reg(raw_conn):
        try:
            from pgvector.asyncpg import register_vector
            await register_vector(raw_conn)
        except Exception:
            pass  # extension not installed yet, or already registered — best-effort
    try:
        dbapi_connection.run_async(_reg)
    except Exception:
        pass  # non-asyncpg driver has no run_async; codec registration is best-effort


_MD = {"endpoint": "https://res.services.ai.azure.com", "embedding_model": "e", "api_version": "v"}


async def _make_app(db: AsyncSession) -> str:
    org = Org(id=str(uuid.uuid4()), name="DI Org", slug=f"di-org-{uuid.uuid4().hex[:8]}")
    db.add(org)
    await db.flush()
    app_row = App(id=str(uuid.uuid4()), org_id=org.id, name="DI App", status="draft")
    db.add(app_row)
    await db.flush()
    return app_row.id


async def _make_kb(db: AsyncSession, app_id: str, **kb_kwargs) -> str:
    org_id = (await db.get(App, app_id)).org_id
    kb = KnowledgeBase(app_id=app_id, org_id=org_id, name=f"di-kb-{uuid.uuid4().hex[:8]}", **kb_kwargs)
    db.add(kb)
    await db.flush()
    return kb.id


def _patch_analyze(result: str = "# DI markdown"):
    return patch("app.services.document_intelligence._analyze", new=AsyncMock(return_value=result))


def _patch_embeddings():
    async def fake(app_id, texts, model=None):
        return [[0.1] * 1536 for _ in texts]

    return patch.object(EmbeddingService, "embed_texts", new=AsyncMock(side_effect=fake))


@pytest.mark.asyncio
class TestTryExtractGating:
    async def test_none_without_integration_or_flag(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        with _patch_analyze() as analyze:
            # No azure_openai integration at all.
            assert await try_extract(db_session, app_id, "a.pdf", "application/pdf", b"x") is None
            # Integration configured but the flag absent/false.
            await IntegrationService(db_session).upsert(app_id, AZURE_OPENAI, "k", dict(_MD), None)
            assert await try_extract(db_session, app_id, "a.pdf", "application/pdf", b"x") is None
            analyze.assert_not_awaited()

    async def test_none_for_unsupported_types_even_with_flag(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        await IntegrationService(db_session).upsert(
            app_id, AZURE_OPENAI, "k", {**_MD, "document_intelligence": True}, None)
        with _patch_analyze() as analyze:
            for name, mime in (("a.csv", "text/csv"), ("b.txt", "text/plain"), ("c.md", None)):
                assert await try_extract(db_session, app_id, name, mime, b"x") is None
            analyze.assert_not_awaited()

    async def test_flag_on_supported_type_returns_di_content(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        await IntegrationService(db_session).upsert(
            app_id, AZURE_OPENAI, "sekret", {**_MD, "document_intelligence": True}, None)
        with _patch_analyze("extracted!") as analyze:
            assert await try_extract(db_session, app_id, "scan.pdf", "application/pdf", b"x") == "extracted!"
            # MIME-only match (no useful extension) also routes through DI.
            assert await try_extract(db_session, app_id, "upload", "image/png", b"x") == "extracted!"
        endpoint, key, _ = analyze.await_args_list[0].args
        assert endpoint == "https://res.services.ai.azure.com"  # trailing slash stripped
        assert key == "sekret"

    async def test_di_endpoint_override_wins(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        await IntegrationService(db_session).upsert(
            app_id, AZURE_OPENAI, "k",
            {**_MD, "document_intelligence": True,
             "document_intelligence_endpoint": "https://other.cognitiveservices.azure.com/"},
            None)
        with _patch_analyze() as analyze:
            await try_extract(db_session, app_id, "a.pdf", None, b"x")
        assert analyze.await_args.args[0] == "https://other.cognitiveservices.azure.com"

    async def test_flag_on_without_endpoint_raises(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        await IntegrationService(db_session).upsert(
            app_id, AZURE_OPENAI, "k", {"document_intelligence": True}, None)
        with pytest.raises(PikeException) as exc:
            await try_extract(db_session, app_id, "a.pdf", None, b"x")
        assert exc.value.code == "DOCUMENT_INTELLIGENCE_NOT_CONFIGURED"


class TestStripPageMarkers:
    def test_strips_all_marker_kinds_and_maps_pages(self):
        text_in = (
            '<!-- PageHeader="Carlos Substation — Project No. 2303530" -->\n'
            "page one body\n"
            '<!-- PageNumber="1" -->\n'
            "<!-- PageBreak -->\n"
            '<!-- PageHeader="Carlos Substation — Project No. 2303530" -->\n'
            "page two body\n"
            '<!-- PageFooter="FILE: 364-2303530-S" -->\n'
            "<!-- PageBreak -->\n"
            "page three body\n"
        )
        clean, page_starts = strip_page_markers(text_in)
        assert "<!--" not in clean
        assert clean == "page one body\npage two body\npage three body\n"
        # Two PageBreaks → pages 2 and 3 start where their bodies start.
        assert page_starts == [clean.index("page two"), clean.index("page three")]

    def test_no_markers_is_identity(self):
        body = "plain text\n\nwith paragraphs. No DI markers."
        clean, page_starts = strip_page_markers(body)
        assert clean == body
        assert page_starts == []
        assert strip_page_markers("") == ("", [])

    def test_non_page_html_comments_survive(self):
        body = "before <!-- a normal comment --> after"
        clean, page_starts = strip_page_markers(body)
        assert clean == body
        assert page_starts == []


def test_upsert_schema_preserves_di_fields():
    """The integrations route coerces metadata through AzureOpenAIMetadata —
    if these fields are missing there, every save silently drops the flag."""
    from app.schemas.integration import AzureOpenAIMetadata

    dumped = AzureOpenAIMetadata(
        endpoint="https://res.services.ai.azure.com", embedding_model="e", api_version="v",
        document_intelligence=True,
        document_intelligence_endpoint="https://other.cognitiveservices.azure.com",
    ).model_dump()
    assert dumped["document_intelligence"] is True
    assert dumped["document_intelligence_endpoint"] == "https://other.cognitiveservices.azure.com"
    # Both default off/absent so existing integrations are untouched.
    defaults = AzureOpenAIMetadata(endpoint="x", embedding_model="e", api_version="v").model_dump()
    assert defaults["document_intelligence"] is False
    assert defaults["document_intelligence_endpoint"] is None


@pytest.mark.asyncio
class TestAddFileDocumentWiring:
    async def test_di_text_used_when_flag_applies(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        kb_id = await _make_kb(db_session, app_id)
        with _patch_embeddings(), \
             patch("app.services.document_intelligence.try_extract",
                   new=AsyncMock(return_value="# DI extracted body")), \
             patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=None)):
            doc = await KbIngestionService(db_session).add_file_document(
                app_id=app_id, kb_id=kb_id, filename="scan.pdf",
                mime="application/pdf", raw_bytes=b"%PDF-fake", actor_id=None)
        assert doc.status == "ready"
        assert doc.raw_text == "# DI extracted body"
        assert doc.chunking == "auto"

    async def test_di_markers_stripped_and_pages_in_chunk_metadata(self, db_session: AsyncSession):
        """Chunks never contain DI layout markers; each chunk carries the page
        range it came from; raw_text keeps the markers so reindex can rebuild
        the page metadata."""
        import json as _json

        from sqlalchemy import text as _sql

        app_id = await _make_app(db_session)
        # Pin the chunk size so page-boundary expectations don't ride the
        # platform default (raised to 2000 by migration 178).
        kb_id = await _make_kb(db_session, app_id, chunk_size=1000, chunk_overlap=150)
        page1 = "alpha beta gamma delta. " * 45   # ~1080 chars → beyond one chunk
        page2 = "epsilon zeta eta theta. " * 25
        di_text = (
            '<!-- PageHeader="Running Header" -->\n' + page1
            + '\n<!-- PageNumber="1" -->\n<!-- PageBreak -->\n'
            + '<!-- PageHeader="Running Header" -->\n' + page2
        )
        with _patch_embeddings(), \
             patch("app.services.document_intelligence.try_extract",
                   new=AsyncMock(return_value=di_text)), \
             patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=None)):
            doc = await KbIngestionService(db_session).add_file_document(
                app_id=app_id, kb_id=kb_id, filename="scan.pdf",
                mime="application/pdf", raw_bytes=b"%PDF-fake", actor_id=None)

        assert doc.status == "ready"
        assert "<!-- PageHeader" in doc.raw_text  # original DI output preserved

        async def _chunks():
            # `kb_chunks` is Tier B — on the app's shard, which is the session
            # the ingestion service just wrote through, not this control one.
            data = await data_for_app(db_session, app_id)
            rows = (await data.execute(_sql(
                "SELECT content, metadata_json FROM kb_chunks "
                "WHERE document_id = :d ORDER BY chunk_index"), {"d": doc.id})).all()
            return [
                (r.content, _json.loads(r.metadata_json) if isinstance(r.metadata_json, str) else r.metadata_json)
                for r in rows
            ]

        chunks = await _chunks()
        assert len(chunks) >= 2
        assert all("<!--" not in content for content, _ in chunks)
        assert chunks[0][1] == {"page_start": 1, "page_end": 1}
        assert chunks[-1][1]["page_end"] == 2

        # Reindex re-chunks from raw_text — page metadata must survive.
        with _patch_embeddings():
            await KbIngestionService(db_session).reindex(app_id=app_id, document_id=doc.id)
        rechunked = await _chunks()
        assert rechunked == chunks

    async def test_single_page_di_doc_gets_page_one_metadata(self, db_session: AsyncSession):
        """A one-page DI doc has markers but no PageBreak — its chunks must
        still carry page metadata (page 1), unlike locally-parsed text."""
        import json as _json

        from sqlalchemy import text as _sql

        app_id = await _make_app(db_session)
        kb_id = await _make_kb(db_session, app_id)
        with _patch_embeddings(), \
             patch("app.services.document_intelligence.try_extract",
                   new=AsyncMock(return_value='<!-- PageHeader="Hdr" -->\nsingle page body')), \
             patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=None)):
            doc = await KbIngestionService(db_session).add_file_document(
                app_id=app_id, kb_id=kb_id, filename="letter.pdf",
                mime="application/pdf", raw_bytes=b"%PDF-fake", actor_id=None)
        row = (await (await data_for_app(db_session, app_id)).execute(_sql(
            "SELECT content, metadata_json FROM kb_chunks WHERE document_id = :d"), {"d": doc.id})).one()
        meta = _json.loads(row.metadata_json) if isinstance(row.metadata_json, str) else row.metadata_json
        assert row.content == "single page body"
        assert meta == {"page_start": 1, "page_end": 1}

    async def test_local_extraction_when_di_returns_none(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        kb_id = await _make_kb(db_session, app_id)
        with _patch_embeddings(), \
             patch("app.services.document_intelligence.try_extract", new=AsyncMock(return_value=None)), \
             patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=None)):
            doc = await KbIngestionService(db_session).add_file_document(
                app_id=app_id, kb_id=kb_id, filename="notes.txt",
                mime="text/plain", raw_bytes=b"local text body", actor_id=None)
        assert doc.status == "ready"
        assert doc.raw_text == "local text body"

    async def test_di_failure_fails_upload_as_422(self, db_session: AsyncSession):
        app_id = await _make_app(db_session)
        kb_id = await _make_kb(db_session, app_id)
        boom = PikeException(code="DOCUMENT_INTELLIGENCE_FAILED", message="Azure said no", status_code=502)
        with _patch_embeddings(), \
             patch("app.services.document_intelligence.try_extract", new=AsyncMock(side_effect=boom)), \
             patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=None)):
            with pytest.raises(ValidationError) as exc:
                await KbIngestionService(db_session).add_file_document(
                    app_id=app_id, kb_id=kb_id, filename="scan.pdf",
                    mime="application/pdf", raw_bytes=b"%PDF-fake", actor_id=None)
        assert "Could not extract text from 'scan.pdf'" in exc.value.message
        assert "Azure said no" in exc.value.message
