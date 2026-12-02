"""
Knowledge Base ingestion + retrieval: pre-chunked (docling) ingestion, chunk
metadata through search and the agent tool, reindex semantics per chunking
mode, chunk export, and original-file download.

Embeddings are mocked with deterministic 1536-dim vectors (no Azure OpenAI in
tests); everything else — chunk INSERTs with the pgvector codec, the raw-SQL
cosine search, the REST endpoints — runs against live Postgres.

Companion to `modules/test_knowledge_bases.py`, and the division between them
is deliberate. The route module runs with *no* embeddings provider, because
that is the state a half-configured app is really in and the failure contract
has to hold there. This file mocks one, because the chunking, metadata and
reindex semantics below only exist on the far side of the embedder. Neither
set of assertions is reachable from the other's setup.
"""
from __future__ import annotations

import json
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select, text

# The QA test engine (conftest) doesn't register the pgvector asyncpg codec the
# app engine has (app/db/session.py) — but the KB chunk INSERT/search bind
# embeddings as Python float lists and need it. conftest rebinds
# app.db.session.engine to the test engine before this module imports, so
# attaching the same best-effort listener here covers every new connection
# (NullPool = fresh connection per checkout).
import app.db.session as _app_session
from app.core.errors import ValidationError
from app.models.agent import Agent
from app.models.agent_knowledge_base import AgentKnowledgeBase
from app.models.app_membership import AppMembership
from app.models.kb_document import KbDocument
from app.models.knowledge_base import KnowledgeBase
from app.models.role import Role
from app.models.user import User
from app.services.embedding_service import EmbeddingService
from app.services.kb_ingestion_service import MAX_CHUNKS, KbIngestionService
from app.services.knowledge_base_service import KnowledgeBaseService
from app.system_tools.kb_handlers import list_knowledge_bases as kb_list_tool
from app.system_tools.kb_handlers import search_knowledge_base as kb_search_tool
from app.system_tools.registry import set_current_agent_id

from ..planes import data_for_app


@event.listens_for(_app_session.engine.sync_engine, "connect")
def _register_pgvector(dbapi_connection, _record):
    async def _reg(raw_conn):
        try:
            from pgvector.asyncpg import register_vector
            await register_vector(raw_conn)
        except Exception:
            # Best-effort: pgvector may be missing or the extension not
            # installed; tests that need the codec fail loudly on their own.
            pass
    try:
        dbapi_connection.run_async(_reg)
    except Exception:
        # Non-fatal: if the driver can't schedule the async registration
        # (e.g. non-asyncpg connection), skip codec setup for this connection.
        pass


_VEC = [0.1] * 1536

_DOCLING_META = {
    "schema_name": "docling_core.transforms.chunker.DocMeta",
    "headings": ["Intro"],
    "doc_items": [{"label": "text", "prov": [{"page_no": 1, "charspan": [0, 20]}]}],
}


def _patch_embeddings():
    async def fake_embed_texts(app_id, texts, model=None):
        return [list(_VEC) for _ in texts]

    async def fake_embed_query(app_id, q, model=None):
        return list(_VEC)

    return (
        patch.object(EmbeddingService, "embed_texts", new=AsyncMock(side_effect=fake_embed_texts)),
        patch.object(EmbeddingService, "embed_query", new=AsyncMock(side_effect=fake_embed_query)),
    )


async def _mk_kb(client: AsyncClient, headers: dict) -> tuple[str, str, str]:
    """org → app → knowledge base; unique slug per call (shared pike_test DB)."""
    sfx = uuid.uuid4().hex[:8]
    r = await client.post("/api/v1/orgs", headers=headers, json={"name": f"KB Org {sfx}", "slug": f"kb-org-{sfx}"})
    assert r.status_code == 201, r.text
    org_id = r.json()["id"]
    r = await client.post(f"/api/v1/orgs/{org_id}/apps", headers=headers, json={"name": f"KB App {sfx}"})
    assert r.status_code == 201, r.text
    app_id = r.json()["id"]
    r = await client.post(f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers, json={"name": "fileskb"})
    assert r.status_code == 201, r.text
    return org_id, app_id, r.json()["id"]


