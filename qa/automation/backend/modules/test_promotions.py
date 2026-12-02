"""Module: governed promotion between environments (Dev → QA → UAT → Prod).

One process plays both installs. The `peer_loopback` fixture points the peer
client back at this same app (`httpx.ASGITransport`), names this install
"QA", and issues it a key "from Dev" — so the target-side code calls the real
peer API exactly as it would across the network. Source and target are two
different orgs, chosen explicitly on approve.
"""
from __future__ import annotations

import httpx
import pytest
from sqlalchemy import update

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
async def peer_loopback(admin: Api, monkeypatch):
    """This install as "QA", pulling from itself as "Dev"."""
    from app.core.config import settings
    from app.main import app as fastapi_app
    from app.services import peer_client, promotion_apply_service

    monkeypatch.setattr(settings, "ENVIRONMENT_NAME", "QA")
    monkeypatch.setattr(settings, "PEER_ALLOW_INSECURE_URLS", True)
    monkeypatch.setattr(peer_client, "_make_transport", lambda: httpx.ASGITransport(app=fastapi_app))
    promotion_apply_service._COUNT_CACHE.clear()

    # Clean slate: links and the upstream are install-wide, not per test.
    for link in await admin.ok("GET", "/admin/peer-links"):
        if not link["revoked_at"]:
            await admin.ok("DELETE", f"/admin/peer-links/{link['id']}", 204)
    await admin.ok("DELETE", "/admin/promotions/upstream", 204)

    issued = await admin.ok("POST", "/admin/peer-links", 201, json={"target_env": "QA"})
    await admin.ok("PUT", "/admin/promotions/upstream",
                   json={"name": "Dev", "base_url": "http://testserver", "key": issued["key"]})
    return issued


@pytest.fixture
async def target_org(admin: Api) -> dict:
    slug = unique("qa").replace("_", "-")
    return await admin.ok("POST", "/orgs", 201, json={"name": f"QA {slug}", "slug": slug})


