"""Knowledge bases crossing an app export/import — `export_import_service.py`.

Until this change a KB did not travel at all. An exported app arrived with no
documents, no chunks and no agent allow-lists, and — the part that failed
silently rather than visibly — a workflow's `generate_document` step arrived
still naming an attachment id belonging to the app it was exported FROM.

The properties these tests are organized around:

* **text always travels, vectors are opt-in.** `raw_text` is what `reindex`
  rebuilds from, so a bundle carrying it can always be made searchable in the
  target. The vectors are ~20 KB of float text per chunk and the target can
  regenerate them, so they ride only when asked for — and the manifest says
  which of the two happened.
* **a vector that travels travels exactly.** Export reads `embedding::text` and
  import writes it back through a double cast. No float is re-parsed on the
  way, and no embedding API is called by an import — a document whose vectors
  cannot be reused lands `pending` with its text, not a surprise bill.
* **converge, never drop.** A KB's documents are the user's own content and its
  vectors cost money, so neither an import nor a re-sync may delete them.
  Knowledge bases are deliberately absent from `_wipe_derived`, and a document
  whose title is already in the target is left alone and reported.
* **an empty allow-list is a decision.** Zero `agent_knowledge_bases` rows means
  "search every KB in the app", so an agent that exported unrestricted has to
  import unrestricted rather than inherit the target's links.

What the environment permits
----------------------------
These apps have no embeddings provider and no blob storage. Neither is a gap:
documents and chunks are seeded directly through the session (as
`test_knowledge_bases.py` already does), which is both the only way to get real
vectors here and a faithful stand-in — export reads the same rows either way.
The attachment-byte half of the template path cannot run without storage, so
what is pinned here is the refusal it produces: the ref is preserved and named,
never silently blanked.
"""
from __future__ import annotations

import io
import json
import uuid
import zipfile

import pytest
from sqlalchemy import text

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


# ── Helpers ───────────────────────────────────────────────────────────────────


def _archive(response) -> zipfile.ZipFile:
    assert response.status_code == 200, response.text
    return zipfile.ZipFile(io.BytesIO(response.content))


def _manifest(response) -> dict:
    return json.loads(_archive(response).read("manifest.json"))


def _upload(content: bytes, name: str = "bundle.zip") -> dict:
    return {"file": (name, content, "application/zip")}


def _vector(seed: int, dim: int = 1536) -> str:
    """A pgvector literal with values that are NOT round numbers.

    `0.5` survives any amount of float sloppiness; `0.1234567` does not. The
    point of these tests is that the exact bytes come back, so the fixture has
    to be able to tell the difference.
    """
    return "[" + ",".join(f"{(seed + i) * 0.0001234567:.7f}" for i in range(dim)) + "]"


async def _stored_vectors(app_id: str, title: str) -> list[str]:
    """What Postgres actually holds for one document, in chunk order.

    `embedding` is pgvector's float4, so a seeded 7-decimal literal is NOT the
    literal that comes back out — the storage rounds it. What has to be exact
    is source-to-target, so the stored form is the yardstick rather than the
    string the fixture happened to write.
    """
    from ..conftest import TestSessionLocal

    async with TestSessionLocal() as session:
        return list((await session.execute(
            text(
                "SELECT c.embedding::text FROM kb_chunks c "
                "JOIN kb_documents d ON d.id = c.document_id "
                "WHERE c.app_id = :app AND d.title = :title ORDER BY c.chunk_index"
            ),
            {"app": app_id, "title": title},
        )).scalars().all())


def _kb_of(manifest: dict, name: str) -> dict:
    kbs = [k for k in manifest.get("knowledge_bases") or [] if k["name"] == name]
    assert kbs, f"{name!r} not in {[k['name'] for k in manifest.get('knowledge_bases') or []]}"
    return kbs[0]


def _issue_kinds(body: dict) -> set[str]:
    return {i["kind"] for i in body.get("issues") or []}


# ── Fixtures ──────────────────────────────────────────────────────────────────


@pytest.fixture
def kbs_url(app) -> str:
    return f"/apps/{app['id']}/knowledge-bases"


@pytest.fixture
def export_url(app) -> str:
    return f"/apps/{app['id']}/export"


@pytest.fixture
def import_url(org) -> str:
    return f"/orgs/{org['id']}/apps/import"


