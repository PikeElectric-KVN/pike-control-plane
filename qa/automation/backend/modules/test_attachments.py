"""Module: `app/api/routes/attachments.py` — blob-backed file endpoints.

Four routes: upload, a short-lived display URL, an authenticated proxy stream,
and delete. A file's bytes live in Azure Blob storage; the `attachments` row
maps `pikeblob:{id}` — the opaque string a record cell holds — to the blob key
and the file's metadata.

The interesting property of this module is that **a file inherits the access
rules of the record cell that points at it**. An attachment stamped with a
`table_id` is governed by `record:{action}` on *that* table, evaluated against
the caller's own app; one stamped with a `record_id` is governed further by the
caller's row-level-security filter on that row. Get this wrong and row security
becomes advisory: the row is hidden from the grid while the photo on it stays
downloadable by id. Most of this suite is that boundary.

What the environment permits
----------------------------
These apps have no blob storage configured, so by default no bytes can be
written or read: upload answers `BLOB_NOT_CONFIGURED` and so does the proxy
stream. The *metadata* plane is entirely unaffected — rows, links, permission
checks, reachability and the deletion queue are all database-only — so most
tests below seed `attachments` rows directly (exactly as
`AttachmentRepository.create` writes them) and exercise everything that does
not require the blob itself. The display-URL route is fully covered this way,
because its no-storage branch is the proxy fallback that production uses
whenever signing is unavailable.

The one group that does need bytes is upload validation — the content-type
allowlist, the size cap, and what a successful upload actually hands back.
Those take the shared `fake_storage` fixture, which patches an in-memory store
over every seam the attachment path resolves storage through, so the route,
the validation order and the outbox all run for real against live Postgres
while only Azure is replaced.
"""
from __future__ import annotations

import uuid
from unittest.mock import patch

import pytest
from sqlalchemy import text

from ..planes import data_for_app
from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def files_url(app) -> str:
    return f"/apps/{app['id']}/files"


@pytest.fixture
def seed_attachment():
    """Insert an `attachments` row, optionally linked to a table and record.

    The link columns are the whole subject of this module and they are stamped
    by the record-write path, not by upload — so a test that needs a linked
    attachment has to write one. The shape matches `AttachmentRepository.create`
    plus the `link_to_table` stamp.
    """
    from ..conftest import TestSessionLocal

    async def _seed(
        app_id: str, *, filename: str = "photo.png", content_type: str = "image/png",
        table_id: str | None = None, record_id: str | None = None,
        size: int = 1024, is_svg: bool = False, created_by: str | None = None,
    ) -> dict:
        attachment_id = str(uuid.uuid4())
        row = {
            "id": attachment_id, "app_id": app_id, "table_id": table_id,
            "record_id": record_id,
            "blob_key": f"apps/{app_id}/{attachment_id}/{filename}",
            "filename": filename, "content_type": content_type, "size": size,
            "is_svg": is_svg, "created_by": created_by,
        }
        async with TestSessionLocal() as session:
            await session.execute(
                text(
                    "INSERT INTO attachments (id, app_id, table_id, record_id, blob_key, "
                    "filename, content_type, size, is_svg, created_by, created_at, updated_at) "
                    "VALUES (:id, :app_id, :table_id, :record_id, :blob_key, :filename, "
                    ":content_type, :size, :is_svg, :created_by, now(), now())"
                ),
                row,
            )
            await session.commit()
        return row

    return _seed


@pytest.fixture
async def attachment(app, seed_attachment) -> dict:
    """An unlinked attachment — the state every upload starts in, before a
    record cell claims it."""
    return await seed_attachment(app["id"])


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


async def _set_row_filter(admin: Api, app: dict, role_name: str, table_id: str,
                          field: str, value: str) -> None:
    """Restrict `role_name` to rows where `field` equals `value`."""
    roles = await admin.ok("GET", f"/apps/{app['id']}/roles")
    role = next(r for r in roles if r["name"] == role_name)
    await admin.ok("PUT", f"/roles/{role['id']}/row-filters", json={
        "filters": [{
            "table_id": table_id,
            "conditions": [{"field": field, "op": "eq", "value": value}],
            "logic": "AND",
        }],
    })


