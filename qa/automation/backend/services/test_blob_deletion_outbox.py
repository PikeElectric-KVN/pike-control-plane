"""Durable blob deletion via the blob_deletion_queue outbox.

Every path that removes an attachments row enqueues the blob delete in the
SAME transaction (record delete, table delete, app delete, KB/template doc
delete, direct file delete); the sweeper removes the bytes post-commit and
retries on failure. Covers the paths that previously orphaned blobs outright
(record/table/app deletes), the snapshot that survives an app delete taking
its azure_blob integration with it, the whole-bank TEMPLATE_IN_USE guard, the
shared-attachment refcount guard, retry/backoff, and rollback atomicity.

Storage is the shared in-memory fake (fake_storage fixture); Postgres is real,
including the outbox table and FOR UPDATE SKIP LOCKED claims.
"""
from __future__ import annotations

import io
import uuid

import pytest
from sqlalchemy import text

from app.core.encryption import decrypt_secret, encrypt_secret
from app.db.routing import commit_data_sessions, rollback_data_sessions
from app.models.app_integration import AZURE_BLOB, AppIntegration
from app.models.kb_document import KbDocument
from app.models.workflow import Workflow, WorkflowStep
from app.repositories.attachment_repo import AttachmentRepository
from app.services.attachment_service import AttachmentService

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


_ORG_OF_APP: dict[str, str] = {}


async def _mk_app(client, headers) -> str:
    sfx = uuid.uuid4().hex[:8]
    r = await client.post("/api/v1/orgs", headers=headers,
                          json={"name": f"Outbox Org {sfx}", "slug": f"outbox-org-{sfx}"})
    assert r.status_code == 201, r.text
    org_id = r.json()["id"]
    r = await client.post(f"/api/v1/orgs/{org_id}/apps", headers=headers, json={"name": f"Outbox App {sfx}"})
    assert r.status_code == 201, r.text
    app_id = r.json()["id"]
    # Remembered here because several tests below assert on the outbox AFTER
    # deleting the app, and by then `apps` has no row to route from. The
    # queue rows deliberately outlive the app — that is the whole point of a
    # durable outbox — so the shard has to be resolved while it still can be.
    _ORG_OF_APP[app_id] = org_id
    return app_id


async def _upload_file(client, headers, app_id, name="notes.txt", body=b"file body"):
    r = await client.post(
        f"/api/v1/apps/{app_id}/files", headers=headers,
        files={"file": (name, body, "text/plain")},
    )
    assert r.status_code == 201, r.text
    return r.json()  # {id, ref, ...}


async def _mk_table_with_record(client, headers, app_id, ref) -> tuple[str, str]:
    r = await client.post(f"/api/v1/apps/{app_id}/tables", headers=headers, json={"name": "Docs"})
    assert r.status_code == 201, r.text
    table_id = r.json()["id"]
    r = await client.post(f"/api/v1/tables/{table_id}/fields", headers=headers,
                          json={"name": "Doc", "field_type": "text"})
    assert r.status_code == 201, r.text
    r = await client.post(f"/api/v1/tables/{table_id}/records", headers=headers, json={"Doc": ref})
    assert r.status_code == 201, r.text
    return table_id, r.json()["id"]


async def _data_for_app(db, app_id):
    """The data-plane session holding this app's Tier A rows.

    `attachments` and `blob_deletion_queue` moved to the org's shard, and
    deliberately have no copy left in the control database — so asking `db`
    (a control session) for them raises `UndefinedTable` rather than quietly
    returning zero rows. Routing from `app_id` keeps every assertion below
    unchanged.
    """
    from app.db.routing import data_db

    org_id = _ORG_OF_APP.get(app_id)
    if org_id is None:
        org_id = (await db.execute(
            text("SELECT org_id FROM apps WHERE id = :a"), {"a": app_id}
        )).scalar_one()
    return await data_db(db, org_id)