@pytest.fixture
def seed_document():
    """Insert a KB document and its chunks directly, vectors included.

    Ingestion needs an embeddings provider and these apps have none, so a
    document with real text and real vectors cannot be produced through the
    API. Export reads these rows, not the route that wrote them, so seeding is
    the faithful shortcut rather than a weaker substitute.
    """
    from ..conftest import TestSessionLocal

    async def _seed(
        app_id: str, kb_id: str, title: str, body: str,
        *, chunks: list[str] | None = None, embed: bool = True,
    ) -> str:
        doc_id = str(uuid.uuid4())
        async with TestSessionLocal() as session:
            pieces = chunks if chunks is not None else [body]
            await session.execute(
                text(
                    "INSERT INTO kb_documents (id, knowledge_base_id, app_id, title, "
                    "source_type, raw_text, status, char_count, chunk_count, chunking, "
                    "created_at, updated_at) "
                    "VALUES (:id, :kb, :app, :title, 'text', :body, 'ready', :chars, "
                    ":n, 'auto', now(), now())"
                ),
                {"id": doc_id, "kb": kb_id, "app": app_id, "title": title,
                 "body": body, "chars": len(body), "n": len(pieces)},
            )
            for index, content in enumerate(pieces):
                await session.execute(
                    text(
                        "INSERT INTO kb_chunks (id, document_id, knowledge_base_id, "
                        "app_id, chunk_index, content, token_count, embedding, "
                        "metadata_json, embed_text, created_at, updated_at) "
                        "VALUES (:id, :doc, :kb, :app, :idx, :content, :tok, "
                        "CAST(CAST(:emb AS text) AS vector), CAST(:meta AS JSON), "
                        ":embed_text, now(), now())"
                    ),
                    {"id": str(uuid.uuid4()), "doc": doc_id, "kb": kb_id, "app": app_id,
                     "idx": index, "content": content, "tok": len(content) // 4,
                     "emb": _vector(index + 1) if embed else None,
                     "meta": '{"page_start": 1}',
                     "embed_text": f"{title} — {content}"},
                )
            await session.commit()
        return doc_id

    return _seed


@pytest.fixture
def set_purpose():
    """Mark a KB as the app's document-template bank.

    `KnowledgeBaseCreate` has no `purpose` field — a template bank is created by
    `DocumentTemplateService`, not by the public route — so the column is set
    directly rather than through an API that deliberately does not expose it.
    """
    from ..conftest import TestSessionLocal

    async def _set(kb_id: str, purpose: str | None = "templates") -> None:
        async with TestSessionLocal() as session:
            await session.execute(
                text("UPDATE knowledge_bases SET purpose = :p WHERE id = :id"),
                {"p": purpose, "id": kb_id},
            )
            await session.commit()

    return _set


@pytest.fixture
def link_agent():
    """Put an agent on a KB's allow-list.

    `agent_knowledge_bases` has no route of its own — the rows are read by the
    KB search system tool — so the link is written the only way it can be.
    """
    from ..conftest import TestSessionLocal

    async def _link(agent_id: str, kb_id: str) -> None:
        async with TestSessionLocal() as session:
            await session.execute(
                text(
                    "INSERT INTO agent_knowledge_bases (agent_id, knowledge_base_id) "
                    "VALUES (:a, :k)"
                ),
                {"a": agent_id, "k": kb_id},
            )
            await session.commit()

    return _link


@pytest.fixture
def agent_kb_ids():
    """Which KBs an agent is restricted to, in the target app."""
    from ..conftest import TestSessionLocal

    async def _read(agent_id: str) -> list[str]:
        async with TestSessionLocal() as session:
            return list((await session.execute(
                text(
                    "SELECT knowledge_base_id FROM agent_knowledge_bases "
                    "WHERE agent_id = :a"
                ),
                {"a": agent_id},
            )).scalars().all())

    return _read


@pytest.fixture
async def kb(admin: Api, kbs_url) -> dict:
    return await admin.ok("POST", kbs_url, 201, json={
        "name": unique("Policies"), "description": "handbook",
    })


@pytest.fixture
async def populated(admin: Api, app, kb, seed_document) -> dict:
    """One KB, two documents, three chunks between them — all with vectors."""
    first = await seed_document(
        app["id"], kb["id"], "Safety Manual", "Hard hats are required.",
        chunks=["Hard hats are required.", "Boots too."],
    )
    second = await seed_document(
        app["id"], kb["id"], "Expenses Policy", "Receipts within 30 days.",
    )
    return {"kb": kb, "documents": [first, second]}