async def _ready_app(admin: Api, org: dict, app: dict) -> dict:
    """A published app over one table with two rows, and a published model."""
    t = await admin.ok("POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("items")})
    col = unique("label")
    field = await admin.ok("POST", f"/tables/{t['id']}/fields", 201,
                           json={"name": col, "label": "Label", "field_type": "text"})
    for v in ("alpha", "beta"):
        await admin.ok("POST", f"/tables/{t['id']}/records", 201, json={col: v})
    # A view naming the table makes the app *use* it (a 2.0 bundle carries only
    # the tables its artifacts mention).
    await admin.ok("POST", f"/tables/{t['id']}/views", 201,
                   json={"name": unique("All"), "config": {"col_order": [field["id"]]}})
    await admin.ok("POST", f"/orgs/{org['id']}/data-model/publish", json={})
    await admin.ok("POST", f"/apps/{app['id']}/publish", 201, json={"release_notes": "v1"})
    return {"table": t, "col": col}


async def _request(admin: Api, app: dict, ref_ids: list[str], **extra) -> dict:
    return await admin.ok("POST", f"/apps/{app['id']}/promotions", 201,
                          json={"target_env": "QA", "reference_table_ids": ref_ids, **extra})


# ── Keys and connection ──────────────────────────────────────────────────────


async def test_a_key_is_shown_once_and_the_connection_tests_green(admin: Api, peer_loopback):
    links = await admin.ok("GET", "/admin/peer-links")
    assert all("key" not in link for link in links)
    assert peer_loopback["key"].startswith("pk_pl_")

    tested = await admin.ok("POST", "/admin/promotions/upstream/test")
    assert tested["meta"]["link"]["target_env"] == "QA"
    assert tested["upstream"]["upstream_env"] == "QA"  # one install plays both


async def test_a_revoked_key_is_refused(admin: Api, peer_loopback):
    await admin.ok("DELETE", f"/admin/peer-links/{peer_loopback['id']}", 204)
    r = await admin.post("/admin/promotions/upstream/test")
    assert r.status_code == 502, r.text
    assert r.json()["error"]["code"] == "PEER_UNAUTHORIZED"


async def test_a_rotated_key_replaces_the_old_one(admin: Api, peer_loopback, test_client):
    rotated = await admin.ok("POST", f"/admin/peer-links/{peer_loopback['id']}/rotate")
    old = await test_client.get("/api/v1/peer/meta", headers={
        "Authorization": f"Bearer {peer_loopback['key']}", "X-Pike-Environment": "QA"})
    assert old.status_code == 401
    new = await test_client.get("/api/v1/peer/meta", headers={
        "Authorization": f"Bearer {rotated['key']}", "X-Pike-Environment": "QA"})
    assert new.status_code == 200, new.text


async def test_a_key_used_by_the_wrong_environment_is_refused(peer_loopback, test_client):
    r = await test_client.get("/api/v1/peer/meta", headers={
        "Authorization": f"Bearer {peer_loopback['key']}", "X-Pike-Environment": "Prod"})
    assert r.status_code == 403, r.text


async def test_the_upstream_key_is_encrypted_at_rest(peer_loopback):
    from sqlalchemy import select
    from app.db import session as db
    from app.models.promotion import PromotionUpstream

    async with db.AsyncSessionLocal() as s:
        stored = (await s.execute(select(PromotionUpstream.key_ciphertext))).scalar_one()
    assert peer_loopback["key"] not in stored


async def test_plain_http_upstreams_are_refused_by_default(admin: Api, peer_loopback, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "PEER_ALLOW_INSECURE_URLS", False)
    r = await admin.put("/admin/promotions/upstream",
                        json={"name": "Dev", "base_url": "http://dev.example.com"})
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "PEER_INSECURE_URL"


async def test_a_frontend_url_is_called_out_as_not_the_api(admin: Api, peer_loopback, monkeypatch):
    """The frontend's web server answers /api/... with the app's HTML page;
    the test must say so instead of failing to parse it."""
    from app.services import peer_client
    monkeypatch.setattr(peer_client, "_make_transport", lambda: httpx.MockTransport(
        lambda request: httpx.Response(200, text="<!doctype html><html></html>", headers={"content-type": "text/html"})
    ))
    r = await admin.post("/admin/promotions/upstream/test")
    assert r.status_code == 502, r.text
    assert r.json()["error"]["code"] == "PEER_NOT_API"
    assert "BACKEND" in r.json()["error"]["message"]


async def test_only_a_super_admin_manages_promotions(admin: Api, org, app, member: Api):
    for method, url in (("GET", "/admin/peer-links"), ("GET", "/admin/promotions/inbox"),
                        ("GET", "/admin/promotions/history")):
        r = await member.client.request(method, f"/api/v1{url}", headers=member.headers)
        assert r.status_code == 403, (url, r.text)
    assert (await member.get("/admin/promotions/inbox/count")).json() == {"count": 0}


# ── Requesting ───────────────────────────────────────────────────────────────


async def test_an_unpublished_app_cannot_be_requested(admin: Api, org, app, peer_loopback):
    await admin.ok("POST", f"/orgs/{org['id']}/data-model/publish", json={})
    r = await admin.post(f"/apps/{app['id']}/promotions", json={"target_env": "QA"})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "APP_NOT_PUBLISHED"

    pre = await admin.ok("GET", f"/apps/{app['id']}/promotions/preflight", params={"target_env": "QA"})
    assert "APP_NOT_PUBLISHED" in {b["code"] for b in pre["blockers"]}


async def test_promote_publishes_a_changed_data_model_itself(admin: Api, org, app, peer_loopback):
    """Nobody has to "publish the data model" as a separate step: the request
    mints the next version when tables changed since the last one."""
    await admin.ok("POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("things")})
    await admin.ok("POST", f"/apps/{app['id']}/publish", 201, json={})
    pre = await admin.ok("GET", f"/apps/{app['id']}/promotions/preflight", params={"target_env": "QA"})
    assert "DATA_MODEL_WILL_PUBLISH" in {n["code"] for n in pre["notices"]}
    assert not {b["code"] for b in pre["blockers"]} & {"DATA_MODEL_UNPUBLISHED", "DATA_MODEL_DRIFTED"}

    req = await admin.ok("POST", f"/apps/{app['id']}/promotions", 201, json={"target_env": "QA"})
    assert req["model_version"] == 1
    status = await admin.ok("GET", f"/orgs/{org['id']}/data-model")
    assert status["version_number"] == 1 and status["drifted"] is False


async def test_one_open_request_per_app_and_environment(admin: Api, org, app, peer_loopback):
    ready = await _ready_app(admin, org, app)
    await _request(admin, app, [ready["table"]["id"]])
    r = await admin.post(f"/apps/{app['id']}/promotions", json={"target_env": "QA"})
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "PROMOTION_ALREADY_OPEN"


async def test_an_unknown_target_is_refused(admin: Api, org, app, peer_loopback):
    await _ready_app(admin, org, app)
    r = await admin.post(f"/apps/{app['id']}/promotions", json={"target_env": "Mars"})
    assert r.status_code == 404, r.text


async def test_a_contributor_cannot_request(admin: Api, org, app, peer_loopback):
    await _ready_app(admin, org, app)
    contributor = await app_user(admin, org, app, "Contributor")
    r = await contributor.post(f"/apps/{app['id']}/promotions", json={"target_env": "QA"})
    assert r.status_code == 403, r.text


async def test_publish_first_publishes_the_draft_and_requests_it(admin: Api, org, app, peer_loopback):
    await _ready_app(admin, org, app)
    # An artifact added after v1 — the draft is now ahead of the published version.
    await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": "Later", "trigger_type": "manual"})
    pre = await admin.ok("GET", f"/apps/{app['id']}/promotions/preflight", params={"target_env": "QA"})
    assert "APP_UNPUBLISHED_CHANGES" in {b["code"] for b in pre["blockers"]}
    req = await _request(admin, app, [], publish_first=True)
    assert req["version_number"] == 2


# ── Approving ────────────────────────────────────────────────────────────────


async def test_a_promoted_app_lands_frozen_with_its_reference_rows(
    admin: Api, org, app, target_org, peer_loopback,
):
    ready = await _ready_app(admin, org, app)
    req = await _request(admin, app, [ready["table"]["id"]], note="first QA drop")

    # The bundle is frozen: a later change at the source does not travel.
    await admin.ok("POST", f"/tables/{ready['table']['id']}/records", 201, json={ready["col"]: "gamma"})

    inbox = await admin.ok("GET", "/admin/promotions/inbox")
    assert req["id"] in {r["id"] for r in inbox["requests"]}
    assert (await admin.ok("GET", "/admin/promotions/inbox/count"))["count"] >= 1

    plan = await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/plan",
                          json={"target_org_id": target_org["id"]})
    assert plan["app"]["mode"] == "create"
    assert plan["data_model"]["action"] == "import"
    assert not plan["blockers"], plan["blockers"]

    log = await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/approve",
                         json={"target_org_id": target_org["id"]})
    assert log["status"] == "applied", log
    assert log["report_status"] == "sent"

    landed = await admin.ok("GET", f"/apps/{log['target_app_id']}")
    assert landed["org_id"] == target_org["id"]
    assert landed["lineage_id"] == app["lineage_id"]  # the same app, across environments
    versions = await admin.ok("GET", f"/apps/{log['target_app_id']}/versions")
    assert max(v["version_number"] for v in versions["items"]) == 1

    tables = await admin.ok("GET", f"/orgs/{target_org['id']}/tables/with-fields")
    there = next(t for t in tables["items"] if t["name"] == ready["table"]["name"])
    rows = await admin.ok("GET", f"/tables/{there['id']}/records")
    assert sorted(r[ready["col"]] for r in rows["items"]) == ["alpha", "beta"]

    source = await admin.ok("GET", f"/apps/{app['id']}/promotions")
    mine = next(r for r in source if r["id"] == req["id"])
    assert mine["status"] == "approved"
    assert mine["decided_by"] == "superadmin@test.com"

    bell = await admin.ok("GET", "/notifications", params={"limit": 50})
    assert any("Promotion to QA approved" == n["title"] for n in bell)


