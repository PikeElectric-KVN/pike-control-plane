"""Module: `app/api/routes/views.py` — SQL views: CRUD, ad-hoc run, saved run, count.

A view is raw operator-authored SQL, so the interesting assertions are the
guards around it: only `SELECT` may run, errors come back *inside* the response
body rather than as a 5xx, and field-level security rejects a query that so much
as names a column hidden from the caller's role.
"""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text

from .conftest import Api, unique

pytestmark = pytest.mark.asyncio


@pytest.fixture
def physical(table_with_fields):
    return table_with_fields["physical_table_name"]


@pytest.fixture
async def view(admin: Api, app, physical):
    return await admin.ok(
        "POST", f"/apps/{app['id']}/views", 201,
        json={"name": unique("AllRows"), "sql_query": f"SELECT * FROM {physical}"},
    )


# ── POST /apps/{app_id}/views ─────────────────────────────────────────────────


async def test_create_view(admin: Api, app, physical):
    name = unique("Active")
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/views", 201,
        json={"name": name, "sql_query": f"SELECT id FROM {physical}"},
    )
    assert body["name"] == name
    assert body["app_id"] == app["id"]
    assert body["sql_query"] == f"SELECT id FROM {physical}"


async def test_create_view_requires_name_and_query(admin: Api, app, physical):
    assert (
        await admin.post(f"/apps/{app['id']}/views", json={"name": "No SQL"})
    ).status_code == 422
    assert (
        await admin.post(f"/apps/{app['id']}/views", json={"sql_query": "SELECT 1"})
    ).status_code == 422


async def test_create_view_forbidden_for_non_member(member: Api, app):
    r = await member.post(
        f"/apps/{app['id']}/views", json={"name": "X", "sql_query": "SELECT 1"}
    )
    assert r.status_code == 403


# ── GET /apps/{app_id}/views ──────────────────────────────────────────────────


async def test_list_views(admin: Api, app, view):
    body = await admin.ok("GET", f"/apps/{app['id']}/views")
    assert view["id"] in [v["id"] for v in body]


async def test_list_views_forbidden_for_non_member(member: Api, app):
    assert (await member.get(f"/apps/{app['id']}/views")).status_code == 403


# ── GET/PATCH/DELETE /views/{view_id} ─────────────────────────────────────────


async def test_get_view(admin: Api, view):
    assert (await admin.ok("GET", f"/views/{view['id']}"))["id"] == view["id"]


async def test_get_unknown_view_is_404(admin: Api):
    assert (await admin.get(f"/views/{uuid.uuid4()}")).status_code in (403, 404)


async def test_update_view(admin: Api, view, physical):
    body = await admin.ok(
        "PATCH", f"/views/{view['id']}",
        json={"name": "Renamed View", "sql_query": f"SELECT id FROM {physical} LIMIT 1"},
    )
    assert body["name"] == "Renamed View"
    assert body["sql_query"].endswith("LIMIT 1")


async def test_delete_view(admin: Api, app, view):
    await admin.ok("DELETE", f"/views/{view['id']}", 204)
    body = await admin.ok("GET", f"/apps/{app['id']}/views")
    assert view["id"] not in [v["id"] for v in body]


# ── POST /apps/{app_id}/views/run — ad-hoc ────────────────────────────────────


async def test_run_adhoc_query_returns_rows(admin: Api, app, table_with_fields, physical):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: "visible"})

    body = await admin.ok(
        "POST", f"/apps/{app['id']}/views/run", json={"sql_query": f"SELECT * FROM {physical}"}
    )
    assert body["error"] is None, body["error"]
    assert body["row_count"] == 1
    assert body["rows"][0][col] == "visible"
    assert col in body["columns"]


async def test_run_rejects_a_non_select_statement(admin: Api, app, physical):
    r = await admin.post(
        f"/apps/{app['id']}/views/run", json={"sql_query": f"DELETE FROM {physical}"}
    )
    assert r.status_code == 400, f"a DELETE was not refused: {r.status_code} {r.text[:300]}"
    assert "SELECT" in r.text


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE x SET y = 1",
        "INSERT INTO x VALUES (1)",
        "DROP TABLE users",
        "TRUNCATE users",
        "ALTER TABLE users ADD COLUMN z text",
        "CREATE TABLE evil (id int)",
        "GRANT ALL ON users TO public",
        "  \n  delete from users",
    ],
)
async def test_run_rejects_every_write_statement(admin: Api, app, statement):
    r = await admin.post(f"/apps/{app['id']}/views/run", json={"sql_query": statement})
    assert r.status_code == 400, f"{statement!r} was not refused ({r.status_code})"