async def _chunk_rows(db, app_id: str, doc_id: str) -> list:
    """This document's chunks, read from the app's shard.

    `kb_chunks` is Tier B, so it is not on the control session these tests hold
    — and the app id has to be passed in, because the document id is on the
    shard and so cannot be what finds it. `data_for_app` hands back the very
    session the ingestion service wrote through, so rows it has only flushed
    are visible here exactly as they were before the split.
    """
    data = await data_for_app(db, app_id)
    rows = (await data.execute(
        text("SELECT id, chunk_index, content, embed_text, token_count, metadata_json FROM kb_chunks "
             "WHERE document_id = :d ORDER BY chunk_index"),
        {"d": doc_id},
    )).all()
    return rows


class FakeStorageBackend:
    def __init__(self, sas: bool = False):
        self.blobs: dict[str, tuple[bytes, str]] = {}
        self.sas = sas

    async def upload(self, key: str, data: bytes, content_type: str) -> None:
        self.blobs[key] = (data, content_type)

    async def download(self, key: str) -> bytes:
        return self.blobs[key][0]

    def signed_url(self, key: str, *args, **kwargs):
        return f"https://fake.blob.local/{key}?sig=abc" if self.sas else None

    async def delete(self, key: str) -> None:
        self.blobs.pop(key, None)


@pytest.mark.asyncio
async def test_prechunked_ingest_stores_metadata_and_embed_text(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)

    chunks = [
        {"text": "First passage.", "metadata": _DOCLING_META, "embed_text": "Intro\nFirst passage."},
        {"text": "Second passage.", "metadata": None, "embed_text": None},
        {"text": "   ", "metadata": None, "embed_text": None},  # empty → stripped
    ]
    p1, _ = _patch_embeddings()
    with p1:
        doc = await KbIngestionService(db_session).add_prechunked_document(
            app_id=app_id, kb_id=kb_id, title="doc.pdf", chunks=chunks,
            source_type="file", filename="doc.pdf", mime="application/pdf",
            # Stale attachment id → warning + stored None, ingest still succeeds.
            source_attachment_id=str(uuid.uuid4()),
        )

    assert doc.status == "ready"
    assert doc.chunking == "external"
    assert doc.chunk_count == 2
    assert doc.source_attachment_id is None

    rows = await _chunk_rows(db_session, app_id, doc.id)
    assert [r.chunk_index for r in rows] == [0, 1]
    assert rows[0].content == "First passage."
    assert rows[0].embed_text == "Intro\nFirst passage."
    meta = rows[0].metadata_json
    if isinstance(meta, str):
        meta = json.loads(meta)
    assert meta == _DOCLING_META
    assert rows[1].embed_text is None
    assert rows[1].metadata_json is None


@pytest.mark.asyncio
async def test_prechunked_caps(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    svc = KbIngestionService(db_session)
    p1, _ = _patch_embeddings()

    # > MAX_CHUNKS gets truncated with a warning, not rejected.
    many = [{"text": f"chunk {i}"} for i in range(MAX_CHUNKS + 1)]
    with p1:
        doc = await svc.add_prechunked_document(app_id=app_id, kb_id=kb_id, title="big", chunks=many)
    assert doc.chunk_count == MAX_CHUNKS

    # Total chars over MAX_TEXT_CHARS is rejected before any doc is created.
    huge = [{"text": "x" * 700_001} for _ in range(3)]
    with pytest.raises(ValidationError):
        await svc.add_prechunked_document(app_id=app_id, kb_id=kb_id, title="too big", chunks=huge)

    # No chunks at all is rejected too.
    with pytest.raises(ValidationError):
        await svc.add_prechunked_document(app_id=app_id, kb_id=kb_id, title="empty", chunks=[{"text": "  "}])


@pytest.mark.asyncio
async def test_reindex_external_preserves_chunks_auto_rechunks(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, p2 = _patch_embeddings()

    with p1, p2:
        ext = await KbIngestionService(db_session).add_prechunked_document(
            app_id=app_id, kb_id=kb_id, title="ext",
            chunks=[{"text": "Alpha.", "metadata": _DOCLING_META, "embed_text": "H\nAlpha."},
                    {"text": "Beta."}],
        )
        before = await _chunk_rows(db_session, app_id, ext.id)

        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{ext.id}/reindex", headers=headers,
        )
        assert r.status_code == 200, r.text
        assert r.json()["status"] == "ready"
        assert r.json()["chunking"] == "external"

        after = await _chunk_rows(db_session, app_id, ext.id)
        # Same chunk ids, content, metadata — only the vectors were rewritten.
        assert [r.id for r in after] == [r.id for r in before]
        assert [r.content for r in after] == ["Alpha.", "Beta."]
        assert after[0].embed_text == "H\nAlpha."
        meta = after[0].metadata_json
        if isinstance(meta, str):
            meta = json.loads(meta)
        assert meta == _DOCLING_META

        # An auto (char-chunked) doc still re-chunks: chunk rows are replaced.
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/text", headers=headers,
            json={"title": "auto doc", "body": "Some pasted text to chunk."},
        )
        assert r.status_code == 201, r.text
        auto_id = r.json()["id"]
        assert r.json()["chunking"] == "auto"
        auto_before = await _chunk_rows(db_session, app_id, auto_id)

        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{auto_id}/reindex", headers=headers,
        )
        assert r.status_code == 200, r.text
        auto_after = await _chunk_rows(db_session, app_id, auto_id)
        assert len(auto_after) == len(auto_before)
        assert set(r.id for r in auto_after).isdisjoint(set(r.id for r in auto_before))