async def test_approving_twice_is_a_no_op(admin: Api, org, app, target_org, peer_loopback):
    await _ready_app(admin, org, app)
    req = await _request(admin, app, [])
    body = {"target_org_id": target_org["id"]}
    first = await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/approve", json=body)
    second = await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/approve", json=body)
    assert first["id"] == second["id"] and second["status"] == "applied"


async def test_an_update_keeps_the_targets_workflow_state(
    admin: Api, org, app, target_org, peer_loopback,
):
    await _ready_app(admin, org, app)
    await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": "Nightly", "trigger_type": "manual"})
    first = await _request(admin, app, [], publish_first=True)
    log = await admin.ok("POST", f"/admin/promotions/requests/{first['id']}/approve",
                         json={"target_org_id": target_org["id"]})
    target_app = log["target_app_id"]
    wf = next(w for w in (await admin.ok("GET", f"/apps/{target_app}/workflows"))["items"] if w["name"] == "Nightly")
    assert wf["is_active"] is False  # arrives off
    await admin.ok("PATCH", f"/workflows/{wf['id']}", json={"is_active": True})

    # v3 at the source: a second workflow.
    await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": "Weekly", "trigger_type": "manual"})
    second = await _request(admin, app, [], publish_first=True)
    plan = await admin.ok("POST", f"/admin/promotions/requests/{second['id']}/plan",
                          json={"target_org_id": target_org["id"]})
    assert plan["app"]["mode"] == "update"
    assert [k["name"] for k in plan["app"]["workflows"]["kept"]] == ["Nightly"]
    assert plan["app"]["workflows"]["new_off"] == ["Weekly"]

    await admin.ok("POST", f"/admin/promotions/requests/{second['id']}/approve",
                   json={"target_org_id": target_org["id"]})
    after = {w["name"]: w for w in (await admin.ok("GET", f"/apps/{target_app}/workflows"))["items"]}
    assert after["Nightly"]["id"] == wf["id"]
    assert after["Nightly"]["is_active"] is True
    assert after["Weekly"]["is_active"] is False