async def _export(api: Api, url: str, *, embeddings: bool = False) -> bytes:
    r = await api.get(url, params={"include_kb_embeddings": str(embeddings).lower()})
    assert r.status_code == 200, r.text
    return r.content


async def _kbs_of_app(api: Api, app_id: str) -> list[dict]:
    return await api.ok("GET", f"/apps/{app_id}/knowledge-bases")


async def _documents_of(api: Api, app_id: str, kb_id: str) -> list[dict]:
    return await api.ok("GET", f"/apps/{app_id}/knowledge-bases/{kb_id}/documents")


async def _agent_named(api: Api, app_id: str, name: str) -> dict:
    body = await api.ok("GET", f"/apps/{app_id}/agents")
    return next(a for a in body["items"] if a["name"] == name)


# ── The manifest ──────────────────────────────────────────────────────────────


async def test_manifest_names_the_knowledge_bases_and_their_documents(
    admin: Api, export_url, populated
):
    """Config and document metadata are in the manifest; content is not.

    The manifest is POSTed whole to build an import plan, so a 2 MB `raw_text`
    inlined in it would be uploaded just to preview the import.
    """
    manifest = _manifest(await admin.get(export_url))
    entry = _kb_of(manifest, populated["kb"]["name"])

    assert entry["embedding_model"] and entry["embedding_dim"] == 1536
    assert {d["title"] for d in entry["documents"]} == {"Safety Manual", "Expenses Policy"}
    assert manifest["counts"]["knowledge_bases"] == 1
    assert manifest["counts"]["kb_documents"] == 2
    assert manifest["counts"]["kb_chunks"] == 3

    blob = json.dumps(manifest)
    assert "Hard hats are required." not in blob, "document text leaked into the manifest"


async def test_text_always_travels_and_vectors_do_not(admin: Api, export_url, populated):
    """The default export carries every document's text and no chunk at all."""
    archive = _archive(await admin.get(export_url))
    names = set(archive.namelist())

    assert {n for n in names if n.startswith("kb_text/")}, "no document text in the bundle"
    assert not {n for n in names if n.startswith("kb_chunks/")}
    assert archive.read(f"kb_text/{populated['documents'][0]}.txt").decode() == \
        "Hard hats are required."


async def test_embeddings_ride_only_when_asked_for(admin: Api, app, export_url, populated):
    archive = zipfile.ZipFile(io.BytesIO(await _export(admin, export_url, embeddings=True)))
    first = populated["documents"][0]

    lines = [
        json.loads(line)
        for line in archive.read(f"kb_chunks/{first}.jsonl").splitlines() if line.strip()
    ]
    assert [c["chunk_index"] for c in lines] == [0, 1]
    assert lines[0]["content"] == "Hard hats are required."
    assert [c["embedding"] for c in lines] == \
        await _stored_vectors(app["id"], "Safety Manual"), \
        "the vectors were not exported verbatim"

    manifest = json.loads(archive.read("manifest.json"))
    assert manifest["export_options"]["include_kb_embeddings"] is True


# ── The round trip ────────────────────────────────────────────────────────────


async def test_import_rebuilds_the_knowledge_base_with_its_documents(
    admin: Api, export_url, import_url, populated
):
    bundle = await _export(admin, export_url, embeddings=True)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))

    kbs = await _kbs_of_app(admin, copy["id"])
    assert [k["name"] for k in kbs] == [populated["kb"]["name"]]
    docs = await _documents_of(admin, copy["id"], kbs[0]["id"])
    assert {d["title"] for d in docs} == {"Safety Manual", "Expenses Policy"}
    assert {d["status"] for d in docs} == {"ready"}


async def test_imported_vectors_are_byte_identical_and_cost_nothing(
    admin: Api, app, export_url, import_url, populated
):
    """The whole reason vectors travel: the target spends no money to use them.

    These apps have no embeddings provider at all, so an import that tried to
    re-embed would raise `EMBEDDINGS_NOT_CONFIGURED` rather than quietly
    succeed. Documents arriving `ready` is therefore proof the vectors were
    reused, not regenerated.
    """
    from ..conftest import TestSessionLocal

    bundle = await _export(admin, export_url, embeddings=True)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))

    async with TestSessionLocal() as session:
        rows = (await session.execute(
            text(
                "SELECT c.chunk_index, c.content, c.embedding::text AS e, c.embed_text "
                "FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id "
                "WHERE c.app_id = :app AND d.title = 'Safety Manual' "
                "ORDER BY c.chunk_index"
            ),
            {"app": copy["id"]},
        )).mappings().all()

    assert [r["chunk_index"] for r in rows] == [0, 1]
    assert [r["e"] for r in rows] == await _stored_vectors(app["id"], "Safety Manual"), \
        "the imported vectors are not the source's vectors"
    assert rows[0]["embed_text"] == "Safety Manual — Hard hats are required."