@pytest.mark.asyncio
async def test_search_returns_metadata_and_chunk_index(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, p2 = _patch_embeddings()

    with p1, p2:
        await KbIngestionService(db_session).add_prechunked_document(
            app_id=app_id, kb_id=kb_id, title="external doc",
            chunks=[{"text": "Docling chunk.", "metadata": _DOCLING_META, "embed_text": "H\nDocling chunk."}],
        )
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/text", headers=headers,
            json={"title": "legacy doc", "body": "Char-chunked text."},
        )
        assert r.status_code == 201, r.text

        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/search", headers=headers,
            json={"query": "anything", "top_k": 10},
        )
        assert r.status_code == 200, r.text
        results = r.json()

    by_title = {x["source_title"]: x for x in results}
    ext = by_title["external doc"]
    assert ext["chunk_index"] == 0
    assert ext["metadata"] == _DOCLING_META
    legacy = by_title["legacy doc"]
    assert legacy["metadata"] is None
    assert legacy["chunk_index"] == 0


@pytest.mark.asyncio
async def test_chunks_export(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, _ = _patch_embeddings()
    with p1:
        doc = await KbIngestionService(db_session).add_prechunked_document(
            app_id=app_id, kb_id=kb_id, title="exportable", chunks=[
                {"text": "One.", "metadata": _DOCLING_META, "embed_text": "H\nOne."},
                {"text": "Two."},
            ],
            filename="exportable.pdf",
        )

    r = await client.get(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc.id}/chunks/export", headers=headers,
    )
    assert r.status_code == 200, r.text
    assert "attachment" in r.headers["content-disposition"]
    assert f"kb-doc-{doc.id[:8]}-chunks.json" in r.headers["content-disposition"]
    payload = r.json()
    assert payload["document_id"] == doc.id
    assert payload["knowledge_base_id"] == kb_id
    assert payload["chunking"] == "external"
    assert payload["chunk_count"] == 2
    assert payload["source_filename"] == "exportable.pdf"
    assert [c["chunk_index"] for c in payload["chunks"]] == [0, 1]
    assert payload["chunks"][0] == {
        "chunk_index": 0, "content": "One.", "embed_text": "H\nOne.", "metadata": _DOCLING_META,
    }
    assert "embedding" not in json.dumps(payload)


@pytest.mark.asyncio
async def test_file_download_404_without_attachment(super_admin_client):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, _ = _patch_embeddings()
    with p1:
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/text", headers=headers,
            json={"title": "no file", "body": "text only"},
        )
        assert r.status_code == 201, r.text
        doc_id = r.json()["id"]
        assert r.json()["source_attachment_id"] is None

    r = await client.get(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/file", headers=headers,
    )
    assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_file_upload_persists_and_downloads_original(super_admin_client):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    fake = FakeStorageBackend()
    p1, _ = _patch_embeddings()

    # The KB archival path writes straight to storage, bypassing
    # AttachmentService.upload's allowlist on purpose (it must accept any
    # MIME type, even ones the allowlist rejects).
    body = b"plain text knowledge\nline two"
    with p1, \
         patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=fake)), \
         patch("app.services.attachment_service.get_storage_backend", new=AsyncMock(return_value=fake)):
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/file", headers=headers,
            files={"file": ("notes.txt", body, "text/plain")},
        )
        assert r.status_code == 201, r.text
        doc = r.json()
        assert doc["source_attachment_id"] is not None
        assert doc["chunking"] == "auto"
        assert len(fake.blobs) == 1

        r = await client.get(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc['id']}/file", headers=headers,
        )
        assert r.status_code == 200, r.text
        assert r.content == body
        assert "attachment" in r.headers["content-disposition"]
        assert "notes.txt" in r.headers["content-disposition"]