async def test_a_button_keeps_pointing_at_the_kept_workflow_after_an_update(
    admin: Api, org, app, target_org, peer_loopback,
):
    """Promotion's update keeps the target's workflow row (id, on/off, runs);
    a page button that runs it must point at THAT id, not the source's."""
    await _ready_app(admin, org, app)
    wf = await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": "Approve", "trigger_type": "manual"})
    page = await admin.ok("POST", f"/apps/{app['id']}/dashboards", 201, json={"name": "Actions"})
    await admin.ok("PATCH", f"/apps/{app['id']}/dashboards/{page['id']}", json={"layout": {"tabs": [{"widgets": [
        {"type": "action", "config": {"workflow_id": wf["id"], "button_label": "Approve"}},
    ]}]}})
    first = await _request(admin, app, [], publish_first=True)
    log = await admin.ok("POST", f"/admin/promotions/requests/{first['id']}/approve",
                         json={"target_org_id": target_org["id"]})
    target_app = log["target_app_id"]

    def _button(pages):
        p = next(d for d in pages["items"] if d["name"] == "Actions")
        return p["layout"]["tabs"][0]["widgets"][0]["config"]["workflow_id"]

    wf_there = next(w for w in (await admin.ok("GET", f"/apps/{target_app}/workflows"))["items"] if w["name"] == "Approve")
    assert _button(await admin.ok("GET", f"/apps/{target_app}/dashboards")) == wf_there["id"]

    await admin.ok("PATCH", f"/apps/{app['id']}", json={"description": "v3"})
    await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": "Other", "trigger_type": "manual"})
    second = await _request(admin, app, [], publish_first=True)
    await admin.ok("POST", f"/admin/promotions/requests/{second['id']}/approve",
                   json={"target_org_id": target_org["id"]})
    assert _button(await admin.ok("GET", f"/apps/{target_app}/dashboards")) == wf_there["id"]


# ── Knowledge bases ──────────────────────────────────────────────────────────


