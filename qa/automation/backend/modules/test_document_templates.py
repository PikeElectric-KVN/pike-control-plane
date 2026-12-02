"""Module: `app/api/routes/document_templates.py` — the .docx template bank.

Two routes over a dedicated `purpose='templates'` knowledge base, and almost
everything interesting about them is a deliberate asymmetry:

* **the gates differ from the KB routes on purpose** — listing needs only
  `knowledge_base:view` so a custom page can populate a template picker, while
  uploading needs `record:create` rather than config access, because portal
  Contributors are explicitly meant to add templates. A test that assumed the
  usual admin-only shape would quietly lock out the intended user;
* **upload validates, GET does not create** — the templates KB springs into
  existence on first upload only, so a GET on a fresh app must answer `[]`
  rather than conjuring an empty KB;
* **a stored template must be fetchable** — unlike KB ingestion, which archives
  the original best-effort, this path is strict: no blob backend means 409, not
  a row pointing at nothing.

Every upload test needs `fake_storage`; `get_storage_backend` is resolved at
call time precisely so the patch lands.
"""
from __future__ import annotations

import io
import uuid
import zipfile

import pytest

from .conftest import Api, app_user, assert_contains, assert_excludes, unique

pytestmark = pytest.mark.asyncio

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
MAX_TEMPLATE_BYTES = 15 * 1024 * 1024


def docx_bytes(body: str = "Hello {{ name }}") -> bytes:
    """The smallest archive that satisfies `validate_docx_template`.

    A real Word file carries a dozen more parts, but the validator asks only
    for a readable zip containing `word/document.xml` — building the minimum
    keeps these tests about the route rather than about python-docx.

    Entries carry a fixed `date_time`. `writestr` with a bare name stamps the
    *current* clock into each local header, so two calls with the same `body`
    return different bytes — and the round-trip test below compares the stored
    blob against a second call.
    """
    parts = (
        (
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.openxmlformats.org/'
            'package/2006/content-types"/>',
        ),
        (
            "word/document.xml",
            '<?xml version="1.0"?><w:document xmlns:w="http://schemas.openxmlformats.org'
            f'/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{body}</w:t>'
            "</w:r></w:p></w:body></w:document>",
        ),
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, content in parts:
            zf.writestr(zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0)), content)
    return buf.getvalue()


def upload_file(name: str = "invoice.docx", data: bytes | None = None, mime: str = DOCX_MIME):
    return {"file": (name, data if data is not None else docx_bytes(), mime)}


@pytest.fixture
def templates_url(app) -> str:
    return f"/apps/{app['id']}/document-templates"


@pytest.fixture
async def template(admin: Api, templates_url, fake_storage) -> dict:
    return await admin.ok("POST", templates_url, 201, files=upload_file())


def _error(response) -> dict:
    body = response.json()
    assert "error" in body, f"not a handled application error: {body}"
    return body["error"]


# ── Upload ────────────────────────────────────────────────────────────────────


async def test_upload_a_template(admin: Api, template):
    assert template["filename"] == "invoice.docx"
    assert template["title"] == "invoice.docx"
    assert template["attachment_id"]
    assert template["ref"] == f"pikeblob:{template['attachment_id']}"


async def test_the_bytes_are_stored_and_fetchable(admin: Api, template, fake_storage, app):
    """The point of the strict persist: a template you cannot read back is a
    workflow that fails at run time instead of at upload time."""
    key = next(k for k in fake_storage.blobs if template["attachment_id"] in k)
    stored, content_type = fake_storage.blobs[key]
    assert stored == docx_bytes()
    assert content_type == DOCX_MIME
    assert key.startswith(f"apps/{app['id']}/")


async def test_the_upload_is_also_a_servable_attachment(admin: Api, app, template, fake_storage):
    """It is an ordinary row in the attachment store, so the file routes serve
    it — which is what lets a designer download a template to edit it."""
    r = await admin.get(f"/apps/{app['id']}/files/{template['attachment_id']}/content")
    assert r.status_code == 200, r.text
    assert r.content == docx_bytes()


