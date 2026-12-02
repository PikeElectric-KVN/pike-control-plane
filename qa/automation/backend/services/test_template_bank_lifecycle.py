"""Document template bank — the app's 'templates' knowledge base.

Covers the dedicated /document-templates endpoints (auto-create on first
upload, docx validation, permission gates), the templates-KB branch of the
generic KB file-upload route, and the deletion semantics introduced with the
bank: KB doc / KB deletion now cleans up OWNED (unlinked) attachments (rows
synchronously, blobs via the blob_deletion_queue outbox + a sweep), and
deleting a template that a generate_document step still references is a 409.

Embeddings are deliberately NOT mocked with vectors here — the template path
must never call EmbeddingService at all (generate_document works in apps with
zero AI configuration), so tests patch embed_texts to raise if touched.

Companion to `modules/test_document_templates.py`, which covers the route
surface — upload validation, listing, scoping and the permission gates. What
is left here is everything the route cannot show on its own: that the bank
auto-creates, that nothing is ever embedded, and what deleting a template or
the whole bank does to the attachments and blobs underneath it.
"""
from __future__ import annotations

import io
import uuid
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select, text

from app.models.app_membership import AppMembership
from app.models.kb_document import KbDocument
from app.models.role import Role
from app.models.user import User
from app.models.workflow import Workflow, WorkflowStep
from app.repositories.attachment_repo import AttachmentRepository
from app.services.embedding_service import EmbeddingService
from app.services.kb_ingestion_service import _extract_text

from ..planes import commit_all, data_for_app

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _docx_bytes(*paragraphs: str) -> bytes:
    from docx import Document

    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def _forbid_embeddings():
    boom = AsyncMock(side_effect=AssertionError("template path must not call EmbeddingService"))
    return patch.object(EmbeddingService, "embed_texts", new=boom)


async def _mk_app(client, headers) -> tuple[str, str]:
    sfx = uuid.uuid4().hex[:8]
    r = await client.post("/api/v1/orgs", headers=headers, json={"name": f"Tpl Org {sfx}", "slug": f"tpl-org-{sfx}"})
    assert r.status_code == 201, r.text
    org_id = r.json()["id"]
    r = await client.post(f"/api/v1/orgs/{org_id}/apps", headers=headers, json={"name": f"Tpl App {sfx}"})
    assert r.status_code == 201, r.text
    return org_id, r.json()["id"]


async def _upload(client, headers, app_id, name="quote.docx", data=None, mime=DOCX_MIME):
    return await client.post(
        f"/api/v1/apps/{app_id}/document-templates", headers=headers,
        files={"file": (name, data if data is not None else _docx_bytes("Hello {{ record.name }}"), mime)},
    )


async def _templates_kb(client, headers, app_id) -> dict | None:
    r = await client.get(f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers)
    assert r.status_code == 200, r.text
    banks = [k for k in r.json() if k.get("purpose") == "templates"]
    assert len(banks) <= 1
    return banks[0] if banks else None


async def _attachment_count(db, app_id) -> int:
    """`attachments` is Tier A — on the app's shard, not on `db`."""
    data = await data_for_app(db, app_id)
    return (await data.execute(
        text("SELECT count(*) FROM attachments WHERE app_id = :a"), {"a": app_id}
    )).scalar_one()


def test_extract_text_docx_branch():
    """A .docx must extract real paragraph/table text, not utf-8 zip garbage."""
    body = _extract_text("t.docx", DOCX_MIME, _docx_bytes("First para", "Second para"))
    assert "First para" in body and "Second para" in body
    assert "�" not in body  # no replacement-char garbage