@pytest.mark.asyncio
async def test_file_url_for_preview(super_admin_client):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    fake = FakeStorageBackend(sas=True)
    p1, _ = _patch_embeddings()

    with p1, \
         patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=fake)), \
         patch("app.services.attachment_service.get_storage_backend", new=AsyncMock(return_value=fake)):
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/file", headers=headers,
            files={"file": ("report.txt", b"plain text body", "text/plain")},
        )
        assert r.status_code == 201, r.text
        doc_id = r.json()["id"]

        # SAS-capable backend → signed URL keeping the filename (extension
        # drives the preview modal's image/pdf detection).
        r = await client.get(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/file/url", headers=headers,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["url"].startswith("https://fake.blob.local/")
        assert "report.txt?sig=" in body["url"]
        assert body["filename"] == "report.txt"
        assert body["content_type"] == "text/plain"

        # No SAS capability → proxy fallback must be the KB-scoped file
        # endpoint (the record-scoped /files proxy applies record RLS).
        fake.sas = False
        r = await client.get(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/file/url", headers=headers,
        )
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["url"].endswith(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/file"
        )
        assert body["expires_in"] == 0

    # Doc without an archived original → 404.
    with p1:
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/text", headers=headers,
            json={"title": "no file", "body": "text only"},
        )
        assert r.status_code == 201, r.text
        r = await client.get(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{r.json()['id']}/file/url", headers=headers,
        )
        assert r.status_code == 404, r.text


@pytest.mark.asyncio
async def test_file_upload_without_storage_backend_still_ingests(super_admin_client):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, _ = _patch_embeddings()
    with p1, patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=None)):
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/file", headers=headers,
            files={"file": ("notes.txt", b"content without blob storage", "text/plain")},
        )
        assert r.status_code == 201, r.text
        assert r.json()["source_attachment_id"] is None
        assert r.json()["status"] == "ready"