async def _queue_rows(db, app_id) -> list:
    data = await _data_for_app(db, app_id)
    return (await data.execute(
        text("SELECT * FROM blob_deletion_queue WHERE app_id = :a ORDER BY created_at"), {"a": app_id}
    )).fetchall()


async def _attachment_count(db, app_id) -> int:
    data = await _data_for_app(db, app_id)
    return (await data.execute(
        text("SELECT count(*) FROM attachments WHERE app_id = :a"), {"a": app_id}
    )).scalar_one()


@pytest.mark.asyncio
async def test_record_delete_cleans_attachments(super_admin_client, fake_storage, db_session, sweep_blobs):
    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)
    up = await _upload_file(client, headers, app_id)
    table_id, record_id = await _mk_table_with_record(client, headers, app_id, up["ref"])

    # Writing the ref into the cell stamped ownership onto the attachment.
    row = (await (await _data_for_app(db_session, app_id)).execute(
        text("SELECT table_id, record_id FROM attachments WHERE id = :i"), {"i": up["id"]}
    )).one()
    assert (row.table_id, row.record_id) == (table_id, record_id)

    r = await client.delete(f"/api/v1/tables/{table_id}/records/{record_id}", headers=headers)
    assert r.status_code == 204, r.text

    assert await _attachment_count(db_session, app_id) == 0
    (job,) = await _queue_rows(db_session, app_id)
    assert job.status == "pending"
    assert len(fake_storage.blobs) == 1  # not yet swept

    await sweep_blobs()
    assert fake_storage.blobs == {}
    assert await _queue_rows(db_session, app_id) == []


@pytest.mark.asyncio
async def test_table_delete_cleans_attachments(super_admin_client, fake_storage, db_session, sweep_blobs):
    """Regression: `TableService.delete_table` lost its `delete_table_attachments` call as
    collateral in commit 88b5238. Attachments carry no FK to tables, so the rows
    survived the table and the blobs were never queued.
    """
    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)
    up = await _upload_file(client, headers, app_id)
    table_id, _ = await _mk_table_with_record(client, headers, app_id, up["ref"])

    r = await client.delete(f"/api/v1/tables/{table_id}", headers=headers)
    assert r.status_code == 204, r.text

    assert await _attachment_count(db_session, app_id) == 0
    (job,) = await _queue_rows(db_session, app_id)
    assert job.status == "pending"

    await sweep_blobs()
    assert fake_storage.blobs == {}
    assert await _queue_rows(db_session, app_id) == []


@pytest.mark.asyncio
async def test_app_delete_enqueues_all_blobs(super_admin_client, fake_storage, db_session, sweep_blobs):
    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)
    up1 = await _upload_file(client, headers, app_id, name="linked.txt")
    await _upload_file(client, headers, app_id, name="loose.txt")  # never linked to a record
    await _mk_table_with_record(client, headers, app_id, up1["ref"])
    assert len(fake_storage.blobs) == 2

    r = await client.delete(f"/api/v1/apps/{app_id}", headers=headers)
    assert r.status_code == 204, r.text

    # Rows died via the apps FK CASCADE; the queue rows survived it.
    assert await _attachment_count(db_session, app_id) == 0
    jobs = await _queue_rows(db_session, app_id)
    assert len(jobs) == 2
    assert all(j.backend_source == "platform" for j in jobs)  # no integration configured

    await sweep_blobs()
    assert fake_storage.blobs == {}
    assert await _queue_rows(db_session, app_id) == []