@pytest.mark.asyncio
async def test_upload_auto_creates_bank_and_never_embeds(super_admin_client, fake_storage):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    with _forbid_embeddings():
        r = await _upload(client, headers, app_id)
        assert r.status_code == 201, r.text
        t = r.json()
        assert t["ref"] == f"pikeblob:{t['attachment_id']}"
        assert t["filename"] == "quote.docx"
        assert t["title"] == "quote.docx"

        bank = await _templates_kb(client, headers, app_id)
        assert bank is not None and bank["name"] == "Templates"

        r = await client.get(f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}/documents", headers=headers)
        (doc,) = r.json()
        assert doc["status"] == "ready"
        assert doc["chunk_count"] == 0
        assert doc["chunking"] == "external"
        assert doc["source_attachment_id"] == t["attachment_id"]
        # extracted text was kept (searchable metadata, not embedded)
        assert doc["char_count"] > 0

        # second upload reuses the same bank
        r = await _upload(client, headers, app_id, name="other.docx")
        assert r.status_code == 201, r.text
        bank2 = await _templates_kb(client, headers, app_id)
        assert bank2["id"] == bank["id"]
        assert len(fake_storage.blobs) == 2

        r = await client.get(f"/api/v1/apps/{app_id}/document-templates", headers=headers)
        assert r.status_code == 200
        assert {x["filename"] for x in r.json()} == {"quote.docx", "other.docx"}


@pytest.mark.asyncio
async def test_list_excludes_unusable_docs(super_admin_client, db_session, fake_storage):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    with _forbid_embeddings():
        r = await _upload(client, headers, app_id)
        assert r.status_code == 201, r.text
        good_id = r.json()["id"]

    bank = await _templates_kb(client, headers, app_id)
    # Hand-plant unusable docs in the bank: no retained bytes / not a docx.
    # `kb_documents` is Tier B, so the plant goes on the app's shard; the GET
    # below is a separate request, so it has to be committed there too.
    kb_data = await data_for_app(db_session, app_id)
    kb_data.add_all([
        KbDocument(knowledge_base_id=bank["id"], app_id=app_id, title="pasted text",
                   source_type="text", raw_text="x", status="ready"),
        KbDocument(knowledge_base_id=bank["id"], app_id=app_id, title="stray.pdf",
                   source_type="file", source_filename="stray.pdf", mime_type="application/pdf",
                   raw_text="x", status="ready",
                   source_attachment_id=None),
    ])
    await commit_all(db_session)

    r = await client.get(f"/api/v1/apps/{app_id}/document-templates", headers=headers)
    assert r.status_code == 200, r.text
    assert [x["id"] for x in r.json()] == [good_id]


@pytest.mark.asyncio
async def test_upload_rejects_non_docx_and_oversize(super_admin_client, fake_storage):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    r = await _upload(client, headers, app_id, name="notes.txt", data=b"plain", mime="text/plain")
    assert r.status_code == 422, r.text
    assert "docx" in r.json()["error"]["message"]

    r = await _upload(client, headers, app_id, name="big.docx", data=b"x" * (15 * 1024 * 1024 + 1))
    assert r.status_code == 422, r.text
    assert "15MB" in r.json()["error"]["message"]

    r = await _upload(client, headers, app_id, name="fake.docx", data=b"not a zip")
    assert r.status_code == 422, r.text

    assert fake_storage.blobs == {}


@pytest.mark.asyncio
async def test_upload_without_storage_409_and_no_phantom_bank(super_admin_client):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    with patch("app.services.storage.factory.get_storage_backend", new=AsyncMock(return_value=None)):
        r = await _upload(client, headers, app_id)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "BLOB_NOT_CONFIGURED"
    # the bank creation rolled back with the failed request — GET never creates
    assert await _templates_kb(client, headers, app_id) is None
    r = await client.get(f"/api/v1/apps/{app_id}/document-templates", headers=headers)
    assert r.status_code == 200 and r.json() == []