async def test_without_embeddings_documents_land_pending_with_their_text(
    admin: Api, export_url, import_url, populated
):
    """No vectors is not an error — it is one Reindex away, and says so."""
    bundle = await _export(admin, export_url)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))

    kbs = await _kbs_of_app(admin, copy["id"])
    docs = await _documents_of(admin, copy["id"], kbs[0]["id"])
    assert {d["status"] for d in docs} == {"pending"}
    assert "kb_reindex_required" in _issue_kinds(copy)

    from ..conftest import TestSessionLocal
    async with TestSessionLocal() as session:
        texts = (await session.execute(
            text("SELECT raw_text FROM kb_documents WHERE app_id = :a"),
            {"a": copy["id"]},
        )).scalars().all()
    assert "Hard hats are required." in texts, "the text did not travel"


# ── Converge, never drop ──────────────────────────────────────────────────────


async def test_a_resync_leaves_existing_documents_alone(
    admin: Api, app, export_url, import_url, populated, seed_document
):
    """`_wipe_derived` clears forms, pages and agents. It must not clear these:
    a document is the user's content and its vectors were paid for."""
    bundle = await _export(admin, export_url, embeddings=True)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))
    kb_id = (await _kbs_of_app(admin, copy["id"]))[0]["id"]

    # Something only the target has, which a sync has every chance to destroy.
    await seed_document(copy["id"], kb_id, "Local Addendum", "Target-only note.")

    synced = await admin.ok(
        "POST", import_url, json=None, files=_upload(bundle),
        data={"mode": "update", "target_app_id": copy["id"]},
    )
    assert synced["id"] == copy["id"]

    docs = await _documents_of(admin, copy["id"], kb_id)
    assert "Local Addendum" in {d["title"] for d in docs}
    assert len(docs) == 3, "a re-sync duplicated or deleted documents"
    assert "kb_documents_skipped" in _issue_kinds(synced)


async def test_reimporting_into_the_same_app_does_not_duplicate_a_kb(
    admin: Api, export_url, import_url, populated
):
    bundle = await _export(admin, export_url, embeddings=True)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))
    await admin.ok(
        "POST", import_url, json=None, files=_upload(bundle),
        data={"mode": "update", "target_app_id": copy["id"]},
    )

    kbs = await _kbs_of_app(admin, copy["id"])
    assert len(kbs) == 1, f"converge by name failed: {[k['name'] for k in kbs]}"


async def test_the_template_bank_converges_on_purpose_not_name(
    admin: Api, app, kb, export_url, import_url, seed_document, set_purpose
):
    """At most one `purpose='templates'` KB exists per app (migration 172), so
    matching it by name would try to create a second and hit the index."""
    await set_purpose(kb["id"])
    await seed_document(app["id"], kb["id"], "Invoice", "{{customer}} owes {{amount}}.")

    bundle = await _export(admin, export_url)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))
    landed = await _kbs_of_app(admin, copy["id"])
    assert [k["purpose"] for k in landed] == ["templates"]

    # Rename the bank in the target: its purpose, not its label, is its identity.
    from ..conftest import TestSessionLocal
    async with TestSessionLocal() as session:
        await session.execute(
            text("UPDATE knowledge_bases SET name = 'Renamed Bank' WHERE id = :id"),
            {"id": landed[0]["id"]},
        )
        await session.commit()

    synced = await admin.ok(
        "POST", import_url, json=None, files=_upload(bundle),
        data={"mode": "update", "target_app_id": copy["id"]},
    )
    assert synced["id"] == copy["id"]

    kbs = await _kbs_of_app(admin, copy["id"])
    assert len(kbs) == 1, "a renamed template bank was imported as a second one"
    assert kbs[0]["name"] == "Renamed Bank", "converging renamed the target's bank"


# ── Agent allow-lists ─────────────────────────────────────────────────────────