# ── Upload ────────────────────────────────────────────────────────────────────


async def test_uploading_without_blob_storage_is_refused(admin: Api, files_url):
    """409, not 500: the request is fine and the app is fine — the app simply
    has nowhere to put the bytes until someone adds the integration."""
    r = await admin.post(files_url, files={"file": ("photo.png", b"\x89PNG\r\n", "image/png")})
    assert r.status_code == 409, r.text
    assert _error(r)["code"] == "BLOB_NOT_CONFIGURED"


async def test_the_storage_check_precedes_the_file_checks(admin: Api, files_url):
    """Pinned as observed, because it decides which error a user sees first.

    Size, emptiness and content type are all validated *after* the backend is
    resolved, so on an app with no storage every upload reads
    `BLOB_NOT_CONFIGURED` — even one that would have been rejected on its own
    merits. That is the right order: "this app cannot store files" is the fact
    worth acting on, and telling someone their .exe is unsupported would send
    them to fix the wrong thing.
    """
    r = await admin.post(files_url, files={"file": ("evil.html", b"<h1>x</h1>", "text/html")})
    assert _error(r)["code"] == "BLOB_NOT_CONFIGURED"

    empty = await admin.post(files_url, files={"file": ("empty.png", b"", "image/png")})
    assert _error(empty)["code"] == "BLOB_NOT_CONFIGURED"


async def test_a_file_is_required(admin: Api, files_url):
    r = await admin.post(files_url)
    assert r.status_code == 422, r.text


async def test_uploading_needs_permission_to_create_records(admin: Api, org, app, files_url):
    """A file is record data, so uploading one is creating record data — and
    the check happens before storage is touched, which is why a Viewer gets 403
    here while an admin gets 409.
    """
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.post(files_url, files={"file": ("photo.png", b"\x89PNG", "image/png")})
    assert r.status_code == 403, r.text


# ── Upload, with somewhere to put the bytes ───────────────────────────────────
#
# Everything above stops at `BLOB_NOT_CONFIGURED`, which means it never reaches
# the validation the route exists to perform. With storage present the checks
# run in order — size, then emptiness, then content type — and a file that
# survives all three is written to the store and recorded in `attachments`.

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


@pytest.mark.parametrize(
    ("filename", "mime", "body"),
    [
        ("notes.txt", "text/plain", b"plain text body"),
        ("data.csv", "text/csv", b"a,b\n1,2\n"),
        ("report.docx", DOCX_MIME, b"PK\x03\x04 fake docx bytes"),
    ],
)
async def test_uploading_a_document(admin: Api, files_url, fake_storage, filename, mime, body):
    """The allowlist is wider than images and PDFs on purpose — these three are
    the types users actually attach to a record, and each one is named
    explicitly in `_ALLOWED_EXACT` rather than matched by a prefix, so each can
    be dropped by a one-line edit without any other test noticing.

    The assertions split deliberately: the response is what the browser stores
    in the record cell, and `fake_storage.blobs` is what was really written. A
    route that returns a well-formed body without uploading leaves a `pikeblob:`
    ref pointing at nothing, and the file appears to save until someone opens
    it.
    """
    r = await admin.post(files_url, files={"file": (filename, body, mime)})
    assert r.status_code == 201, r.text

    resp = r.json()
    assert resp["ref"] == f"pikeblob:{resp['id']}", (
        "the cell value must be derivable from the id — anything else and the "
        f"record cannot resolve its own attachment: {resp['ref']!r}"
    )
    assert resp["content_type"] == mime
    assert resp["filename"] == filename
    assert resp["size"] == len(body)

    stored, stored_ct = next(iter(fake_storage.blobs.values()))
    assert stored == body, "the stored bytes are not the bytes that were sent"
    assert stored_ct == mime


async def test_html_is_not_an_attachment(admin: Api, files_url, fake_storage):
    """Markup is the one rejection that is a security control rather than a
    policy: the proxy stream serves a file back under its stored content type,
    so an accepted `text/html` upload is a stored XSS on this API's own origin,
    reachable by anyone the file is shared with.
    """
    r = await admin.post(files_url, files={"file": ("page.html", b"<script>alert(1)</script>", "text/html")})

    assert r.status_code == 415, r.text
    assert _error(r)["code"] == "UNSUPPORTED_TYPE"
    assert fake_storage.blobs == {}, "the refused file was written to storage anyway"