@pytest.mark.asyncio
async def test_app_delete_snapshots_integration_config(super_admin_client, fake_storage, db_session, sweep_blobs):
    """The azure_blob integration row is cascade-deleted WITH the app — the
    queue row must carry a verbatim ciphertext + container snapshot so the
    sweeper can still reach the right container afterwards."""
    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)
    await _upload_file(client, headers, app_id)

    ciphertext = encrypt_secret("DefaultEndpointsProtocol=https;AccountName=acc;AccountKey=a2V5;EndpointSuffix=core.windows.net")
    db_session.add(AppIntegration(
        id=str(uuid.uuid4()), app_id=app_id, integration_type=AZURE_BLOB,
        encrypted_value=ciphertext, metadata_json={"container": "app-container"},
    ))
    await db_session.commit()

    r = await client.delete(f"/api/v1/apps/{app_id}", headers=headers)
    assert r.status_code == 204, r.text

    (job,) = await _queue_rows(db_session, app_id)
    assert job.backend_source == "integration"
    assert job.encrypted_connection_string == ciphertext  # ciphertext copied verbatim, never re-encrypted
    assert job.container == "app-container"
    assert decrypt_secret(job.encrypted_connection_string).startswith("DefaultEndpointsProtocol=")

    await sweep_blobs()  # build_backend is faked, so the snapshot row sweeps too
    assert fake_storage.blobs == {}


@pytest.mark.asyncio
async def test_delete_templates_bank_referenced_by_workflow_409(super_admin_client, fake_storage, db_session, sweep_blobs):
    """Whole-bank delete must enforce the same TEMPLATE_IN_USE guard as the
    per-document delete — it used to bypass it and destroy in-use templates."""
    from docx import Document

    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)

    doc = Document()
    doc.add_paragraph("Hello {{ record.name }}")
    buf = io.BytesIO()
    doc.save(buf)
    r = await client.post(
        f"/api/v1/apps/{app_id}/document-templates", headers=headers,
        files={"file": ("quote.docx", buf.getvalue(), DOCX_MIME)},
    )
    assert r.status_code == 201, r.text
    att_id = r.json()["attachment_id"]
    r = await client.get(f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers)
    (bank,) = [k for k in r.json() if k.get("purpose") == "templates"]

    wf = Workflow(id=str(uuid.uuid4()), app_id=app_id, name="Quote Generator",
                  trigger_type="manual", is_active=True, trigger_config={})
    step = WorkflowStep(id=str(uuid.uuid4()), workflow_id=wf.id, node_type="action",
                        action_type="generate_document",
                        action_config={"template_ref": f"pikeblob:{att_id}"})
    db_session.add_all([wf, step])
    await db_session.commit()

    r = await client.delete(f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}", headers=headers)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "TEMPLATE_IN_USE"
    assert "Quote Generator" in r.json()["error"]["message"]
    # nothing deleted, nothing queued
    assert await _attachment_count(db_session, app_id) == 1
    assert await _queue_rows(db_session, app_id) == []
    r = await client.get(f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers)
    assert any(k["id"] == bank["id"] for k in r.json())

    # unreference → bank delete now succeeds and the blob sweeps
    await db_session.execute(text("DELETE FROM workflow_steps WHERE id = :i"), {"i": step.id})
    await db_session.commit()
    r = await client.delete(f"/api/v1/apps/{app_id}/knowledge-bases/{bank['id']}", headers=headers)
    assert r.status_code == 204, r.text
    await sweep_blobs()
    assert fake_storage.blobs == {}