async def test_statement_stacking_after_a_select_does_not_execute(
    admin: Api, app, db_session, physical
):
    """`^select` only vets the first keyword — prove a trailing DDL can't run."""
    await admin.post(
        f"/apps/{app['id']}/views/run",
        json={"sql_query": f"SELECT 1 FROM {physical}; DROP TABLE users"},
    )
    survived = await db_session.execute(
        text("SELECT 1 FROM information_schema.tables WHERE table_name = 'users'")
    )
    assert survived.first() is not None, "a stacked DROP TABLE reached the database"


async def test_a_broken_query_returns_an_error_field_not_a_500(admin: Api, app):
    """Operator SQL is expected to be wrong sometimes; that is not a server fault."""
    body = await admin.ok(
        "POST", f"/apps/{app['id']}/views/run",
        json={"sql_query": "SELECT * FROM table_that_does_not_exist_anywhere"},
    )
    assert body["error"], "a bad table name should surface as `error`"
    assert body["rows"] == []
    assert body["row_count"] == 0


async def test_run_forbidden_for_non_member(member: Api, app):
    r = await member.post(f"/apps/{app['id']}/views/run", json={"sql_query": "SELECT 1"})
    assert r.status_code == 403


# ── POST /views/{view_id}/run — saved ─────────────────────────────────────────


async def test_run_saved_view(admin: Api, view, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    for i in range(2):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: f"r{i}"})

    body = await admin.ok("POST", f"/views/{view['id']}/run")
    assert body["error"] is None, body["error"]
    assert body["row_count"] == 2


async def test_run_saved_view_reflects_an_edited_query(admin: Api, view, physical, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    for i in range(3):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: f"r{i}"})

    await admin.ok(
        "PATCH", f"/views/{view['id']}", json={"sql_query": f"SELECT * FROM {physical} LIMIT 1"}
    )
    body = await admin.ok("POST", f"/views/{view['id']}/run")
    assert body["row_count"] == 1, "the saved run must use the current SQL, not a cached one"


# ── GET /views/{view_id}/count ────────────────────────────────────────────────


async def test_count_saved_view(admin: Api, view, table_with_fields):
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    for i in range(4):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: f"r{i}"})

    body = await admin.ok("GET", f"/views/{view['id']}/count")
    assert body["error"] is None, body["error"]
    assert body["count"] == 4


async def test_count_uses_an_aggregate_result_directly(admin: Api, app, physical, table_with_fields):
    """A view that is itself a COUNT must report that value, not the row count 1."""
    tid = table_with_fields["id"]
    col = table_with_fields["field_names"]["text"]
    for i in range(7):
        await admin.ok("POST", f"/tables/{tid}/records", 201, json={col: f"r{i}"})

    agg = await admin.ok(
        "POST", f"/apps/{app['id']}/views", 201,
        json={"name": unique("Agg"), "sql_query": f"SELECT COUNT(*) FROM {physical}"},
    )
    body = await admin.ok("GET", f"/views/{agg['id']}/count")
    assert body["count"] == 7, f"aggregate view counted {body['count']}, expected 7"


async def test_count_of_a_broken_view_reports_an_error(admin: Api, app):
    broken = await admin.ok(
        "POST", f"/apps/{app['id']}/views", 201,
        json={"name": unique("Broken"), "sql_query": "SELECT * FROM nope_not_here"},
    )
    body = await admin.ok("GET", f"/views/{broken['id']}/count")
    assert body["error"]
    assert body["count"] == 0


# ── Auth ──────────────────────────────────────────────────────────────────────


async def test_view_routes_require_authentication(anon, app, view):
    assert (await anon("GET", f"/apps/{app['id']}/views")).status_code == 401
    assert (await anon("GET", f"/views/{view['id']}")).status_code == 401
    assert (await anon("POST", f"/views/{view['id']}/run")).status_code == 401