@pytest.mark.asyncio
async def test_viewer_can_list_but_not_upload_contributor_can(super_admin_client, db_session, fake_storage):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    async def register(email):
        await client.post("/api/v1/auth/register", json={
            "email": email, "password": "Password123!", "full_name": "T User"})
        r = await client.post("/api/v1/auth/login", json={
            "email": email, "password": "Password123!"})
        assert r.status_code == 200
        uid = (await db_session.execute(select(User.id).where(User.email == email))).scalar_one()
        return uid, {"Authorization": f"Bearer {r.json()['access_token']}"}

    uniq = uuid.uuid4().hex[:8]
    viewer_id, viewer_hdrs = await register(f"tpl-viewer-{uniq}@example.com")
    contrib_id, contrib_hdrs = await register(f"tpl-contrib-{uniq}@example.com")
    roles = (await db_session.execute(select(Role).where(Role.app_id == app_id))).scalars().all()
    by_name = {r.name: r for r in roles}
    db_session.add_all([
        AppMembership(id=str(uuid.uuid4()), app_id=app_id, user_id=viewer_id, role_id=by_name["Viewer"].id),
        AppMembership(id=str(uuid.uuid4()), app_id=app_id, user_id=contrib_id, role_id=by_name["Contributor"].id),
    ])
    await db_session.commit()

    with _forbid_embeddings():
        r = await client.get(f"/api/v1/apps/{app_id}/document-templates", headers=viewer_hdrs)
        assert r.status_code == 200 and r.json() == []

        r = await _upload(client, viewer_hdrs, app_id)
        assert r.status_code == 403, r.text  # Viewer lacks record:create

        r = await _upload(client, contrib_hdrs, app_id)
        assert r.status_code == 201, r.text  # Contributor mirrors /files upload

        r = await client.get(f"/api/v1/apps/{app_id}/document-templates", headers=viewer_hdrs)
        assert r.status_code == 200 and len(r.json()) == 1


@pytest.mark.asyncio
async def test_delete_doc_cleans_owned_attachment_and_blob(super_admin_client, db_session, fake_storage, sweep_blobs):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    with _forbid_embeddings():
        r = await _upload(client, headers, app_id)
        assert r.status_code == 201, r.text
        doc_id, att_id = r.json()["id"], r.json()["attachment_id"]
        bank = await _templates_kb(client, headers, app_id)
        assert len(fake_storage.blobs) == 1
        assert await _attachment_count(db_session, app_id) == 1

        r = await client.delete(
            f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}/documents/{doc_id}", headers=headers)
        assert r.status_code == 204, r.text

    assert await _attachment_count(db_session, app_id) == 0
    await sweep_blobs()  # blob deletion rides the outbox, post-commit
    assert fake_storage.blobs == {}
    # and the id is really gone, not just unlinked
    assert (await (await data_for_app(db_session, app_id)).execute(
        text("SELECT count(*) FROM attachments WHERE id = :i"), {"i": att_id})).scalar_one() == 0