@pytest.mark.asyncio
async def test_shared_unlinked_attachment_survives_until_last_doc(super_admin_client, fake_storage, db_session, sweep_blobs):
    """Prechunked docs can SHARE one unlinked attachment. Deleting one doc must
    not destroy the other doc's bytes — only the last reference cleans up."""
    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)
    r = await client.post(f"/api/v1/apps/{app_id}/knowledge-bases", headers=headers, json={"name": "shared"})
    assert r.status_code == 201, r.text
    kb_id = r.json()["id"]

    blob_key = f"apps/{app_id}/x/shared.pdf"
    fake_storage.blobs[blob_key] = (b"pdf bytes", "application/pdf")
    att = await AttachmentRepository(db_session).create(
        id=str(uuid.uuid4()), app_id=app_id, blob_key=blob_key,
        filename="shared.pdf", content_type="application/pdf", size=9, is_svg=False,
        created_by=None, table_id=None, record_id=None,
    )
    docs = [
        KbDocument(knowledge_base_id=kb_id, app_id=app_id, title=f"doc {i}",
                   source_type="file", source_filename="shared.pdf",
                   mime_type="application/pdf", raw_text="x", status="ready",
                   chunking="external", source_attachment_id=att.id)
        for i in (1, 2)
    ]
    # `kb_documents` is Tier B, so the docs join the attachment on that same
    # shard session rather than the control one.
    (await _data_for_app(db_session, app_id)).add_all(docs)
    # `AttachmentRepository.create` wrote to the org's SHARD, on a data session
    # hung off `db_session`. Committing only the control session would leave
    # that INSERT open in its own transaction, invisible to the requests below
    # — they would find no attachment, skip the cleanup, and the failure would
    # look like "the app forgot to delete it". Same order `get_db` uses: data
    # first, then control.
    await commit_data_sessions(db_session)
    await db_session.commit()

    r = await client.delete(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{docs[0].id}", headers=headers)
    assert r.status_code == 204, r.text
    assert await _attachment_count(db_session, app_id) == 1  # doc 2 still owns the bytes
    assert await _queue_rows(db_session, app_id) == []

    r = await client.delete(
        f"/api/v1/apps/{app_id}/knowledge-bases/{kb_id}/documents/{docs[1].id}", headers=headers)
    assert r.status_code == 204, r.text
    assert await _attachment_count(db_session, app_id) == 0
    await sweep_blobs()
    assert fake_storage.blobs == {}


@pytest.mark.asyncio
async def test_sweep_retries_after_transient_failure(super_admin_client, fake_storage, db_session, sweep_blobs):
    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)
    up = await _upload_file(client, headers, app_id)
    r = await client.delete(f"/api/v1/apps/{app_id}/files/{up['id']}", headers=headers)
    assert r.status_code == 204, r.text

    real_delete = fake_storage.delete
    calls = {"n": 0}

    async def flaky_delete(key):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient azure error")
        await real_delete(key)

    fake_storage.delete = flaky_delete

    assert await sweep_blobs() == 0
    (job,) = await _queue_rows(db_session, app_id)
    assert job.status == "pending"
    assert job.attempts == 1
    assert "transient azure error" in job.last_error
    assert len(fake_storage.blobs) == 1  # blob untouched, retry scheduled

    # A due-later row must not be claimed until its backoff elapses.
    assert await sweep_blobs() == 0
    assert calls["n"] == 1

    data = await _data_for_app(db_session, app_id)
    await data.execute(
        text("UPDATE blob_deletion_queue SET next_attempt_at = NOW() - INTERVAL '1 second' WHERE id = :i"),
        {"i": job.id},
    )
    # The sweeper below runs on its own session, so this has to be committed
    # on the DATA session that wrote it — committing the control session would
    # leave the update invisible and the row unclaimable.
    await data.commit()
    assert await sweep_blobs() == 1
    assert fake_storage.blobs == {}
    assert await _queue_rows(db_session, app_id) == []


@pytest.mark.asyncio
async def test_rollback_leaves_row_and_blob_intact(super_admin_client, fake_storage, db_session):
    """The whole point of the outbox: an uncommitted delete that rolls back
    must leave the attachment row, the queue, AND the blob exactly as before."""
    client, headers = super_admin_client
    app_id = await _mk_app(client, headers)
    up = await _upload_file(client, headers, app_id)

    await AttachmentService(db_session).delete(app_id, up["id"])
    # `AttachmentService.delete` deletes the `attachments` row and inserts the
    # queue row on the org's SHARD. Rolling back only the control session would
    # leave that DELETE pending on the data session — and the assertions below
    # read through that same session, so they would see the half-rolled-back
    # state. Mirror the except path in `get_db`: data sessions first, then
    # control.
    await rollback_data_sessions(db_session)
    await db_session.rollback()

    assert await _attachment_count(db_session, app_id) == 1
    assert await _queue_rows(db_session, app_id) == []
    assert len(fake_storage.blobs) == 1