@pytest.mark.asyncio
async def test_tool_handler_includes_metadata(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    fake_results = [{
        "content": "Passage.", "score": 0.87654321, "source_title": "Doc",
        "document_id": "d-1", "knowledge_base_id": kb_id,
        "chunk_index": 3, "metadata": _DOCLING_META,
    }]
    with patch.object(KnowledgeBaseService, "search", new=AsyncMock(return_value=fake_results)):
        out = await kb_search_tool(
            db=db_session, app_id=app_id, actor_id=None,
            input_data={"query": "q", "knowledge_base_name": "fileskb"},
        )
    item = out["results"][0]
    assert item["chunk_index"] == 3
    assert item["metadata"] == _DOCLING_META
    assert item["score"] == 0.8765


@pytest.mark.asyncio
async def test_search_tool_requires_kb_name_and_lists_available(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, _ = await _mk_kb(client, headers)
    with pytest.raises(ValidationError) as exc:
        await kb_search_tool(db=db_session, app_id=app_id, actor_id=None, input_data={"query": "q"})
    assert "knowledge_base_name" in exc.value.message
    assert "fileskb" in exc.value.message  # error is self-healing: names the available KBs


@pytest.mark.asyncio
async def test_search_tool_unknown_kb_notes_available(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, _ = await _mk_kb(client, headers)
    out = await kb_search_tool(
        db=db_session, app_id=app_id, actor_id=None,
        input_data={"query": "q", "knowledge_base_name": "ghost"},
    )
    assert out["results"] == []
    assert "ghost" in out["note"]
    assert "fileskb" in out["note"]


@pytest.mark.asyncio
async def test_list_kb_tool_returns_metadata_and_skips_templates(super_admin_client, db_session):
    client, headers = super_admin_client
    org_id, app_id, _ = await _mk_kb(client, headers)
    r = await client.post(
        f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers,
        json={"name": "policies", "description": "HR policies"},
    )
    assert r.status_code == 201, r.text
    policies_id = r.json()["id"]
    # `kb_documents` is Tier B and `knowledge_bases` is not — the document goes
    # to the app's shard, the KB row stays control-side. The tool below reads
    # both and stitches them, which is why this seed has to straddle the two.
    kb_data = await data_for_app(db_session, app_id)
    kb_data.add(KbDocument(
        knowledge_base_id=policies_id, app_id=app_id, title="Handbook",
        source_type="text", raw_text="x", status="ready",
    ))
    await kb_data.flush()
    # The template bank must not be listed — its docs are never embedded.
    db_session.add(KnowledgeBase(app_id=app_id, org_id=org_id, name="Templates", purpose="templates"))
    await db_session.flush()

    out = await kb_list_tool(db=db_session, app_id=app_id, actor_id=None, input_data={})
    by_name = {k["name"]: k for k in out["knowledge_bases"]}
    assert set(by_name) == {"fileskb", "policies"}
    assert by_name["policies"]["description"] == "HR policies"
    assert by_name["policies"]["document_count"] == 1
    assert by_name["fileskb"]["document_count"] == 0


@pytest.mark.asyncio
async def test_kb_tools_respect_agent_allowlist(super_admin_client, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    r = await client.post(f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers, json={"name": "policies"})
    assert r.status_code == 201, r.text
    agent = Agent(app_id=app_id, name="QA Agent")
    db_session.add(agent)
    await db_session.flush()
    db_session.add(AgentKnowledgeBase(agent_id=agent.id, knowledge_base_id=kb_id))
    await db_session.flush()

    set_current_agent_id(agent.id)
    try:
        listed = await kb_list_tool(db=db_session, app_id=app_id, actor_id=None, input_data={})
        searched = await kb_search_tool(
            db=db_session, app_id=app_id, actor_id=None,
            input_data={"query": "q", "knowledge_base_name": "policies"},
        )
    finally:
        set_current_agent_id(None)
    assert [k["name"] for k in listed["knowledge_bases"]] == ["fileskb"]
    # A KB outside the allow-list is not searchable, even by exact name.
    assert searched["results"] == []
    assert "policies" in searched["note"]


@pytest.mark.asyncio
async def test_non_member_forbidden_on_new_endpoints(super_admin_client, test_user, db_session):
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, _ = _patch_embeddings()
    with p1:
        doc = await KbIngestionService(db_session).add_prechunked_document(
            app_id=app_id, kb_id=kb_id, title="private", chunks=[{"text": "secret"}],
        )

    outsider = test_user["headers"]
    r = await client.get(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc.id}/chunks/export", headers=outsider,
    )
    assert r.status_code in (401, 403), r.text
    r = await client.get(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc.id}/file", headers=outsider,
    )
    assert r.status_code in (401, 403), r.text
    r = await client.get(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc.id}/file/url", headers=outsider,
    )
    assert r.status_code in (401, 403), r.text


@pytest.mark.asyncio
async def test_kb_deletes_require_config_access(super_admin_client, db_session):
    """Pins the contract the custom-page Pike SDK relies on: any app member can
    list KBs and documents, but document/KB deletion 403s for non-admin roles
    with a populated error.message (surfaced verbatim by the page bridge)."""
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, _ = _patch_embeddings()
    with p1:
        doc = await KbIngestionService(db_session).add_prechunked_document(
            app_id=app_id, kb_id=kb_id, title="keepme", chunks=[{"text": "content"}],
        )

    # A Viewer member: has knowledge_base:view but neither edit nor delete.
    sfx = uuid.uuid4().hex[:8]
    email = f"kb-viewer-{sfx}@example.com"
    await client.post("/api/v1/auth/register", json={
        "email": email, "password": "Password123!", "full_name": "KB Viewer"})
    r = await client.post("/api/v1/auth/login", json={"email": email, "password": "Password123!"})
    assert r.status_code == 200
    viewer_hdrs = {"Authorization": f"Bearer {r.json()['access_token']}"}
    viewer_id = (await db_session.execute(select(User.id).where(User.email == email))).scalar_one()
    roles = (await db_session.execute(select(Role).where(Role.app_id == app_id))).scalars().all()
    viewer_role = next(x for x in roles if x.name == "Viewer")
    db_session.add(AppMembership(id=str(uuid.uuid4()), app_id=app_id, user_id=viewer_id, role_id=viewer_role.id))
    await db_session.commit()

    # Lists work for any member (Pike.listKnowledgeBases / Pike.listDocuments).
    r = await client.get(f"/api/v1/apps/{app_id}/knowledge-bases", headers=viewer_hdrs)
    assert r.status_code == 200, r.text
    r = await client.get(f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents", headers=viewer_hdrs)
    assert r.status_code == 200, r.text

    # Deletes 403 with a message (Pike.deleteDocument / Pike.deleteKnowledgeBase
    # reject with exactly this text via bridgeError).
    r = await client.delete(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc.id}", headers=viewer_hdrs,
    )
    assert r.status_code == 403, r.text
    assert r.json()["error"]["message"]
    r = await client.delete(f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}", headers=viewer_hdrs)
    assert r.status_code == 403, r.text
    assert r.json()["error"]["message"]

    # Nothing was deleted.
    r = await client.get(f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents", headers=headers)
    assert r.status_code == 200, r.text
    assert len(r.json()) == 1


_CTX_BODY = (
    "# Overview\n\n"
    + "Alpha beta gamma delta epsilon zeta eta. " * 12
    + "\n\n## Transformer Specs\n\n"
    + "The contractor shall furnish all materials for the transformer. " * 10
)


async def _set_chunking(db, kb_id: str, size: int, overlap: int) -> None:
    """Pin chunk geometry so multi-chunk expectations don't ride the platform
    default (2000 since migration 178)."""
    await db.execute(
        text("UPDATE knowledge_bases SET chunk_size = :s, chunk_overlap = :o WHERE id = :id"),
        {"s": size, "o": overlap, "id": kb_id},
    )
    await db.commit()


@pytest.mark.asyncio
async def test_auto_chunks_embed_contextualized_strings(super_admin_client, db_session):
    """TC-kb-024: the embedded string is `title — breadcrumb\\n\\ncontent`,
    stored in embed_text; content stays clean; token_count follows embed_text."""
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    await _set_chunking(db_session, kb_id, 300, 0)
    p1, _ = _patch_embeddings()

    with p1 as embed_mock:
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/text", headers=headers,
            json={"title": "Carlos_Substation.pdf", "body": _CTX_BODY},
        )
        assert r.status_code == 201, r.text
        doc_id = r.json()["id"]

    embedded = embed_mock.await_args.args[1]
    rows = await _chunk_rows(db_session, app_id, doc_id)
    assert len(rows) >= 3
    assert embedded == [r.embed_text for r in rows]
    for row in rows:
        assert row.embed_text.startswith("Carlos_Substation.pdf — Overview")
        assert row.embed_text.endswith(f"\n\n{row.content}")
        assert not row.content.startswith("Carlos_Substation.pdf")  # content stays clean
        assert row.token_count == len(row.embed_text) // 4
    # Chunks in the second section carry the deeper breadcrumb.
    assert rows[-1].embed_text.startswith("Carlos_Substation.pdf — Overview > Transformer Specs\n\n")


@pytest.mark.asyncio
async def test_untitled_no_headings_embed_text_null(super_admin_client, db_session):
    """TC-kb-024: pasted text with the "Untitled" sentinel and no headings adds
    no prefix — content is embedded verbatim and embed_text stays NULL."""
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    p1, _ = _patch_embeddings()

    with p1 as embed_mock:
        doc = await KbIngestionService(db_session).add_text_document(
            app_id=app_id, kb_id=kb_id, title="",
            body="Plain pasted text with no headings at all.", actor_id=None,
        )
    assert doc.title == "Untitled"
    rows = await _chunk_rows(db_session, app_id, doc.id)
    assert len(rows) == 1
    assert rows[0].embed_text is None
    assert embed_mock.await_args.args[1] == [rows[0].content]


@pytest.mark.asyncio
async def test_auto_reindex_regenerates_embed_text(super_admin_client, db_session):
    """TC-kb-024: auto reindex re-chunks from raw_text — new chunk rows carry
    the same contextualized embed_text."""
    client, headers = super_admin_client
    _, app_id, kb_id = await _mk_kb(client, headers)
    await _set_chunking(db_session, kb_id, 300, 0)
    p1, _ = _patch_embeddings()

    with p1:
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/text", headers=headers,
            json={"title": "spec.md", "body": _CTX_BODY},
        )
        assert r.status_code == 201, r.text
        doc_id = r.json()["id"]
        before = await _chunk_rows(db_session, app_id, doc_id)

        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc_id}/reindex", headers=headers,
        )
        assert r.status_code == 200, r.text

    after = await _chunk_rows(db_session, app_id, doc_id)
    assert set(r.id for r in after).isdisjoint(set(r.id for r in before))  # rows replaced
    assert [r.content for r in after] == [r.content for r in before]
    assert [r.embed_text for r in after] == [r.embed_text for r in before]
    assert all(r.embed_text and r.embed_text.startswith("spec.md — ") for r in after)