async def _seed_kb_doc(app_id: str, kb_id: str, title: str, body: str) -> str:
    """A ready document with one embedded chunk, written straight to the DB —
    these apps have no embeddings provider (see test_export_import_kb.py)."""
    import uuid
    from sqlalchemy import text
    from ..conftest import TestSessionLocal

    doc_id = str(uuid.uuid4())
    vec = "[" + ",".join(f"{(i + 1) * 0.0001234567:.7f}" for i in range(1536)) + "]"
    async with TestSessionLocal() as s:
        await s.execute(text(
            "INSERT INTO kb_documents (id, knowledge_base_id, app_id, title, source_type, raw_text, "
            "status, char_count, chunk_count, chunking, created_at, updated_at) VALUES "
            "(:id, :kb, :app, :t, 'text', :b, 'ready', :n, 1, 'auto', now(), now())"
        ), {"id": doc_id, "kb": kb_id, "app": app_id, "t": title, "b": body, "n": len(body)})
        await s.execute(text(
            "INSERT INTO kb_chunks (id, document_id, knowledge_base_id, app_id, chunk_index, content, "
            "token_count, embedding, embed_text, created_at, updated_at) VALUES "
            "(:id, :doc, :kb, :app, 0, :b, 1, CAST(CAST(:v AS text) AS vector), :b, now(), now())"
        ), {"id": str(uuid.uuid4()), "doc": doc_id, "kb": kb_id, "app": app_id, "b": body, "v": vec})
        await s.commit()
    return doc_id


async def _set_doc_text(doc_id: str, body: str) -> None:
    from sqlalchemy import text
    from ..conftest import TestSessionLocal
    async with TestSessionLocal() as s:
        await s.execute(text("UPDATE kb_documents SET raw_text = :b, char_count = :n WHERE id = :id"),
                        {"b": body, "n": len(body), "id": doc_id})
        await s.execute(text("UPDATE kb_chunks SET content = :b, embed_text = :b WHERE document_id = :id"),
                        {"b": body, "id": doc_id})
        await s.commit()


async def _target_docs(admin: Api, app_id: str, kb_name: str) -> list[dict]:
    kb = next(k for k in await admin.ok("GET", f"/apps/{app_id}/knowledge-bases") if k["name"] == kb_name)
    return await admin.ok("GET", f"/apps/{app_id}/knowledge-bases/{kb['id']}/documents")


async def test_knowledge_bases_arrive_searchable_and_follow_changes(
    admin: Api, org, app, target_org, peer_loopback,
):
    """Same embedding model on both sides: the vectors travel, so documents
    land ready with no re-embedding. A document changed at the source is
    updated on the next promotion (a plain import would leave it alone)."""
    await _ready_app(admin, org, app)
    kb = await admin.ok("POST", f"/apps/{app['id']}/knowledge-bases", 201, json={"name": "Policies"})
    doc = await _seed_kb_doc(app["id"], kb["id"], "Leave policy", "version one")
    first = await _request(admin, app, [], publish_first=True)
    log = await admin.ok("POST", f"/admin/promotions/requests/{first['id']}/approve",
                         json={"target_org_id": target_org["id"]})
    assert log["result"]["knowledge_bases"]["added"] == 1
    assert log["result"]["knowledge_bases"]["pending"] == 0
    (landed,) = await _target_docs(admin, log["target_app_id"], "Policies")
    assert landed["status"] == "ready" and landed["chunk_count"] == 1

    await _set_doc_text(doc, "version two, longer")
    await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": unique("Bump"), "trigger_type": "manual"})
    second = await _request(admin, app, [], publish_first=True)
    log2 = await admin.ok("POST", f"/admin/promotions/requests/{second['id']}/approve",
                          json={"target_org_id": target_org["id"]})
    assert log2["result"]["knowledge_bases"]["updated"] == 1
    (again,) = await _target_docs(admin, log["target_app_id"], "Policies")
    assert again["id"] == landed["id"], "updated in place, not duplicated"
    assert again["char_count"] == len("version two, longer") and again["status"] == "ready"


