"""Module: `app/api/routes/tables.py` — table CRUD, physical provisioning, stats, app search.

These assertions reach past the API into `information_schema`: a table route
that returns 201 but provisions nothing is the failure mode worth catching, and
only the catalogue can tell the difference.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from .conftest import Api, assert_contains, unique

pytestmark = pytest.mark.asyncio


def _split(physical_table_name: str, fallback_schema: str) -> tuple[str, str]:
    """Split `physical_table_name` into (schema, table).

    The API hands back an already-qualified `org_<slug>_<id>.tbl_<hash>`; the
    org's `db_schema` is only the fallback for an unqualified name, so that
    catalogue lookups never end up double-prefixed.
    """
    if "." in physical_table_name:
        schema, _, table = physical_table_name.partition(".")
        return schema, table
    return fallback_schema, physical_table_name


async def _physical_columns(db_session, qualified: str, fallback_schema: str) -> set[str]:
    schema, table = _split(qualified, fallback_schema)
    rows = await db_session.execute(
        text(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = :s AND table_name = :t"
        ),
        {"s": schema, "t": table},
    )
    return {r[0] for r in rows}


async def _table_exists(db_session, qualified: str, fallback_schema: str) -> bool:
    schema, table = _split(qualified, fallback_schema)
    row = await db_session.execute(
        text(
            "SELECT 1 FROM information_schema.tables "
            "WHERE table_schema = :s AND table_name = :t"
        ),
        {"s": schema, "t": table},
    )
    return row.first() is not None


# ── POST /apps/{app_id}/tables ────────────────────────────────────────────────


async def test_create_table(admin: Api, app):
    name = unique("customers")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": name, "display_name": "Customers", "description": "crm"},
    )
    assert body["name"] == name
    assert body["display_name"] == "Customers"
    # Scoped to the org, not to the app that created it.
    assert body["org_id"] == app["org_id"]
    assert body["physical_table_name"], "a table must be given a physical name"


async def test_create_table_provisions_real_postgres_table(admin: Api, org, app, db_session):
    """The metadata row is not the deliverable — the physical table is."""
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("physical")}
    )
    schema = (await admin.ok("GET", f"/orgs/{org['id']}"))["db_schema"]

    assert await _table_exists(db_session, body["physical_table_name"], schema), (
        f"{body['physical_table_name']} was not created in Postgres"
    )


async def test_new_table_has_system_columns(admin: Api, org, app, db_session):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("syscols")}
    )
    schema = (await admin.ok("GET", f"/orgs/{org['id']}"))["db_schema"]
    cols = await _physical_columns(db_session, body["physical_table_name"], schema)

    for required in ("id", "created_at", "updated_at"):
        assert required in cols, f"system column {required} missing from {cols}"


async def test_create_table_requires_name(admin: Api, app):
    assert (await admin.post(f"/apps/{app['id']}/tables", json={})).status_code == 422


async def test_create_table_forbidden_for_non_member(member: Api, app):
    r = await member.post(f"/apps/{app['id']}/tables", json={"name": unique("nope")})
    assert r.status_code == 403


async def test_same_display_name_twice_gets_distinct_physical_tables(admin: Api, app):
    """Two tables may share a label; their physical names must still differ."""
    first = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": unique("dup"), "display_name": "Orders"},
    )
    second = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201,
        json={"name": unique("dup"), "display_name": "Orders"},
    )
    assert first["physical_table_name"] != second["physical_table_name"]


# ── GET /apps/{app_id}/tables ─────────────────────────────────────────────────


async def test_list_tables(admin: Api, app, table):
    assert_contains(await admin.ok("GET", f"/apps/{app['id']}/tables"), table["id"], "table")


async def test_list_tables_paginates(admin: Api, app, table):
    body = await admin.ok("GET", f"/apps/{app['id']}/tables", params={"limit": 1})
    assert len(body["items"]) <= 1


async def test_list_tables_forbidden_for_non_member(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/tables")).status_code == 403


# ── GET /tables/{table_id} ────────────────────────────────────────────────────


async def test_get_table_embeds_fields(admin: Api, table_with_fields):
    body = await admin.ok("GET", f"/tables/{table_with_fields['id']}")
    names = {f["name"] for f in body["fields"]}
    for expected in table_with_fields["field_names"].values():
        assert expected in names, f"{expected} missing from embedded fields {names}"


async def test_get_unknown_table_is_404(admin: Api):
    assert (await admin.get(f"/tables/{uuid.uuid4()}")).status_code == 404


async def test_get_table_forbidden_for_non_member(member: Api, table):
    assert (await member.get(f"/tables/{table['id']}")).status_code in (403, 404)


# ── GET /tables/{table_id}/stats ──────────────────────────────────────────────


async def test_table_stats_counts_rows(admin: Api, table_with_fields):
    tid = table_with_fields["id"]
    text_col = table_with_fields["field_names"]["text"]
    for i in range(3):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={text_col: f"row-{i}"})

    stats = await admin.ok("GET", f"/tables/{tid}/stats")
    assert isinstance(stats, dict)
    counts = [v for v in stats.values() if isinstance(v, int)]
    assert any(c >= 3 for c in counts), f"no row count >= 3 in stats payload {stats}"


# ── PATCH /tables/{table_id} ──────────────────────────────────────────────────


async def test_update_table_display_name(admin: Api, table):
    body = await admin.ok(
        "PATCH", f"/tables/{table['id']}",
        json={"display_name": "Renamed", "description": "updated"},
    )
    assert body["display_name"] == "Renamed"
    assert body["description"] == "updated"


async def test_update_table_forbidden_for_non_member(member: Api, table):
    r = await member.patch(f"/tables/{table['id']}", json={"display_name": "X"})
    assert r.status_code in (403, 404)


# ── DELETE /tables/{table_id} ─────────────────────────────────────────────────


async def test_delete_table_drops_the_physical_table(admin: Api, org, app, db_session):
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/tables", 201, json={"name": unique("dropme")}
    )
    schema = (await admin.ok("GET", f"/orgs/{org['id']}"))["db_schema"]
    assert await _table_exists(db_session, body["physical_table_name"], schema)

    await admin.ok("DELETE", f"/tables/{body['id']}", 204)

    assert (await admin.get(f"/tables/{body['id']}")).status_code == 404
    assert not await _table_exists(db_session, body["physical_table_name"], schema), (
        "deleting a table must DROP it, not just unlink the metadata row"
    )


async def test_delete_table_forbidden_for_non_member(member: Api, table):
    assert (await member.delete(f"/tables/{table['id']}")).status_code in (403, 404)


# ── GET /apps/{app_id}/search ─────────────────────────────────────────────────


async def test_app_search_finds_record_text(admin: Api, app, table_with_fields):
    tid = table_with_fields["id"]
    needle = unique("needle")
    await admin.ok(
        "POST", f"/tables/{tid}/records", 201,
        json={table_with_fields["field_names"]["text"]: needle},
    )

    body = await admin.ok("GET", f"/apps/{app['id']}/search", params={"q": needle})
    assert needle in str(body), f"search for {needle} returned {str(body)[:400]}"


async def test_app_search_forbidden_for_non_member(member: Api, app):
    r = await member.get(f"/apps/{app['id']}/search", params={"q": "anything"})
    assert r.status_code == 403


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_table_routes_require_authentication(anon, app, table):
    assert (await anon("GET", f"/apps/{app['id']}/tables")).status_code == 401
    assert (await anon("GET", f"/tables/{table['id']}")).status_code == 401
    assert (await anon("DELETE", f"/tables/{table['id']}")).status_code == 401