async def test_an_oversize_file_is_refused(admin: Api, files_url, fake_storage):
    """The cap is checked against the bytes already in memory, so it bounds what
    reaches *storage*, not what reaches the process. Still worth pinning: it is
    the only thing standing between one user and an app's whole storage quota.

    The limit is shrunk for the test rather than shipping 50 MB through
    ASGITransport — the branch is the same one either way.
    """
    with patch("app.services.attachment_service.MAX_ATTACHMENT_BYTES", 1024):
        r = await admin.post(files_url, files={"file": ("big.txt", b"x" * 2048, "text/plain")})

    assert r.status_code == 413, r.text
    assert _error(r)["code"] == "FILE_TOO_LARGE"
    assert fake_storage.blobs == {}


async def test_deleting_an_uploaded_file_retires_its_blob(
    admin: Api, files_url, fake_storage, db_session, sweep_blobs, app
):
    """The full round trip the metadata-only delete tests can only half-assert:
    the row goes immediately, the blob does not go until a sweeper pass claims
    the outbox entry.

    The intermediate assertion is the point. Azure is deliberately *not* called
    inside the request, so between the 204 and the sweep the bytes still exist —
    which is what makes the delete safe to roll back, and what makes a missing
    sweeper show up as orphaned storage rather than as a broken endpoint.
    """
    r = await admin.post(files_url, files={"file": ("notes.md", b"# heading", "text/markdown")})
    assert r.status_code == 201, r.text
    attachment_id = r.json()["id"]
    assert len(fake_storage.blobs) == 1

    await admin.ok("DELETE", f"{files_url}/{attachment_id}", 204)

    assert len(fake_storage.blobs) == 1, "the blob was deleted inside the request"
    # `blob_deletion_queue` is Tier A — the entry is committed on the app's own
    # shard, in the same transaction as the attachment row it retires.
    data = await data_for_app(db_session, app["id"])
    pending = (await data.execute(
        text("SELECT count(*) FROM blob_deletion_queue "
             "WHERE app_id = :a AND status = 'pending'"),
        {"a": app["id"]},
    )).scalar_one()
    assert pending == 1, "the row was deleted without queueing its blob"

    await sweep_blobs()

    assert fake_storage.blobs == {}, "the sweep left the blob behind"
    remaining = (await data.execute(
        text("SELECT count(*) FROM blob_deletion_queue WHERE app_id = :a"),
        {"a": app["id"]},
    )).scalar_one()
    assert remaining == 0, "the swept entry was not cleared, so it will be retried forever"

    assert (await admin.get(f"{files_url}/{attachment_id}/url")).status_code == 404


# ── The display URL ───────────────────────────────────────────────────────────


async def test_the_display_url_falls_back_to_the_authenticated_proxy(
    admin: Api, app, files_url, attachment
):
    """With no storage there is nothing to sign, so the URL points back at this
    API's own streaming route. `expires_in: 0` is how the frontend tells the
    two apart — a signed URL is cached until it expires, a proxy URL is not.
    """
    body = await admin.ok("GET", f"{files_url}/{attachment['id']}/url")

    assert body["expires_in"] == 0
    assert body["url"].endswith(f"/api/v1/apps/{app['id']}/files/{attachment['id']}/content")
    assert body["filename"] == "photo.png"
    assert body["content_type"] == "image/png"


async def test_an_unknown_attachment_is_not_found(admin: Api, files_url):
    r = await admin.get(f"{files_url}/{uuid.uuid4()}/url")
    assert r.status_code == 404, r.text


async def test_another_orgs_attachment_is_not_found(admin: Api, files_url, seed_attachment):
    """404 rather than 403, deliberately: a distinguishable 403 would confirm
    the id exists somewhere, which is all an attacker needs to enumerate."""
    other_org = await admin.ok("POST", "/orgs", 201, json={
        "name": "Other", "slug": unique("org").replace("_", "-"),
    })
    other_app = await admin.ok("POST", f"/orgs/{other_org['id']}/apps", 201,
                               json={"name": unique("App")})
    foreign = await seed_attachment(other_app["id"])

    r = await admin.get(f"{files_url}/{foreign['id']}/url")
    assert r.status_code == 404, r.text