async def test_reindex_pending_reports_what_it_could_not_embed(admin: Api, app):
    """No embeddings provider here: each pending document is marked failed with
    the reason, and the call says so rather than erroring."""
    from sqlalchemy import text
    from ..conftest import TestSessionLocal

    kb = await admin.ok("POST", f"/apps/{app['id']}/knowledge-bases", 201, json={"name": unique("KB")})
    doc = await _seed_kb_doc(app["id"], kb["id"], "Pending doc", "some text")
    async with TestSessionLocal() as s:
        await s.execute(text("UPDATE kb_documents SET status = 'pending', chunk_count = 0 WHERE id = :id"), {"id": doc})
        await s.execute(text("DELETE FROM kb_chunks WHERE document_id = :id"), {"id": doc})
        await s.commit()
    out = await admin.ok("POST", f"/apps/{app['id']}/knowledge-bases/{kb['id']}/reindex-pending")
    assert out["reindexed"] == 0 and out["failed"] == 1 and out["errors"]
    docs = await admin.ok("GET", f"/apps/{app['id']}/knowledge-bases/{kb['id']}/documents")
    assert docs[0]["status"] == "failed"


# ── Publishing only by promotion ─────────────────────────────────────────────


@pytest.fixture
async def promotion_only(admin: Api):
    """Turn the install-wide switch on for one test, and off again after."""
    await admin.ok("PUT", "/admin/promotions/settings", json={"publish_via_promotion_only": True})
    yield
    await admin.ok("PUT", "/admin/promotions/settings", json={"publish_via_promotion_only": False})


async def test_only_a_super_admin_flips_the_switch(member: Api):
    assert (await member.put("/admin/promotions/settings", json={"publish_via_promotion_only": True})).status_code == 403
    assert (await member.get("/admin/promotions/settings")).status_code == 403


async def test_with_the_switch_on_versions_only_arrive_by_promotion(
    admin: Api, org, app, target_org, peer_loopback, test_client,
):
    await _ready_app(admin, org, app)
    req = await _request(admin, app, [])
    await admin.ok("PUT", "/admin/promotions/settings", json={"publish_via_promotion_only": True})
    try:
        meta = (await test_client.get("/api/v1/meta")).json()
        assert meta["publish_via_promotion_only"] is True

        for method, url, body in (
            ("POST", f"/apps/{app['id']}/publish", {}),
            ("POST", f"/apps/{app['id']}/versions/1/revert", None),
            ("POST", f"/orgs/{org['id']}/data-model/publish", {}),
        ):
            r = await admin.client.request(method, f"/api/v1{url}", headers=admin.headers, json=body)
            assert r.status_code == 409, (url, r.text)
            assert r.json()["error"]["code"] == "PUBLISH_VIA_PROMOTION_ONLY", url

        export = await admin.get(f"/apps/{app['id']}/export")
        r = await admin.post(f"/orgs/{target_org['id']}/apps/import", files={"file": ("a.zip", export.content, "application/zip")})
        assert r.status_code == 409 and r.json()["error"]["code"] == "PUBLISH_VIA_PROMOTION_ONLY", r.text

        # Promotion itself still lands — and at the source's version number.
        log = await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/approve",
                             json={"target_org_id": target_org["id"]})
        assert log["status"] == "applied"
        versions = await admin.ok("GET", f"/apps/{log['target_app_id']}/versions")
        assert max(v["version_number"] for v in versions["items"]) == req["version_number"]
    finally:
        await admin.ok("PUT", "/admin/promotions/settings", json={"publish_via_promotion_only": False})


