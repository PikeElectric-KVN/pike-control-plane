"""Module: shared tables between orgs (master data such as Employees).

A provider org shares a table — chosen columns, a row filter — and a subscriber
org gets a READ-ONLY copy kept in sync. Covers who may do what, what leaves the
provider, sync through every write path (including raw SQL, which only the
capture trigger can see), the copy refusing every write, roles in the
subscriber org applying on top, and what happens when a share ends.
"""
from __future__ import annotations

import pytest
from sqlalchemy import text

from .conftest import Api, app_user, unique

pytestmark = pytest.mark.asyncio


async def _sync() -> None:
    from app.services.share_sync_service import sync_due
    for _ in range(3):  # other tests' subscriptions share the queue
        await sync_due(limit=200)


async def _raw(org_id: str, sql: str, params: dict | None = None) -> None:
    """A write that bypasses every service — what AI-chat SQL or psql would do."""
    from app.db.routing import control_session, data_db
    async with control_session() as db:
        await (await data_db(db, org_id)).execute(text(sql), params or {})


@pytest.fixture
async def provider(admin: Api, org, app) -> dict:
    """`org` with an Employees table: name, email, division, salary; three rows."""
    t = await admin.ok("POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("employees")})
    cols = {}
    for key, ftype in (("name", "text"), ("email", "email"), ("division", "text"), ("salary", "number")):
        cols[key] = unique(key)
        await admin.ok("POST", f"/tables/{t['id']}/fields", 201,
                       json={"name": cols[key], "label": key.title(), "field_type": ftype})
    fresh = await admin.ok("GET", f"/tables/{t['id']}")
    fid = {f["name"]: f["id"] for f in fresh["fields"]}
    rows = {}
    for who, div, pay in (("ana", "Electric", 100), ("bo", "Electric", 200), ("cy", "Gas", 300)):
        rows[who] = await admin.ok("POST", f"/tables/{t['id']}/records", 201, json={
            cols["name"]: who, cols["email"]: f"{who}@corp.test", cols["division"]: div, cols["salary"]: pay,
        })
    return {"org": org, "table": fresh, "cols": cols, "fid": fid, "rows": rows}


@pytest.fixture
async def subscriber(admin: Api) -> dict:
    slug = unique("electric").replace("_", "-")
    return await admin.ok("POST", "/orgs", 201, json={"name": f"Electric {slug}", "slug": slug})


async def _publish(admin: Api, p: dict, *, division: str | None = "Electric") -> dict:
    c = p["cols"]
    body = {
        "table_id": p["table"]["id"], "name": unique("Employees"),
        "field_ids": [p["fid"][c["name"]], p["fid"][c["email"]], p["fid"][c["division"]]],  # no salary
    }
    if division:
        body["row_filter"] = {"conditions": [{"field": c["division"], "op": "eq", "value": division}]}
    return await admin.ok("POST", f"/orgs/{p['org']['id']}/shares", 201, json=body)


async def _subscribe(admin: Api, share: dict, sub_org: dict) -> dict:
    req = await admin.ok("POST", f"/orgs/{sub_org['id']}/share-subscriptions", 201, json={"share_id": share["id"]})
    return await admin.ok("POST", f"/share-subscriptions/{req['id']}/approve", json={})


async def _replica_rows(admin: Api, replica_id: str) -> list[dict]:
    return (await admin.ok("GET", f"/tables/{replica_id}/records", params={"limit": 500}))["items"]


@pytest.fixture
async def shared(admin: Api, provider, subscriber) -> dict:
    share = await _publish(admin, provider)
    sub = await _subscribe(admin, share, subscriber)
    return {**provider, "share": share, "sub": sub, "subscriber": subscriber, "replica_id": sub["replica_table_id"]}


# ── What leaves the provider ─────────────────────────────────────────────────


async def test_the_copy_holds_only_the_shared_columns_and_filtered_rows(admin: Api, shared):
    c = shared["cols"]
    assert shared["sub"]["status"] == "active"
    replica = await admin.ok("GET", f"/tables/{shared['replica_id']}")
    assert replica["org_id"] == shared["subscriber"]["id"]
    assert replica["replica"]["status"] == "active"
    names = {f["name"] for f in replica["fields"]}
    assert {c["name"], c["email"], c["division"]} <= names
    assert c["salary"] not in names  # never left the provider

    rows = await _replica_rows(admin, shared["replica_id"])
    assert sorted(r[c["name"]] for r in rows) == ["ana", "bo"]  # Gas filtered out
    assert all(c["salary"] not in r for r in rows)
    # Same record ids as the source, so links between copies line up.
    assert {r["id"] for r in rows} == {shared["rows"]["ana"]["id"], shared["rows"]["bo"]["id"]}


async def test_a_per_subscriber_filter_overrides_the_default(admin: Api, provider, subscriber):
    share = await _publish(admin, provider)
    req = await admin.ok("POST", f"/orgs/{subscriber['id']}/share-subscriptions", 201, json={"share_id": share["id"]})
    c = provider["cols"]
    sub = await admin.ok("POST", f"/share-subscriptions/{req['id']}/approve", json={
        "row_filter": {"conditions": [{"field": c["division"], "op": "eq", "value": "Gas"}]},
    })
    rows = await _replica_rows(admin, sub["replica_table_id"])
    assert [r[c["name"]] for r in rows] == ["cy"]


async def test_filters_that_could_widen_or_need_a_user_are_refused(admin: Api, provider):
    c = provider["cols"]
    base = {"table_id": provider["table"]["id"], "name": unique("Bad"), "field_ids": [provider["fid"][c["name"]]]}
    for cond in ({"field": "no_such_col", "op": "eq", "value": "x"},
                 {"field": c["email"], "op": "eq", "value": "{{current_user_email}}"},
                 {"field": c["division"], "op": "in_related", "value": {}}):
        r = await admin.post(f"/orgs/{provider['org']['id']}/shares", json={**base, "row_filter": {"conditions": [cond]}})
        assert r.status_code == 422, (cond, r.text)


# ── Sync ─────────────────────────────────────────────────────────────────────


async def test_every_kind_of_provider_change_reaches_the_copy(admin: Api, shared):
    c, t, rid = shared["cols"], shared["table"]["id"], shared["replica_id"]
    new = await admin.ok("POST", f"/tables/{t}/records", 201,
                         json={c["name"]: "dee", c["email"]: "dee@corp.test", c["division"]: "Electric"})
    await admin.ok("PATCH", f"/tables/{t}/records/{shared['rows']['ana']['id']}", json={c["email"]: "ana@new.test"})
    await admin.ok("PATCH", f"/tables/{t}/records/{shared['rows']['bo']['id']}", json={c["division"]: "Gas"})
    await _sync()
    rows = {r[c["name"]]: r for r in await _replica_rows(admin, rid)}
    assert set(rows) == {"ana", "dee"}  # bo edited out of the filter
    assert rows["ana"][c["email"]] == "ana@new.test"

    await admin.ok("DELETE", f"/tables/{t}/records/{new['id']}", 204)
    # A write no service sees — only the capture trigger does.
    phys = shared["table"]["physical_table_name"]
    await _raw(shared["org"]["id"], f"UPDATE {phys} SET {c['name']} = 'ANA' WHERE id = :i", {"i": shared["rows"]["ana"]["id"]})
    await _sync()
    rows = {r[c["name"]] for r in await _replica_rows(admin, rid)}
    assert rows == {"ANA"}

    await _raw(shared["org"]["id"], f"TRUNCATE {phys}")
    await _sync()
    assert await _replica_rows(admin, rid) == []


async def test_a_pruned_log_forces_a_correct_full_resync(admin: Api, shared):
    from app.services.share_sync_service import prune_logs
    c, t = shared["cols"], shared["table"]["id"]
    await admin.ok("POST", f"/tables/{t}/records", 201, json={c["name"]: "eve", c["division"]: "Electric"})
    schema = shared["table"]["physical_table_name"].split(".")[0]
    # Age every entry past the retention window, unconsumed.
    await _raw(shared["org"]["id"], f"UPDATE {schema}._pike_share_changes SET at = now() - interval '30 days'")
    await prune_logs()
    await _sync()
    names = {r[c["name"]] for r in await _replica_rows(admin, shared["replica_id"])}
    assert names == {"ana", "bo", "eve"}


# ── The copy is read-only ────────────────────────────────────────────────────


async def test_nobody_writes_to_the_copy_not_even_a_super_admin(admin: Api, shared):
    c, rid = shared["cols"], shared["replica_id"]
    r = await admin.post(f"/tables/{rid}/records", json={c["name"]: "mallory"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "SHARED_TABLE_READ_ONLY", r.text
    ana = shared["rows"]["ana"]["id"]
    assert (await admin.patch(f"/tables/{rid}/records/{ana}", json={c["name"]: "x"})).status_code == 403
    assert (await admin.delete(f"/tables/{rid}/records/{ana}")).status_code == 403
    r = await admin.post(f"/tables/{rid}/fields", json={"name": unique("extra"), "field_type": "text"})
    assert r.status_code == 403, r.text
    assert (await admin.patch(f"/tables/{rid}", json={"name": "Renamed"})).status_code == 403

    replica = await admin.ok("GET", f"/tables/{rid}")
    with pytest.raises(Exception, match="read-only copy"):
        await _raw(shared["subscriber"]["id"], f"DELETE FROM {replica['physical_table_name']}")
    assert len(await _replica_rows(admin, rid)) == 2


async def test_the_provider_cannot_drop_or_retype_a_shared_column(admin: Api, shared):
    fid = shared["fid"][shared["cols"]["email"]]
    r = await admin.delete(f"/fields/{fid}")
    assert r.status_code == 409 and r.json()["error"]["code"] == "FIELD_SHARED", r.text
    r = await admin.patch(f"/fields/{fid}", json={"field_type": "text"})
    assert r.status_code == 409, r.text
    # An unshared column is still the provider's to change.
    await admin.ok("DELETE", f"/fields/{shared['fid'][shared['cols']['salary']]}", 204)


# ── Inside the subscriber org ────────────────────────────────────────────────


async def test_subscriber_apps_link_to_the_copy_and_their_roles_apply(admin: Api, shared):
    sub_org = shared["subscriber"]
    sub_app = await admin.ok("POST", f"/orgs/{sub_org['id']}/apps", 201, json={"name": unique("Timesheets")})
    local = await admin.ok("POST", f"/apps/{sub_app['id']}/tables", 201, json={"name": unique("timesheets")})
    await admin.ok("POST", f"/tables/{local['id']}/fields", 201, json={
        "name": unique("employee"), "field_type": "uuid",
        "link_config": {"kind": "table", "table_id": shared["replica_id"]},
    })

    viewer = await app_user(admin, sub_org, sub_app, "Viewer")
    hdr = {"X-Pike-App-Id": sub_app["id"]}
    rows = await viewer.ok("GET", f"/tables/{shared['replica_id']}/records", headers=hdr)
    assert len(rows["items"]) == 2
    contributor = await app_user(admin, sub_org, sub_app, "Contributor")
    r = await contributor.post(f"/tables/{shared['replica_id']}/records", json={shared["cols"]["name"]: "x"}, headers=hdr)
    assert r.status_code == 403, r.text


async def test_the_copy_is_not_part_of_the_subscribers_data_model(admin: Api, shared):
    r = await admin.post(f"/orgs/{shared['subscriber']['id']}/data-model/export", json={"record_tables": []})
    assert r.status_code == 200, r.text
    import io
    import json
    import zipfile
    manifest = json.loads(zipfile.ZipFile(io.BytesIO(r.content)).read("manifest.json"))
    assert shared["replica_id"] not in {t.get("_eid") for t in manifest.get("tables", [])}


# ── Who may ──────────────────────────────────────────────────────────────────


async def test_only_org_admins_share_and_subscribe(admin: Api, provider, subscriber, member: Api):
    c = provider["cols"]
    await admin.ok("POST", f"/orgs/{provider['org']['id']}/members", 201, json={"user_id": member.user_id, "role": "member"})
    r = await member.post(f"/orgs/{provider['org']['id']}/shares",
                          json={"table_id": provider["table"]["id"], "field_ids": [provider["fid"][c["name"]]]})
    assert r.status_code == 403, r.text
    share = await _publish(admin, provider)
    r = await member.post(f"/orgs/{subscriber['id']}/share-subscriptions", json={"share_id": share["id"]})
    assert r.status_code == 403, r.text


async def test_a_request_waits_for_the_provider_and_a_rejection_needs_a_note(admin: Api, provider, subscriber):
    share = await _publish(admin, provider)
    req = await admin.ok("POST", f"/orgs/{subscriber['id']}/share-subscriptions", 201, json={"share_id": share["id"]})
    assert req["status"] == "pending" and req["replica_table_id"] is None
    dup = await admin.post(f"/orgs/{subscriber['id']}/share-subscriptions", json={"share_id": share["id"]})
    assert dup.status_code == 409
    assert (await admin.post(f"/share-subscriptions/{req['id']}/reject", json={"note": " "})).status_code == 422
    done = await admin.ok("POST", f"/share-subscriptions/{req['id']}/reject", json={"note": "Not yet"})
    assert done["status"] == "rejected" and done["decision_note"] == "Not yet"


# ── Ending ───────────────────────────────────────────────────────────────────


async def test_revoking_purges_the_rows_and_keeps_the_table(admin: Api, shared):
    done = await admin.ok("POST", f"/share-subscriptions/{shared['sub']['id']}/revoke", json={"note": "Reorg"})
    assert done["status"] == "revoked"
    replica = await admin.ok("GET", f"/tables/{shared['replica_id']}")
    assert replica["replica"]["status"] == "revoked"
    assert await _replica_rows(admin, shared["replica_id"]) == []
    # And it stays read-only and stops syncing.
    c = shared["cols"]
    await admin.ok("POST", f"/tables/{shared['table']['id']}/records", 201, json={c["name"]: "zed", c["division"]: "Electric"})
    await _sync()
    assert await _replica_rows(admin, shared["replica_id"]) == []


async def test_unsubscribing_and_deleting_the_copy_both_end_the_share(admin: Api, shared, provider, subscriber):
    done = await admin.ok("DELETE", f"/share-subscriptions/{shared['sub']['id']}")
    assert done["status"] == "ended"
    assert await _replica_rows(admin, shared["replica_id"]) == []

    again = await _subscribe(admin, shared["share"], subscriber)
    await admin.ok("DELETE", f"/tables/{again['replica_table_id']}", 204)
    subs = await admin.ok("GET", f"/orgs/{subscriber['id']}/share-subscriptions")
    assert next(s for s in subs if s["id"] == again["id"])["status"] == "ended"


async def test_adding_a_column_to_a_share_fills_it_in_every_copy(admin: Api, shared):
    c = shared["cols"]
    ids = [f["id"] for f in shared["share"]["fields"]] + [shared["fid"][c["salary"]]]
    await admin.ok("PATCH", f"/shares/{shared['share']['id']}", json={"field_ids": ids})
    await _sync()
    rows = {r[c["name"]]: r for r in await _replica_rows(admin, shared["replica_id"])}
    assert rows["ana"][c["salary"]] == 100

    await admin.ok("PATCH", f"/shares/{shared['share']['id']}", json={"field_ids": ids[:-1]})
    replica = await admin.ok("GET", f"/tables/{shared['replica_id']}")
    assert c["salary"] not in {f["name"] for f in replica["fields"]}
