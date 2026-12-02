"""Module: `app/api/routes/knowledge_bases.py` — per-app RAG collections.

A knowledge base is a collection of documents an agent can search. Thirteen
routes cover the collection, its documents (pasted text or uploaded file), the
original files behind them, and a retrieval playground.

Four properties this suite is built around:

* **a KB spans two databases.** `knowledge_bases` is configuration and lives in
  the control database; `kb_documents` and `kb_chunks` grow with what the app
  ingests and live on the org's shard. Every assertion that a document appears,
  disappears or carries a count is therefore also a check that the two planes
  were addressed correctly — a mistake there does not fail quietly, it raises
  `UndefinedTable`;
* **ingestion needs an embeddings provider and these apps have none.** That is
  not a gap in the coverage, it is the most common production failure and it
  has a precise contract: the document row is persisted as `failed` with the
  provider's message attached, *then* the error is raised. A user who uploads a
  file against a half-configured app must be able to see why in the UI, so the
  tests below assert the wreckage as carefully as the happy path;
* **one path ingests with no provider at all** — a body with nothing to index
  produces zero chunks and never reaches the embedder, which is what makes the
  non-embedding half of the pipeline testable end to end;
* **`knowledge_base` is one resource type with five distinct actions**
  (view / create / edit / delete / run), and the built-in roles split across
  them: a Viewer may read a KB but not search it, a Contributor may search it
  but not add to it. Each route is pinned to the action it actually checks.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

# The cap itself, not a copy of it. It has been raised once already (10 MB →
# 50 MB) without this test moving, which turned the refusal into a silent pass.
from app.api.routes.knowledge_bases import _MAX_UPLOAD

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def kbs_url(app) -> str:
    return f"/apps/{app['id']}/knowledge-bases"


@pytest.fixture
async def kb(admin: Api, kbs_url) -> dict:
    return await admin.ok("POST", kbs_url, 201, json={
        "name": unique("KB"), "description": "fixture knowledge base",
    })


@pytest.fixture
async def empty_document(admin: Api, kbs_url, kb) -> dict:
    """A document that ingests completely without an embeddings provider.

    A body with no indexable text produces no chunks, and `_process` returns
    `ready` before it would have called the embedder. It is the one way to get
    a real, fully-ingested document in an app with no AI configured — so the
    document-level routes are exercised against a row the service wrote rather
    than one the test inserted.
    """
    return await admin.ok("POST", f"{kbs_url}/{kb['id']}/documents/text", 201, json={
        "title": "Blank page", "body": "   \n\n   ",
    })


@pytest.fixture
def seed_chunks():
    """Attach chunks to a document directly, without embedding them.

    `kb_chunks.embedding` is nullable, and the export route never selects it —
    so chunks written this way are exactly what export has to serve, and no
    provider is needed to produce them.
    """
    from ..conftest import TestSessionLocal

    async def _seed(app_id: str, kb_id: str, doc_id: str, pieces: list[str]) -> None:
        async with TestSessionLocal() as session:
            for index, content in enumerate(pieces):
                await session.execute(
                    text(
                        "INSERT INTO kb_chunks (id, document_id, knowledge_base_id, app_id, "
                        "chunk_index, content, token_count, metadata_json, embed_text, "
                        "created_at, updated_at) "
                        "VALUES (:id, :doc, :kb, :app, :idx, :content, :tok, "
                        "CAST(:meta AS JSON), :embed_text, now(), now())"
                    ),
                    {
                        "id": str(uuid.uuid4()), "doc": doc_id, "kb": kb_id, "app": app_id,
                        "idx": index, "content": content, "tok": len(content) // 4,
                        "meta": '{"page_start": 1, "page_end": 1}',
                        "embed_text": f"Blank page — {content}",
                    },
                )
            await session.commit()

    return _seed


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


# ── The collection ────────────────────────────────────────────────────────────


async def test_creating_a_knowledge_base(admin: Api, app, kbs_url):
    body = await admin.ok("POST", kbs_url, 201, json={
        "name": "Support Docs", "description": "everything the agent should know",
    })
    assert body["name"] == "Support Docs"
    assert body["app_id"] == app["id"]
    assert body["document_count"] == 0


async def test_the_embedding_model_is_pinned_at_creation(admin: Api, kbs_url):
    """Chunks embedded by different models are not comparable, so the model is
    fixed per-KB rather than read from configuration at search time. A later
    change to the app's provider cannot silently poison an existing index.
    """
    body = await admin.ok("POST", kbs_url, 201, json={"name": unique("KB")})
    assert body["embedding_provider"] == "azure_openai"
    assert body["embedding_model"] == "text-embedding-3-small"
    assert body["embedding_dim"] == 1536


async def test_an_ordinary_knowledge_base_has_no_special_purpose(admin: Api, kbs_url):
    """`purpose` marks the app's document-template bank, which is created
    through its own route. Nothing a user creates here may claim it."""
    body = await admin.ok("POST", kbs_url, 201, json={"name": unique("KB"), "purpose": "templates"})
    assert body["purpose"] is None


async def test_a_name_is_required(admin: Api, kbs_url):
    for payload in ({}, {"name": ""}):
        r = await admin.post(kbs_url, json=payload)
        assert r.status_code == 422, f"{payload} -> {r.status_code}"


async def test_a_knowledge_base_is_listed(admin: Api, kbs_url, kb):
    assert_contains(await admin.ok("GET", kbs_url), kb["id"], "knowledge base")


async def test_the_listing_is_scoped_to_the_app(admin: Api, org, kbs_url, kb):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    assert_excludes(
        await admin.ok("GET", f"/apps/{other['id']}/knowledge-bases"), kb["id"], "knowledge base"
    )


async def test_another_apps_knowledge_base_is_not_found(admin: Api, org, kb):
    """404 rather than 403: the id belongs to a tenant this request is not
    addressing, so the honest answer is that it does not exist here."""
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    r = await admin.get(f"/apps/{other['id']}/knowledge-bases/{kb['id']}")
    assert r.status_code == 404, r.text


async def test_an_unknown_knowledge_base_is_not_found(admin: Api, kbs_url):
    r = await admin.get(f"{kbs_url}/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


async def test_deleting_a_knowledge_base(admin: Api, kbs_url, kb):
    await admin.ok("DELETE", f"{kbs_url}/{kb['id']}", 204)

    assert (await admin.get(f"{kbs_url}/{kb['id']}")).status_code == 404
    assert_excludes(await admin.ok("GET", kbs_url), kb["id"], "knowledge base")


async def test_deleting_an_unknown_knowledge_base_is_not_found(admin: Api, kbs_url):
    r = await admin.delete(f"{kbs_url}/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


# ── Documents ─────────────────────────────────────────────────────────────────


async def test_a_new_knowledge_base_has_no_documents(admin: Api, kbs_url, kb):
    assert await admin.ok("GET", f"{kbs_url}/{kb['id']}/documents") == []


async def test_a_body_with_nothing_to_index_is_ready_with_no_chunks(
    admin: Api, kbs_url, kb, empty_document
):
    """Not an error: there is nothing wrong with the document, there is simply
    nothing in it to retrieve. Marking it `failed` would send the user looking
    for a problem with their provider that does not exist.
    """
    assert empty_document["status"] == "ready"
    assert empty_document["chunk_count"] == 0
    assert empty_document["error"] is None
    assert empty_document["source_type"] == "text"
    assert empty_document["chunking"] == "auto"


async def test_a_document_is_listed_and_counted(admin: Api, kbs_url, kb, empty_document):
    docs = await admin.ok("GET", f"{kbs_url}/{kb['id']}/documents")
    assert_contains(docs, empty_document["id"], "document")

    detail = await admin.ok("GET", f"{kbs_url}/{kb['id']}")
    assert detail["document_count"] == 1, (
        "the count is read from the org's shard while the KB itself is "
        "control-plane; a wrong session here reads zero"
    )


async def test_ingestion_reports_the_missing_provider(admin: Api, kbs_url, kb):
    """Embedding is the stage that needs configuration, and it names itself."""
    r = await admin.post(f"{kbs_url}/{kb['id']}/documents/text", json={
        "title": "Real content", "body": "Pike is a low-code platform. " * 20,
    })
    assert r.status_code == 400, r.text
    assert _error(r)["code"] == "EMBEDDINGS_NOT_CONFIGURED"


async def test_a_failed_document_is_kept_so_it_can_be_retried(admin: Api, kbs_url, kb):
    """A document whose first ingestion fails is kept as `failed` so the user can fix the
    cause and press Reindex. Regression: `_create_doc` only flushed the new row, so the
    rollback that opens `_mark_failed` discarded it and the upload vanished entirely.
    """
    await admin.post(f"{kbs_url}/{kb['id']}/documents/text", json={
        "title": "Real content", "body": "Pike is a low-code platform. " * 20,
    })

    docs = await admin.ok("GET", f"{kbs_url}/{kb['id']}/documents")
    failed = next((d for d in docs if d["title"] == "Real content"), None)
    assert failed is not None, (
        "the document vanished with its own failure; nothing is left to retry"
    )
    assert failed["status"] == "failed"
    assert failed["error"] and "EMBEDDINGS" in failed["error"].upper()
    assert failed["chunk_count"] == 0
    assert failed["char_count"] > 0, "the extracted text was measured before embedding"


async def test_a_text_document_needs_a_title_and_a_body(admin: Api, kbs_url, kb):
    for payload in (
        {"body": "text"},
        {"title": "t"},
        {"title": "", "body": "text"},
        {"title": "t", "body": ""},
    ):
        r = await admin.post(f"{kbs_url}/{kb['id']}/documents/text", json=payload)
        assert r.status_code == 422, f"{payload} -> {r.status_code}"


async def test_an_uploaded_file_is_extracted_before_it_is_embedded(admin: Api, kbs_url, kb):
    """Extraction and embedding are separate stages, and only the second needs
    a provider — so the upload path is reachable here as long as the extracted
    text yields no chunks. The file's bytes still have to arrive as measured
    text, which is what proves extraction ran.
    """
    content = b"   \n   \t   \n"
    doc = await admin.ok(
        "POST", f"{kbs_url}/{kb['id']}/documents/file", 201,
        files={"file": ("notes.txt", content, "text/plain")},
    )
    assert doc["source_type"] == "file"
    assert doc["source_filename"] == "notes.txt"
    assert doc["title"] == "notes.txt", "the filename is the document's title"
    assert doc["mime_type"] == "text/plain"
    assert doc["char_count"] == len(content), "the file was not decoded intact"
    assert doc["status"] == "ready"


async def test_an_uploaded_file_reports_the_missing_provider(admin: Api, kbs_url, kb):
    r = await admin.post(
        f"{kbs_url}/{kb['id']}/documents/file",
        files={"file": ("notes.txt", b"Pike knowledge base upload. " * 20, "text/plain")},
    )
    assert r.status_code == 400, r.text
    assert _error(r)["code"] == "EMBEDDINGS_NOT_CONFIGURED"


async def test_an_oversized_upload_is_refused(admin: Api, kbs_url, kb):
    """The cap matters because ingestion runs inside the request — extraction,
    chunking and embedding all hold a worker. The route reads the whole body
    before measuring it, so one byte over is the only way to provoke this."""
    r = await admin.post(
        f"{kbs_url}/{kb['id']}/documents/file",
        files={"file": ("huge.txt", b"x" * (_MAX_UPLOAD + 1), "text/plain")},
    )
    assert r.status_code == 422, r.text

    assert await admin.ok("GET", f"{kbs_url}/{kb['id']}/documents") == [], (
        "the rejected upload left a document row behind"
    )


async def test_deleting_a_document(admin: Api, kbs_url, kb, empty_document):
    await admin.ok("DELETE", f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}", 204)

    assert_excludes(
        await admin.ok("GET", f"{kbs_url}/{kb['id']}/documents"), empty_document["id"], "document"
    )
    assert (await admin.ok("GET", f"{kbs_url}/{kb['id']}"))["document_count"] == 0


async def test_deleting_an_unknown_document_is_not_found(admin: Api, kbs_url, kb):
    r = await admin.delete(f"{kbs_url}/{kb['id']}/documents/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


async def test_a_document_cannot_be_reached_through_another_knowledge_base(
    admin: Api, kbs_url, kb, empty_document
):
    """The document id alone is not authority — the KB in the path has to own
    it, or one KB's routes become a window onto another's documents."""
    other = await admin.ok("POST", kbs_url, 201, json={"name": unique("KB")})

    for method, suffix in (
        ("DELETE", ""), ("GET", "/chunks/export"), ("GET", "/file"), ("GET", "/file/url"),
    ):
        r = await admin.request(
            method, f"{kbs_url}/{other['id']}/documents/{empty_document['id']}{suffix}"
        )
        assert r.status_code == 404, f"{method} {suffix or '(delete)'} -> {r.status_code}"


async def test_reindex_is_scoped_to_the_knowledge_base_in_the_url(
    admin: Api, kbs_url, kb, empty_document
):
    """Regression: the route passed only `app_id` and `document_id` to `reindex`,
    so the KB in the URL was ignored — unlike every sibling document route,
    which 404s on a mismatch.
    """
    other = await admin.ok("POST", kbs_url, 201, json={"name": unique("KB")})
    r = await admin.post(
        f"{kbs_url}/{other['id']}/documents/{empty_document['id']}/reindex"
    )
    assert r.status_code == 404, (
        f"a document was reindexed through a KB that does not own it: {r.status_code}"
    )


async def test_reindexing_a_document_with_nothing_to_index(
    admin: Api, kbs_url, kb, empty_document
):
    """Reindex re-chunks from the stored `raw_text`, so it takes the same
    no-chunks shortcut and stays available on an app with no provider."""
    body = await admin.ok(
        "POST", f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}/reindex"
    )
    assert body["status"] == "ready"
    assert body["chunk_count"] == 0


async def test_reindexing_an_unknown_document_is_not_found(admin: Api, kbs_url, kb):
    r = await admin.post(f"{kbs_url}/{kb['id']}/documents/{uuid.uuid4()}/reindex")
    assert r.status_code == 404, r.text


# ── Chunk export ──────────────────────────────────────────────────────────────


async def test_exporting_a_documents_chunks(
    admin: Api, app, kbs_url, kb, empty_document, seed_chunks
):
    """The export is the only window onto what retrieval actually sees — it is
    how someone debugging a bad answer finds out the document was chunked
    badly, so it carries the chunk text and its provenance, in order.
    """
    await seed_chunks(app["id"], kb["id"], empty_document["id"], ["first piece", "second piece"])

    r = await admin.get(f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}/chunks/export")
    assert r.status_code == 200, r.text
    payload = r.json()

    assert payload["document_id"] == empty_document["id"]
    assert payload["knowledge_base_id"] == kb["id"]
    assert payload["title"] == "Blank page"
    assert payload["chunk_count"] == 2
    assert [c["content"] for c in payload["chunks"]] == ["first piece", "second piece"]
    assert payload["chunks"][0]["metadata"] == {"page_start": 1, "page_end": 1}
    assert payload["chunks"][0]["embed_text"] == "Blank page — first piece", (
        "the embedded string differs from the stored content, and the export is "
        "where that difference is visible"
    )


async def test_the_export_downloads_as_a_named_file(
    admin: Api, app, kbs_url, kb, empty_document, seed_chunks
):
    await seed_chunks(app["id"], kb["id"], empty_document["id"], ["only piece"])

    r = await admin.get(f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}/chunks/export")
    assert r.headers["content-type"].startswith("application/json")
    assert "attachment" in r.headers["content-disposition"]
    assert empty_document["id"][:8] in r.headers["content-disposition"]


async def test_exporting_a_document_with_no_chunks(admin: Api, kbs_url, kb, empty_document):
    r = await admin.get(f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}/chunks/export")
    assert r.status_code == 200, r.text
    assert r.json()["chunks"] == []


async def test_deleting_a_document_takes_its_chunks(
    admin: Api, app, kbs_url, kb, empty_document, seed_chunks
):
    """Both ends are on the shard, so the cascade is real and deletion must not
    leave orphaned chunks — they would keep surfacing in search results for a
    document that no longer exists."""
    await seed_chunks(app["id"], kb["id"], empty_document["id"], ["doomed"])
    await admin.ok("DELETE", f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}", 204)

    from ..conftest import TestSessionLocal
    async with TestSessionLocal() as session:
        left = (await session.execute(
            text("SELECT count(*) FROM kb_chunks WHERE document_id = :d"),
            {"d": empty_document["id"]},
        )).scalar_one()
    assert left == 0, f"{left} orphaned chunk(s) outlived their document"


# ── The original file ─────────────────────────────────────────────────────────


async def test_a_pasted_document_has_no_original_file(
    admin: Api, kbs_url, kb, empty_document
):
    """404 with a reason, not an empty download: there was never a file, which
    is different from the file having gone missing."""
    for suffix in ("/file", "/file/url"):
        r = await admin.get(f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}{suffix}")
        assert r.status_code == 404, f"{suffix} -> {r.status_code}"
        assert "original" in _error(r)["message"].lower()


# ── Retrieval ─────────────────────────────────────────────────────────────────


async def test_search_needs_the_embeddings_provider(admin: Api, kbs_url, kb):
    """Searching embeds the query, so the same provider that ingestion needs is
    needed to read — and the same error names it."""
    r = await admin.post(f"{kbs_url}/{kb['id']}/search", json={"query": "anything"})
    assert r.status_code == 400, r.text
    assert _error(r)["code"] == "EMBEDDINGS_NOT_CONFIGURED"


@pytest.mark.parametrize("payload", [
    {},
    {"query": ""},
    {"query": "x", "top_k": 0},
    {"query": "x", "top_k": 21},
])
async def test_the_search_request_is_bounded(admin: Api, kbs_url, kb, payload):
    """`top_k` caps the context an agent can pull into one prompt; unbounded it
    is both a cost and a prompt-stuffing lever."""
    r = await admin.post(f"{kbs_url}/{kb['id']}/search", json=payload)
    assert r.status_code == 422, f"{payload} -> {r.status_code}"


async def test_searching_an_unknown_knowledge_base_is_not_found(admin: Api, kbs_url):
    r = await admin.post(f"{kbs_url}/{uuid.uuid4()}/search", json={"query": "x"})
    assert r.status_code in (400, 404), r.text


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_viewer_may_read_a_knowledge_base(admin: Api, org, app, kbs_url, kb,
                                                  empty_document):
    viewer = await app_user(admin, org, app, "Viewer")

    assert_contains(await viewer.ok("GET", kbs_url), kb["id"], "knowledge base")
    await viewer.ok("GET", f"{kbs_url}/{kb['id']}")
    assert_contains(
        await viewer.ok("GET", f"{kbs_url}/{kb['id']}/documents"),
        empty_document["id"], "document",
    )
    await viewer.ok("GET", f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}/chunks/export")


async def test_a_viewer_may_not_search(admin: Api, org, app, kbs_url, kb):
    """Retrieval is `run`, not `view`. It costs an embedding call per query, so
    the read-only role that may look at the documents may not interrogate them.
    """
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.post(f"{kbs_url}/{kb['id']}/search", json={"query": "x"})
    assert r.status_code == 403, r.text


async def test_a_contributor_may_search_but_not_change_the_collection(
    admin: Api, org, app, kbs_url, kb, empty_document
):
    """The Contributor split in one test: `view` + `run` and nothing else. A
    knowledge base is what the app's agents know, so editing it is a design
    change even though adding a document feels like adding data.
    """
    contributor = await app_user(admin, org, app, "Contributor")

    search = await contributor.post(f"{kbs_url}/{kb['id']}/search", json={"query": "x"})
    assert search.status_code == 400, (
        f"a Contributor should pass the gate and reach the embedder: {search.status_code}"
    )

    denied = [
        ("POST", kbs_url, {"json": {"name": unique("KB")}}),
        ("DELETE", f"{kbs_url}/{kb['id']}", {}),
        ("POST", f"{kbs_url}/{kb['id']}/documents/text", {"json": {"title": "t", "body": "b"}}),
        ("DELETE", f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}", {}),
        ("POST", f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}/reindex", {}),
    ]
    for method, url, kw in denied:
        r = await contributor.request(method, url, **kw)
        assert r.status_code == 403, f"{method} {url} -> {r.status_code}: {r.text[:200]}"


async def test_an_outsider_is_refused(member: Api, kbs_url, kb):
    for method, url in (
        ("GET", kbs_url),
        ("POST", kbs_url),
        ("GET", f"{kbs_url}/{kb['id']}"),
        ("DELETE", f"{kbs_url}/{kb['id']}"),
        ("GET", f"{kbs_url}/{kb['id']}/documents"),
        ("POST", f"{kbs_url}/{kb['id']}/search"),
    ):
        r = await member.request(method, url, json={"name": "x", "query": "x"})
        assert r.status_code in (403, 404), f"{method} {url} -> {r.status_code}"


async def test_anonymous_callers_are_rejected(anon, kbs_url, kb, empty_document):
    doc_url = f"{kbs_url}/{kb['id']}/documents/{empty_document['id']}"
    for method, url in (
        ("GET", kbs_url),
        ("POST", kbs_url),
        ("GET", f"{kbs_url}/{kb['id']}"),
        ("DELETE", f"{kbs_url}/{kb['id']}"),
        ("GET", f"{kbs_url}/{kb['id']}/documents"),
        ("POST", f"{kbs_url}/{kb['id']}/documents/text"),
        ("POST", f"{kbs_url}/{kb['id']}/search"),
        ("DELETE", doc_url),
        ("POST", f"{doc_url}/reindex"),
        ("GET", f"{doc_url}/chunks/export"),
        ("GET", f"{doc_url}/file"),
        ("GET", f"{doc_url}/file/url"),
    ):
        r = await anon(method, url, json={"name": "x", "query": "x", "title": "t", "body": "b"})
        assert r.status_code in (401, 403), f"{method} {url} -> {r.status_code}"