async def test_with_the_switch_on_promote_cannot_mint_versions(admin: Api, org, app, peer_loopback, promotion_only):
    await admin.ok("POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("x")})
    pre = await admin.ok("GET", f"/apps/{app['id']}/promotions/preflight", params={"target_env": "QA"})
    codes = {b["code"]: b for b in pre["blockers"]}
    assert "DATA_MODEL_UNPUBLISHED" in codes
    assert codes["APP_NOT_PUBLISHED"]["fixable"] is False


async def test_a_runtime_picked_in_the_target_survives_the_next_promotion(
    admin: Api, org, app, target_org, peer_loopback,
):
    """QA's runtime may be named differently from Dev's. Once picked on a step
    in QA, it is QA's configuration: the next promotion keeps it."""
    import uuid
    await _ready_app(admin, org, app)
    from .test_export_import import _runtime_graph
    wf = await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": "Sync SQL", "trigger_type": "manual"})
    await admin.ok("PUT", f"/workflows/{wf['id']}/graph", json=_runtime_graph(str(uuid.uuid4()), None))
    first = await _request(admin, app, [], publish_first=True)
    log = await admin.ok("POST", f"/admin/promotions/requests/{first['id']}/approve", json={"target_org_id": target_org["id"]})
    target_app = log["target_app_id"]

    qa_rt = await admin.ok("POST", f"/orgs/{target_org['id']}/runtimes", 201, json={"name": unique("QA worker")})
    twf = next(w for w in (await admin.ok("GET", f"/apps/{target_app}/workflows"))["items"] if w["name"] == "Sync SQL")
    tsteps = await admin.ok("GET", f"/workflows/{twf['id']}/steps")
    tstep = next(st for st in tsteps if st["node_type"] == "action")
    ttrig = next(st for st in tsteps if st["node_type"] == "trigger")
    picked = _runtime_graph(tstep["id"], qa_rt["id"], trigger_id=ttrig["id"])
    await admin.ok("PUT", f"/workflows/{twf['id']}/graph", json=picked)
    # Picking it in QA left nothing to publish there.
    diff = await admin.ok("GET", f"/apps/{target_app}/diff")
    assert not diff["modified"], diff

    await admin.ok("POST", f"/apps/{app['id']}/workflows", 201, json={"name": unique("Other"), "trigger_type": "manual"})
    second = await _request(admin, app, [], publish_first=True)
    await admin.ok("POST", f"/admin/promotions/requests/{second['id']}/approve", json={"target_org_id": target_org["id"]})
    twf2 = next(w for w in (await admin.ok("GET", f"/apps/{target_app}/workflows"))["items"] if w["name"] == "Sync SQL")
    tstep2 = next(st for st in await admin.ok("GET", f"/workflows/{twf2['id']}/steps") if st["node_type"] == "action")
    assert tstep2["action_config"].get("runtime_id") == qa_rt["id"]
    node = next(n for n in twf2["flow_graph"]["nodes"] if n["data"].get("label") == "Fetch from SQL")
    assert node["data"]["actionConfig"].get("runtime_id") == qa_rt["id"]


async def test_a_rejection_needs_a_note_and_reaches_the_requester(
    admin: Api, org, app, peer_loopback,
):
    await _ready_app(admin, org, app)
    req = await _request(admin, app, [])
    r = await admin.post(f"/admin/promotions/requests/{req['id']}/reject", json={"note": "  "})
    assert r.status_code == 422, r.text

    await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/reject", json={"note": "Not this sprint"})
    mine = next(x for x in await admin.ok("GET", f"/apps/{app['id']}/promotions") if x["id"] == req["id"])
    assert mine["status"] == "rejected"
    assert mine["decision_note"] == "Not this sprint"


async def test_a_cancelled_request_cannot_be_approved(admin: Api, org, app, target_org, peer_loopback):
    await _ready_app(admin, org, app)
    req = await _request(admin, app, [])
    await admin.ok("POST", f"/promotions/{req['id']}/cancel")
    r = await admin.post(f"/admin/promotions/requests/{req['id']}/approve",
                         json={"target_org_id": target_org["id"]})
    assert r.status_code == 409, r.text


async def test_a_tampered_bundle_is_refused_and_nothing_lands(
    admin: Api, org, app, target_org, peer_loopback,
):
    from app.db import session as db
    from app.models.promotion import PromotionBundle

    await _ready_app(admin, org, app)
    req = await _request(admin, app, [])
    async with db.AsyncSessionLocal() as s:
        await s.execute(
            update(PromotionBundle).where(PromotionBundle.request_id == req["id"], PromotionBundle.kind == "app")
            .values(content=b"PK\x03\x04 not what was frozen")
        )
        await s.commit()

    r = await admin.post(f"/admin/promotions/requests/{req['id']}/approve",
                         json={"target_org_id": target_org["id"]})
    assert r.status_code == 502, r.text
    assert r.json()["error"]["code"] == "PEER_BUNDLE_TAMPERED"
    assert (await admin.ok("GET", f"/orgs/{target_org['id']}/apps"))["items"] == []
    tables = await admin.ok("GET", f"/orgs/{target_org['id']}/tables/with-fields")
    assert tables["items"] == []

    mine = next(x for x in await admin.ok("GET", f"/apps/{app['id']}/promotions") if x["id"] == req["id"])
    assert mine["status"] == "failed"
    history = await admin.ok("GET", "/admin/promotions/history")
    assert next(h for h in history if h["source_request_id"] == req["id"])["status"] == "failed"


# ── Data model only ──────────────────────────────────────────────────────────


async def test_a_data_model_promotes_into_an_org_with_no_apps(
    admin: Api, org, app, target_org, peer_loopback,
):
    ready = await _ready_app(admin, org, app)
    req = await admin.ok("POST", f"/orgs/{org['id']}/data-model/promotions", 201,
                         json={"target_env": "QA", "reference_table_ids": [ready["table"]["id"]]})
    assert req["kind"] == "data_model" and req["app_id"] is None

    plan = await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/plan",
                          json={"target_org_id": target_org["id"]})
    assert "app" not in plan and plan["data_model"]["action"] == "import"

    log = await admin.ok("POST", f"/admin/promotions/requests/{req['id']}/approve",
                         json={"target_org_id": target_org["id"]})
    assert log["status"] == "applied" and log["mode"] == "model"

    status = await admin.ok("GET", f"/orgs/{target_org['id']}/data-model")
    assert status["version_number"] == 1 and status["drifted"] is False
    tables = await admin.ok("GET", f"/orgs/{target_org['id']}/tables/with-fields")
    there = next(t for t in tables["items"] if t["name"] == ready["table"]["name"])
    rows = await admin.ok("GET", f"/tables/{there['id']}/records")
    assert len(rows["items"]) == 2