async def test_a_filename_is_sanitised(admin: Api, templates_url, fake_storage):
    """Path separators and exotic characters are scrubbed before they reach a
    blob key, which is built by interpolating the name into a path."""
    body = await admin.ok(
        "POST", templates_url, 201, files=upload_file("../../etc/pass wd.docx")
    )
    assert "/" not in body["filename"] and "\\" not in body["filename"]
    assert ".." not in body["filename"]
    assert body["filename"].endswith(".docx")


async def test_a_docx_suffix_is_forced(admin: Api, templates_url, fake_storage):
    """Accepted on its MIME type, so the name has to be repaired to match."""
    body = await admin.ok("POST", templates_url, 201, files=upload_file("report", mime=DOCX_MIME))
    assert body["filename"] == "report.docx"


async def test_a_docx_extension_alone_is_enough(admin: Api, templates_url, fake_storage):
    """Browsers routinely send `application/octet-stream` for a .docx."""
    body = await admin.ok(
        "POST", templates_url, 201,
        files=upload_file("letter.docx", mime="application/octet-stream"),
    )
    assert body["filename"] == "letter.docx"


# ── Upload validation ─────────────────────────────────────────────────────────


async def test_a_non_docx_is_refused(admin: Api, templates_url, fake_storage):
    r = await admin.post(templates_url, files=upload_file("notes.txt", b"hello", "text/plain"))
    assert r.status_code == 422, r.text
    assert "GEN_DOC_BAD_TEMPLATE" in _error(r)["message"]


async def test_a_file_that_is_not_a_zip_is_refused(admin: Api, templates_url, fake_storage):
    """The name says .docx; the bytes are a renamed PDF."""
    r = await admin.post(templates_url, files=upload_file("fake.docx", b"%PDF-1.4 not a zip"))
    assert r.status_code == 422, r.text
    assert "not a valid .docx" in _error(r)["message"]