async def test_a_restricted_agent_arrives_restricted(
    admin: Api, app, export_url, import_url, populated, link_agent, agent_kb_ids
):
    agent = await admin.ok("POST", f"/apps/{app['id']}/agents", 201, json={
        "name": unique("Helper"), "system_prompt": "Answer from the handbook.",
    })
    await link_agent(agent["id"], populated["kb"]["id"])

    bundle = await _export(admin, export_url)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))

    new_agent = await _agent_named(admin, copy["id"], agent["name"])
    target_kb = (await _kbs_of_app(admin, copy["id"]))[0]["id"]
    assert await agent_kb_ids(new_agent["id"]) == [target_kb], \
        "the allow-list did not follow the agent, or still points at the source"


async def test_an_unrestricted_agent_arrives_unrestricted(
    admin: Api, app, export_url, import_url, populated, agent_kb_ids
):
    """Zero rows means "every KB in the app". Importing a link the source did
    not have would silently narrow what the agent can read."""
    agent = await admin.ok("POST", f"/apps/{app['id']}/agents", 201, json={
        "name": unique("Open"), "system_prompt": "Answer from anywhere.",
    })

    bundle = await _export(admin, export_url)
    copy = await admin.ok("POST", import_url, json=None, files=_upload(bundle))

    new_agent = await _agent_named(admin, copy["id"], agent["name"])
    assert await agent_kb_ids(new_agent["id"]) == []


# ── The plan ──────────────────────────────────────────────────────────────────


async def test_the_plan_prices_the_knowledge_bases_before_the_import(
    admin: Api, org, export_url, populated
):
    """Whether the vectors are in the file is the one thing the modal must show:
    without them every document lands `pending` and a Reindex is a bill."""
    manifest = _manifest(await admin.get(export_url))
    plan = await admin.ok(
        "POST", f"/orgs/{org['id']}/apps/import/plan", json={"manifest": manifest})

    assert plan["knowledge_bases"]["count"] == 1
    assert plan["knowledge_bases"]["documents"] == 2
    assert plan["knowledge_bases"]["chunks"] == 3
    assert plan["knowledge_bases"]["embeddings_included"] is False


async def test_a_bundle_with_no_knowledge_bases_still_imports(
    admin: Api, export_url, import_url
):
    """Every key this change adds is optional, which is why the format number
    did not move — a 2.0 bundle written before it has none of them."""
    manifest = _manifest(await admin.get(export_url))
    assert manifest["knowledge_bases"] == []

    copy = await admin.ok("POST", import_url, json=None, files=_upload(
        await _export(admin, export_url)))
    assert await _kbs_of_app(admin, copy["id"]) in ([], {"items": []})


# ── File references in workflows ──────────────────────────────────────────────


async def test_an_unrepointable_file_reference_is_kept_and_named(
    admin: Api, app, export_url, import_url
):
    """The bug this half of the change exists for, in the one form this
    environment can produce.

    A `pikeblob:` ref whose attachment did not travel must survive the import
    untouched AND be reported. Blanking it — which is what record cells do —
    would leave a `generate_document` step that fails at run time saying
    nothing, and no trace in the import report of why.
    """
    stale = str(uuid.uuid4())
    ref = f"pikeblob:{stale}"
    name = unique("Paperwork")
    workflow = await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={
        "name": name, "trigger_type": "manual",
    })
    # `WorkflowCreate` carries no graph — the canvas saves one afterwards, and
    # that is also the only path that writes the steps the export reads.
    await admin.ok("PUT", f"/workflows/{workflow['id']}/graph", json={
        "nodes": [
            {"id": "n1", "node_type": "trigger", "next_step_id": "n2"},
            {"id": "n2", "node_type": "action", "action_type": "generate_document",
             "action_config": {"template_ref": ref}},
        ],
        "flow_graph": {"nodes": [{"id": "n2", "data": {"template_ref": ref}}], "edges": []},
    })

    copy = await admin.ok("POST", import_url, json=None, files=_upload(
        await _export(admin, export_url)))

    assert "blob_ref_unmapped" in _issue_kinds(copy)
    body = await admin.ok("GET", f"/apps/{copy['id']}/workflows")
    new_workflow = next(w for w in body["items"] if w["name"] == name)
    assert new_workflow["flow_graph"]["nodes"][0]["data"]["template_ref"] == ref, \
        "an unmappable reference was rewritten or cleared instead of reported"

    steps = await admin.ok("GET", f"/workflows/{new_workflow['id']}/steps")
    action = next(s for s in steps if s["action_type"] == "generate_document")
    assert action["action_config"]["template_ref"] == ref