async def test_a_sibling_app_may_reach_a_file_on_a_shared_table(
    admin: Api, org, app, table_with_fields, seed_attachment
):
    """Apps in one org share a schema and may all reference each other's
    tables, so a file hanging off such a row has to be reachable from any of
    them — otherwise linking a shared table into a second app silently breaks
    every image on it.
    """
    linked = await seed_attachment(app["id"], table_id=table_with_fields["id"])
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})

    body = await admin.ok("GET", f"/apps/{sibling['id']}/files/{linked['id']}/url")
    assert body["url"].endswith(f"/apps/{sibling['id']}/files/{linked['id']}/content"), (
        "the proxy URL must name the CALLING app, so the next request re-checks "
        f"that caller's own access rather than the storing app's: {body['url']}"
    )


async def test_an_unlinked_file_is_not_reachable_from_a_sibling_app(
    admin: Api, org, app, attachment
):
    """Reachability across apps rides on the shared *table*. An attachment with
    no table is not shared data yet — it is a loose upload belonging to the app
    that made it."""
    sibling = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})

    r = await admin.get(f"/apps/{sibling['id']}/files/{attachment['id']}/url")
    assert r.status_code == 404, r.text


# ── The proxy stream ──────────────────────────────────────────────────────────


async def test_streaming_bytes_without_storage_is_refused(admin: Api, files_url, attachment):
    """The row survives the storage it was written to, so this is reachable
    whenever an integration is removed — and it has to say so rather than
    serving an empty file."""
    r = await admin.get(f"{files_url}/{attachment['id']}/content")
    assert r.status_code == 409, r.text
    assert _error(r)["code"] == "BLOB_NOT_CONFIGURED"


async def test_streaming_an_unknown_attachment_is_not_found(admin: Api, files_url):
    r = await admin.get(f"{files_url}/{uuid.uuid4()}/content")
    assert r.status_code == 404, r.text


# ── Delete ────────────────────────────────────────────────────────────────────


async def test_deleting_an_attachment(admin: Api, files_url, attachment):
    await admin.ok("DELETE", f"{files_url}/{attachment['id']}", 204)

    assert (await admin.get(f"{files_url}/{attachment['id']}/url")).status_code == 404


async def test_deleting_queues_the_blob_rather_than_erasing_it_inline(
    admin: Api, files_url, attachment
):
    """The row delete and the queue entry are one transaction, and Azure is
    never called inside the request. If the transaction rolls back, the blob is
    not queued either — which is what stops a failed delete from destroying a
    file whose row still points at it.
    """
    await admin.ok("DELETE", f"{files_url}/{attachment['id']}", 204)

    from ..conftest import TestSessionLocal
    async with TestSessionLocal() as session:
        queued = (await session.execute(
            text("SELECT count(*) FROM blob_deletion_queue WHERE blob_key = :k"),
            {"k": attachment["blob_key"]},
        )).scalar_one()
    assert queued == 1, "the blob was dropped from the database without being queued"


async def test_deleting_an_unknown_attachment_is_not_found(admin: Api, files_url):
    r = await admin.delete(f"{files_url}/{uuid.uuid4()}")
    assert r.status_code == 404, r.text


async def test_deleting_needs_permission_to_edit_records(admin: Api, org, app, files_url,
                                                         attachment):
    """Removing a file removes data from a record, so it is an edit — a role
    that may look at the file may not destroy it."""
    viewer = await app_user(admin, org, app, "Viewer")
    r = await viewer.delete(f"{files_url}/{attachment['id']}")
    assert r.status_code == 403, r.text

    assert (await admin.get(f"{files_url}/{attachment['id']}/url")).status_code == 200, (
        "the refused delete removed the attachment anyway"
    )


async def test_a_contributor_may_delete_a_file(admin: Api, org, app, files_url, attachment):
    contributor = await app_user(admin, org, app, "Contributor")
    await contributor.ok("DELETE", f"{files_url}/{attachment['id']}", 204)