async def test_a_zip_without_a_word_document_is_refused(admin: Api, templates_url, fake_storage):
    """A valid archive of the wrong kind — the structural check earns its keep."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("readme.txt", "not a word file")

    r = await admin.post(templates_url, files=upload_file("empty.docx", buf.getvalue()))
    assert r.status_code == 422, r.text
    assert "word/document.xml" in _error(r)["message"]


async def test_an_oversized_template_is_refused(admin: Api, templates_url, fake_storage):
    """15MB cap. The payload is incompressible so the limit is hit on real bytes."""
    import os

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as zf:
        zf.writestr("word/document.xml", "<w:document/>")
        zf.writestr("bulk.bin", os.urandom(MAX_TEMPLATE_BYTES + 1024))

    r = await admin.post(templates_url, files=upload_file("huge.docx", buf.getvalue()))
    assert r.status_code == 422, r.text
    assert "15MB" in _error(r)["message"]


async def test_a_rejected_upload_stores_nothing(admin: Api, templates_url, fake_storage):
    """Validation runs before the KB is created and before any byte is written."""
    before = set(fake_storage.blobs)
    await admin.post(templates_url, files=upload_file("notes.txt", b"hello", "text/plain"))

    assert set(fake_storage.blobs) == before
    assert await admin.ok("GET", templates_url) == []


async def test_upload_without_blob_storage_is_a_conflict(admin: Api, templates_url):
    """No `fake_storage` here, so no backend is configured.

    Refusing loudly is the whole point: KB ingestion archives originals
    best-effort, but a template with no retrievable bytes would break a
    workflow later, far from the action that caused it.
    """
    r = await admin.post(templates_url, files=upload_file())
    assert r.status_code == 409, r.text
    assert _error(r)["code"] == "BLOB_NOT_CONFIGURED"


# ── List ──────────────────────────────────────────────────────────────────────


async def test_list_templates(admin: Api, templates_url, template):
    assert_contains(await admin.ok("GET", templates_url), template["id"], "template")


async def test_an_app_with_no_uploads_lists_nothing(admin: Api, templates_url):
    """And, importantly, GET does not create the templates KB as a side effect."""
    assert await admin.ok("GET", templates_url) == []


async def test_listing_is_newest_first(admin: Api, templates_url, fake_storage):
    """The picker should offer the template just uploaded at the top."""
    names = ["one.docx", "two.docx", "three.docx"]
    for name in names:
        await admin.ok("POST", templates_url, 201, files=upload_file(name))

    listed = [t["filename"] for t in await admin.ok("GET", templates_url)]
    assert listed[: len(names)] == list(reversed(names)), listed


async def test_listing_is_scoped_to_the_app(admin: Api, org, template, fake_storage):
    other = await admin.ok("POST", f"/orgs/{org['id']}/apps", 201, json={"name": unique("App")})
    assert_excludes(
        await admin.ok("GET", f"/apps/{other['id']}/document-templates"), template["id"], "template"
    )


async def test_an_ordinary_kb_document_is_not_a_template(admin: Api, app, templates_url, template):
    """The bank is one KB among several; a PDF in the docs KB must not appear
    in a template picker that will try to render it as Word."""
    kb = await admin.ok("POST", f"/apps/{app['id']}/knowledge-bases", 201,
                        json={"name": unique("Docs")})
    listed = await admin.ok("GET", templates_url)
    assert all(t["id"] != kb["id"] for t in listed)
    assert_contains(listed, template["id"], "template")


async def test_an_unknown_app_is_refused_for_a_normal_user(member: Api):
    r = await member.get(f"/apps/{uuid.uuid4()}/document-templates")
    assert r.status_code in (403, 404), r.text


async def test_an_unknown_app_is_refused_for_a_super_admin_too(admin: Api):
    """Being able to reach every app is not the same as every app existing.

    `require_app_member` short-circuits for super admins, and it used to
    fabricate a virtual membership without ever loading the app, so a
    nonexistent id sailed through the gate. This route survived that only
    because its next statement was a SELECT that found no templates KB and
    returned `[]`; a route writing before it read tripped a foreign key and
    500d instead (pinned at the time in test_workflow_secrets.py). The gate now
    confirms the app exists before waving a super admin through, so both answer
    404.
    """
    r = await admin.get(f"/apps/{uuid.uuid4()}/document-templates")
    assert r.status_code == 404, r.text


# ── Authority ─────────────────────────────────────────────────────────────────


async def test_a_contributor_may_upload(admin: Api, org, app, templates_url, fake_storage):
    """The documented requirement: portal Contributors add templates from a
    custom page, so this route is gated on `record:create`, not config access."""
    contributor = await app_user(admin, org, app, "Contributor")

    body = await contributor.ok(
        "POST", templates_url, 201, files=upload_file("contributor.docx")
    )
    assert_contains(await contributor.ok("GET", templates_url), body["id"], "template")


async def test_a_viewer_may_list_but_not_upload(admin: Api, org, app, templates_url, template, fake_storage):
    """`knowledge_base:view` to read the picker, `record:create` to add to it."""
    viewer = await app_user(admin, org, app, "Viewer")

    assert_contains(await viewer.ok("GET", templates_url), template["id"], "template")

    r = await viewer.post(templates_url, files=upload_file("viewer.docx"))
    assert r.status_code == 403, r.text


async def test_an_outsider_is_refused(member: Api, templates_url, fake_storage):
    r = await member.get(templates_url)
    assert r.status_code in (403, 404), r.text

    r = await member.post(templates_url, files=upload_file())
    assert r.status_code in (403, 404), r.text


async def test_anonymous_callers_are_rejected(anon, templates_url):
    for method in ("GET", "POST"):
        r = await anon(method, templates_url)
        assert r.status_code in (401, 403), f"{method} -> {r.status_code}"