async def test_the_same_model_version_again_upserts_reference_rows(
    admin: Api, org, app, target_org, peer_loopback,
):
    ready = await _ready_app(admin, org, app)
    first = await admin.ok("POST", f"/orgs/{org['id']}/data-model/promotions", 201,
                           json={"target_env": "QA", "reference_table_ids": [ready["table"]["id"]]})
    await admin.ok("POST", f"/admin/promotions/requests/{first['id']}/approve",
                   json={"target_org_id": target_org["id"]})

    # Same model version, one row changed and one added at the source.
    rows = await admin.ok("GET", f"/tables/{ready['table']['id']}/records")
    alpha = next(r for r in rows["items"] if r[ready["col"]] == "alpha")
    await admin.ok("PATCH", f"/tables/{ready['table']['id']}/records/{alpha['id']}", json={ready["col"]: "ALPHA"})
    await admin.ok("POST", f"/tables/{ready['table']['id']}/records", 201, json={ready["col"]: "delta"})

    second = await admin.ok("POST", f"/orgs/{org['id']}/data-model/promotions", 201,
                            json={"target_env": "QA", "reference_table_ids": [ready["table"]["id"]]})
    plan = await admin.ok("POST", f"/admin/promotions/requests/{second['id']}/plan",
                          json={"target_org_id": target_org["id"]})
    assert plan["data_model"]["action"] == "records_only"
    await admin.ok("POST", f"/admin/promotions/requests/{second['id']}/approve",
                   json={"target_org_id": target_org["id"]})

    tables = await admin.ok("GET", f"/orgs/{target_org['id']}/tables/with-fields")
    there = next(t for t in tables["items"] if t["name"] == ready["table"]["name"])
    landed = await admin.ok("GET", f"/tables/{there['id']}/records")
    assert sorted(r[ready["col"]] for r in landed["items"]) == ["ALPHA", "beta", "delta"]