# ── Table- and row-level access ───────────────────────────────────────────────


@pytest.fixture
async def record(admin: Api, table_with_fields) -> dict:
    return await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201,
        json={table_with_fields["field_names"]["text"]: "visible"},
    )


@pytest.fixture
async def hidden_record(admin: Api, table_with_fields) -> dict:
    return await admin.ok(
        "POST", f"/tables/{table_with_fields['id']}/records", 201,
        json={table_with_fields["field_names"]["text"]: "hidden"},
    )


async def test_a_viewer_may_read_a_file_on_a_row_they_can_see(
    admin: Api, org, app, files_url, table_with_fields, record, seed_attachment
):
    viewer = await app_user(admin, org, app, "Viewer")
    await _set_row_filter(admin, app, "Viewer", table_with_fields["id"],
                          table_with_fields["field_names"]["text"], "visible")
    linked = await seed_attachment(
        app["id"], table_id=table_with_fields["id"], record_id=record["id"]
    )

    body = await viewer.ok("GET", f"{files_url}/{linked['id']}/url")
    assert body["filename"] == "photo.png"


async def test_row_security_reaches_the_file_on_the_row(
    admin: Api, org, app, files_url, table_with_fields, hidden_record, seed_attachment
):
    """The point of the whole module. A role restricted to some rows must not
    be able to pull the attachment off a row it cannot see — otherwise the
    photo, scan or signed PDF on a hidden record is one id away, and row
    security protects the grid but not the data.
    """
    viewer = await app_user(admin, org, app, "Viewer")
    await _set_row_filter(admin, app, "Viewer", table_with_fields["id"],
                          table_with_fields["field_names"]["text"], "visible")
    linked = await seed_attachment(
        app["id"], table_id=table_with_fields["id"], record_id=hidden_record["id"]
    )

    for suffix in ("/url", "/content"):
        r = await viewer.get(f"{files_url}/{linked['id']}{suffix}")
        assert r.status_code == 403, f"{suffix} -> {r.status_code}: {r.text[:200]}"


async def test_row_security_does_not_restrict_an_admin(
    admin: Api, app, files_url, table_with_fields, hidden_record, seed_attachment
):
    """Filters are per-role and admins have none — the same rule the grid
    applies, so the file endpoint cannot be stricter than the record itself."""
    await _set_row_filter(admin, app, "Viewer", table_with_fields["id"],
                          table_with_fields["field_names"]["text"], "visible")
    linked = await seed_attachment(
        app["id"], table_id=table_with_fields["id"], record_id=hidden_record["id"]
    )

    await admin.ok("GET", f"{files_url}/{linked['id']}/url")


async def test_an_attachment_with_no_record_falls_back_to_the_table_check(
    admin: Api, org, app, files_url, table_with_fields, seed_attachment
):
    """`record_id` is stamped on the first write, so older files have only a
    `table_id`. They must keep working under the table-level check rather than
    failing closed — and must not escape it either."""
    viewer = await app_user(admin, org, app, "Viewer")
    await _set_row_filter(admin, app, "Viewer", table_with_fields["id"],
                          table_with_fields["field_names"]["text"], "visible")
    linked = await seed_attachment(app["id"], table_id=table_with_fields["id"])

    await viewer.ok("GET", f"{files_url}/{linked['id']}/url")


async def test_an_outsider_is_refused(member: Api, files_url, attachment):
    for method, suffix in (("GET", "/url"), ("GET", "/content"), ("DELETE", "")):
        r = await member.request(method, f"{files_url}/{attachment['id']}{suffix}")
        assert r.status_code in (403, 404), f"{method}{suffix} -> {r.status_code}"

    assert (await member.post(files_url)).status_code in (403, 404, 422)


async def test_anonymous_callers_are_rejected(anon, files_url, attachment):
    for method, suffix in (("POST", ""), ("GET", f"/{attachment['id']}/url"),
                           ("GET", f"/{attachment['id']}/content"),
                           ("DELETE", f"/{attachment['id']}")):
        r = await anon(method, f"{files_url}{suffix}")
        assert r.status_code in (401, 403), f"{method}{suffix} -> {r.status_code}"