@pytest.mark.asyncio
async def test_delete_doc_keeps_record_linked_attachment(super_admin_client, db_session):
    """The prechunked path LINKS attachments owned by record cells — deleting
    the KB doc must never delete those bytes."""
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)
    r = await client.post(f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers, json={"name": "reg"})
    assert r.status_code == 201, r.text
    kb_id = r.json()["id"]

    att = await AttachmentRepository(db_session).create(
        id=str(uuid.uuid4()), app_id=app_id, blob_key=f"apps/{app_id}/x/linked.pdf",
        filename="linked.pdf", content_type="application/pdf", size=3, is_svg=False,
        created_by=None, table_id=str(uuid.uuid4()), record_id=str(uuid.uuid4()),
    )
    doc = KbDocument(knowledge_base_id=kb_id, app_id=app_id, title="linked doc",
                     source_type="file", source_filename="linked.pdf",
                     mime_type="application/pdf", raw_text="x", status="ready",
                     chunking="external", source_attachment_id=att.id)
    # Tier B, and it points at the Tier A attachment the repository just wrote —
    # both are on this app's shard, which is what makes them one commit.
    (await data_for_app(db_session, app_id)).add(doc)
    await commit_all(db_session)

    r = await client.delete(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{doc.id}", headers=headers)
    assert r.status_code == 204, r.text
    assert await _attachment_count(db_session, app_id) == 1  # survived


@pytest.mark.asyncio
async def test_delete_bank_cleans_attachments_and_recreates_on_next_upload(super_admin_client, db_session, fake_storage, sweep_blobs):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    with _forbid_embeddings():
        assert (await _upload(client, headers, app_id, name="a.docx")).status_code == 201
        assert (await _upload(client, headers, app_id, name="b.docx")).status_code == 201
        bank = await _templates_kb(client, headers, app_id)

        r = await client.delete(f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}", headers=headers)
        assert r.status_code == 204, r.text

        assert await _attachment_count(db_session, app_id) == 0
        await sweep_blobs()  # blob deletion rides the outbox, post-commit
        assert fake_storage.blobs == {}
        r = await client.get(f"/api/v1/apps/{app_id}/document-templates", headers=headers)
        assert r.status_code == 200 and r.json() == []

        # next upload recreates the bank
        assert (await _upload(client, headers, app_id, name="c.docx")).status_code == 201
        bank2 = await _templates_kb(client, headers, app_id)
        assert bank2 is not None and bank2["id"] != bank["id"]


@pytest.mark.asyncio
async def test_delete_template_referenced_by_workflow_409(super_admin_client, db_session, fake_storage):
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    with _forbid_embeddings():
        r = await _upload(client, headers, app_id)
        assert r.status_code == 201, r.text
        doc_id, att_id = r.json()["id"], r.json()["attachment_id"]
        bank = await _templates_kb(client, headers, app_id)

        wf = Workflow(id=str(uuid.uuid4()), app_id=app_id, name="Quote Generator",
                      trigger_type="manual", is_active=True, trigger_config={})
        step = WorkflowStep(id=str(uuid.uuid4()), workflow_id=wf.id, node_type="action",
                            action_type="generate_document",
                            action_config={"template_ref": f"pikeblob:{att_id}"})
        db_session.add_all([wf, step])
        await db_session.commit()

        r = await client.delete(
            f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}/documents/{doc_id}", headers=headers)
        assert r.status_code == 409, r.text
        assert r.json()["error"]["code"] == "TEMPLATE_IN_USE"
        assert "Quote Generator" in r.json()["error"]["message"]
        assert await _attachment_count(db_session, app_id) == 1  # nothing deleted

        # unreference → delete now succeeds
        await db_session.execute(text("DELETE FROM workflow_steps WHERE id = :i"), {"i": step.id})
        await db_session.commit()
        r = await client.delete(
            f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}/documents/{doc_id}", headers=headers)
        assert r.status_code == 204, r.text
        assert await _attachment_count(db_session, app_id) == 0


@pytest.mark.asyncio
async def test_kb_route_upload_into_bank_validates_and_skips_embedding(super_admin_client, fake_storage):
    """POST .../knowledge-bases/{bank}/documents/file must behave exactly like
    the dedicated endpoint when the target KB is the template bank."""
    client, headers = super_admin_client
    _, app_id = await _mk_app(client, headers)

    with _forbid_embeddings():
        assert (await _upload(client, headers, app_id)).status_code == 201
        bank = await _templates_kb(client, headers, app_id)

        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}/documents/file", headers=headers,
            files={"file": ("via-kb.docx", _docx_bytes("Hi"), DOCX_MIME)},
        )
        assert r.status_code == 201, r.text
        doc = r.json()
        assert doc["status"] == "ready" and doc["chunk_count"] == 0 and doc["chunking"] == "external"

        # non-docx into the bank is rejected (the generic path would accept .txt)
        r = await client.post(
            f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}/documents/file", headers=headers,
            files={"file": ("notes.txt", b"plain", "text/plain")},
        )
        assert r.status_code == 422, r.text

        r = await client.get(f"/api/v1/apps/{app_id}/document-templates", headers=headers)
        assert {x["filename"] for x in r.json()} == {"quote.docx", "via-kb.docx"}
